import json
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import RequestFactory, override_settings

from regulations.middleware import SessionSecurityMiddleware
from regulations.models import SessionSecurityConfiguration


class SessionDict(dict):
    modified = False
    flushed = False

    def flush(self):
        self.clear()
        self.flushed = True


def config(**overrides):
    values = {
        "idle_timeout_enabled": False,
        "idle_timeout_minutes": 60,
        "absolute_timeout_enabled": False,
        "absolute_timeout_minutes": 1440,
        "redirect_to_login_on_timeout": True,
        "logout_scope": SessionSecurityConfiguration.LOGOUT_SCOPE_LOCAL,
    }
    values.update(overrides)
    return SessionSecurityConfiguration(**values)


def request(authenticated=True, path="/api/data/", accept="application/json", xhr=False):
    headers = {"HTTP_ACCEPT": accept}
    if xhr:
        headers["HTTP_X_REQUESTED_WITH"] = "XMLHttpRequest"
    current_request = RequestFactory().get(path, **headers)
    current_request.user = SimpleNamespace(is_authenticated=authenticated)
    current_request.session = SessionDict()
    return current_request


def test_middleware_is_after_authentication_middleware():
    authentication_index = settings.MIDDLEWARE.index("django.contrib.auth.middleware.AuthenticationMiddleware")
    session_security_index = settings.MIDDLEWARE.index(
        "regulations.middleware.SessionSecurityMiddleware"
    )

    assert session_security_index > authentication_index


def test_anonymous_request_does_not_load_configuration():
    current_request = request(authenticated=False)
    response = object()
    middleware = SessionSecurityMiddleware(lambda request: response)

    with patch.object(SessionSecurityConfiguration, "get_solo") as get_solo:
        assert middleware(current_request) is response

    get_solo.assert_not_called()
    assert current_request.session_security_policy is None
    assert current_request.session_security_state is None
    assert current_request.session == {}


def test_authenticated_request_exposes_disabled_policy_without_timestamps():
    current_request = request()
    response = object()
    middleware = SessionSecurityMiddleware(lambda request: response)

    with patch.object(SessionSecurityConfiguration, "get_solo", return_value=config()):
        assert middleware(current_request) is response

    assert current_request.session_security_policy.idle_timeout_enabled is False
    assert current_request.session_security_policy.absolute_timeout_enabled is False
    assert current_request.session_security_state is None
    assert current_request.session == {}


def test_authenticated_enabled_request_initializes_timestamps_and_state():
    current_request = request()
    response = object()
    middleware = SessionSecurityMiddleware(lambda request: response)

    with patch.object(
        SessionSecurityConfiguration,
        "get_solo",
        return_value=config(idle_timeout_enabled=True),
    ):
        assert middleware(current_request) is response

    assert current_request.session_security_policy.idle_timeout_enabled is True
    assert current_request.session_security_state.expired is False
    assert "session_security_started_at" in current_request.session
    assert "session_security_last_activity_at" in current_request.session
    assert current_request.session.modified is True


def test_expired_request_is_flushed_and_continues_as_anonymous():
    current_request = request()
    response = object()

    def get_response(request):
        assert request.user.is_authenticated is False
        assert request.session_security_expired is True
        return response

    middleware = SessionSecurityMiddleware(get_response)

    with (
        patch.object(SessionSecurityConfiguration, "get_solo", return_value=config(idle_timeout_enabled=True)),
        patch(
            "regulations.middleware.get_session_timeout_state",
            return_value=SimpleNamespace(expired=True),
        ),
    ):
        assert middleware(current_request) is response

    assert current_request.session.flushed is True
    assert current_request.session == {}
    assert current_request.session_security_policy is None
    assert current_request.session_security_state is None


def test_expired_browser_request_redirects_to_login_by_default():
    current_request = request(path="/private/?q=test", accept="text/html")
    response = object()

    middleware = SessionSecurityMiddleware(lambda request: response)

    with (
        patch.object(SessionSecurityConfiguration, "get_solo", return_value=config(idle_timeout_enabled=True)),
        patch(
            "regulations.middleware.get_session_timeout_state",
            return_value=SimpleNamespace(expired=True),
        ),
    ):
        response = middleware(current_request)

    assert response.status_code == 302
    assert response.url.startswith("/login/?next=")
    assert current_request.user.is_authenticated is False


def test_expired_api_request_never_redirects_to_login():
    current_request = request(path="/v3/resources/public", accept="application/json")
    response = object()

    def get_response(request):
        assert request.user.is_authenticated is False
        return response

    middleware = SessionSecurityMiddleware(get_response)

    with (
        patch.object(SessionSecurityConfiguration, "get_solo", return_value=config(idle_timeout_enabled=True)),
        patch(
            "regulations.middleware.get_session_timeout_state",
            return_value=SimpleNamespace(expired=True),
        ),
    ):
        assert middleware(current_request) is response


