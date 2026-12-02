from uuid import UUID

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from .models import AdminDraft, AdminDraftConfiguration
from .serialization import serialize_form_payload
from .services import can_manage_draft, create_draft


class DraftableAdminMixin:
    """Opt a standard ModelAdmin form into isolated server-side drafts."""

    change_form_template = "admin_drafts/change_form.html"

    def _draft_content_type(self):
        return ContentType.objects.get_for_model(self.model, for_concrete_model=False)

    def _draft_target(self, obj):
        return obj if obj is not None and getattr(obj, "pk", None) is not None else None

    def _get_requested_draft(self, request):
        draft_id = request.GET.get("draft") or request.POST.get("_admin_draft_id")
        if not draft_id:
            return None
        try:
            draft = AdminDraft.objects.get(pk=UUID(draft_id))
        except (AdminDraft.DoesNotExist, ValueError):
            raise PermissionDenied("The requested draft does not exist.")
        if not can_manage_draft(request.user, draft):
            raise PermissionDenied("You do not have access to the requested draft.")
        return draft

    def _validate_draft_target(self, draft, obj):
        if draft.content_type_id != self._draft_content_type().pk:
            raise PermissionDenied("The draft does not belong to this Admin form.")
        target_id = str(obj.pk) if obj is not None and obj.pk is not None else None
        if draft.target_object_id != target_id:
            raise PermissionDenied("The draft does not belong to this Admin object.")
        if draft.status != AdminDraft.STATUS_ACTIVE:
            raise PermissionDenied("The requested draft is no longer active.")

    @staticmethod
    def _restore_form(form, payload):
        fields = payload.get("fields", {})
        many_to_many = payload.get("many_to_many", {})
        for name, value in {**fields, **many_to_many}.items():
            if name in form.fields:
                form.initial[name] = value

    @classmethod
    def _restore_inline_formsets(cls, inline_admin_formsets, payload):
        inline_payload = payload.get("inlines", {})
        for inline_admin_formset in inline_admin_formsets:
            rows = inline_payload.get(inline_admin_formset.formset.prefix, [])
            for child_form, row in zip(inline_admin_formset.formset.forms, rows):
                cls._restore_form(child_form, row)

    def _get_or_create_draft(self, request, obj, form, inline_admin_formsets):
        if not AdminDraftConfiguration.get_solo().drafts_enabled:
            return None

        draft = self._get_requested_draft(request)
        if draft is not None:
            self._validate_draft_target(draft, obj)
            return draft

        formsets = [inline_admin_formset.formset for inline_admin_formset in inline_admin_formsets]
        payload = serialize_form_payload(form, formsets=formsets)
        draft, _ = create_draft(
            request.user,
            self._draft_content_type(),
            target=self._draft_target(obj),
            label=str(obj) if obj is not None else f"New {self.model._meta.verbose_name}",
            payload=payload,
            base_snapshot=payload,
        )
        return draft

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        response = super().changeform_view(request, object_id, form_url, extra_context)
        if request.method != "GET" or not hasattr(response, "context_data"):
            return response

        context = response.context_data
        draft = self._get_or_create_draft(
            request,
            context.get("original"),
            context["adminform"].form,
            context.get("inline_admin_formsets", ()),
        )
        if draft is None:
            return response

        self._restore_form(context["adminform"].form, draft.payload)
        self._restore_inline_formsets(context.get("inline_admin_formsets", ()), draft.payload)
        context.update(
            {
                "admin_draft": draft,
                "admin_draft_id": str(draft.pk),
                "admin_draft_revision": draft.draft_revision,
                "admin_draft_detail_url": reverse("admin_drafts:detail", args=[draft.pk]),
                "admin_draft_save_url": reverse("admin_drafts:save", args=[draft.pk]),
                "admin_draft_discard_url": reverse("admin_drafts:discard", args=[draft.pk]),
                "admin_draft_attachment_url": reverse("admin_drafts:attachment", args=[draft.pk]),
                "admin_draft_discard_redirect_url": reverse(
                    f"admin:{self.model._meta.app_label}_{self.model._meta.model_name}_changelist"
                ),
            }
        )
        return response
