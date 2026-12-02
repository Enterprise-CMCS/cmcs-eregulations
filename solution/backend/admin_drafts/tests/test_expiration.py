from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from admin_drafts.models import AdminDraft, AdminDraftAttachment
from admin_drafts.services import create_draft, expire_drafts


@pytest.mark.django_db
def test_expire_drafts_clears_due_content_and_attachment_but_keeps_metadata():
    owner = get_user_model().objects.create_user(username="owner")
    content_type = ContentType.objects.get_for_model(AdminDraft)
    now = timezone.now()
    expired, _ = create_draft(owner, content_type, payload={"fields": {"title": "Old"}}, now=now - timedelta(days=2))
    expired.expires_at = now - timedelta(minutes=1)
    expired.save(update_fields=("expires_at",))
    AdminDraftAttachment.objects.create(
        draft=expired,
        field_name="file_upload",
        original_filename="old.txt",
        content_type="text/plain",
        size=3,
        sha256="a" * 64,
        content_bytes=b"old",
    )
    future, _ = create_draft(owner, content_type, payload={"fields": {"title": "Future"}}, now=now)

    assert expire_drafts(now=now, batch_size=1) == 1
    expired.refresh_from_db()
    future.refresh_from_db()
    assert expired.status == AdminDraft.STATUS_EXPIRED
    assert expired.payload == {}
    assert expired.owner_id == owner.pk
    assert not AdminDraftAttachment.objects.filter(draft=expired).exists()
    assert future.status == AdminDraft.STATUS_ACTIVE
    assert expire_drafts(now=now, batch_size=1) == 0
