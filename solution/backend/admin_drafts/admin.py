from django.contrib import admin
from solo.admin import SingletonModelAdmin

from .models import AdminDraftConfiguration


@admin.register(AdminDraftConfiguration)
class AdminDraftConfigurationAdmin(SingletonModelAdmin):
    fieldsets = (
        (
            "Draft behavior",
            {
                "fields": ("drafts_enabled", "retention_days", "max_attachment_size_mb"),
            },
        ),
    )
