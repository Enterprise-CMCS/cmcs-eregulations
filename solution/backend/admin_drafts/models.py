import uuid

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from solo.models import SingletonModel


class AdminDraftConfiguration(SingletonModel):
    """Global policy for opt-in Django Admin draft persistence."""

    drafts_enabled = models.BooleanField(
        default=True,
        help_text="Allow Admin classes using DraftableAdminMixin to persist server-side drafts.",
        verbose_name="Enable Admin drafts",
    )
    retention_days = models.PositiveIntegerField(
        default=90,
        validators=[MinValueValidator(1), MaxValueValidator(3650)],
        help_text="Number of days after the last successful draft save before an active draft expires.",
        verbose_name="Draft retention (days)",
    )
    max_attachment_size_mb = models.PositiveIntegerField(
        default=10,
        validators=[MinValueValidator(1), MaxValueValidator(1024)],
        help_text="Maximum size of the single uploaded file stored for an InternalFile draft, in megabytes.",
        verbose_name="Maximum draft attachment size (MB)",
    )

    class Meta:
        verbose_name = "Admin Draft Configuration"

    def __str__(self):
        return "Admin Draft Configuration"


class AdminDraft(models.Model):
    """A user-owned, unpublished snapshot of an opt-in Admin form."""

    STATUS_ACTIVE = "active"
    STATUS_PUBLISHED = "published"
    STATUS_DISCARDED = "discarded"
    STATUS_EXPIRED = "expired"
    STATUS_CONFLICTED = "conflicted"
    STATUS_CHOICES = (
        (STATUS_ACTIVE, "Active"),
        (STATUS_PUBLISHED, "Published"),
        (STATUS_DISCARDED, "Discarded"),
        (STATUS_EXPIRED, "Expired"),
        (STATUS_CONFLICTED, "Conflicted"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="admin_drafts",
    )
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.PROTECT,
        related_name="admin_drafts",
    )
    target_object_id = models.CharField(max_length=255, blank=True, null=True)
    target = GenericForeignKey("content_type", "target_object_id")
    label = models.CharField(max_length=255, blank=True)
    payload = models.JSONField(default=dict)
    base_snapshot = models.JSONField(default=dict)
    base_revision = models.CharField(max_length=255, blank=True)
    draft_revision = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    last_saved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="admin_drafts_last_saved",
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="admin_drafts_published",
    )
    recovered_from = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recovered_drafts",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    discarded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Draft"
        verbose_name_plural = "Drafts"
        ordering = ("-updated_at",)
        constraints = (
            models.UniqueConstraint(
                fields=("owner", "content_type", "target_object_id"),
                condition=models.Q(status="active", target_object_id__isnull=False),
                name="admin_draft_one_active_existing",
            ),
        )
        indexes = (
            models.Index(fields=("owner", "status", "updated_at")),
            models.Index(fields=("content_type", "target_object_id", "status")),
            models.Index(fields=("status", "expires_at")),
        )

    def __str__(self):
        return self.label or f"Draft {self.pk}"


class AdminDraftAttachment(models.Model):
    """The single file staged for an Admin draft until explicit publication."""

    draft = models.OneToOneField(
        AdminDraft,
        on_delete=models.CASCADE,
        related_name="attachment",
    )
    field_name = models.CharField(max_length=100)
    original_filename = models.CharField(max_length=512)
    content_type = models.CharField(max_length=255, blank=True)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    content_bytes = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.original_filename
