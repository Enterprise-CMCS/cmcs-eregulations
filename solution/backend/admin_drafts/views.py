import json

from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .auth import admin_reauthentication_url
from .models import AdminDraft
from .navigation import draft_resume_url
from .services import (
    DraftAccessError,
    DraftRevisionConflict,
    DraftStateError,
    can_edit_draft,
    can_manage_draft,
    discard_draft,
    recover_draft,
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
        "status": draft.status,
        "draft_revision": draft.draft_revision,
        "created_at": draft.created_at.isoformat(),
        "updated_at": draft.updated_at.isoformat(),
        "expires_at": draft.expires_at.isoformat() if draft.expires_at else None,
    }


@require_GET
def draft_list(request):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)

    drafts = AdminDraft.objects.filter(status=AdminDraft.STATUS_ACTIVE)
    if not request.user.is_superuser:
        drafts = drafts.filter(owner=request.user)
    return JsonResponse({"drafts": [_draft_data(draft) for draft in drafts]})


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
def draft_recover(request, draft_id):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)
    try:
        draft = AdminDraft.objects.get(pk=draft_id)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    if not request.user.is_superuser:
        return JsonResponse({"detail": "Only superusers can recover drafts."}, status=403)
    try:
        recovered = recover_draft(draft, request.user)
    except DraftAccessError as exc:
        return JsonResponse({"detail": str(exc)}, status=403)
    except DraftStateError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    if "text/html" in request.headers.get("Accept", ""):
        return redirect(draft_resume_url(recovered) or reverse("admin:admin_drafts_admindraft_changelist"))
    return JsonResponse(_draft_data(recovered), status=201)


@require_POST
def draft_save(request, draft_id):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)
    try:
        draft = AdminDraft.objects.get(pk=draft_id)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    if not can_edit_draft(request.user, draft):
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
        current = AdminDraft.objects.get(pk=draft_id)
        return JsonResponse({"detail": "Draft revision conflict.", "draft": _draft_data(current)}, status=409)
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
        discarded = discard_draft(draft, request.user)
    except DraftAccessError as exc:
        return JsonResponse({"detail": str(exc)}, status=403)
    except DraftStateError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    return JsonResponse(_draft_data(discarded))


@require_POST
def draft_attachment(request, draft_id):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)
    try:
        draft = AdminDraft.objects.get(pk=draft_id)
    except AdminDraft.DoesNotExist:
        return JsonResponse({"detail": "Draft not found."}, status=404)
    if not can_edit_draft(request.user, draft):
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
    return JsonResponse({
        "field_name": attachment.field_name,
        "original_filename": attachment.original_filename,
        "content_type": attachment.content_type,
        "size": attachment.size,
        "sha256": attachment.sha256,
    })