def test_silent_expired_browser_request_continues_as_anonymous():
    current_request = request(path="/private/", accept="text/html")
    response = object()

    def get_response(request):
        assert request.user.is_authenticated is False
        return response

    middleware = SessionSecurityMiddleware(get_response)

    with (
        patch.object(
            SessionSecurityConfiguration,
            "get_solo",
            return_value=config(idle_timeout_enabled=True, redirect_to_login_on_timeout=False),
        ),
        patch(
            "regulations.middleware.get_session_timeout_state",
            return_value=SimpleNamespace(expired=True),
        ),
    ):
        assert middleware(current_request) is response


def test_expired_xhr_request_never_redirects_to_login():
    current_request = request(path="/search/", accept="text/html", xhr=True)
    response = object()
    middleware = SessionSecurityMiddleware(lambda request: response)

    with (
        patch.object(SessionSecurityConfiguration, "get_solo", return_value=config(idle_timeout_enabled=True)),
        patch(
            "regulations.middleware.get_session_timeout_state",
            return_value=SimpleNamespace(expired=True),
        ),
    ):
        assert middleware(current_request) is response


def test_expired_browser_request_redirects_through_eua_when_configured():
    current_request = request(path="/private/", accept="text/html")
    current_request.session.update({"oidc_id_token": "id-token"})
    response = object()
    middleware = SessionSecurityMiddleware(lambda request: response)

    with (
        override_settings(OIDC_END_EUA_SESSION="https://idp.example/logout", STAGE_ENV="prod"),
        patch.object(
            SessionSecurityConfiguration,
            "get_solo",
            return_value=config(
                idle_timeout_enabled=True,
                logout_scope=SessionSecurityConfiguration.LOGOUT_SCOPE_EUA,
            ),
        ),
        patch(
            "regulations.middleware.get_session_timeout_state",
            return_value=SimpleNamespace(expired=True),
        ),
    ):
        response = middleware(current_request)

    assert response.status_code == 302
    assert response.url.startswith("https://idp.example/logout?")
    assert "id_token_hint=id-token" in response.url
    assert "post_logout_redirect_uri=" in response.url


def test_eua_scope_falls_back_to_local_login_without_id_token():
    current_request = request(path="/private/", accept="text/html")
    response = object()
    middleware = SessionSecurityMiddleware(lambda request: response)

    with (
        override_settings(OIDC_END_EUA_SESSION="https://idp.example/logout", STAGE_ENV="prod"),
        patch.object(
            SessionSecurityConfiguration,
            "get_solo",
            return_value=config(
                idle_timeout_enabled=True,
                logout_scope=SessionSecurityConfiguration.LOGOUT_SCOPE_EUA,
            ),
        ),
        patch(
            "regulations.middleware.get_session_timeout_state",
            return_value=SimpleNamespace(expired=True),
        ),
    ):
        response = middleware(current_request)

    assert response.status_code == 302
    assert response.url.startswith("/login/?next=")


def test_expired_admin_browser_request_uses_enabled_admin_login_with_next():
    current_request = request(path="/admin/resources/internallink/1/change/?draft=draft-id", accept="text/html")
    middleware = SessionSecurityMiddleware(lambda request: object())

    with (
        override_settings(ADMIN_LOGIN_ENABLED_OVERRIDE="true"),
        patch.object(SessionSecurityConfiguration, "get_solo", return_value=config(idle_timeout_enabled=True)),
        patch("regulations.middleware.get_session_timeout_state", return_value=SimpleNamespace(expired=True)),
    ):
        response = middleware(current_request)

    assert response.status_code == 302
    assert response.url.startswith("/admin/login/?next=")
    assert "%2Fadmin%2Fresources%2Finternallink%2F1%2Fchange%2F%3Fdraft%3Ddraft-id" in response.url


def test_expired_admin_browser_request_uses_public_login_when_admin_login_disabled():
    current_request = request(path="/admin/resources/internallink/add/?draft=draft-id", accept="text/html")
    middleware = SessionSecurityMiddleware(lambda request: object())

    with (
        override_settings(ADMIN_LOGIN_ENABLED_OVERRIDE="false"),
        patch.object(SessionSecurityConfiguration, "get_solo", return_value=config(idle_timeout_enabled=True)),
        patch("regulations.middleware.get_session_timeout_state", return_value=SimpleNamespace(expired=True)),
    ):
        response = middleware(current_request)

    assert response.status_code == 302
    assert response.url.startswith("/login/?next=")


def test_expired_admin_draft_request_returns_json_reauthentication_url():
    current_request = request(path="/admin/drafts/draft-id/save/", accept="application/json")
    current_request.META["HTTP_X_ADMIN_DRAFT_NEXT"] = "/admin/resources/internallink/add/?draft=draft-id"
    middleware = SessionSecurityMiddleware(lambda request: object())

    with (
        override_settings(ADMIN_LOGIN_ENABLED_OVERRIDE="false"),
        patch.object(SessionSecurityConfiguration, "get_solo", return_value=config(idle_timeout_enabled=True)),
        patch("regulations.middleware.get_session_timeout_state", return_value=SimpleNamespace(expired=True)),
    ):
        response = middleware(current_request)

    assert response.status_code == 401
    response_data = json.loads(response.content)
    assert response_data["reauthentication_url"].startswith("/login/?next=")
    assert "draft-id" in response_data["reauthentication_url"]
