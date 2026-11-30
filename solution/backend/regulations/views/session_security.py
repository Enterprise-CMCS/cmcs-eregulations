from django.http import HttpResponse
from django.views.decorators.http import require_POST

from regulations.session_security import record_session_activity


@require_POST
def session_activity(request):
    """Record server time as activity for the authenticated browser session."""

    if not request.user.is_authenticated:
        return HttpResponse(status=401)

    record_session_activity(request.session)
    return HttpResponse(status=204)
