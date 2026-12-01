from datetime import datetime, timedelta, timezone

import pytest

from regulations.models import SessionSecurityConfiguration
from regulations.session_security import (
    InvalidSessionTimestamp,
    SessionSecurityConfigurationError,
    SessionTimeoutPolicy,
    ensure_session_timestamps,
    get_session_timeout_state,
    record_session_activity,
)


class SessionDict(dict):
    modified = False


def at(hour, minute=0):
    return datetime(2026, 1, 1, hour, minute, tzinfo=timezone.utc)


def policy(**overrides):
    values = {
        "idle_timeout_enabled": False,
        "idle_timeout_minutes": 60,
        "absolute_timeout_enabled": False,
        "absolute_timeout_minutes": 1440,
        "redirect_to_login_on_timeout": True,
        "logout_scope": SessionSecurityConfiguration.LOGOUT_SCOPE_LOCAL,
    }
    values.update(overrides)
    config = SessionSecurityConfiguration(**values)
    return SessionTimeoutPolicy.from_configuration(config)


def test_missing_timestamps_are_initialized_together():
    session = SessionDict()

    timestamps = ensure_session_timestamps(session, now=at(10))

    assert timestamps.started_at == at(10)
    assert timestamps.last_activity_at == at(10)
    assert session.modified is True
    assert session["session_security_started_at"] == at(10).isoformat()
    assert session["session_security_last_activity_at"] == at(10).isoformat()


def test_activity_updates_only_last_activity():
    session = SessionDict()
    ensure_session_timestamps(session, now=at(10))

    timestamps = record_session_activity(session, now=at(11))

    assert timestamps.started_at == at(10)
    assert timestamps.last_activity_at == at(11)
    assert session["session_security_started_at"] == at(10).isoformat()
    assert session["session_security_last_activity_at"] == at(11).isoformat()


def test_timeout_state_exposes_deadlines_and_remaining_time():
    session = SessionDict()
    ensure_session_timestamps(session, now=at(10))

    state = get_session_timeout_state(
        session,
        policy(idle_timeout_enabled=True, absolute_timeout_enabled=True),
        now=at(10, 30),
    )

    assert state.idle_deadline == at(11)
    assert state.absolute_deadline == at(10) + timedelta(days=1)
    assert state.idle_remaining_seconds == 30 * 60
    assert state.absolute_remaining_seconds == (23 * 60 + 30) * 60
    assert state.remaining_seconds == 30 * 60
    assert state.expired is False


def test_idle_timeout_expires_after_last_activity():
    session = SessionDict()
    ensure_session_timestamps(session, now=at(10))
    record_session_activity(session, now=at(11))

    state = get_session_timeout_state(session, policy(idle_timeout_enabled=True), now=at(12))

    assert state.idle_expired is True
    assert state.absolute_expired is False
    assert state.expired is True
    assert state.remaining_seconds == 0


def test_absolute_timeout_does_not_extend_with_activity():
    session = SessionDict()
    ensure_session_timestamps(session, now=at(10))
    record_session_activity(session, now=at(11))

    state = get_session_timeout_state(
        session,
        policy(absolute_timeout_enabled=True),
        now=at(10) + timedelta(days=1, minutes=1),
    )

    assert state.absolute_expired is True
    assert state.idle_expired is False


def test_disabled_timeouts_have_no_deadlines():
    session = SessionDict()

    state = get_session_timeout_state(session, policy(), now=at(10))

    assert state.idle_deadline is None
    assert state.absolute_deadline is None
    assert state.remaining_seconds is None
    assert state.expired is False


def test_invalid_timestamp_is_rejected():
    session = SessionDict(
        session_security_started_at="not-a-timestamp",
        session_security_last_activity_at=at(10).isoformat(),
    )

    with pytest.raises(InvalidSessionTimestamp):
        ensure_session_timestamps(session, now=at(11))


def test_invalid_persisted_policy_is_rejected():
    config = SessionSecurityConfiguration(
        idle_timeout_enabled=True,
        idle_timeout_minutes=60,
        absolute_timeout_enabled=True,
        absolute_timeout_minutes=30,
        redirect_to_login_on_timeout=True,
        logout_scope=SessionSecurityConfiguration.LOGOUT_SCOPE_LOCAL,
    )

    with pytest.raises(SessionSecurityConfigurationError, match="cannot be shorter"):
        SessionTimeoutPolicy.from_configuration(config)
