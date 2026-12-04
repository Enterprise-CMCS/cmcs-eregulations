import json

from django import forms
from django.contrib import admin
from django.contrib.contenttypes.models import ContentType
from django.core.signing import BadSignature, loads
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_POST

from .auth import admin_reauthentication_url
from .mixins import DraftableAdminMixin
from .models import AdminDraft
from .navigation import draft_resume_url
from .serialization import payloads_equal, three_way_merge_payload, validate_draft_payload
from .services import (
    DraftAccessError,
    DraftRevisionConflict,
    DraftStateError,
    attachment_data,
    attachment_snapshot,
    can_manage_draft,
    create_draft,
    discard_draft,
    save_attachment,
    save_draft,
)


def _authenticated_staff(request):
    return bool(request.user.is_authenticated and request.user.is_staff)


def _unauthorized_response(request):
    return JsonResponse(
        {
            "detail": "Authentication is required.",
            "reauthentication_url": admin_reauthentication_url(
                request,
                request.headers.get("X-Admin-Draft-Next"),
            ),
        },
        status=401,
    )


def _draft_data(draft):
    return {
        "id": str(draft.pk),
        "content_type": f"{draft.content_type.app_label}.{draft.content_type.model}",
        "target_object_id": draft.target_object_id,
        "label": draft.label,
        "payload": draft.payload,
        "draft_revision": draft.draft_revision,
        "attachment": attachment_snapshot(draft),
        "created_at": draft.created_at.isoformat(),
        "updated_at": draft.updated_at.isoformat(),
        "expires_at": draft.expires_at.isoformat() if draft.expires_at else None,
        "save_url": reverse("admin_drafts:save", args=[draft.pk]),
        "discard_url": reverse("admin_drafts:discard", args=[draft.pk]),
        "attachment_url": reverse("admin_drafts:attachment", args=[draft.pk]),
    }


def _draft_merge_conflict_response(request, current, base_payload, local_payload, *, detail, choices=None):
    merged_payload, conflicts = three_way_merge_payload(
        base_payload,
        current.payload,
        local_payload,
        choices=choices,
    )
    model = current.content_type.model_class()
    model_admin = admin.site._registry.get(model)
    if isinstance(model_admin, DraftableAdminMixin):
        target = model_admin.get_object(request, current.target_object_id) if current.target_object_id else None
        conflicts = model_admin._label_conflicts(request, target, conflicts)
    return JsonResponse({
        "detail": detail,
        "draft": _draft_data(current),
        "base_payload": base_payload,
        "local_payload": local_payload,
        "merged_payload": merged_payload,
        "conflicts": conflicts,
    }, status=409)


def _is_draft_file_field(request, draft, field_name):
    if not field_name or len(field_name) > 100:
        return False
    model = draft.content_type.model_class()
    model_admin = admin.site._registry.get(model)
    if not isinstance(model_admin, DraftableAdminMixin):
        return False
    target = model_admin.get_object(request, draft.target_object_id) if draft.target_object_id else None
    if draft.target_object_id and target is None:
        return False
    form_class = model_admin.get_form(request, target, change=target is not None)
    field = form_class.base_fields.get(field_name)
    return isinstance(field, forms.FileField) and not field.disabled


@require_POST
def draft_create(request):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)
    try:
        data = json.loads(request.body)
        metadata = loads(data["base_token"])
    except (BadSignature, KeyError, TypeError, ValueError):
        return JsonResponse({"detail": "Draft creation metadata is invalid."}, status=400)
    if not isinstance(data, dict) or not isinstance(data.get("payload"), dict):
        return JsonResponse({"detail": "Request must include an object payload."}, status=400)
    if not isinstance(metadata, dict) or not isinstance(metadata.get("base_snapshot"), dict):
        return JsonResponse({"detail": "Draft creation metadata is invalid."}, status=400)
    try:
        validate_draft_payload(data["payload"])
        validate_draft_payload(metadata["base_snapshot"])
    except ValueError:
        return JsonResponse({"detail": "The draft operation could not be completed."}, status=400)
    if not isinstance(metadata.get("content_type_id"), int) or not isinstance(metadata.get("label"), str):
        return JsonResponse({"detail": "Draft creation metadata is invalid."}, status=400)
    if metadata.get("target_object_id") is not None and not isinstance(metadata["target_object_id"], str):
        return JsonResponse({"detail": "Draft creation metadata is invalid."}, status=400)

    try:
        content_type = ContentType.objects.get(pk=metadata["content_type_id"])
        model = content_type.model_class()
        model_admin = admin.site._registry.get(model)
        if not isinstance(model_admin, DraftableAdminMixin):
            raise DraftAccessError("This Admin form does not support drafts.")
        target_object_id = metadata.get("target_object_id")
        target = model_admin.get_object(request, target_object_id) if target_object_id else None
        if target_object_id:
            if target is None:
                return JsonResponse({"detail": "The target object no longer exists."}, status=404)
            if not model_admin.has_change_permission(request, target):
                raise DraftAccessError("You do not have permission to draft this object.")
        if not target_object_id and not model_admin.has_add_permission(request):
            raise DraftAccessError("You do not have permission to draft this object.")
        draft, created = create_draft(
            request.user,
            content_type,
            target=target,
            label=metadata["label"],
            payload=data["payload"],
            base_snapshot=metadata["base_snapshot"],
        )
    except (ContentType.DoesNotExist, KeyError, TypeError, ValueError):
        return JsonResponse({"detail": "The draft operation could not be completed."}, status=400)
    except DraftAccessError:
        return JsonResponse({"detail": "This draft operation is not permitted."}, status=403)
    except DraftStateError:
        return JsonResponse({"detail": "The draft operation could not be completed."}, status=400)
    if not created:
        return JsonResponse({
            "detail": "A draft already exists for this object.",
            "draft": _draft_data(draft),
            "resume_url": draft_resume_url(draft),
        }, status=409)
    return JsonResponse(_draft_data(draft), status=201)


