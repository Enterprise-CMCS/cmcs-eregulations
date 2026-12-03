"""Side-effect-free serialization and merge helpers for Admin drafts."""

import json
from collections.abc import Mapping
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from uuid import UUID

from django import forms

_MISSING = object()


def _payload_values_equal(first, second):
    if first is _MISSING or second is _MISSING:
        return first is second
    if isinstance(first, Mapping) and isinstance(second, Mapping):
        return first.keys() == second.keys() and all(
            _payload_values_equal(first[key], second[key]) for key in first
        )
    if isinstance(first, (list, tuple)) and isinstance(second, (list, tuple)):
        return len(first) == len(second) and all(
            _payload_values_equal(left, right) for left, right in zip(first, second)
        )
    if isinstance(first, (int, float, Decimal)) and not isinstance(first, bool) and isinstance(second, str):
        try:
            return Decimal(str(first)) == Decimal(second)
        except InvalidOperation:
            return False
    if isinstance(second, (int, float, Decimal)) and not isinstance(second, bool) and isinstance(first, str):
        try:
            return Decimal(str(second)) == Decimal(first)
        except InvalidOperation:
            return False
    return first == second


def payloads_equal(first, second):
    """Compare form payload values while tolerating browser numeric strings."""

    return _payload_values_equal(first, second)


def _display_conflict_path(path):
    root, separator, label = path.partition(".")
    if separator and root in {"fields", "many_to_many", "inlines", "file_fields"}:
        return label
    return path


def validate_draft_payload(payload):
    """Reject malformed serialized form sections before storing or restoring them."""

    if not isinstance(payload, Mapping):
        raise ValueError("Draft payload must be an object.")
    if set(payload) - {"fields", "many_to_many", "inlines", "file_fields"}:
        raise ValueError("Draft payload contains an unsupported section.")

    for section in ("fields", "many_to_many", "file_fields", "inlines"):
        if section in payload and not isinstance(payload[section], Mapping):
            raise ValueError(f"Draft payload section '{section}' must be an object.")

    for values in payload.get("many_to_many", {}).values():
        if not isinstance(values, list):
            raise ValueError("Draft multiple-selection values must be arrays.")

    for rows in payload.get("inlines", {}).values():
        if not isinstance(rows, list) or any(not isinstance(row, Mapping) for row in rows):
            raise ValueError("Draft inline groups must contain arrays of objects.")

    if any(not isinstance(value, str) for value in payload.get("file_fields", {}).values()):
        raise ValueError("Draft file identities must be strings.")

    return payload


def _json_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    if hasattr(value, "pk"):
        return _json_value(value.pk)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_value(item) for item in value]
    return value


def _field_value(data, key, field, initial=None):
    if data is None:
        value = initial if initial is not None else field.initial
        if isinstance(field, (forms.MultipleChoiceField, forms.ModelMultipleChoiceField)) and value is None:
            return []
        return _json_value(value)

    if hasattr(data, "getlist"):
        values = data.getlist(key)
        present = key in data
    else:
        raw_value = data.get(key)
        values = raw_value if isinstance(raw_value, list) else [raw_value] if raw_value is not None else []
        present = key in data

    if isinstance(field, forms.BooleanField):
        return bool(values) and str(values[-1]).lower() not in {"", "0", "false", "off", "no"}
    if isinstance(field, (forms.MultipleChoiceField, forms.ModelMultipleChoiceField)) or getattr(
        field.widget, "allow_multiple_selected", False
    ):
        return [_json_value(value) for value in values]
    if not present:
        return False if isinstance(field, forms.BooleanField) else ""
    return _json_value(values[-1] if values else "")


def _serialize_fields(form, data=None, prefix=""):
    fields = {}
    many_to_many = {}
    for name, field in form.fields.items():
        if isinstance(field, forms.FileField):
            continue
        key = form.add_prefix(name) if data is not None else name
        value = _field_value(data, key, field, form.initial.get(name))
        if isinstance(field, forms.ModelMultipleChoiceField):
            many_to_many[name] = value
        else:
            fields[name] = value
    return fields, many_to_many


