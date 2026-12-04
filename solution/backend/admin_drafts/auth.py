from urllib.parse import urlsplit

from django.urls import reverse
from django.utils.http import urlencode

from regulations.admin_login import is_admin_login_enabled


def is_admin_request(request):
    return request.path.startswith("/admin/") and not request.path.startswith("/admin/login/")


def admin_login_path(request):
    name = "login" if is_admin_login_enabled(request) else "custom_login"
    return reverse(name)


def safe_next_path(request, candidate=None):
    value = candidate or request.get_full_path()
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or not value.startswith("/") or value.startswith("//"):
        return "/"
    return value


def admin_reauthentication_url(request, next_path=None):
    return f"{admin_login_path(request)}?{urlencode({'next': safe_next_path(request, next_path)})}"
