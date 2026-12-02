import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import Client
from django.urls import reverse

from admin_drafts.models import AdminDraftConfiguration
from admin_drafts.services import create_draft


@pytest.fixture
def users(db):
    user_model = get_user_model()
    return (
        user_model.objects.create_user(username="owner", is_staff=True),
        user_model.objects.create_user(username="other", is_staff=True),
        user_model.objects.create_superuser(username="root"),
    )


@pytest.mark.django_db
def test_html_draft_list_has_resume_and_discard_actions(users):
    owner, _, _ = users
    draft, _ = create_draft(owner, ContentType.objects.get_for_model(AdminDraftConfiguration), label="New draft")
    client = Client()
    client.force_login(owner)

    response = client.get(reverse("admin_drafts:list"), HTTP_ACCEPT="text/html")

    assert response.status_code == 200
    assert f"draft={draft.pk}" in response.content.decode()
    assert reverse("admin_drafts:discard", args=[draft.pk]) in response.content.decode()


@pytest.mark.django_db
def test_html_draft_list_is_owner_scoped(users):
    owner, other, superuser = users
    content_type = ContentType.objects.get_for_model(AdminDraftConfiguration)
    owner_draft, _ = create_draft(owner, content_type, label="Owner draft")
    other_draft, _ = create_draft(other, content_type, label="Other draft")
    client = Client()
    client.force_login(owner)

    owner_response = client.get(reverse("admin_drafts:list"), HTTP_ACCEPT="text/html")
    assert str(owner_draft.pk) in owner_response.content.decode()
    assert str(other_draft.pk) not in owner_response.content.decode()

    client.force_login(superuser)
    superuser_response = client.get(reverse("admin_drafts:list"), HTTP_ACCEPT="text/html")
    assert str(owner_draft.pk) in superuser_response.content.decode()
    assert str(other_draft.pk) in superuser_response.content.decode()
