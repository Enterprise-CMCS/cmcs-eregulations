import json

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import Client
from django.urls import reverse

from admin_drafts.models import AdminDraft, AdminDraftConfiguration
from admin_drafts.services import create_draft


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
def test_draft_list_is_owner_scoped_for_staff_users(users, draft):
    client = Client()
    _login(client, users[0])

    response = client.get(reverse("admin_drafts:list"))

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["drafts"]] == [str(draft.pk)]


@pytest.mark.django_db
def test_superuser_can_list_other_users_drafts(users, draft):
    client = Client()
    _login(client, users[2])

    response = client.get(reverse("admin_drafts:list"))

    assert response.status_code == 200
    assert response.json()["drafts"][0]["id"] == str(draft.pk)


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
def test_disabled_configuration_blocks_draft_save_and_recovery(users, draft):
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
    client.force_login(users[2])
    recover_response = client.post(reverse("admin_drafts:recover", args=[draft.pk]))

    assert save_response.status_code == 400
    assert recover_response.status_code == 400
    draft.refresh_from_db()
    assert draft.payload == {"fields": {"title": "Draft"}}


@pytest.mark.django_db
def test_other_user_cannot_retrieve_or_discard_draft(users, draft):
    client = Client()
    _login(client, users[1])

    detail = client.get(reverse("admin_drafts:detail", args=[draft.pk]))
    discard = client.post(reverse("admin_drafts:discard", args=[draft.pk]))

    assert detail.status_code == 403
    assert discard.status_code == 403


@pytest.mark.django_db
def test_superuser_can_recover_draft_by_cloning_it(users, draft):
    client = Client()
    _login(client, users[2])

    response = client.post(reverse("admin_drafts:recover", args=[draft.pk]))

    assert response.status_code == 201
    recovered = AdminDraft.objects.get(pk=response.json()["id"])
    assert recovered.owner_id == users[2].pk
    assert recovered.recovered_from_id == draft.pk


@pytest.mark.django_db
def test_unauthenticated_draft_requests_return_json_401(draft):
    client = Client()

    response = client.get(reverse("admin_drafts:detail", args=[draft.pk]))

    assert response.status_code == 401
    assert response.json()["detail"] == "Authentication is required."
