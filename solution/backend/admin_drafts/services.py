"""State transitions and access control for Admin drafts."""

from copy import deepcopy
from datetime import timedelta
from hashlib import sha256

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import AdminDraft, AdminDraftAttachment, AdminDraftConfiguration


class DraftAccessError(PermissionError):
    """Raised when a user cannot access or mutate a draft."""


class DraftStateError(ValueError):
    """Raised when a draft cannot accept the requested state transition."""


class DraftRevisionConflict(DraftStateError):
    """Raised when a stale browser revision attempts to overwrite a draft."""


def _ensure_drafts_enabled():
    if not AdminDraftConfiguration.get_solo().drafts_enabled:
        raise DraftStateError("Admin drafts are disabled.")


def _target_object_id(target):
    return str(target.pk) if target is not None else None


def _preserve_file_baseline(payload, base_snapshot):
    payload = deepcopy(payload)
    if "file_fields" in base_snapshot:
        payload["file_fields"] = deepcopy(base_snapshot["file_fields"])
    return payload


def _expiry_time(now=None):
    now = now or timezone.now()
    return now + timedelta(days=AdminDraftConfiguration.get_solo().retention_days)


def can_manage_draft(user, draft):
    return bool(user and user.is_authenticated and (user.is_superuser or draft.owner_id == user.pk))


def attachment_data(attachment):
    if attachment is None:
        return None
    return {
        "field_name": attachment.field_name,
        "original_filename": attachment.original_filename,
        "content_type": attachment.content_type,
        "size": attachment.size,
        "sha256": attachment.sha256,
    }


def attachment_snapshot(draft):
    return attachment_data(getattr(draft, "attachment", None))


@transaction.atomic
def create_draft(owner, content_type, *, target=None, label="", payload=None, base_snapshot=None, now=None):
    """Create an active draft without touching the target object."""

    if not owner.is_authenticated:
        raise DraftAccessError("An authenticated owner is required.")
    _ensure_drafts_enabled()
    if payload is None:
        payload = {}
    if base_snapshot is None:
        base_snapshot = {}
    payload = _preserve_file_baseline(payload, base_snapshot)
    now = now or timezone.now()
    target_object_id = _target_object_id(target)
    if target_object_id is not None:
        existing = AdminDraft.objects.select_for_update().filter(
            owner=owner,
            content_type=content_type,
            target_object_id=target_object_id,
        ).first()
        if existing:
            return existing, False

    try:
        with transaction.atomic():
            draft = AdminDraft.objects.create(
                owner=owner,
                content_type=content_type,
                target_object_id=target_object_id,
                label=label,
                payload=deepcopy(payload),
                base_snapshot=deepcopy(base_snapshot),
                last_saved_by=owner,
                expires_at=_expiry_time(now),
            )
    except IntegrityError:
        if target_object_id is None:
            raise
        existing = AdminDraft.objects.select_for_update().filter(
            owner=owner,
            content_type=content_type,
            target_object_id=target_object_id,
        ).first()
        if existing is None:
            raise
        return existing, False
    return draft, True


@transaction.atomic
def save_draft(draft, user, payload, *, expected_revision, label=None, now=None):
    """Persist draft state only and increment its optimistic revision."""

    _ensure_drafts_enabled()
    if type(expected_revision) is not int or expected_revision < 0:
        raise DraftStateError("A valid draft revision is required.")
    draft = AdminDraft.objects.select_for_update().get(pk=draft.pk)
    if not can_manage_draft(user, draft):
        raise DraftAccessError("You do not have access to this draft.")
    if draft.draft_revision != expected_revision:
        raise DraftRevisionConflict("The draft was changed by another request.")
    if not isinstance(payload, dict):
        raise DraftStateError("Draft payload must be an object.")

    now = now or timezone.now()
    draft.payload = _preserve_file_baseline(payload, draft.base_snapshot)
    draft.draft_revision += 1
    draft.last_saved_by = user
    draft.expires_at = _expiry_time(now)
    if label is not None:
        draft.label = label
    draft.save(update_fields=("payload", "draft_revision", "last_saved_by", "expires_at", "label", "updated_at"))
    return draft


