import pytest

from regulations.context_processors import session_security_config
from regulations.models import SessionSecurityConfiguration


class User:
    def __init__(self, is_authenticated=True):
        self.is_authenticated = is_authenticated


class Request:
    def __init__(self, is_authenticated=True):
        self.user = User(is_authenticated=is_authenticated)


@pytest.mark.django_db
def test_session_security_context_disables_activity_for_anonymous_requests():
    request = Request(is_authenticated=False)

    assert session_security_config(request) == {"session_activity_enabled": False}


@pytest.mark.django_db
def test_session_security_context_reflects_idle_timeout_setting():
    config = SessionSecurityConfiguration.get_solo()
    config.idle_timeout_enabled = True
    config.save()

    assert session_security_config(Request()) == {"session_activity_enabled": True}
