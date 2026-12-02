import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.test import RequestFactory

from admin_drafts.mixins import DraftableAdminMixin
from admin_drafts.models import AdminDraftAttachment, AdminDraftConfiguration
from admin_drafts.services import create_draft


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
