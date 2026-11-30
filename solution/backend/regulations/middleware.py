from django.contrib.auth.models import AnonymousUser

from regulations.models import SiteConfiguration

from .models import SessionSecurityConfiguration
from .session_security import SessionTimeoutPolicy, get_session_timeout_state


class ProcessResponse:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        config = SiteConfiguration.objects.first()
        response = self.get_response(request)

        # Add Strict-Transport-Security header if HTTPS
        if request.is_secure() and not response.get("Strict-Transport-Security"):
            response["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"

        # Add X-Robots-Tag header based on configuration
        if not config.allow_indexing:
            response["X-Robots-Tag"] = "noindex"

        return response


class SessionSecurityMiddleware:
    """Attach timeout policy/state to authenticated requests.

    Expired-session response handling is intentionally separate from this
    integration layer so browser redirect, silent logout, and EUA behavior can
    be reviewed independently.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.session_security_policy = None
        request.session_security_state = None
        request.session_security_expired = False

        if not getattr(getattr(request, "user", None), "is_authenticated", False):
            return self.get_response(request)

        config = SessionSecurityConfiguration.get_solo()
        policy = SessionTimeoutPolicy.from_configuration(config)
        request.session_security_policy = policy

        if policy.idle_timeout_enabled or policy.absolute_timeout_enabled:
            request.session_security_state = get_session_timeout_state(request.session, policy)
            if request.session_security_state.expired:
                request.session.flush()
                request.user = AnonymousUser()
                request.session_security_policy = None
                request.session_security_state = None
                request.session_security_expired = True

        return self.get_response(request)
