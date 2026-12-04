import json

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from admin_drafts.models import AdminDraftAttachment, AdminDraftConfiguration
from admin_drafts.services import create_draft, save_draft
from resources.models import InternalFile


@pytest.fixture
def owner(db):
    return get_user_model().objects.create_user(username="owner", is_staff=True)


@pytest.fixture
def draft(owner):
    content_type = ContentType.objects.get_for_model(InternalFile)
    return create_draft(owner, content_type)[0]


def _upload_data(uploaded, *, field_name="file_upload", expected_revision=0, expected_attachment=None):
    return {
        "file": uploaded,
        "field_name": field_name,
        "expected_revision": str(expected_revision),
        "expected_attachment": json.dumps(expected_attachment),
    }


@pytest.mark.django_db
def test_attachment_endpoint_stores_bytes_without_creating_canonical_data(owner, draft):
    client = Client()
    client.force_login(owner)
    uploaded = SimpleUploadedFile("draft.txt", b"draft content", content_type="text/plain")

    response = client.post(
        reverse("admin_drafts:attachment", args=[draft.pk]),
        _upload_data(uploaded),
    )

    assert response.status_code == 200
    attachment = AdminDraftAttachment.objects.get(draft=draft)
    assert bytes(attachment.content_bytes) == b"draft content"
    assert response.json()["original_filename"] == "draft.txt"
    assert response.json()["attachment"]["sha256"] == attachment.sha256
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
        _upload_data(uploaded),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "The draft operation could not be completed."
    assert not AdminDraftAttachment.objects.filter(draft=draft).exists()


@pytest.mark.parametrize("field_name", ["not_a_file_field", "x" * 101])
@pytest.mark.django_db
def test_attachment_endpoint_rejects_unknown_or_overlong_file_field(owner, draft, field_name):
    client = Client()
    client.force_login(owner)
    uploaded = SimpleUploadedFile("draft.txt", b"draft content", content_type="text/plain")

    response = client.post(
        reverse("admin_drafts:attachment", args=[draft.pk]),
        _upload_data(uploaded, field_name=field_name),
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
        _upload_data(uploaded),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "The draft operation could not be completed."
    assert not AdminDraftAttachment.objects.filter(draft=draft).exists()


@pytest.mark.django_db
def test_stale_attachment_upload_cannot_replace_a_newer_staged_file(owner, draft):
    client = Client()
    client.force_login(owner)
    first = SimpleUploadedFile("first.pdf", b"first", content_type="application/pdf")
    second = SimpleUploadedFile("second.pdf", b"second", content_type="application/pdf")

    first_response = client.post(
        reverse("admin_drafts:attachment", args=[draft.pk]),
        _upload_data(first),
    )
    stale_response = client.post(
        reverse("admin_drafts:attachment", args=[draft.pk]),
        _upload_data(second),
    )

    assert first_response.status_code == 200
    assert stale_response.status_code == 409
    assert stale_response.json()["attachment"]["original_filename"] == "first.pdf"
    assert stale_response.json()["draft_revision"] == 1
    attachment = AdminDraftAttachment.objects.get(draft=draft)
    assert attachment.original_filename == "first.pdf"
    assert bytes(attachment.content_bytes) == b"first"


@pytest.mark.django_db
def test_attachment_upload_can_follow_unrelated_draft_revision_change(owner, draft):
    client = Client()
    client.force_login(owner)
    save_draft(draft, owner, {"fields": {"title": "Updated"}}, expected_revision=0)
    uploaded = SimpleUploadedFile("draft.pdf", b"draft", content_type="application/pdf")

    response = client.post(
        reverse("admin_drafts:attachment", args=[draft.pk]),
        _upload_data(uploaded, expected_revision=0, expected_attachment=None),
    )

    assert response.status_code == 200
    assert response.json()["draft_revision"] == 2
    assert AdminDraftAttachment.objects.get(draft=draft).original_filename == "draft.pdf"
