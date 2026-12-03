import json
from copy import copy, deepcopy
from io import BytesIO
from uuid import UUID

from django.contrib import messages
from django.contrib.admin.utils import flatten_fieldsets, unquote
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist, PermissionDenied
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.core.signing import dumps
from django.db import router, transaction
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.text import capfirst

from .auth import admin_login_path
from .models import AdminDraft, AdminDraftConfiguration
from .serialization import (
    payload_digest,
    serialize_form_payload,
    three_way_merge_payload,
    validate_draft_payload,
)
from .services import (
    DraftRevisionConflict,
    DraftStateError,
    attachment_snapshot,
    can_manage_draft,
    publish_draft,
    rebase_draft,
)


class DraftableAdminMixin:
    """Opt a standard ModelAdmin form into isolated server-side drafts."""

    change_form_template = "admin_drafts/change_form.html"

    def _draft_content_type(self):
        return ContentType.objects.get_for_model(self.model, for_concrete_model=False)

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

    def _get_draft(self, request, obj):
        if request.GET.get("view_current") == "1":
            return None

        draft = self._get_requested_draft(request)
        if draft is not None:
            self._validate_draft_target(draft, obj)
            return draft

        if obj is None:
            return None
        return self._find_existing_draft(request, obj)

    def _find_existing_draft(self, request, obj):
        if obj is None:
            return None
        return AdminDraft.objects.filter(
            owner=request.user,
            content_type=self._draft_content_type(),
            target_object_id=str(obj.pk),
        ).first()

    def _draft_edit_url(self, request, obj, draft=None):
        query = request.GET.copy()
        query.pop("view_current", None)
        query.pop("conflict", None)
        query.pop("draft_merge", None)
        if draft is None:
            query.pop("draft", None)
        else:
            query["draft"] = str(draft.pk)
        query_string = query.urlencode()
        return f"{request.path}?{query_string}" if query_string else request.path

    def _pending_draft_context(self, request, obj, form, inline_admin_formsets):
        formsets = [inline_admin_formset.formset for inline_admin_formset in inline_admin_formsets]
        base_snapshot = serialize_form_payload(form, formsets=formsets)
        target_object_id = str(obj.pk) if obj is not None and obj.pk is not None else None
        label = str(obj) if obj is not None else f"New {self.model._meta.verbose_name}"
        base_token = dumps({
            "base_snapshot": base_snapshot,
            "content_type_id": self._draft_content_type().pk,
            "label": label,
            "target_object_id": target_object_id,
        })
        return {
            "admin_draft_pending": True,
            "admin_draft_create_url": reverse("admin_drafts:create"),
            "admin_draft_base_token": base_token,
            "admin_draft_persistence_enabled": True,
        }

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

    @staticmethod
    def _draft_payload_with_staged_attachment(draft, payload=None):
        payload = deepcopy(draft.payload if payload is None else payload)
        if "file_fields" in draft.base_snapshot:
            payload["file_fields"] = deepcopy(draft.base_snapshot["file_fields"])
        attachment = getattr(draft, "attachment", None)
        if attachment is not None:
            payload.setdefault("file_fields", {})[attachment.field_name] = json.dumps(
                {
                    "staged_file": attachment.original_filename,
                    "size": attachment.size,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        return payload

    @staticmethod
    def _draft_base_snapshot(draft, current_payload):
        base_snapshot = deepcopy(draft.base_snapshot)
        attachment = getattr(draft, "attachment", None)
        field_name = attachment.field_name if attachment is not None else None
        current_file_fields = current_payload.get("file_fields", {})
        if field_name and field_name in current_file_fields:
            base_file_fields = base_snapshot.setdefault("file_fields", {})
            if field_name not in base_file_fields:
                base_file_fields[field_name] = json.dumps({"original_state": "unknown"}, sort_keys=True)
        return base_snapshot

    def _label_conflicts(self, request, obj, conflicts):
        inline_labels = {}
        if any(conflict["path"].startswith("inlines.") for conflict in conflicts):
            snapshot_request = self._snapshot_request(request)
            formsets, inline_instances = self._create_formsets(snapshot_request, obj, obj is not None)
            for formset, inline in zip(formsets, inline_instances):
                inline_labels[formset.prefix] = capfirst(str(inline.model._meta.verbose_name_plural))

        model_form = None
        for conflict in conflicts:
            root, separator, remainder = conflict["path"].partition(".")
            if not separator:
                continue
            if root == "inlines":
                inline_prefix = remainder.split(".", maxsplit=1)[0]
                conflict["display_path"] = f"{inline_labels.get(inline_prefix, inline_prefix)} (all rows)"
                continue
            if root not in {"fields", "many_to_many", "file_fields"}:
                continue

            field_name, _, nested_path = remainder.partition(".")
            try:
                label = self.model._meta.get_field(field_name).verbose_name
            except FieldDoesNotExist:
                if model_form is None:
                    snapshot_request = self._snapshot_request(request)
                    fieldsets = self.get_fieldsets(snapshot_request, obj)
                    model_form_class = self.get_form(
                        snapshot_request,
                        obj,
                        change=obj is not None,
                        fields=flatten_fieldsets(fieldsets),
                    )
                    model_form = model_form_class(instance=obj) if obj is not None else model_form_class()
                field = model_form.fields.get(field_name)
                label = field.label if field is not None and field.label else field_name.replace("_", " ")
            label = capfirst(str(label))
            conflict["display_path"] = f"{label} › {nested_path}" if nested_path else label
        return conflicts

    def _submitted_payload(self, request, obj, draft=None):
        fieldsets = self.get_fieldsets(request, obj)
        model_form = self.get_form(
            request,
            obj,
            change=obj is not None,
            fields=flatten_fieldsets(fieldsets),
        )
        form = model_form(request.POST, request.FILES, instance=obj)
        formsets, _ = self._create_formsets(request, obj, obj is not None)
        payload = serialize_form_payload(form, formsets)
        return self._draft_payload_with_staged_attachment(draft, payload) if draft is not None else payload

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

    def _locked_object(self, request, object_id):
        if object_id is None:
            return None
        obj = self.get_object(request, unquote(object_id))
        if obj is None:
            return None
        try:
            return self.model._base_manager.select_for_update().get(pk=obj.pk)
        except self.model.DoesNotExist:
            return None

    def _current_admin_url(self, obj):
        if obj is None:
            return reverse(f"admin:{self.model._meta.app_label}_{self.model._meta.model_name}_add")
        return f"{reverse(
            f"admin:{self.model._meta.app_label}_{self.model._meta.model_name}_change",
            args=[obj.pk],
        )}?view_current=1"

    def _conflict_response(self, request, draft):
        messages.warning(
            request,
            "The saved version changed while this draft was open. Review the comparison before publishing.",
        )
        query = urlencode({"draft": str(draft.pk), "conflict": "1"})
        return HttpResponseRedirect(f"{request.path}?{query}")

    def _draft_form_url(self, request, draft):
        query = request.GET.copy()
        query.pop("conflict", None)
        query.pop("draft_merge", None)
        query["draft"] = str(draft.pk)
        return f"{request.path}?{query.urlencode()}"

    def save_model(self, request, obj, form, change, *args, **kwargs):
        super().save_model(request, obj, form, change, *args, **kwargs)
        request._admin_draft_saved_object = obj

    def _prepare_draft_post(self, request, object_id, draft):
        obj = self._locked_object(request, object_id)
        self._validate_draft_target(draft, obj)
        expected_revision = request.POST.get("_admin_draft_revision")
        if expected_revision and expected_revision != str(draft.draft_revision):
            messages.warning(request, "This draft changed in another session. The latest draft has been reloaded.")
            return obj, HttpResponseRedirect(self._draft_form_url(request, draft))
        if obj is not None:
            current_payload = self._canonical_payload(request, obj)
            submitted_payload = self._submitted_payload(request, obj, draft)
            base_snapshot = self._draft_base_snapshot(draft, current_payload)
            merged_payload, conflicts = three_way_merge_payload(
                base_snapshot,
                current_payload,
                submitted_payload,
            )
            if conflicts:
                return obj, self._conflict_response(request, draft)
            if current_payload != base_snapshot:
                try:
                    rebase_draft(
                        draft,
                        request.user,
                        merged_payload,
                        current_payload,
                        expected_revision=draft.draft_revision,
                    )
                except (AdminDraft.DoesNotExist, DraftRevisionConflict):
                    messages.warning(request, "This draft changed in another session. Reload the latest draft before saving.")
                    return obj, HttpResponseRedirect(self._draft_form_url(request, draft))
                except DraftStateError:
                    messages.error(request, "Draft saving was disabled before the merge completed.")
                    return obj, HttpResponseRedirect(self._draft_form_url(request, draft))
                messages.success(
                    request,
                    "Non-conflicting changes were merged into your draft. Review them, then click Save to publish.",
                )
                return obj, HttpResponseRedirect(self._draft_form_url(request, draft))
        self._restore_attachment(request, draft)
        return obj, None

    def _resolve_draft_conflicts_post(self, request, object_id, draft):
        obj = self._locked_object(request, object_id)
        self._validate_draft_target(draft, obj)
        if obj is None:
            messages.error(request, "This draft has no canonical version to compare.")
            return HttpResponseRedirect(self._draft_form_url(request, draft))

        current_payload = self._canonical_payload(request, obj)
        expected_hash = request.POST.get("_admin_draft_conflict_hash", "")
        expected_revision = request.POST.get("_admin_draft_revision", "")
        if expected_hash != payload_digest(current_payload) or expected_revision != str(draft.draft_revision):
            messages.warning(
                request,
                "The current version or draft changed while you were resolving conflicts. "
                "Review the refreshed comparison.",
            )
            return self._conflict_response(request, draft)

        submitted_payload = self._submitted_payload(request, obj, draft)
        base_snapshot = self._draft_base_snapshot(draft, current_payload)
        _, current_conflicts = three_way_merge_payload(
            base_snapshot,
            current_payload,
            submitted_payload,
        )
        choices = {
            conflict["path"]: request.POST.get(f"_draft_conflict_choice_{conflict['choice_key']}")
            for conflict in current_conflicts
        }
        if any(value not in {"current", "draft"} for value in choices.values()):
            messages.error(request, "Choose which value to keep for every conflicting field.")
            return self._conflict_response(request, draft)

        merged_payload, unresolved = three_way_merge_payload(
            base_snapshot,
            current_payload,
            submitted_payload,
            choices=choices,
        )
        if unresolved:
            messages.error(request, "Some conflicts remain unresolved. Review the refreshed comparison.")
            return self._conflict_response(request, draft)

        try:
            attachment = getattr(draft, "attachment", None)
            discard_attachment = bool(
                attachment and choices.get(f"file_fields.{attachment.field_name}") == "current"
            )
            rebase_draft(
                draft,
                request.user,
                merged_payload,
                current_payload,
                expected_revision=draft.draft_revision,
                discard_attachment=discard_attachment,
            )
        except (AdminDraft.DoesNotExist, DraftRevisionConflict):
            messages.warning(request, "This draft changed in another session. Review the refreshed comparison.")
            return self._conflict_response(request, draft)
        except DraftStateError:
            messages.error(request, "Draft saving was disabled before the conflicts were resolved.")
            return HttpResponseRedirect(self._draft_form_url(request, draft))

        messages.success(request, "Conflict choices were applied to your draft. Review it, then click Save to publish.")
        return HttpResponseRedirect(self._draft_form_url(request, draft))

    def _apply_get_draft_context(self, request, context, drafts_enabled, viewing_current):
        draft = self._get_draft(request, context.get("original"))
        if draft is None:
            if not viewing_current and drafts_enabled:
                context.update(self._pending_draft_context(
                    request,
                    context.get("original"),
                    context["adminform"].form,
                    context.get("inline_admin_formsets", ()),
                ))
            elif viewing_current:
                current_draft = self._find_existing_draft(request, context.get("original"))
                context.update({
                    "admin_view_current": True,
                    "admin_view_current_edit_url": self._draft_edit_url(
                        request,
                        context.get("original"),
                        current_draft,
                    ),
                    "admin_view_current_object_type": self.model._meta.verbose_name,
                    "admin_form_read_only": True,
                })
            return

        try:
            validate_draft_payload(draft.payload)
            validate_draft_payload(draft.base_snapshot)
        except ValueError:
            context.update(self._draft_context(request, draft, drafts_enabled=drafts_enabled))
            context["admin_draft_payload_invalid"] = True
            context["admin_form_read_only"] = True
            return

        self._restore_form(context["adminform"].form, draft.payload)
        self._restore_inline_formsets(context.get("inline_admin_formsets", ()), draft.payload)
        context.update(self._draft_context(request, draft, drafts_enabled=drafts_enabled))
        if request.GET.get("draft_merge") in {"merged", "resolved"}:
            context["admin_draft_merge_status"] = request.GET["draft_merge"]
        if not drafts_enabled:
            context["admin_draft_persistence_disabled"] = True
            context["admin_form_read_only"] = True
        if request.GET.get("conflict") == "1" and context.get("original") is not None:
            current_payload = self._canonical_payload(request, context["original"])
            base_snapshot = self._draft_base_snapshot(draft, current_payload)
            _, conflicts = three_way_merge_payload(
                base_snapshot,
                current_payload,
                self._draft_payload_with_staged_attachment(draft),
            )
            context["admin_draft_conflicts"] = self._label_conflicts(
                request,
                context["original"],
                conflicts,
            )
            context["admin_draft_conflict_hash"] = payload_digest(current_payload)
            context["admin_draft_conflict_auto_merge"] = (
                current_payload != base_snapshot and not conflicts
            )
            context["admin_draft_current_url"] = self._current_admin_url(context["original"])

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        if request.method == "POST":
            with transaction.atomic(using=router.db_for_write(self.model)):
                return self._handle_changeform_view(request, object_id, form_url, extra_context)
        return self._handle_changeform_view(request, object_id, form_url, extra_context)

    def _handle_changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        viewing_current = request.GET.get("view_current") == "1"
        drafts_enabled = AdminDraftConfiguration.get_solo().drafts_enabled
        draft = None
        if request.method == "POST":
            draft = self._get_requested_draft(request)
            if draft is not None and not drafts_enabled:
                messages.error(request, "Draft saving is currently disabled. Discard the draft or try again later.")
                return HttpResponseRedirect(request.get_full_path())
            if draft is not None:
                try:
                    validate_draft_payload(draft.payload)
                    validate_draft_payload(draft.base_snapshot)
                except ValueError:
                    return HttpResponseRedirect(self._draft_form_url(request, draft))
                if request.POST.get("_resolve_draft_conflicts") == "1":
                    return self._resolve_draft_conflicts_post(request, object_id, draft)
                _, conflict_response = self._prepare_draft_post(request, object_id, draft)
                if conflict_response is not None:
                    return conflict_response

        response = super().changeform_view(request, object_id, form_url, extra_context)
        if request.method == "POST" and draft is not None:
            saved_object = getattr(request, "_admin_draft_saved_object", None)
            if response.status_code in {301, 302, 303, 307, 308} and saved_object is not None:
                publish_draft(draft, request.user)
            if hasattr(response, "context_data"):
                response.context_data.update(self._draft_context(request, draft))
            return response
        if request.method != "GET" or not hasattr(response, "context_data"):
            return response

        context = response.context_data
        self._apply_get_draft_context(request, context, drafts_enabled, viewing_current)
        return response

    def _draft_context(self, request, draft, *, drafts_enabled=True):
        return {
            "admin_draft": draft,
            "admin_draft_id": str(draft.pk),
            "admin_draft_revision": draft.draft_revision,
            "admin_draft_save_url": reverse("admin_drafts:save", args=[draft.pk]),
            "admin_draft_discard_url": reverse("admin_drafts:discard", args=[draft.pk]),
            "admin_draft_attachment_url": reverse("admin_drafts:attachment", args=[draft.pk]),
            "admin_draft_attachment": json.dumps(attachment_snapshot(draft)),
            "admin_draft_login_url": admin_login_path(request),
            "admin_draft_persistence_enabled": drafts_enabled,
        }
