import json

from django.contrib import admin
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_GET, require_POST

from .auth import admin_reauthentication_url
from .models import AdminDraft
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


def _resume_url(draft):
    model = draft.content_type.model_class()
    if model not in admin.site._registry:
        return None
    route = "change" if draft.target_object_id else "add"
    name = f"admin:{draft.content_type.app_label}_{draft.content_type.model}_{route}"
    args = [draft.target_object_id] if draft.target_object_id else []
    return f"{reverse(name, args=args)}?{urlencode({'draft': str(draft.pk)})}"


def _html_draft_data(draft, user):
    data = _draft_data(draft)
    data["owner"] = draft.owner.get_username()
    data["resume_url"] = _resume_url(draft)
    data["can_resume"] = draft.owner_id == user.pk
    data["can_recover"] = bool(user.is_superuser and draft.owner_id != user.pk)
    data["recover_url"] = reverse("admin_drafts:recover", args=[draft.pk])
    return data


@require_GET
def draft_list(request):
    if not _authenticated_staff(request):
        return _unauthorized_response(request)

    drafts = AdminDraft.objects.filter(status=AdminDraft.STATUS_ACTIVE)
    if not request.user.is_superuser:
        drafts = drafts.filter(owner=request.user)
    if "text/html" in request.headers.get("Accept", ""):
        return render(request, "admin_drafts/list.html", {"drafts": [_html_draft_data(draft, request.user) for draft in drafts]})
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
        return redirect(_resume_url(recovered) or reverse("admin_drafts:list"))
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
