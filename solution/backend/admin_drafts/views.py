import json

from django.contrib import admin
from django.contrib.contenttypes.models import ContentType
from django.core.signing import BadSignature, loads
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .auth import admin_reauthentication_url
from .mixins import DraftableAdminMixin
from .models import AdminDraft
from .navigation import draft_resume_url
from .services import (
    DraftAccessError,
    DraftRevisionConflict,
    DraftStateError,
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
        "created_at": draft.created_at.isoformat(),
        "updated_at": draft.updated_at.isoformat(),
        "expires_at": draft.expires_at.isoformat() if draft.expires_at else None,
        "detail_url": reverse("admin_drafts:detail", args=[draft.pk]),
        "save_url": reverse("admin_drafts:save", args=[draft.pk]),
        "discard_url": reverse("admin_drafts:discard", args=[draft.pk]),
        "attachment_url": reverse("admin_drafts:attachment", args=[draft.pk]),
    }


@require_GET
def draft_list(request):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)

    drafts = AdminDraft.objects.all()
    if not request.user.is_superuser:
        drafts = drafts.filter(owner=request.user)
    return JsonResponse({"drafts": [_draft_data(draft) for draft in drafts]})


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
    except (ContentType.DoesNotExist, KeyError, TypeError, ValueError) as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    except DraftAccessError as exc:
        return JsonResponse({"detail": str(exc)}, status=403)
    except DraftStateError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    if not created:
        return JsonResponse({
            "detail": "A draft already exists for this object.",
            "draft": _draft_data(draft),
            "resume_url": draft_resume_url(draft),
        }, status=409)
    return JsonResponse(_draft_data(draft), status=201)


@require_GET
def draft_detail(request, draft_id):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)
    try:
        draft = AdminDraft.objects.get(pk=draft_id)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    if not can_manage_draft(request.user, draft):
        return JsonResponse({"detail": "You do not have access to this draft."}, status=403)
    return JsonResponse(_draft_data(draft))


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
        data = json.loads(request.body)
    except (TypeError, ValueError):
        return JsonResponse({"detail": "Request body must be valid JSON."}, status=400)
    if not isinstance(data, dict) or not isinstance(data.get("payload"), dict):
        return JsonResponse({"detail": "Request must include an object payload."}, status=400)

    try:
        saved = save_draft(
            draft,
            request.user,
            data["payload"],
            expected_revision=data.get("expected_revision"),
            label=data.get("label"),
        )
    except DraftRevisionConflict:
        try:
            current = AdminDraft.objects.get(pk=draft_id)
        except AdminDraft.DoesNotExist:
            return JsonResponse({"detail": "Draft not found."}, status=404)
        return JsonResponse({"detail": "Draft revision conflict.", "draft": _draft_data(current)}, status=409)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    except DraftAccessError as exc:
        return JsonResponse({"detail": str(exc)}, status=403)
    except DraftStateError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    return JsonResponse(_draft_data(saved))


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
    except DraftAccessError as exc:
        return JsonResponse({"detail": str(exc)}, status=403)
    except DraftStateError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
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
        attachment = save_attachment(
            draft,
            request.user,
            uploaded_file,
            field_name=request.POST.get("field_name", ""),
        )
    except DraftAccessError as exc:
        return JsonResponse({"detail": str(exc)}, status=403)
    except DraftStateError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    return JsonResponse({
        "field_name": attachment.field_name,
        "original_filename": attachment.original_filename,
        "content_type": attachment.content_type,
        "size": attachment.size,
        "sha256": attachment.sha256,
    })
