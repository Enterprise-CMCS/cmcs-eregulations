from django.contrib.auth import views as auth_views
from django.contrib.auth.models import AnonymousUser
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from admin_drafts.auth import admin_reauthentication_url, is_admin_request
from regulations.models import SiteConfiguration

from .logout import build_eua_logout_url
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

    @staticmethod
    def _is_browser_navigation(request):
        if request.headers.get("X-Requested-With", "").lower() == "xmlhttprequest":
            return False
        if "text/html" not in request.headers.get("Accept", ""):
            return False
        fetch_destination = request.headers.get("Sec-Fetch-Dest")
        return fetch_destination in (None, "document")

    @staticmethod
    def _login_redirect(request):
        return auth_views.redirect_to_login(request.get_full_path(), login_url=reverse("custom_login"))

    def _expired_response(self, request, policy, id_token):
        if is_admin_request(request):
            next_path = request.headers.get("X-Admin-Draft-Next")
            login_url = admin_reauthentication_url(request, next_path)
            if policy.logout_scope == SessionSecurityConfiguration.LOGOUT_SCOPE_EUA:
                eua_logout_url = build_eua_logout_url(request, id_token, post_logout_redirect_uri=login_url)
                if eua_logout_url is not None:
                    return redirect(eua_logout_url)
            if self._is_browser_navigation(request):
                return redirect(login_url)
            return JsonResponse({"detail": "Authentication is required.", "reauthentication_url": login_url}, status=401)
        if not policy.redirect_to_login_on_timeout or not self._is_browser_navigation(request):
            return None
        if policy.logout_scope == SessionSecurityConfiguration.LOGOUT_SCOPE_EUA:
            eua_logout_url = build_eua_logout_url(request, id_token)
            if eua_logout_url is not None:
                return redirect(eua_logout_url)
        return self._login_redirect(request)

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
                expired_policy = policy
                id_token = request.session.get("oidc_id_token")
                request.session.flush()
                request.user = AnonymousUser()
                request.session_security_policy = None
                request.session_security_state = None
                request.session_security_expired = True
                response = self.get_response(request)
                return self._expired_response(request, expired_policy, id_token) or response

        return self.get_response(request)
