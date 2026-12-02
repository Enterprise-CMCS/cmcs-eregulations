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
    return create_draft(
        users[0],
        ContentType.objects.get_for_model(AdminDraftConfiguration),
        label="Owner draft",
    )[0]


@pytest.mark.django_db
def test_admin_draft_changelist_is_owner_scoped(users, draft):
    client = Client()
    client.force_login(users[0])
    response = client.get(reverse("admin:admin_drafts_admindraft_changelist"))

    assert response.status_code == 200
    assert "Owner draft" in response.content.decode()

    client.force_login(users[1])
    response = client.get(reverse("admin:admin_drafts_admindraft_changelist"))
    assert str(draft.pk) not in response.content.decode()


@pytest.mark.django_db
def test_owner_changelist_row_resumes_underlying_form(users, draft):
    client = Client()
    client.force_login(users[0])

    response = client.get(reverse("admin:admin_drafts_admindraft_change", args=[draft.pk]))

    assert response.status_code == 302
    assert response["Location"].startswith("/admin/admin_drafts/admindraftconfiguration/add/?draft=")


@pytest.mark.django_db
def test_superuser_can_discard_selected_drafts(users, draft):
    client = Client()
    client.force_login(users[2])

    response = client.post(
        reverse("admin:admin_drafts_admindraft_changelist"),
        {"action": "discard_selected", "_selected_action": [str(draft.pk)]},
        follow=True,
    )

    draft.refresh_from_db()
    assert response.status_code == 200
    assert draft.status == AdminDraft.STATUS_DISCARDED
