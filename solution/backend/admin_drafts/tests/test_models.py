import uuid

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType

from admin_drafts.models import AdminDraft, AdminDraftAttachment


@pytest.mark.django_db
def test_admin_draft_supports_new_object_payloads():
    user = get_user_model().objects.create_user(username="draft-owner")
    content_type = ContentType.objects.get_for_model(AdminDraft)

    draft = AdminDraft.objects.create(
        owner=user,
        content_type=content_type,
        label="New draft",
        payload={"fields": {"title": "Unpublished"}},
    )

    assert isinstance(draft.pk, uuid.UUID)
    assert draft.target_object_id is None
    assert draft.status == AdminDraft.STATUS_ACTIVE
    assert draft.payload["fields"]["title"] == "Unpublished"


@pytest.mark.django_db
def test_admin_draft_attachment_is_one_to_one_and_stores_bytes():
    user = get_user_model().objects.create_user(username="draft-owner")
    content_type = ContentType.objects.get_for_model(AdminDraft)
    draft = AdminDraft.objects.create(owner=user, content_type=content_type)

    attachment = AdminDraftAttachment.objects.create(
        draft=draft,
        field_name="file_upload",
        original_filename="document.txt",
        content_type="text/plain",
        size=4,
        sha256="a" * 64,
        content_bytes=b"data",
    )

    assert draft.attachment == attachment
    assert attachment.content_bytes == b"data"
    assert AdminDraftAttachment.objects.filter(draft=draft).count() == 1