def _file_field_values(form):
    file_fields = {}
    instance = getattr(form, "instance", None)
    for name, field in form.fields.items():
        if not isinstance(field, forms.FileField):
            continue
        value = form.initial.get(name)
        file_name = getattr(value, "name", None) or getattr(instance, "file_name", "") or ""
        identity = {"name": str(file_name)}
        if file_name and instance is not None:
            updated_at = getattr(instance, "updated_at", None)
            if updated_at:
                identity["updated_at"] = _json_value(updated_at)
        file_fields[name] = json.dumps(identity, ensure_ascii=False, sort_keys=True)
    return file_fields


def serialize_form_payload(form, formsets=()):
    """Serialize a bound or unbound form without cleaning or saving it."""

    data = form.data if form.is_bound else None
    fields, many_to_many = _serialize_fields(form, data=data)
    inlines = {}
    for formset in formsets:
        rows = []
        for child_form in formset.forms:
            child_data = child_form.data if child_form.is_bound else None
            child_fields, child_many_to_many = _serialize_fields(
                child_form,
                data=child_data,
            )
            row = {**child_fields, **child_many_to_many}
            if formset.can_delete:
                row["DELETE"] = _field_value(
                    child_data,
                    child_form.add_prefix("DELETE"),
                    forms.BooleanField(required=False),
                    child_form.initial.get("DELETE", False),
                )
            rows.append(row)
        inlines[formset.prefix] = rows

    payload = {"fields": fields}
    if many_to_many:
        payload["many_to_many"] = many_to_many
    file_fields = _file_field_values(form)
    if file_fields:
        payload["file_fields"] = file_fields
    if inlines:
        payload["inlines"] = inlines
    return payload


def three_way_merge_payload(base, current, draft, choices=None):
    """Merge disjoint JSON mapping changes and describe values needing a choice.

    Lists are treated as atomic values. This avoids positional inline/M2M merges
    until those collections have stable row/member identity.
    """

    choices = choices or {}
    conflicts = []

    def clone(value):
        return _MISSING if value is _MISSING else deepcopy(value)

    def display(value):
        if value is _MISSING:
            return "(not present)"
        if value is None or value == "":
            return "(empty)"
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
        return str(value)

    def merge(base_value, current_value, draft_value, path):
        if _payload_values_equal(draft_value, base_value):
            return clone(current_value)
        if _payload_values_equal(current_value, base_value):
            return clone(draft_value)
        if _payload_values_equal(current_value, draft_value):
            return clone(current_value)

        values = (base_value, current_value, draft_value)
        if any(isinstance(value, Mapping) for value in values if value is not _MISSING) and all(
            value is _MISSING or isinstance(value, Mapping) for value in values
        ):
            merged = {}
            keys = set().union(*(value.keys() for value in values if isinstance(value, Mapping)))
            for key in sorted(keys, key=str):
                result = merge(
                    base_value.get(key, _MISSING) if isinstance(base_value, Mapping) else _MISSING,
                    current_value.get(key, _MISSING) if isinstance(current_value, Mapping) else _MISSING,
                    draft_value.get(key, _MISSING) if isinstance(draft_value, Mapping) else _MISSING,
                    f"{path}.{key}" if path else str(key),
                )
                if result is not _MISSING:
                    merged[key] = result
            return merged

        choice_path = path or "value"
        selected = choices.get(choice_path)
        if selected == "current":
            return clone(current_value)
        if selected == "draft":
            return clone(draft_value)

        conflicts.append({
            "path": path or "value",
            "display_path": _display_conflict_path(path or "value"),
            "choice_key": sha256((path or "value").encode("utf-8")).hexdigest()[:16],
            "base": None if base_value is _MISSING else clone(base_value),
            "current": None if current_value is _MISSING else clone(current_value),
            "draft": None if draft_value is _MISSING else clone(draft_value),
            "base_present": base_value is not _MISSING,
            "current_present": current_value is not _MISSING,
            "draft_present": draft_value is not _MISSING,
            "base_display": display(base_value),
            "current_display": display(current_value),
            "draft_display": display(draft_value),
        })
        return clone(draft_value)

    merged = merge(base, current, draft, "")
    conflicts.sort(key=lambda conflict: conflict["path"])
    return merged, conflicts


def payload_digest(payload):
    """Return a stable digest for optimistic checks of a serialized payload."""

    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(serialized.encode("utf-8")).hexdigest()
