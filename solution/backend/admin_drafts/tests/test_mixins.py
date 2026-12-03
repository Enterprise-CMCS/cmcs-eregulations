import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.signing import loads
from django.test import RequestFactory

from admin_drafts.mixins import DraftableAdminMixin
from admin_drafts.models import AdminDraft, AdminDraftConfiguration
from admin_drafts.services import create_draft


class DraftConfigurationAdmin(DraftableAdminMixin, admin.ModelAdmin):
    fields = ("drafts_enabled", "retention_days", "max_attachment_size_mb")


class DraftOwnerInline(admin.StackedInline):
    model = AdminDraft
    fk_name = "owner"
    extra = 0
    max_num = 3
    fields = ("label",)


class DraftParentAdmin(DraftableAdminMixin, admin.ModelAdmin):
    fields = ("username",)
    inlines = (DraftOwnerInline,)


@pytest.mark.django_db
def test_mixin_creates_new_object_draft_and_exposes_metadata():
    user = get_user_model().objects.create_superuser(username="root")
    request = RequestFactory().get("/admin/admin_drafts/admindraftconfiguration/add/")
    request.user = user
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)

    response = model_admin.add_view(request)

    assert response.status_code == 200
    assert response.context_data["admin_draft_pending"] is True
    assert response.context_data["admin_draft_base_token"]
    assert not AdminDraft.objects.filter(owner=user).exists()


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
    metadata = loads(first_response.context_data["admin_draft_base_token"])
    draft, _ = create_draft(
        user,
        model_admin._draft_content_type(),
        target=configuration,
        payload=metadata["base_snapshot"],
        base_snapshot=metadata["base_snapshot"],
        label=metadata["label"],
    )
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
def test_mixin_displays_corrupt_draft_as_read_only_instead_of_failing_to_render():
    user = get_user_model().objects.create_superuser(username="root")
    configuration = AdminDraftConfiguration.get_solo()
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)
    first_request = RequestFactory().get(
        f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/"
    )
    first_request.user = user
    metadata = loads(model_admin.change_view(first_request, str(configuration.pk)).context_data[
        "admin_draft_base_token"
    ])
    draft, _ = create_draft(
        user,
        model_admin._draft_content_type(),
        target=configuration,
        payload={"fields": []},
        base_snapshot=metadata["base_snapshot"],
        label=metadata["label"],
    )

    request = RequestFactory().get(
        f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/?draft={draft.pk}"
    )
    request.user = user
    response = model_admin.change_view(request, str(configuration.pk))

    assert response.context_data["admin_draft_payload_invalid"] is True
    assert response.context_data["admin_form_read_only"] is True
    response.render()
    assert "Discard it to start a new draft" in response.content.decode()


@pytest.mark.django_db
def test_existing_draft_remains_readable_when_draft_persistence_is_disabled():
    user = get_user_model().objects.create_superuser(username="root")
    configuration = AdminDraftConfiguration.get_solo()
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)
    request = RequestFactory().get(f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/")
    request.user = user
    first_response = model_admin.change_view(request, str(configuration.pk))
    metadata = loads(first_response.context_data["admin_draft_base_token"])
    draft, _ = create_draft(
        user,
        model_admin._draft_content_type(),
        target=configuration,
        payload=metadata["base_snapshot"],
        base_snapshot=metadata["base_snapshot"],
        label=metadata["label"],
    )
    configuration.drafts_enabled = False
    configuration.save()

    request = RequestFactory().get(
        f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/?draft={draft.pk}"
    )
    request.user = user
    response = model_admin.change_view(request, str(configuration.pk))

    assert response.context_data["admin_draft"].pk == draft.pk
    assert response.context_data["admin_draft_persistence_disabled"] is True
    assert response.context_data["admin_form_read_only"] is True


@pytest.mark.django_db
def test_disabled_drafts_do_not_create_pending_form_state():
    user = get_user_model().objects.create_superuser(username="root")
    configuration = AdminDraftConfiguration.get_solo()
    configuration.drafts_enabled = False
    configuration.save()
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)
    request = RequestFactory().get("/admin/admin_drafts/admindraftconfiguration/add/")
    request.user = user

    response = model_admin.add_view(request)

    assert "admin_draft" not in response.context_data
    assert "admin_draft_pending" not in response.context_data
    assert not response.context_data.get("admin_form_read_only", False)
    assert all(not field.disabled for field in response.context_data["adminform"].form.fields.values())


@pytest.mark.django_db
def test_mixin_reconstructs_new_inline_rows_from_resumed_draft():
    user = get_user_model().objects.create_superuser(username="root")
    model_admin = DraftParentAdmin(get_user_model(), admin.site)
    first_request = RequestFactory().get("/admin/auth/user/add/")
    first_request.user = user
    first_response = model_admin.add_view(first_request)
    metadata = loads(first_response.context_data["admin_draft_base_token"])
    inline_prefix = next(iter(metadata["base_snapshot"]["inlines"]))
    draft, _ = create_draft(
        user,
        model_admin._draft_content_type(),
        payload=metadata["base_snapshot"],
        base_snapshot=metadata["base_snapshot"],
        label=metadata["label"],
    )
    draft.payload["inlines"][inline_prefix] = [
        {"label": "first"},
        {"label": "second"},
    ]
    draft.save(update_fields=("payload",))

    request = RequestFactory().get(f"/admin/auth/user/add/?draft={draft.pk}")
    request.user = user
    response = model_admin.add_view(request)
    formset = response.context_data["inline_admin_formsets"][0].formset

    assert len(formset.forms) == 2
    assert [form.initial["label"] for form in formset.forms] == ["first", "second"]
