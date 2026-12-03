from datetime import datetime

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from admin_drafts.models import AdminDraft, AdminDraftAttachment, AdminDraftConfiguration
from admin_drafts.services import (
    DraftAccessError,
    DraftRevisionConflict,
    DraftStateError,
    create_draft,
    discard_draft,
    rebase_draft,
    save_attachment,
    save_draft,
)


@pytest.fixture
def users(db):
    user_model = get_user_model()
    return (
        user_model.objects.create_user(username="owner"),
        user_model.objects.create_user(username="other"),
        user_model.objects.create_superuser(username="root"),
    )


@pytest.fixture
def content_type():
    return ContentType.objects.get_for_model(AdminDraft)


@pytest.mark.django_db
def test_existing_object_draft_is_reused_and_new_object_drafts_are_distinct(users, content_type):
    owner, _, _ = users
    target = AdminDraft.objects.create(owner=owner, content_type=content_type)
    first, created = create_draft(owner, content_type, target=target)
    second, created_again = create_draft(owner, content_type, target=target)
    new_first, _ = create_draft(owner, content_type)
    new_second, _ = create_draft(owner, content_type)

    assert created is True
    assert created_again is False
    assert first.pk == second.pk
    assert new_first.pk != new_second.pk


@pytest.mark.django_db
def test_save_draft_increments_revision_and_refreshes_expiry(users, content_type):
    owner, _, _ = users
    start = timezone.make_aware(datetime(2026, 1, 1, 12, 0), timezone.get_current_timezone())
    draft, _ = create_draft(owner, content_type, now=start)

    saved = save_draft(draft, owner, {"fields": {"title": "Updated"}}, expected_revision=0, now=start)

    assert saved.draft_revision == 1
    assert saved.payload == {"fields": {"title": "Updated"}}
    assert saved.expires_at > start

    with pytest.raises(DraftRevisionConflict):
        save_draft(saved, owner, {"fields": {"title": "Stale"}}, expected_revision=0)


@pytest.mark.django_db
def test_rebase_draft_updates_payload_and_base_without_publishing(users, content_type):
    owner, _, _ = users
    draft, _ = create_draft(owner, content_type, payload={"fields": {"title": "Draft"}})
    merged_payload = {"fields": {"title": "Draft", "summary": "Current"}}
    current_snapshot = {"fields": {"title": "Original", "summary": "Current"}}

    rebased = rebase_draft(
        draft,
        owner,
        merged_payload,
        current_snapshot,
        expected_revision=0,
    )

    assert rebased.payload == merged_payload
    assert rebased.base_snapshot == current_snapshot
    assert rebased.draft_revision == 1
    assert AdminDraft.objects.filter(pk=draft.pk).exists()

    with pytest.raises(DraftRevisionConflict):
        rebase_draft(draft, owner, {}, {}, expected_revision=0)


@pytest.mark.django_db
def test_rebase_can_discard_a_staged_attachment_when_current_file_is_kept(users, content_type):
    owner, _, _ = users
    baseline = {"file_fields": {"file_upload": '{"name": "old.pdf"}'}}
    draft, _ = create_draft(owner, content_type, base_snapshot=baseline)
    attachment = AdminDraftAttachment.objects.create(
        draft=draft,
        field_name="file_upload",
        original_filename="staged.pdf",
        content_type="application/pdf",
        size=4,
        sha256="b" * 64,
        content_bytes=b"data",
    )
    current = {"file_fields": {"file_upload": '{"name": "current.pdf"}'}}

    rebased = rebase_draft(
        draft,
        owner,
        {"file_fields": {"file_upload": "staged marker"}},
        current,
        expected_revision=0,
        discard_attachment=True,
    )

    assert rebased.payload == current
    assert not AdminDraftAttachment.objects.filter(pk=attachment.pk).exists()


@pytest.mark.django_db
def test_non_owner_cannot_save_or_discard_draft(users, content_type):
    owner, other, _ = users
    draft, _ = create_draft(owner, content_type)

    with pytest.raises(DraftAccessError):
        save_draft(draft, other, {}, expected_revision=0)
    with pytest.raises(DraftAccessError):
        discard_draft(draft, other)


@pytest.mark.django_db
def test_superuser_can_edit_another_users_draft(users, content_type):
    owner, _, superuser = users
    draft, _ = create_draft(owner, content_type)

    saved = save_draft(draft, superuser, {"fields": {"title": "Changed"}}, expected_revision=0)

    assert saved.last_saved_by_id == superuser.pk


@pytest.mark.django_db
def test_owner_and_superuser_can_save_attachment_bytes(users, content_type):
    owner, other, superuser = users
    draft, _ = create_draft(owner, content_type)

    uploaded = SimpleUploadedFile("draft.txt", b"data", content_type="text/plain")
    with pytest.raises(DraftAccessError):
        save_attachment(
            draft,
            other,
            uploaded,
            field_name="file_upload",
            expected_revision=0,
            expected_attachment=None,
        )

    save_attachment(
        draft,
        superuser,
        uploaded,
        field_name="file_upload",
        expected_revision=0,
        expected_attachment=None,
    )
    assert AdminDraftAttachment.objects.filter(draft=draft).exists()
    draft.refresh_from_db()
    assert draft.last_saved_by_id == superuser.pk
    assert draft.draft_revision == 1
    assert draft.expires_at > timezone.now()


@pytest.mark.parametrize("field_name", ["", "x" * 101])
@pytest.mark.django_db
def test_save_attachment_rejects_invalid_field_name(users, content_type, field_name):
    owner, _, _ = users
    draft, _ = create_draft(owner, content_type)
    uploaded = SimpleUploadedFile("draft.txt", b"data", content_type="text/plain")

    with pytest.raises(DraftStateError, match="field name"):
        save_attachment(
            draft,
            owner,
            uploaded,
            field_name=field_name,
            expected_revision=0,
            expected_attachment=None,
        )


@pytest.mark.django_db
def test_disabled_configuration_blocks_new_draft_and_persistence_operations(users, content_type):
    owner, _, _ = users
    draft, _ = create_draft(owner, content_type)
    config = AdminDraftConfiguration.get_solo()
    config.drafts_enabled = False
    config.save()

    with pytest.raises(DraftStateError, match="disabled"):
        create_draft(owner, content_type)
    with pytest.raises(DraftStateError, match="disabled"):
        save_draft(draft, owner, {}, expected_revision=0)


@pytest.mark.django_db
def test_discard_clears_payload_and_attachment(users, content_type):
    owner, _, _ = users
    draft, _ = create_draft(owner, content_type, payload={"fields": {"title": "Draft"}})
    AdminDraftAttachment.objects.create(
        draft=draft,
        field_name="file_upload",
        original_filename="draft.txt",
        content_type="text/plain",
        size=4,
        sha256="a" * 64,
        content_bytes=b"data",
    )

    draft_pk = draft.pk
    discard_draft(draft, owner)
    assert not AdminDraft.objects.filter(pk=draft_pk).exists()
    assert not AdminDraftAttachment.objects.filter(draft_id=draft_pk).exists()
