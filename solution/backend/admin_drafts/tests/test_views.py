import json

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.signing import dumps
from django.test import Client
from django.urls import reverse

from admin_drafts.models import AdminDraft, AdminDraftConfiguration
from admin_drafts.services import create_draft
from resources.models import PublicLink


@pytest.fixture
def users(db):
    user_model = get_user_model()
    return (
        user_model.objects.create_user(username="owner", is_staff=True),
        user_model.objects.create_user(username="other", is_staff=True),
        user_model.objects.create_superuser(username="root"),
    )


@pytest.fixture
def draft(users):
    content_type = ContentType.objects.get_for_model(AdminDraft)
    return create_draft(users[0], content_type, payload={"fields": {"title": "Draft"}})[0]


def _login(client, user):
    client.force_login(user)


@pytest.mark.django_db
def test_draft_create_endpoint_creates_first_draft_on_change():
    user = get_user_model().objects.create_superuser(username="root")
    token = dumps({
        "base_snapshot": {"fields": {"title": ""}},
        "content_type_id": ContentType.objects.get_for_model(PublicLink).pk,
        "label": "New Public Link",
        "target_object_id": None,
    })
    client = Client()
    _login(client, user)

    response = client.post(
        reverse("admin_drafts:create"),
        data=json.dumps({"base_token": token, "payload": {"fields": {"title": "Changed"}}}),
        content_type="application/json",
    )

    assert response.status_code == 201
    draft = AdminDraft.objects.get(pk=response.json()["id"])
    assert draft.payload == {"fields": {"title": "Changed"}}


@pytest.mark.django_db
def test_draft_create_endpoint_rejects_duplicate_existing_target_without_overwriting():
    user = get_user_model().objects.create_superuser(username="root")
    target = PublicLink.objects.create(title="Current")
    content_type = ContentType.objects.get_for_model(PublicLink)
    existing, _ = create_draft(
        user,
        content_type,
        target=target,
        payload={"fields": {"title": "Existing draft"}},
    )
    token = dumps({
        "base_snapshot": {"fields": {"title": "Current"}},
        "content_type_id": content_type.pk,
        "label": str(target),
        "target_object_id": str(target.pk),
    })
    client = Client()
    _login(client, user)

    response = client.post(
        reverse("admin_drafts:create"),
        data=json.dumps({"base_token": token, "payload": {"fields": {"title": "Lost"}}}),
        content_type="application/json",
    )

    assert response.status_code == 409
    assert response.json()["draft"]["id"] == str(existing.pk)
    existing.refresh_from_db()
    assert existing.payload == {"fields": {"title": "Existing draft"}}


@pytest.mark.django_db
def test_draft_create_endpoint_rejects_missing_existing_target():
    user = get_user_model().objects.create_superuser(username="root")
    content_type = ContentType.objects.get_for_model(PublicLink)
    token = dumps({
        "base_snapshot": {"fields": {"title": "Missing"}},
        "content_type_id": content_type.pk,
        "label": "Missing Public Link",
        "target_object_id": "999999",
    })
    client = Client()
    _login(client, user)

    response = client.post(
        reverse("admin_drafts:create"),
        data=json.dumps({"base_token": token, "payload": {"fields": {"title": "Changed"}}}),
        content_type="application/json",
    )

    assert response.status_code == 404