def _save_draft_without_merge(request, draft, payload, *, expected_revision, label):
    try:
        saved = save_draft(
            draft,
            request.user,
            payload,
            expected_revision=expected_revision,
            label=label,
        )
    except DraftRevisionConflict:
        try:
            current = AdminDraft.objects.get(pk=draft.pk)
        except AdminDraft.DoesNotExist:
            return JsonResponse({"detail": "Draft not found."}, status=404)
        return JsonResponse({"detail": "Draft revision conflict.", "draft": _draft_data(current)}, status=409)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    except DraftAccessError:
        return JsonResponse({"detail": "This draft operation is not permitted."}, status=403)
    except DraftStateError:
        return JsonResponse({"detail": "The draft operation could not be completed."}, status=400)
    return JsonResponse(_draft_data(saved))


def _retry_draft_merge(request, draft_id, base_payload, local_payload, label):
    try:
        current = AdminDraft.objects.get(pk=draft_id)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    merged, conflicts = three_way_merge_payload(base_payload, current.payload, local_payload)
    if conflicts:
        return _draft_merge_conflict_response(
            request,
            current,
            base_payload,
            local_payload,
            detail="Draft revision conflict.",
        )

    try:
        saved = save_draft(
            current,
            request.user,
            merged,
            expected_revision=current.draft_revision,
            label=label,
        )
    except DraftRevisionConflict:
        try:
            latest = AdminDraft.objects.get(pk=draft_id)
        except AdminDraft.DoesNotExist:
            return JsonResponse({"detail": "Draft not found."}, status=404)
        return _draft_merge_conflict_response(
            request,
            latest,
            base_payload,
            local_payload,
            detail="Draft changed again while merging.",
        )
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    except DraftAccessError:
        return JsonResponse({"detail": "This draft operation is not permitted."}, status=403)
    except DraftStateError:
        return JsonResponse({"detail": "The draft operation could not be completed."}, status=400)
    return JsonResponse({**_draft_data(saved), "merged": True})


def _save_draft_with_merge(request, draft, base_payload, payload, choices, *, expected_revision, label):
    _, current_conflicts = three_way_merge_payload(base_payload, draft.payload, payload)
    current_paths = {conflict["path"] for conflict in current_conflicts}
    if choices and (expected_revision != draft.draft_revision or set(choices) - current_paths):
        return _draft_merge_conflict_response(
            request,
            draft,
            base_payload,
            payload,
            detail="Draft changed while conflicts were being resolved.",
        )

    merged, conflicts = three_way_merge_payload(base_payload, draft.payload, payload, choices=choices)
    if conflicts:
        return _draft_merge_conflict_response(
            request,
            draft,
            base_payload,
            payload,
            detail="Draft changes overlap and need your attention.",
            choices=choices,
        )

    try:
        saved = save_draft(
            draft,
            request.user,
            merged,
            expected_revision=expected_revision,
            label=label,
        )
    except DraftRevisionConflict:
        return _retry_draft_merge(request, draft.pk, base_payload, payload, label)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    except DraftAccessError:
        return JsonResponse({"detail": "This draft operation is not permitted."}, status=403)
    except DraftStateError:
        return JsonResponse({"detail": "The draft operation could not be completed."}, status=400)

    if choices:
        return JsonResponse({**_draft_data(saved), "resolved": True})
    if not payloads_equal(merged, payload):
        return JsonResponse({**_draft_data(saved), "merged": True})
    return JsonResponse(_draft_data(saved))


