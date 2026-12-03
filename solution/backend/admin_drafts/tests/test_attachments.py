import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from admin_drafts.models import AdminDraft, AdminDraftAttachment, AdminDraftConfiguration
from admin_drafts.services import create_draft


@pytest.fixture
def owner(db):
    return get_user_model().objects.create_user(username="owner", is_staff=True)


@pytest.fixture
def draft(owner):
    content_type = ContentType.objects.get_for_model(AdminDraft)
    return create_draft(owner, content_type)[0]


@pytest.mark.django_db
def test_attachment_endpoint_stores_bytes_without_creating_canonical_data(owner, draft):
    client = Client()
    client.force_login(owner)
    uploaded = SimpleUploadedFile("draft.txt", b"draft content", content_type="text/plain")

    response = client.post(
        reverse("admin_drafts:attachment", args=[draft.pk]),
        {"file": uploaded, "field_name": "file_upload"},
    )

    assert response.status_code == 200
    attachment = AdminDraftAttachment.objects.get(draft=draft)
    assert bytes(attachment.content_bytes) == b"draft content"
    assert response.json()["original_filename"] == "draft.txt"
    draft.refresh_from_db()
    assert response.json()["draft_revision"] == draft.draft_revision == 1


@pytest.mark.django_db
def test_attachment_endpoint_rejects_files_over_configured_limit(owner, draft):
    config = AdminDraftConfiguration.get_solo()
    config.max_attachment_size_mb = 1
    config.save()
    client = Client()
    client.force_login(owner)
    uploaded = SimpleUploadedFile("large.txt", b"x" * (1024 * 1024 + 1), content_type="text/plain")

    response = client.post(
        reverse("admin_drafts:attachment", args=[draft.pk]),
        {"file": uploaded, "field_name": "file_upload"},
    )

    assert response.status_code == 400
    assert not AdminDraftAttachment.objects.filter(draft=draft).exists()


@pytest.mark.django_db
def test_attachment_endpoint_rejects_upload_when_drafts_are_disabled(owner, draft):
    config = AdminDraftConfiguration.get_solo()
    config.drafts_enabled = False
    config.save()
    client = Client()
    client.force_login(owner)
    uploaded = SimpleUploadedFile("draft.txt", b"draft content", content_type="text/plain")

    response = client.post(
        reverse("admin_drafts:attachment", args=[draft.pk]),
        {"file": uploaded, "field_name": "file_upload"},
    )

    assert response.status_code == 400
    assert not AdminDraftAttachment.objects.filter(draft=draft).exists()
