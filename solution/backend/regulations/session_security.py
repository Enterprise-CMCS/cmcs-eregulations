from dataclasses import dataclass
from datetime import datetime, timedelta

from django.utils import timezone

from .models import SessionSecurityConfiguration

SESSION_STARTED_AT_KEY = "session_security_started_at"
LAST_ACTIVITY_AT_KEY = "session_security_last_activity_at"


class SessionSecurityConfigurationError(ValueError):
    """Raised when persisted session-security settings cannot be used safely."""


class InvalidSessionTimestamp(ValueError):
    """Raised when a session timestamp is missing or has an invalid value."""


@dataclass(frozen=True)
class SessionTimeoutPolicy:
    """Validated timeout policy derived from the admin singleton."""

    idle_timeout_enabled: bool
    idle_timeout: timedelta
    absolute_timeout_enabled: bool
    absolute_timeout: timedelta
    redirect_to_login_on_timeout: bool
    logout_scope: str

    @classmethod
    def from_configuration(cls, config: SessionSecurityConfiguration) -> "SessionTimeoutPolicy":
        """Build a runtime policy and reject unsafe persisted configuration."""

        idle_minutes = config.idle_timeout_minutes
        absolute_minutes = config.absolute_timeout_minutes

        if config.idle_timeout_enabled and idle_minutes < 1:
            raise SessionSecurityConfigurationError("Idle timeout duration must be at least one minute.")

        if config.absolute_timeout_enabled and absolute_minutes < 1:
            raise SessionSecurityConfigurationError("Absolute timeout duration must be at least one minute.")

        if config.idle_timeout_enabled and config.absolute_timeout_enabled and absolute_minutes < idle_minutes:
            raise SessionSecurityConfigurationError("Absolute timeout duration cannot be shorter than the idle timeout.")

        if config.logout_scope not in {
            SessionSecurityConfiguration.LOGOUT_SCOPE_LOCAL,
            SessionSecurityConfiguration.LOGOUT_SCOPE_EUA,
        }:
            raise SessionSecurityConfigurationError("Automatic logout scope is invalid.")

        if not config.redirect_to_login_on_timeout and config.logout_scope == SessionSecurityConfiguration.LOGOUT_SCOPE_EUA:
            raise SessionSecurityConfigurationError("EUA logout requires redirecting the browser to the EUA logout endpoint.")

        return cls(
            idle_timeout_enabled=config.idle_timeout_enabled,
            idle_timeout=timedelta(minutes=idle_minutes),
            absolute_timeout_enabled=config.absolute_timeout_enabled,
            absolute_timeout=timedelta(minutes=absolute_minutes),
            redirect_to_login_on_timeout=config.redirect_to_login_on_timeout,
            logout_scope=config.logout_scope,
        )


@dataclass(frozen=True)
class SessionTimestamps:
    """The server-side timestamps used to evaluate a browser session."""

    started_at: datetime
    last_activity_at: datetime


@dataclass(frozen=True)
class SessionTimeoutState:
    """Deadline and remaining-time information for a session.

    This state is intentionally independent of HTTP response behavior so it can
    later power a timeout warning or countdown without changing the middleware.
    """

    started_at: datetime
    last_activity_at: datetime
    idle_deadline: datetime | None
    absolute_deadline: datetime | None
    idle_remaining_seconds: int | None
    absolute_remaining_seconds: int | None
    idle_expired: bool
    absolute_expired: bool

    @property
    def expired(self) -> bool:
        return self.idle_expired or self.absolute_expired

    @property
    def remaining_seconds(self) -> int | None:
        """Return the earliest enabled deadline in whole seconds."""

        remaining = [
            value
            for value in (self.idle_remaining_seconds, self.absolute_remaining_seconds)
            if value is not None
        ]
        return min(remaining) if remaining else None


def _serialize_timestamp(value: datetime) -> str:
    if timezone.is_naive(value):
        raise InvalidSessionTimestamp("Session timestamps must be timezone-aware.")
    return value.isoformat()


def _ensure_aware_timestamp(value: datetime) -> datetime:
    if timezone.is_naive(value):
        return timezone.make_aware(value, timezone.get_current_timezone())
    return value


def _parse_timestamp(value: object, key: str) -> datetime:
    if not isinstance(value, str):
        raise InvalidSessionTimestamp(f"Session value {key!r} is not a timestamp.")
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise InvalidSessionTimestamp(f"Session value {key!r} is not a valid timestamp.") from exc
    if timezone.is_naive(timestamp):
        raise InvalidSessionTimestamp(f"Session value {key!r} is not timezone-aware.")
    return timestamp


def ensure_session_timestamps(session, now: datetime | None = None) -> SessionTimestamps:
    """Initialize missing session timestamps and return the resulting values.

    A session created before this feature may not contain either timestamp. In
    that case both timestamps start at the current request. If one value is
    missing, both are reset together so a partial or corrupted session cannot
    receive an inconsistent lifetime.
    """

    now = _ensure_aware_timestamp(now or timezone.now())
    started_value = session.get(SESSION_STARTED_AT_KEY)
    activity_value = session.get(LAST_ACTIVITY_AT_KEY)
    if started_value is None or activity_value is None:
        serialized_now = _serialize_timestamp(now)
        session[SESSION_STARTED_AT_KEY] = serialized_now
        session[LAST_ACTIVITY_AT_KEY] = serialized_now
        session.modified = True
        return SessionTimestamps(started_at=now, last_activity_at=now)

    return SessionTimestamps(
        started_at=_parse_timestamp(started_value, SESSION_STARTED_AT_KEY),
        last_activity_at=_parse_timestamp(activity_value, LAST_ACTIVITY_AT_KEY),
    )


def record_session_activity(session, now: datetime | None = None) -> SessionTimestamps:
    """Record activity without changing the session's absolute start time."""

    now = _ensure_aware_timestamp(now or timezone.now())
    timestamps = ensure_session_timestamps(session, now=now)
    session[LAST_ACTIVITY_AT_KEY] = _serialize_timestamp(now)
    session.modified = True
    return SessionTimestamps(started_at=timestamps.started_at, last_activity_at=now)


def get_session_timeout_state(
    session,
    policy: SessionTimeoutPolicy,
    now: datetime | None = None,
) -> SessionTimeoutState:
    """Calculate timeout deadlines and remaining time for a session."""

    now = _ensure_aware_timestamp(now or timezone.now())
    timestamps = ensure_session_timestamps(session, now=now)
    idle_deadline = (
        timestamps.last_activity_at + policy.idle_timeout
        if policy.idle_timeout_enabled
        else None
    )
    absolute_deadline = (
        timestamps.started_at + policy.absolute_timeout
        if policy.absolute_timeout_enabled
        else None
    )

    return SessionTimeoutState(
        started_at=timestamps.started_at,
        last_activity_at=timestamps.last_activity_at,
        idle_deadline=idle_deadline,
        absolute_deadline=absolute_deadline,
        idle_remaining_seconds=(
            max(0, int((idle_deadline - now).total_seconds()))
            if idle_deadline is not None
            else None
        ),
        absolute_remaining_seconds=(
            max(0, int((absolute_deadline - now).total_seconds()))
            if absolute_deadline is not None
            else None
        ),
        idle_expired=idle_deadline is not None and now >= idle_deadline,
        absolute_expired=absolute_deadline is not None and now >= absolute_deadline,
    )
