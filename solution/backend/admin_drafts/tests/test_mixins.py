import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory

from admin_drafts.mixins import DraftableAdminMixin
from admin_drafts.models import AdminDraft, AdminDraftConfiguration


class DraftConfigurationAdmin(DraftableAdminMixin, admin.ModelAdmin):
    fields = ("drafts_enabled", "retention_days", "max_attachment_size_mb")


class DraftRecoveryInline(admin.StackedInline):
    model = AdminDraft
    fk_name = "recovered_from"
    extra = 0
    max_num = 3
    fields = ("label",)


class DraftParentAdmin(DraftableAdminMixin, admin.ModelAdmin):
    fields = ("label",)
    inlines = (DraftRecoveryInline,)


@pytest.mark.django_db
def test_mixin_creates_new_object_draft_and_exposes_metadata():
    user = get_user_model().objects.create_superuser(username="root")
    request = RequestFactory().get("/admin/admin_drafts/admindraftconfiguration/add/")
    request.user = user
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)

    response = model_admin.add_view(request)

    assert response.status_code == 200
    assert response.context_data["admin_draft"].owner_id == user.pk
    assert response.context_data["admin_draft"].target_object_id is None
    assert response.context_data["admin_draft_id"]


@pytest.mark.django_db
def test_mixin_restores_existing_draft_values_without_saving_canonical_object():
    user = get_user_model().objects.create_superuser(username="root")
    configuration = AdminDraftConfiguration.get_solo()
    configuration.retention_days = 90
    configuration.save()
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)
    request = RequestFactory().get(f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/")
    request.user = user

    first_response = model_admin.change_view(request, str(configuration.pk))
    draft = first_response.context_data["admin_draft"]
    draft.payload = {"fields": {"drafts_enabled": False, "retention_days": 12, "max_attachment_size_mb": 10}}
    draft.save(update_fields=("payload",))

    second_request = RequestFactory().get(
        f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/?draft={draft.pk}"
    )
    second_request.user = user
    second_response = model_admin.change_view(second_request, str(configuration.pk))

    form = second_response.context_data["adminform"].form
    configuration.refresh_from_db()
    assert form.initial["retention_days"] == 12
    assert configuration.retention_days == 90


@pytest.mark.django_db
def test_mixin_reconstructs_new_inline_rows_from_resumed_draft():
    user = get_user_model().objects.create_superuser(username="root")
    if AdminDraft not in admin.site._registry:
        admin.site.register(AdminDraft, DraftParentAdmin)
    model_admin = DraftParentAdmin(AdminDraft, admin.site)
    first_request = RequestFactory().get("/admin/admin_drafts/admindraft/add/")
    first_request.user = user
    first_response = model_admin.add_view(first_request)
    draft = first_response.context_data["admin_draft"]
    inline_prefix = next(iter(draft.payload["inlines"]))
    draft.payload["inlines"][inline_prefix] = [
        {"label": "first"},
        {"label": "second"},
    ]
    draft.save(update_fields=("payload",))

    request = RequestFactory().get(f"/admin/admin_drafts/admindraft/add/?draft={draft.pk}")
    request.user = user
    response = model_admin.add_view(request)
    formset = response.context_data["inline_admin_formsets"][0].formset

    assert len(formset.forms) == 2
    assert [form.initial["label"] for form in formset.forms] == ["first", "second"]
