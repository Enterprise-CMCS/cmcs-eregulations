import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.signing import loads
from django.test import RequestFactory

from admin_drafts.mixins import DraftableAdminMixin
from admin_drafts.models import AdminDraft, AdminDraftConfiguration
from admin_drafts.services import create_draft
from resources.models import PublicLink


class DraftConfigurationAdmin(DraftableAdminMixin, admin.ModelAdmin):
    fields = ("drafts_enabled", "retention_days", "max_attachment_size_mb")


class DraftPublicLinkAdmin(DraftableAdminMixin, admin.ModelAdmin):
    fields = ("title", "url")


def _request(path, user, data=None):
    request = RequestFactory().post(path, data or {})
    request.user = user
    request._dont_enforce_csrf_checks = True
    SessionMiddleware(lambda _: None).process_request(request)
    request.session.save()
    request._messages = FallbackStorage(request)
    return request


def _create_existing_draft(model_admin, user, configuration):
    request = RequestFactory().get("/admin/admin_drafts/admindraftconfiguration/change/")
    request.user = user
    response = model_admin.change_view(request, str(configuration.pk))
    metadata = loads(response.context_data["admin_draft_base_token"])
    return create_draft(
        user,
        model_admin._draft_content_type(),
        target=configuration,
        payload=metadata["base_snapshot"],
        base_snapshot=metadata["base_snapshot"],
        label=metadata["label"],
    )[0]


@pytest.mark.django_db
def test_explicit_admin_save_publishes_draft():
    user = get_user_model().objects.create_superuser(username="root")
    configuration = AdminDraftConfiguration.get_solo()
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)
    draft = _create_existing_draft(model_admin, user, configuration)

    request = _request(
        f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/",
        user,
        {
            "drafts_enabled": "on",
            "retention_days": "120",
            "max_attachment_size_mb": "10",
            "_save": "Save",
            "_admin_draft_id": str(draft.pk),
        },
    )
    response = model_admin.change_view(request, str(configuration.pk))

    configuration.refresh_from_db()
    assert response.status_code in {301, 302, 303, 307, 308}
    assert configuration.retention_days == 120
    assert not AdminDraft.objects.filter(pk=draft.pk).exists()


@pytest.mark.django_db
def test_explicit_admin_save_publishes_lazy_created_new_object_draft():
    user = get_user_model().objects.create_superuser(username="root")
    model_admin = DraftPublicLinkAdmin(PublicLink, admin.site)
    get_request = RequestFactory().get("/admin/resources/publiclink/add/")
    get_request.user = user
    pending = model_admin.add_view(get_request)
    metadata = loads(pending.context_data["admin_draft_base_token"])
    draft, _ = create_draft(
        user,
        model_admin._draft_content_type(),
        payload={"fields": {"title": "Saved public link", "url": ""}},
        base_snapshot=metadata["base_snapshot"],
        label=metadata["label"],
    )

    request = _request(
        "/admin/resources/publiclink/add/",
        user,
        {"title": "Saved public link", "url": "", "_save": "Save", "_admin_draft_id": str(draft.pk)},
    )
    response = model_admin.add_view(request)

    assert response.status_code in {301, 302, 303, 307, 308}
    saved_link = PublicLink.objects.get(title="Saved public link")
    assert saved_link.pk is not None
    assert not AdminDraft.objects.filter(pk=draft.pk).exists()


@pytest.mark.django_db
def test_explicit_admin_save_is_blocked_when_draft_persistence_is_disabled():
    user = get_user_model().objects.create_superuser(username="root")
    configuration = AdminDraftConfiguration.get_solo()
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)
    draft = _create_existing_draft(model_admin, user, configuration)
    configuration.drafts_enabled = False
    configuration.save()

    request = _request(
        f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/?draft={draft.pk}",
        user,
        {
            "drafts_enabled": "on",
            "retention_days": "120",
            "max_attachment_size_mb": "10",
            "_save": "Save",
            "_admin_draft_id": str(draft.pk),
        },
    )
    response = model_admin.change_view(request, str(configuration.pk))

    configuration.refresh_from_db()
    assert response.status_code == 302
    assert configuration.retention_days == 90
    assert AdminDraft.objects.filter(pk=draft.pk).exists()


@pytest.mark.django_db
def test_explicit_admin_save_without_a_draft_works_when_drafts_are_disabled():
    user = get_user_model().objects.create_superuser(username="root")
    configuration = AdminDraftConfiguration.get_solo()
    configuration.drafts_enabled = False
    configuration.save()
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)
    request = _request(
        f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/",
        user,
        {
            "retention_days": "120",
            "max_attachment_size_mb": "10",
            "_save": "Save",
        },
    )

    response = model_admin.change_view(request, str(configuration.pk))

    configuration.refresh_from_db()
    assert response.status_code in {301, 302, 303, 307, 308}
    assert configuration.retention_days == 120
    assert configuration.drafts_enabled is False
    assert not AdminDraft.objects.filter(owner=user).exists()


@pytest.mark.django_db
def test_canonical_change_conflict_blocks_publication_and_preserves_newer_value():
    user = get_user_model().objects.create_superuser(username="root")
    configuration = AdminDraftConfiguration.get_solo()
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)
    draft = _create_existing_draft(model_admin, user, configuration)

    configuration.retention_days = 300
    configuration.save()
    request = _request(
        f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/?draft={draft.pk}",
        user,
        {
            "drafts_enabled": "on",
            "retention_days": "120",
            "max_attachment_size_mb": "10",
            "_save": "Save",
            "_admin_draft_id": str(draft.pk),
        },
    )

    response = model_admin.change_view(request, str(configuration.pk))

    configuration.refresh_from_db()
    draft.refresh_from_db()
    assert response.status_code == 302
    assert "conflict=1" in response["Location"]
    assert configuration.retention_days == 300
    assert AdminDraft.objects.filter(pk=draft.pk).exists()


@pytest.mark.django_db
def test_current_version_link_bypasses_draft_restoration():
    user = get_user_model().objects.create_superuser(username="root")
    configuration = AdminDraftConfiguration.get_solo()
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)
    draft = _create_existing_draft(model_admin, user, configuration)
    draft.payload = {"fields": {"drafts_enabled": False, "retention_days": 12, "max_attachment_size_mb": 10}}
    draft.save(update_fields=("payload",))
    configuration.retention_days = 300
    configuration.save()

    request = RequestFactory().get(
        f"/admin/admin_drafts/admindraftconfiguration/{configuration.pk}/change/?view_current=1"
    )
    request.user = user
    response = model_admin.change_view(request, str(configuration.pk))

    assert "admin_draft" not in response.context_data
    assert response.context_data["adminform"].form.initial["retention_days"] == 300
    assert response.context_data["admin_view_current"] is True
    assert response.context_data["admin_view_current_edit_url"].endswith(f"?draft={draft.pk}")
    response.render()
    content = response.content.decode()
    assert "You're viewing the currently saved version" in content
    assert f'?draft={draft.pk}' in content
    assert 'data-admin-view-current-edit' in content
    assert 'a:not([data-admin-view-current-edit])' in content
    assert "beforeinput" in content
