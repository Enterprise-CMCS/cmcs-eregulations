"""State transitions and access control for Admin drafts."""

from copy import deepcopy
from datetime import timedelta
from hashlib import sha256

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from .models import AdminDraft, AdminDraftAttachment, AdminDraftConfiguration
from .serialization import payload_revision


class DraftAccessError(PermissionError):
    """Raised when a user cannot access or mutate a draft."""


class DraftStateError(ValueError):
    """Raised when a draft cannot accept the requested state transition."""


class DraftRevisionConflict(DraftStateError):
    """Raised when a stale browser revision attempts to overwrite a draft."""


def _ensure_drafts_enabled():
    if not AdminDraftConfiguration.get_solo().drafts_enabled:
        raise DraftStateError("Admin drafts are disabled.")


def _content_type_for(target):
    if isinstance(target, ContentType):
        return target
    return ContentType.objects.get_for_model(target, for_concrete_model=False)


def _target_object_id(target):
    return str(target.pk) if target is not None else None


def _expiry_time(now=None):
    now = now or timezone.now()
    return now + timedelta(days=AdminDraftConfiguration.get_solo().retention_days)


def can_manage_draft(user, draft):
    return bool(user and user.is_authenticated and (user.is_superuser or draft.owner_id == user.pk))


def get_active_draft(owner, target=None, content_type=None):
    """Return the owner’s active draft for an existing object, if present."""

    if not owner.is_authenticated:
        raise DraftAccessError("An authenticated owner is required.")
    content_type = content_type or _content_type_for(target)
    target_object_id = _target_object_id(target)
    if target_object_id is None:
        return None
    return AdminDraft.objects.filter(
        owner=owner,
        content_type=content_type,
        target_object_id=target_object_id,
    ).first()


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

    draft = AdminDraft.objects.create(
        owner=owner,
        content_type=content_type,
        target_object_id=target_object_id,
        label=label,
        payload=deepcopy(payload),
        base_snapshot=deepcopy(base_snapshot),
        base_revision=payload_revision(base_snapshot),
        last_saved_by=owner,
        expires_at=_expiry_time(now),
    )
    return draft, True


@transaction.atomic
def save_draft(draft, user, payload, *, expected_revision=None, label=None, now=None):
    """Persist draft state only and increment its optimistic revision."""

    _ensure_drafts_enabled()
    draft = AdminDraft.objects.select_for_update().get(pk=draft.pk)
    if not can_manage_draft(user, draft):
        raise DraftAccessError("You do not have access to this draft.")
    if expected_revision is not None and draft.draft_revision != expected_revision:
        raise DraftRevisionConflict("The draft was changed by another request.")
    if not isinstance(payload, dict):
        raise DraftStateError("Draft payload must be an object.")

    now = now or timezone.now()
    draft.payload = deepcopy(payload)
    draft.draft_revision += 1
    draft.last_saved_by = user
    draft.expires_at = _expiry_time(now)
    if label is not None:
        draft.label = label
    draft.save(update_fields=("payload", "draft_revision", "last_saved_by", "expires_at", "label", "updated_at"))
    return draft


@transaction.atomic
def save_attachment(draft, user, uploaded_file, *, field_name, now=None):
    """Store the one draft attachment without creating an S3 or model object."""

    _ensure_drafts_enabled()
    draft = AdminDraft.objects.select_for_update().get(pk=draft.pk)
    if not can_manage_draft(user, draft):
        raise DraftAccessError("You do not have access to this draft.")
    if not field_name:
        raise DraftStateError("An attachment field name is required.")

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
    return attachment


@transaction.atomic
def publish_draft(draft, user, *, target=None, now=None):
    """Mark a successfully published draft and remove staged attachment bytes."""

    _ensure_drafts_enabled()
    draft = AdminDraft.objects.select_for_update().get(pk=draft.pk)
    if not can_manage_draft(user, draft):
        raise DraftAccessError("You do not have access to this draft.")

    if target is not None:
        draft.target_object_id = str(target.pk)
    attachment = getattr(draft, "attachment", None)
    if attachment is not None:
        attachment.delete()
    draft.delete()
    return None


@transaction.atomic
def expire_drafts(*, now=None, batch_size=100):
    """Delete due drafts in bounded, idempotent batches."""

    now = now or timezone.now()
    total = 0
    while True:
        draft_ids = list(
            AdminDraft.objects.filter(
                expires_at__isnull=False,
                expires_at__lte=now,
            ).values_list("pk", flat=True)[:batch_size]
        )
        if not draft_ids:
            return total

        drafts = AdminDraft.objects.filter(pk__in=draft_ids)
        total += drafts.count()
        drafts.delete()


@transaction.atomic
def discard_draft(draft, user, *, now=None):
    """Delete a draft while leaving every canonical object untouched."""

    draft = AdminDraft.objects.select_for_update().get(pk=draft.pk)
    if not can_manage_draft(user, draft):
        raise DraftAccessError("You do not have access to this draft.")
    draft.delete()
    return None
