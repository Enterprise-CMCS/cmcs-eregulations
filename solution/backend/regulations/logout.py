from urllib.parse import urlencode

from django.conf import settings


def build_eua_logout_url(request, id_token, post_logout_redirect_uri=None):
    """Build the EUA logout URL for an explicitly captured ID token."""

    if not id_token or not settings.OIDC_END_EUA_SESSION:
        return None

    logout_redirect_url = post_logout_redirect_uri or request.build_absolute_uri('/') + settings.STAGE_ENV + '/login'
    if post_logout_redirect_uri is None:
        logout_redirect_url = logout_redirect_url.replace('//login', '/login').replace('/prod', '')
    query = urlencode({
        'id_token_hint': id_token,
        'post_logout_redirect_uri': logout_redirect_url,
    })
    return f'{settings.OIDC_END_EUA_SESSION}?{query}'


def eua_logout(request):
    id_token = request.session.get('oidc_id_token')
    logout_url = build_eua_logout_url(request, id_token)
    if logout_url is not None:
        return logout_url
    return "id_token is not available in the user session."
