from datetime import timedelta
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.utils import timezone

from admin_drafts.models import AdminDraft, AdminDraftAttachment
from admin_drafts.services import create_draft, expire_drafts


@pytest.mark.django_db
def test_expire_drafts_deletes_due_content_and_attachment():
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
    assert not AdminDraft.objects.filter(pk=expired.pk).exists()
    assert not AdminDraftAttachment.objects.filter(draft_id=expired.pk).exists()
    assert AdminDraft.objects.filter(pk=future.pk).exists()
    assert expire_drafts(now=now, batch_size=1) == 0


@pytest.mark.django_db
def test_expire_drafts_rejects_non_positive_batch_size():
    with pytest.raises(ValueError, match="greater than zero"):
        expire_drafts(batch_size=0)


@pytest.mark.django_db
def test_expire_admin_drafts_command_returns_deleted_count():
    owner = get_user_model().objects.create_user(username="owner")
    content_type = ContentType.objects.get_for_model(AdminDraft)
    expired, _ = create_draft(owner, content_type, now=timezone.now() - timedelta(days=2))
    expired.expires_at = timezone.now() - timedelta(minutes=1)
    expired.save(update_fields=("expires_at",))
    output = StringIO()

    call_command("expire_admin_drafts", batch_size=1, stdout=output)

    assert "Deleted 1 Admin draft(s)." in output.getvalue()
