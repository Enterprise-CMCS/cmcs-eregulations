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
