import pytest
from django.core.exceptions import ValidationError

from regulations.models import SessionSecurityConfiguration


@pytest.mark.django_db
def test_session_security_configuration_defaults():
    config = SessionSecurityConfiguration.get_solo()

    assert config.idle_timeout_enabled is False
    assert config.idle_timeout_minutes == 60
    assert config.absolute_timeout_enabled is False
    assert config.absolute_timeout_minutes == 1440
    assert config.redirect_to_login_on_timeout is True
    assert config.logout_scope == SessionSecurityConfiguration.LOGOUT_SCOPE_LOCAL


@pytest.mark.django_db
def test_session_security_configuration_rejects_silent_eua_logout():
    config = SessionSecurityConfiguration.get_solo()
    config.redirect_to_login_on_timeout = False
    config.logout_scope = SessionSecurityConfiguration.LOGOUT_SCOPE_EUA

    with pytest.raises(ValidationError, match="EUA logout requires redirecting"):
        config.full_clean()


@pytest.mark.django_db
def test_session_security_configuration_allows_disabled_timeouts_with_defaults():
    config = SessionSecurityConfiguration.get_solo()
    config.full_clean()


@pytest.mark.django_db
def test_session_security_configuration_rejects_zero_enabled_durations():
    config = SessionSecurityConfiguration.get_solo()
    config.idle_timeout_enabled = True
    config.idle_timeout_minutes = 0

    with pytest.raises(ValidationError, match="Idle timeout duration"):
        config.full_clean()

    config.idle_timeout_enabled = False
    config.absolute_timeout_enabled = True
    config.absolute_timeout_minutes = 0

    with pytest.raises(ValidationError, match="Absolute timeout duration"):
        config.full_clean()


@pytest.mark.django_db
def test_session_security_configuration_rejects_shorter_absolute_duration():
    config = SessionSecurityConfiguration.get_solo()
    config.idle_timeout_enabled = True
    config.idle_timeout_minutes = 60
    config.absolute_timeout_enabled = True
    config.absolute_timeout_minutes = 59

    with pytest.raises(ValidationError, match="cannot be shorter"):
        config.full_clean()
