from django.contrib import admin, messages
from django.http import Http404, HttpResponseRedirect
from django.urls import reverse
from solo.admin import SingletonModelAdmin

from .models import AdminDraft, AdminDraftConfiguration
from .navigation import draft_resume_url
from .services import DraftAccessError, DraftStateError, discard_draft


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


@admin.register(AdminDraft)
class AdminDraftAdmin(admin.ModelAdmin):
    """Read-only changelist and safe lifecycle actions for Admin drafts."""

    actions = ("discard_selected",)
    list_display = ("label_display", "content_type", "owner", "updated_at", "expires_at")
    list_filter = ("content_type", "updated_at")
    search_fields = ("label", "target_object_id", "owner__username")
    ordering = ("-updated_at",)

    def get_model_perms(self, request):
        if not request.user.is_authenticated or not request.user.is_staff:
            return {}
        return {"view": True, "change": True}

    def has_module_permission(self, request):
        return bool(request.user.is_authenticated and request.user.is_staff)

    def has_view_permission(self, request, obj=None):
        return bool(
            request.user.is_authenticated
            and request.user.is_staff
            and (obj is None or request.user.is_superuser or obj.owner_id == request.user.pk)
        )

    def has_change_permission(self, request, obj=None):
        return bool(
            request.user.is_authenticated
            and request.user.is_staff
            and obj is not None
            and (request.user.is_superuser or obj.owner_id == request.user.pk)
        )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Draft")
    def label_display(self, obj):
        return obj.label or str(obj.pk)

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if not request.user.is_superuser:
            queryset = queryset.filter(owner=request.user)
        return queryset

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    @admin.action(description="Delete selected drafts")
    def discard_selected(self, request, queryset):
        deleted = 0
        for draft in queryset:
            try:
                discard_draft(draft, request.user)
            except (DraftAccessError, DraftStateError):
                continue
            deleted += 1
        self.message_user(request, f"Deleted {deleted} draft(s).", messages.SUCCESS)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        draft = self.get_object(request, object_id)
        if draft is None or not self.has_view_permission(request, draft):
            raise Http404
        resume_url = draft_resume_url(draft)
        if resume_url is None:
            self.message_user(request, "This draft’s Admin form is no longer registered.", messages.ERROR)
            return HttpResponseRedirect(reverse("admin:admin_drafts_admindraft_changelist"))
        return HttpResponseRedirect(resume_url)
