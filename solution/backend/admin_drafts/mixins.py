from copy import copy
from io import BytesIO
from uuid import UUID

from django.contrib import messages
from django.contrib.admin.utils import flatten_fieldsets, unquote
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.urls.exceptions import NoReverseMatch
from django.utils.http import urlencode

from .auth import admin_login_path
from .models import AdminDraft, AdminDraftConfiguration
from .serialization import payload_diff_paths, serialize_form_payload
from .services import can_edit_draft, create_draft, publish_draft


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
        if not can_edit_draft(request.user, draft):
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
            formset = inline_admin_formset.formset
            rows = inline_payload.get(formset.prefix, [])
            if len(rows) > formset.absolute_max:
                raise PermissionDenied("The draft contains too many inline forms.")
            initial_count = formset.initial_form_count()
            if formset.max_num >= 0 and initial_count <= formset.max_num and len(rows) > formset.max_num:
                raise PermissionDenied("The draft contains more inline forms than this Admin form allows.")
            if len(rows) > len(formset.forms):
                formset.extra = max(formset.extra, len(rows) - initial_count)
                formset.__dict__.pop("forms", None)
                formset.__dict__.pop("management_form", None)
            for child_form, row in zip(formset.forms, rows):
                cls._restore_form(child_form, {"fields": row})

    def _get_or_create_draft(self, request, obj, form, inline_admin_formsets):
        if not AdminDraftConfiguration.get_solo().drafts_enabled:
            return None
        if request.GET.get("view_current") == "1":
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

    def _snapshot_request(self, request):
        snapshot_request = copy(request)
        snapshot_request.method = "GET"
        snapshot_request.GET = request.GET.copy()
        return snapshot_request

    def _canonical_payload(self, request, obj):
        snapshot_request = self._snapshot_request(request)
        fieldsets = self.get_fieldsets(snapshot_request, obj)
        model_form = self.get_form(
            snapshot_request,
            obj,
            change=obj is not None,
            fields=flatten_fieldsets(fieldsets),
        )
        form = model_form(instance=obj) if obj is not None else model_form()
        formsets, inline_instances = self._create_formsets(snapshot_request, obj, obj is not None)
        inline_admin_formsets = self.get_inline_formsets(snapshot_request, formsets, inline_instances, obj)
        return serialize_form_payload(form, [item.formset for item in inline_admin_formsets])

    def _submitted_payload(self, request, obj):
        fieldsets = self.get_fieldsets(request, obj)
        model_form = self.get_form(
            request,
            obj,
            change=obj is not None,
            fields=flatten_fieldsets(fieldsets),
        )
        form = model_form(request.POST, request.FILES, instance=obj)
        formsets, _ = self._create_formsets(request, obj, obj is not None)
        return serialize_form_payload(form, formsets)

    @staticmethod
    def _restore_attachment(request, draft):
        attachment = getattr(draft, "attachment", None)
        if attachment is None or attachment.field_name in request.FILES:
            return
        files = request.FILES.copy()
        content = bytes(attachment.content_bytes)
        files[attachment.field_name] = InMemoryUploadedFile(
            BytesIO(content),
            attachment.field_name,
            attachment.original_filename,
            attachment.content_type or "application/octet-stream",
            len(content),
            None,
        )
        request._files = files

    def _conflict_fields(self, draft, current_payload, submitted_payload):
        canonical_changes = payload_diff_paths(draft.base_snapshot, current_payload)
        submitted_changes = payload_diff_paths(draft.base_snapshot, submitted_payload)
        return sorted(canonical_changes & submitted_changes)

    def _current_admin_url(self, obj):
        if obj is None:
            return reverse(f"admin:{self.model._meta.app_label}_{self.model._meta.model_name}_add")
        return f"{reverse(
            f"admin:{self.model._meta.app_label}_{self.model._meta.model_name}_change",
            args=[obj.pk],
        )}?view_current=1"

    def _conflict_response(self, request, draft, fields):
        messages.error(
            request,
            "Draft conflicts detected in: " + ", ".join(fields) + ". Review the current version before saving.",
        )
        query = urlencode({"draft": str(draft.pk), "conflict": "1"})
        return HttpResponseRedirect(f"{request.path}?{query}")

    def save_model(self, request, obj, form, change, *args, **kwargs):
        super().save_model(request, obj, form, change, *args, **kwargs)
        request._admin_draft_saved_object = obj

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        draft = None
        obj = None
        if request.method == "POST":
            draft = self._get_requested_draft(request)
            if draft is not None:
                obj = self.get_object(request, unquote(object_id)) if object_id is not None else None
                self._validate_draft_target(draft, obj)
                if obj is not None:
                    conflicts = self._conflict_fields(
                        draft,
                        self._canonical_payload(request, obj),
                        self._submitted_payload(request, obj),
                    )
                    if conflicts:
                        return self._conflict_response(request, draft, conflicts)
                self._restore_attachment(request, draft)

        response = super().changeform_view(request, object_id, form_url, extra_context)
        if request.method == "POST" and draft is not None:
            saved_object = getattr(request, "_admin_draft_saved_object", None)
            if response.status_code in {301, 302, 303, 307, 308} and saved_object is not None:
                publish_draft(draft, request.user, target=saved_object)
            if hasattr(response, "context_data"):
                response.context_data.update(self._draft_context(request, draft))
            return response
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
        context.update(self._draft_context(request, draft))
        if request.GET.get("conflict") == "1" and context.get("original") is not None:
            context["admin_draft_conflicts"] = self._conflict_fields(
                draft,
                self._canonical_payload(request, context["original"]),
                draft.payload,
            )
            context["admin_draft_current_url"] = self._current_admin_url(context["original"])
        return response

    def _draft_context(self, request, draft):
        try:
            discard_redirect_url = reverse(
                f"admin:{self.model._meta.app_label}_{self.model._meta.model_name}_changelist"
            )
        except NoReverseMatch:
            discard_redirect_url = reverse("admin:index")
        return {
            "admin_draft": draft,
            "admin_draft_id": str(draft.pk),
            "admin_draft_revision": draft.draft_revision,
            "admin_draft_detail_url": reverse("admin_drafts:detail", args=[draft.pk]),
            "admin_draft_save_url": reverse("admin_drafts:save", args=[draft.pk]),
            "admin_draft_discard_url": reverse("admin_drafts:discard", args=[draft.pk]),
            "admin_draft_attachment_url": reverse("admin_drafts:attachment", args=[draft.pk]),
            "admin_draft_discard_redirect_url": discard_redirect_url,
            "admin_draft_login_url": admin_login_path(request),
        }
