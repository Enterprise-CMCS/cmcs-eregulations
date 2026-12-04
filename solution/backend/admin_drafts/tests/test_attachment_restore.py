import json
from types import SimpleNamespace

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.test import RequestFactory

from admin_drafts.mixins import DraftableAdminMixin
from admin_drafts.models import AdminDraftAttachment, AdminDraftConfiguration
from admin_drafts.serialization import three_way_merge_payload
from admin_drafts.services import create_draft
from resources.models import InternalFile


class DraftConfigurationAdmin(DraftableAdminMixin, admin.ModelAdmin):
    fields = ("drafts_enabled", "retention_days", "max_attachment_size_mb")


@pytest.mark.django_db
def test_staged_attachment_is_restored_into_explicit_post_files():
    user = get_user_model().objects.create_superuser(username="root")
    content_type = ContentType.objects.get_for_model(AdminDraftConfiguration)
    draft, _ = create_draft(user, content_type)
    AdminDraftAttachment.objects.create(
        draft=draft,
        field_name="file_upload",
        original_filename="draft.txt",
        content_type="text/plain",
        size=4,
        sha256="a" * 64,
        content_bytes=b"data",
    )
    request = RequestFactory().post("/admin/draft/", {})
    request.user = user
    model_admin = DraftConfigurationAdmin(AdminDraftConfiguration, admin.site)

    model_admin._restore_attachment(request, draft)

    uploaded = request.FILES["file_upload"]
    assert isinstance(uploaded, InMemoryUploadedFile)
    assert uploaded.name == "draft.txt"
    assert uploaded.read() == b"data"


def test_staged_attachment_is_compared_as_one_file_conflict_value():
    draft = SimpleNamespace(
        payload={"fields": {"title": "Draft"}},
        base_snapshot={"file_fields": {"file_upload": '{"name": "current.pdf"}'}},
        attachment=SimpleNamespace(
            field_name="file_upload",
            original_filename="staged.pdf",
            size=4,
            sha256="a" * 64,
        ),
    )

    payload = DraftableAdminMixin._draft_payload_with_staged_attachment(draft)

    assert json.loads(payload["file_fields"]["file_upload"]) == {
        "staged_file": "staged.pdf",
        "size": 4,
    }


@pytest.mark.django_db
def test_internal_file_replacement_conflicts_with_a_changed_canonical_file():
    user = get_user_model().objects.create_superuser(username="root")
    internal_file = InternalFile.objects.create(title="Draft conflict test", file_name="original.pdf")
    model_admin = admin.site._registry[InternalFile]
    request = RequestFactory().get(f"/admin/resources/internalfile/{internal_file.pk}/change/")
    request.user = user
    base_snapshot = model_admin._canonical_payload(request, internal_file)
    labeled = model_admin._label_conflicts(
        request,
        internal_file,
        [{"path": "fields.document_id", "display_path": "document_id"}],
    )
    assert labeled[0]["display_path"] == "Document ID"
    draft, _ = create_draft(
        user,
        ContentType.objects.get_for_model(InternalFile, for_concrete_model=False),
        target=internal_file,
        payload=base_snapshot,
        base_snapshot=base_snapshot,
    )
    AdminDraftAttachment.objects.create(
        draft=draft,
        field_name="file_upload",
        original_filename="staged.pdf",
        content_type="application/pdf",
        size=4,
        sha256="c" * 64,
        content_bytes=b"data",
    )
    internal_file.file_name = "current.pdf"
    internal_file.save(update_fields=("file_name",))
    current_snapshot = model_admin._canonical_payload(request, internal_file)
    draft_payload = model_admin._draft_payload_with_staged_attachment(draft)

    _, conflicts = three_way_merge_payload(base_snapshot, current_snapshot, draft_payload)

    assert [conflict["path"] for conflict in conflicts] == ["file_fields.file_upload"]
