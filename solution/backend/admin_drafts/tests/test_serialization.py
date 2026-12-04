import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from django import forms
from django.forms import formset_factory
from django.http import QueryDict

from admin_drafts.models import AdminDraft
from admin_drafts.serialization import (
    payload_digest,
    payloads_equal,
    serialize_form_payload,
    three_way_merge_payload,
    validate_draft_payload,
)


class ExampleForm(forms.Form):
    title = forms.CharField()
    enabled = forms.BooleanField(required=False)
    subjects = forms.ModelMultipleChoiceField(queryset=AdminDraft.objects.all())


class InlineForm(forms.Form):
    name = forms.CharField()


class FileUploadForm(forms.Form):
    file_upload = forms.FileField(required=False)


def test_serialize_bound_form_preserves_scalar_boolean_and_multiple_values():
    data = QueryDict("title=Draft&enabled=on&subjects=1&subjects=2")
    form = ExampleForm(data)

    payload = serialize_form_payload(form)

    assert payload == {
        "fields": {"title": "Draft", "enabled": True},
        "many_to_many": {"subjects": ["1", "2"]},
    }


def test_serialize_formset_preserves_rows_and_delete_flags():
    formset_class = formset_factory(InlineForm, extra=0, can_delete=True)
    data = QueryDict(
        "rows-TOTAL_FORMS=2&rows-INITIAL_FORMS=0&rows-MIN_NUM_FORMS=0&rows-MAX_NUM_FORMS="
        "&rows-0-name=one&rows-1-name=two&rows-1-DELETE=on"
    )
    formset = formset_class(data, prefix="rows")
    form = forms.Form()

    payload = serialize_form_payload(form, formsets=[formset])

    assert payload["inlines"] == {
        "rows": [
            {"name": "one", "DELETE": False},
            {"name": "two", "DELETE": True},
        ]
    }


def test_three_way_merge_keeps_disjoint_field_changes():
    base = {"fields": {"title": "base", "summary": "base"}}
    current = {"fields": {"title": "canonical", "summary": "base"}}
    draft = {"fields": {"title": "base", "summary": "draft"}}

    merged, conflicts = three_way_merge_payload(base, current, draft)

    assert merged == {"fields": {"title": "canonical", "summary": "draft"}}
    assert conflicts == []


def test_three_way_merge_auto_resolves_identical_changes():
    base = {"fields": {"title": "base"}}
    current = {"fields": {"title": "same"}}
    draft = {"fields": {"title": "same"}}

    merged, conflicts = three_way_merge_payload(base, current, draft)

    assert merged == current
    assert conflicts == []


def test_three_way_merge_treats_browser_numeric_strings_as_unchanged_values():
    base = {"fields": {"quantity": 10}}
    current = {"fields": {"quantity": 20}}
    draft = {"fields": {"quantity": "10"}}

    merged, conflicts = three_way_merge_payload(base, current, draft)

    assert merged == current
    assert conflicts == []


def test_three_way_merge_reports_and_resolves_true_field_conflict():
    base = {"fields": {"title": "base"}}
    current = {"fields": {"title": "canonical"}}
    draft = {"fields": {"title": "draft"}}

    merged, conflicts = three_way_merge_payload(base, current, draft)

    assert merged == draft
    assert conflicts == [{
        "path": "fields.title",
        "display_path": "title",
        "choice_key": "0394040568788875",
        "base": "base",
        "current": "canonical",
        "draft": "draft",
        "base_present": True,
        "current_present": True,
        "draft_present": True,
        "base_display": "base",
        "current_display": "canonical",
        "draft_display": "draft",
    }]

    resolved, remaining = three_way_merge_payload(base, current, draft, {"fields.title": "current"})

    assert resolved == current
    assert remaining == []


def test_three_way_merge_treats_inline_lists_as_one_safe_conflict_group():
    base = {"inlines": {"rows": [{"id": "1", "name": "base"}]}}
    current = {"inlines": {"rows": [{"id": "1", "name": "canonical"}]}}
    draft = {"inlines": {"rows": [{"id": "1", "name": "draft"}]}}

    _, conflicts = three_way_merge_payload(base, current, draft)

    assert len(conflicts) == 1
    assert conflicts[0]["path"] == "inlines.rows"


def test_payload_digest_is_stable_across_mapping_order():
    first = {"fields": {"title": "Draft", "enabled": True}}
    second = {"fields": {"enabled": True, "title": "Draft"}}

    assert payload_digest(first) == payload_digest(second)


def test_payloads_equal_normalizes_numeric_values_from_browser_forms():
    assert payloads_equal({"fields": {"quantity": 10}}, {"fields": {"quantity": "10"}})


def test_file_field_snapshot_uses_file_name_and_canonical_update_time():
    form = FileUploadForm()
    form.instance = SimpleNamespace(
        file_name="policy.pdf",
        updated_at=datetime(2026, 12, 3, 10, 30),
    )

    payload = serialize_form_payload(form)

    assert json.loads(payload["file_fields"]["file_upload"]) == {
        "name": "policy.pdf",
        "updated_at": "2026-12-03T10:30:00",
    }


@pytest.mark.parametrize("payload", [
    {"fields": []},
    {"many_to_many": {"subjects": "1"}},
    {"inlines": {"rows": [{"name": "one"}, None]}},
    {"file_fields": {"file_upload": {"name": "policy.pdf"}}},
    {"unsupported": {}},
])
def test_validate_draft_payload_rejects_malformed_sections(payload):
    with pytest.raises(ValueError):
        validate_draft_payload(payload)


def test_validate_draft_payload_accepts_empty_multiple_select_and_inline_rows():
    payload = {
        "fields": {"title": "Draft"},
        "many_to_many": {"subjects": []},
        "inlines": {"rows": []},
    }

    assert validate_draft_payload(payload) is payload


def test_staged_file_and_canonical_file_change_is_a_single_conflict():
    base = {"file_fields": {"file_upload": '{"name": "old.pdf"}'}}
    current = {"file_fields": {"file_upload": '{"name": "current.pdf"}'}}
    draft = {"file_fields": {"file_upload": '{"staged_file": "draft.pdf"}'}}

    _, conflicts = three_way_merge_payload(base, current, draft)

    assert len(conflicts) == 1
    assert conflicts[0]["path"] == "file_fields.file_upload"