@require_POST
def draft_save(request, draft_id):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)
    try:
        draft = AdminDraft.objects.get(pk=draft_id)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    if not can_manage_draft(request.user, draft):
        return JsonResponse({"detail": "You do not have access to this draft."}, status=403)
    try:
        validate_draft_payload(draft.payload)
        validate_draft_payload(draft.base_snapshot)
    except ValueError:
        return JsonResponse({"detail": "Stored draft data is invalid; discard this draft."}, status=409)
    try:
        data = json.loads(request.body)
    except (TypeError, ValueError):
        return JsonResponse({"detail": "Request body must be valid JSON."}, status=400)
    if not isinstance(data, dict) or not isinstance(data.get("payload"), dict):
        return JsonResponse({"detail": "Request must include an object payload."}, status=400)

    expected_revision = data.get("expected_revision")
    if type(expected_revision) is not int or expected_revision < 0:
        return JsonResponse({"detail": "A valid expected_revision is required."}, status=400)
    base_payload = data.get("base_payload")
    choices = data.get("conflict_choices", {})
    if base_payload is not None and not isinstance(base_payload, dict):
        return JsonResponse({"detail": "Base payload must be an object."}, status=400)
    try:
        validate_draft_payload(data["payload"])
        if base_payload is not None:
            validate_draft_payload(base_payload)
    except ValueError:
        return JsonResponse({"detail": "The draft operation could not be completed."}, status=400)
    if not isinstance(choices, dict) or any(value not in {"current", "draft"} for value in choices.values()):
        return JsonResponse({"detail": "Conflict choices are invalid."}, status=400)
    if choices and base_payload is None:
        return JsonResponse({"detail": "A base payload is required to resolve draft conflicts."}, status=400)

    if base_payload is None:
        return _save_draft_without_merge(
            request,
            draft,
            data["payload"],
            expected_revision=expected_revision,
            label=data.get("label"),
        )
    return _save_draft_with_merge(
        request,
        draft,
        base_payload,
        data["payload"],
        choices,
        expected_revision=expected_revision,
        label=data.get("label"),
    )


@require_POST
def draft_discard(request, draft_id):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)
    try:
        draft = AdminDraft.objects.get(pk=draft_id)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    try:
        discard_draft(draft, request.user)
    except DraftAccessError:
        return JsonResponse({"detail": "This draft operation is not permitted."}, status=403)
    except DraftStateError:
        return JsonResponse({"detail": "The draft operation could not be completed."}, status=400)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    return JsonResponse({"deleted": True})


@require_POST
def draft_attachment(request, draft_id):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)
    try:
        draft = AdminDraft.objects.get(pk=draft_id)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    if not can_manage_draft(request.user, draft):
        return JsonResponse({"detail": "You do not have access to this draft."}, status=403)
    uploaded_file = request.FILES.get("file")
    if uploaded_file is None:
        return JsonResponse({"detail": "An attachment is required."}, status=400)
    try:
        expected_revision = int(request.POST["expected_revision"])
        expected_attachment = json.loads(request.POST["expected_attachment"])
    except (KeyError, TypeError, ValueError):
        return JsonResponse({"detail": "Attachment revision metadata is invalid."}, status=400)
    if expected_attachment is not None and not isinstance(expected_attachment, dict):
        return JsonResponse({"detail": "Attachment state must be an object or null."}, status=400)
    if expected_attachment is not None and (
        set(expected_attachment) != {"field_name", "original_filename", "content_type", "size", "sha256"}
        or any(not isinstance(expected_attachment[key], str) for key in (
            "field_name", "original_filename", "content_type", "sha256",
        ))
        or type(expected_attachment["size"]) is not int
        or expected_attachment["size"] < 0
    ):
        return JsonResponse({"detail": "Attachment state is invalid."}, status=400)
    field_name = request.POST.get("field_name", "")
    if not _is_draft_file_field(request, draft, field_name):
        return JsonResponse({"detail": "The attachment field is not an editable file field."}, status=400)
    try:
        attachment, draft_revision = save_attachment(
            draft,
            request.user,
            uploaded_file,
            field_name=field_name,
            expected_revision=expected_revision,
            expected_attachment=expected_attachment,
        )
    except DraftAccessError:
        return JsonResponse({"detail": "This draft operation is not permitted."}, status=403)
    except DraftRevisionConflict:
        try:
            latest = AdminDraft.objects.get(pk=draft_id)
        except AdminDraft.DoesNotExist:
            return JsonResponse({"detail": "Draft not found."}, status=404)
        return JsonResponse({
            "detail": "The staged attachment changed in another session.",
            "draft_revision": latest.draft_revision,
            "attachment": attachment_snapshot(latest),
        }, status=409)
    except DraftStateError:
        return JsonResponse({"detail": "The draft operation could not be completed."}, status=400)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    return JsonResponse({
        "field_name": attachment.field_name,
        "original_filename": attachment.original_filename,
        "content_type": attachment.content_type,
        "size": attachment.size,
        "sha256": attachment.sha256,
        "attachment": attachment_data(attachment),
        "draft_revision": draft_revision,
    })
