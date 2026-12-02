from django import forms
from django.forms import formset_factory
from django.http import QueryDict

from admin_drafts.models import AdminDraft
from admin_drafts.serialization import payload_revision, serialize_form_payload


class ExampleForm(forms.Form):
    title = forms.CharField()
    enabled = forms.BooleanField(required=False)
    subjects = forms.ModelMultipleChoiceField(queryset=AdminDraft.objects.all())


class InlineForm(forms.Form):
    name = forms.CharField()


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


def test_payload_revision_is_deterministic_for_mapping_order():
    first = {"fields": {"title": "Draft", "enabled": True}}
    second = {"fields": {"enabled": True, "title": "Draft"}}

    assert payload_revision(first) == payload_revision(second)
