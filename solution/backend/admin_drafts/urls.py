from django.urls import path

from .views import draft_attachment, draft_create, draft_discard, draft_save

app_name = "admin_drafts"

urlpatterns = [
    path("create/", draft_create, name="create"),
    path("<uuid:draft_id>/save/", draft_save, name="save"),
    path("<uuid:draft_id>/discard/", draft_discard, name="discard"),
    path("<uuid:draft_id>/attachment/", draft_attachment, name="attachment"),
]
