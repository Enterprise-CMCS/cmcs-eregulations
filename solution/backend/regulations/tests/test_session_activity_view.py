from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from regulations.models import SessionSecurityConfiguration
from regulations.session_security import LAST_ACTIVITY_AT_KEY, SESSION_STARTED_AT_KEY


class SessionActivityViewTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="activity-user")
        self.client = Client(enforce_csrf_checks=True)
        self.url = reverse("session_activity")

    def test_requires_post(self):
        self.client.force_login(self.user)

        response = self.client.get(self.url)

        assert response.status_code == 405

    def test_requires_authentication(self):
        unauthenticated_client = Client()

        response = unauthenticated_client.post(self.url)

        assert response.status_code == 401

    def test_requires_csrf_token(self):
        self.client.force_login(self.user)

        response = self.client.post(self.url)

        assert response.status_code == 403

    def test_records_server_activity_with_csrf_token(self):
        self.client.force_login(self.user)
        session = self.client.session
        session[SESSION_STARTED_AT_KEY] = "2026-01-01T10:00:00-05:00"
        session[LAST_ACTIVITY_AT_KEY] = "2026-01-01T10:00:00-05:00"
        session.save()
        csrf_token = self.client.get("/login/").cookies["csrftoken"].value

        response = self.client.post(self.url, HTTP_X_CSRFTOKEN=csrf_token)

        assert response.status_code == 204
        updated_session = self.client.session
        assert updated_session[SESSION_STARTED_AT_KEY] == "2026-01-01T10:00:00-05:00"
        assert updated_session[LAST_ACTIVITY_AT_KEY] != "2026-01-01T10:00:00-05:00"

    def test_activity_endpoint_does_not_depend_on_timeout_being_enabled(self):
        self.client.force_login(self.user)
        config = SessionSecurityConfiguration.get_solo()
        config.idle_timeout_enabled = False
        config.save()
        csrf_token = self.client.get("/login/").cookies["csrftoken"].value

        response = self.client.post(self.url, HTTP_X_CSRFTOKEN=csrf_token)

        assert response.status_code == 204