@pytest.mark.django_db
def test_draft_create_rejects_malformed_nested_payload():
    user = get_user_model().objects.create_superuser(username="root")
    content_type = ContentType.objects.get_for_model(PublicLink)
    token = dumps({
        "base_snapshot": {"fields": {"title": ""}},
        "content_type_id": content_type.pk,
        "label": "New Public Link",
        "target_object_id": None,
    })
    client = Client()
    _login(client, user)

    response = client.post(
        reverse("admin_drafts:create"),
        data=json.dumps({"base_token": token, "payload": {"fields": []}}),
        content_type="application/json",
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "The draft operation could not be completed."
    assert not AdminDraft.objects.filter(owner=user).exists()


@pytest.mark.django_db
def test_draft_save_requires_csrf_and_updates_payload(users, draft):
    client = Client(enforce_csrf_checks=True)
    _login(client, users[0])
    url = reverse("admin_drafts:save", args=[draft.pk])
    body = {"expected_revision": 0, "payload": {"fields": {"title": "Updated"}}}

    missing_csrf = client.post(url, data=json.dumps(body), content_type="application/json")
    assert missing_csrf.status_code == 403

    client = Client()
    _login(client, users[0])
    response = client.post(url, data=json.dumps(body), content_type="application/json")

    assert response.status_code == 200
    assert response.json()["draft_revision"] == 1
    draft.refresh_from_db()
    assert draft.payload == body["payload"]


@pytest.mark.parametrize("revision_input", ["missing", None, True, "0", -1])
@pytest.mark.django_db
def test_draft_save_requires_non_negative_integer_revision(users, draft, revision_input):
    client = Client()
    _login(client, users[0])
    body = {
        "base_payload": {"fields": {"title": "Draft"}},
        "payload": {"fields": {"title": "Updated"}},
    }
    if revision_input != "missing":
        body["expected_revision"] = revision_input

    response = client.post(
        reverse("admin_drafts:save", args=[draft.pk]),
        data=json.dumps(body),
        content_type="application/json",
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "A valid expected_revision is required."
    draft.refresh_from_db()
    assert draft.draft_revision == 0
    assert draft.payload == {"fields": {"title": "Draft"}}


@pytest.mark.django_db
def test_draft_save_rejects_malformed_nested_payload_without_mutating(users, draft):
    client = Client()
    _login(client, users[0])

    response = client.post(
        reverse("admin_drafts:save", args=[draft.pk]),
        data=json.dumps({"expected_revision": 0, "payload": {"fields": []}}),
        content_type="application/json",
    )

    assert response.status_code == 400
    draft.refresh_from_db()
    assert draft.payload == {"fields": {"title": "Draft"}}


@pytest.mark.django_db
def test_draft_save_returns_conflict_without_overwriting(users, draft):
    client = Client()
    _login(client, users[0])
    url = reverse("admin_drafts:save", args=[draft.pk])
    body = {"expected_revision": 0, "payload": {"fields": {"title": "Updated"}}}
    client.post(url, data=json.dumps(body), content_type="application/json")

    response = client.post(url, data=json.dumps(body), content_type="application/json")

    assert response.status_code == 409
    draft.refresh_from_db()
    assert draft.payload == {"fields": {"title": "Updated"}}


@pytest.mark.django_db
def test_draft_save_auto_merges_disjoint_changes_from_another_session(users, draft):
    client = Client()
    _login(client, users[0])
    base_payload = {"fields": {"title": "Base title", "summary": "Base summary"}}
    draft.payload = base_payload
    draft.save(update_fields=("payload",))
    url = reverse("admin_drafts:save", args=[draft.pk])
    remote = {"fields": {"title": "Remote title", "summary": "Base summary"}}
    local = {"fields": {"title": "Base title", "summary": "Local summary"}}
    client.post(
        url,
        data=json.dumps({"expected_revision": 0, "base_payload": base_payload, "payload": remote}),
        content_type="application/json",
    )

    response = client.post(
        url,
        data=json.dumps({"expected_revision": 0, "base_payload": base_payload, "payload": local}),
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json()["merged"] is True
    draft.refresh_from_db()
    assert draft.payload == {"fields": {"title": "Remote title", "summary": "Local summary"}}
    assert draft.draft_revision == 2


@pytest.mark.django_db
def test_draft_save_resolves_overlapping_change_to_latest_draft_value(users, draft):
    client = Client()
    _login(client, users[0])
    base_payload = {"fields": {"title": "Base"}}
    remote = {"fields": {"title": "Remote"}}
    local = {"fields": {"title": "Local"}}
    draft.payload = base_payload
    draft.save(update_fields=("payload",))
    url = reverse("admin_drafts:save", args=[draft.pk])
    client.post(
        url,
        data=json.dumps({"expected_revision": 0, "base_payload": base_payload, "payload": remote}),
        content_type="application/json",
    )

    conflict = client.post(
        url,
        data=json.dumps({"expected_revision": 0, "base_payload": base_payload, "payload": local}),
        content_type="application/json",
    )

    assert conflict.status_code == 409
    assert conflict.json()["conflicts"][0]["path"] == "fields.title"
    resolved = client.post(
        url,
        data=json.dumps({
            "expected_revision": conflict.json()["draft"]["draft_revision"],
            "base_payload": base_payload,
            "payload": local,
            "conflict_choices": {"fields.title": "current"},
        }),
        content_type="application/json",
    )

    assert resolved.status_code == 200
    assert resolved.json()["resolved"] is True
    draft.refresh_from_db()
    assert draft.payload == remote


@pytest.mark.django_db
def test_stale_base_payload_cannot_overwrite_latest_draft_at_current_revision(users, draft):
    client = Client()
    _login(client, users[0])
    base_payload = {"fields": {"title": "Base"}}
    remote = {"fields": {"title": "Remote"}}
    local = {"fields": {"title": "Local"}}
    draft.payload = base_payload
    draft.save(update_fields=("payload",))
    url = reverse("admin_drafts:save", args=[draft.pk])
    client.post(
        url,
        data=json.dumps({"expected_revision": 0, "base_payload": base_payload, "payload": remote}),
        content_type="application/json",
    )

    response = client.post(
        url,
        data=json.dumps({"expected_revision": 1, "base_payload": base_payload, "payload": local}),
        content_type="application/json",
    )

    assert response.status_code == 409
    assert response.json()["conflicts"][0]["path"] == "fields.title"
    draft.refresh_from_db()
    assert draft.payload == remote
    assert draft.draft_revision == 1


@pytest.mark.django_db
def test_disabled_configuration_blocks_draft_save(users, draft):
    config = AdminDraftConfiguration.get_solo()
    config.drafts_enabled = False
    config.save()
    client = Client()
    _login(client, users[0])
    body = {"expected_revision": 0, "payload": {"fields": {"title": "Blocked"}}}

    save_response = client.post(
        reverse("admin_drafts:save", args=[draft.pk]),
        data=json.dumps(body),
        content_type="application/json",
    )
    assert save_response.status_code == 400
    assert save_response.json()["detail"] == "The draft operation could not be completed."
    draft.refresh_from_db()
    assert draft.payload == {"fields": {"title": "Draft"}}


@pytest.mark.django_db
def test_other_user_cannot_discard_draft(users, draft):
    client = Client()
    _login(client, users[1])

    discard = client.post(reverse("admin_drafts:discard", args=[draft.pk]))

    assert discard.status_code == 403
    assert discard.json()["detail"] == "This draft operation is not permitted."


@pytest.mark.django_db
def test_unauthenticated_draft_discard_returns_json_401(draft):
    client = Client()

    response = client.post(reverse("admin_drafts:discard", args=[draft.pk]))

    assert response.status_code == 401
    assert response.json()["detail"] == "Authentication is required."
