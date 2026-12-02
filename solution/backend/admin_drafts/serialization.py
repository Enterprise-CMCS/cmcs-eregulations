"""Side-effect-free serialization helpers for draft-capable Admin forms."""

import json
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from uuid import UUID

from django import forms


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
    if inlines:
        payload["inlines"] = inlines
    return payload


def payload_revision(payload):
    """Return a deterministic revision for a JSON-compatible draft payload."""

    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(serialized.encode("utf-8")).hexdigest()


def payload_diff_paths(first, second, prefix=""):
    """Return stable field paths whose JSON values differ."""

    if isinstance(first, Mapping) and isinstance(second, Mapping):
        paths = set()
        for key in set(first) | set(second):
            path = f"{prefix}.{key}" if prefix else str(key)
            paths.update(payload_diff_paths(first.get(key), second.get(key), path))
        return paths
    if isinstance(first, list) and isinstance(second, list):
        paths = set()
        for index in range(max(len(first), len(second))):
            path = f"{prefix}.{index}" if prefix else str(index)
            first_value = first[index] if index < len(first) else None
            second_value = second[index] if index < len(second) else None
            paths.update(payload_diff_paths(first_value, second_value, path))
        return paths
    return set() if first == second else {prefix or "value"}
