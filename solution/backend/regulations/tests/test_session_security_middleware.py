from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings

from regulations.middleware import SessionSecurityMiddleware
from regulations.models import SessionSecurityConfiguration


class SessionDict(dict):
    modified = False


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


def request(authenticated=True):
    return SimpleNamespace(
        user=SimpleNamespace(is_authenticated=authenticated),
        session=SessionDict(),
    )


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
