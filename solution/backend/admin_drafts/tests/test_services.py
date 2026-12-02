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
    recover_draft,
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
def test_non_owner_cannot_save_or_discard_draft(users, content_type):
    owner, other, _ = users
    draft, _ = create_draft(owner, content_type)

    with pytest.raises(DraftAccessError):
        save_draft(draft, other, {})
    with pytest.raises(DraftAccessError):
        discard_draft(draft, other)


@pytest.mark.django_db
def test_superuser_must_recover_before_editing_another_users_draft(users, content_type):
    owner, _, superuser = users
    draft, _ = create_draft(owner, content_type)

    with pytest.raises(DraftAccessError):
        save_draft(draft, superuser, {"fields": {"title": "Changed"}})


@pytest.mark.django_db
def test_only_draft_owner_can_save_attachment_bytes(users, content_type):
    owner, other, superuser = users
    draft, _ = create_draft(owner, content_type)

    for user in (other, superuser):
        uploaded = SimpleUploadedFile("draft.txt", b"data", content_type="text/plain")
        with pytest.raises(DraftAccessError):
            save_attachment(draft, user, uploaded, field_name="file_upload")

    assert not AdminDraftAttachment.objects.filter(draft=draft).exists()


@pytest.mark.django_db
def test_disabled_configuration_blocks_new_draft_and_persistence_operations(users, content_type):
    owner, _, superuser = users
    draft, _ = create_draft(owner, content_type)
    config = AdminDraftConfiguration.get_solo()
    config.drafts_enabled = False
    config.save()

    with pytest.raises(DraftStateError, match="disabled"):
        create_draft(owner, content_type)
    with pytest.raises(DraftStateError, match="disabled"):
        save_draft(draft, owner, {})
    with pytest.raises(DraftStateError, match="disabled"):
        recover_draft(draft, superuser)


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

    discarded = discard_draft(draft, owner)
    discarded.refresh_from_db()

    assert discarded.status == AdminDraft.STATUS_DISCARDED
    assert discarded.payload == {}
    assert not AdminDraftAttachment.objects.filter(draft=discarded).exists()


@pytest.mark.django_db
def test_superuser_recovers_by_cloning_draft(users, content_type):
    owner, _, superuser = users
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

    recovered = recover_draft(draft, superuser)

    assert recovered.pk != draft.pk
    assert recovered.owner_id == superuser.pk
    assert recovered.recovered_from_id == draft.pk
    assert recovered.payload == draft.payload
    assert bytes(recovered.attachment.content_bytes) == b"data"