@transaction.atomic
def rebase_draft(draft, user, payload, base_snapshot, *, expected_revision, discard_attachment=False, now=None):
    """Store a resolved merge as a draft without publishing the canonical object."""

    _ensure_drafts_enabled()
    draft = AdminDraft.objects.select_for_update().get(pk=draft.pk)
    if not can_manage_draft(user, draft):
        raise DraftAccessError("You do not have access to this draft.")
    if draft.draft_revision != expected_revision:
        raise DraftRevisionConflict("The draft was changed by another request.")
    if not isinstance(payload, dict) or not isinstance(base_snapshot, dict):
        raise DraftStateError("Draft payload and base snapshot must be objects.")

    now = now or timezone.now()
    draft.payload = _preserve_file_baseline(payload, base_snapshot)
    draft.base_snapshot = deepcopy(base_snapshot)
    draft.draft_revision += 1
    draft.last_saved_by = user
    draft.expires_at = _expiry_time(now)
    draft.save(update_fields=(
        "payload",
        "base_snapshot",
        "draft_revision",
        "last_saved_by",
        "expires_at",
        "updated_at",
    ))
    if discard_attachment:
        attachment = getattr(draft, "attachment", None)
        if attachment is not None:
            attachment.delete()
    return draft


@transaction.atomic
def save_attachment(
    draft,
    user,
    uploaded_file,
    *,
    field_name,
    expected_revision,
    expected_attachment,
    now=None,
):
    """Store the one draft attachment without creating an S3 or model object."""

    _ensure_drafts_enabled()
    draft = AdminDraft.objects.select_for_update().get(pk=draft.pk)
    if not can_manage_draft(user, draft):
        raise DraftAccessError("You do not have access to this draft.")
    if type(expected_revision) is not int or expected_revision < 0:
        raise DraftStateError("A valid draft revision is required for attachment uploads.")
    if draft.draft_revision < expected_revision:
        raise DraftRevisionConflict("The attachment request has a future draft revision.")
    if attachment_snapshot(draft) != expected_attachment:
        raise DraftRevisionConflict("A staged attachment was replaced by another request.")
    if not isinstance(field_name, str) or not field_name or len(field_name) > 100:
        raise DraftStateError("A valid attachment field name is required.")

    max_size = AdminDraftConfiguration.get_solo().max_attachment_size_mb * 1024 * 1024
    if uploaded_file.size > max_size:
        raise DraftStateError(f"The attachment exceeds the {max_size // (1024 * 1024)} MB limit.")
    content = b"".join(uploaded_file.chunks())
    if len(content) > max_size:
        raise DraftStateError(f"The attachment exceeds the {max_size // (1024 * 1024)} MB limit.")

    now = now or timezone.now()
    attachment, _ = AdminDraftAttachment.objects.update_or_create(
        draft=draft,
        defaults={
            "field_name": field_name,
            "original_filename": uploaded_file.name,
            "content_type": uploaded_file.content_type or "",
            "size": len(content),
            "sha256": sha256(content).hexdigest(),
            "content_bytes": content,
            "updated_at": now,
        },
    )
    draft.last_saved_by = user
    draft.expires_at = _expiry_time(now)
    draft.draft_revision += 1
    draft.save(update_fields=("draft_revision", "last_saved_by", "expires_at", "updated_at"))
    return attachment, draft.draft_revision


@transaction.atomic
def publish_draft(draft, user):
    """Delete a successfully published draft and staged attachment bytes."""

    _ensure_drafts_enabled()
    try:
        draft = AdminDraft.objects.select_for_update().get(pk=draft.pk)
    except AdminDraft.DoesNotExist:
        return None
    if not can_manage_draft(user, draft):
        raise DraftAccessError("You do not have access to this draft.")

    draft.delete()
    return None


def expire_drafts(*, now=None, batch_size=100):
    """Delete due drafts in bounded, idempotent batches."""

    if batch_size <= 0:
        raise ValueError("batch_size must be greater than zero")

    now = now or timezone.now()
    total = 0
    while True:
        with transaction.atomic():
            draft_ids = list(
                AdminDraft.objects.filter(
                    expires_at__isnull=False,
                    expires_at__lte=now,
                ).values_list("pk", flat=True)[:batch_size]
            )
            if not draft_ids:
                return total

            drafts = AdminDraft.objects.filter(
                pk__in=draft_ids,
                expires_at__isnull=False,
                expires_at__lte=now,
            )
            deleted_count = drafts.count()
            drafts.delete()
            total += deleted_count


@transaction.atomic
def discard_draft(draft, user):
    """Delete a draft while leaving every canonical object untouched."""

    try:
        draft = AdminDraft.objects.select_for_update().get(pk=draft.pk)
    except AdminDraft.DoesNotExist:
        return None
    if not can_manage_draft(user, draft):
        raise DraftAccessError("You do not have access to this draft.")
    draft.delete()
    return None
