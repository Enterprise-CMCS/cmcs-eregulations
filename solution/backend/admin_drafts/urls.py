from django.urls import path

from .views import draft_attachment, draft_detail, draft_discard, draft_list, draft_recover, draft_save

app_name = "admin_drafts"

urlpatterns = [
    path("", draft_list, name="list"),
    path("<uuid:draft_id>/", draft_detail, name="detail"),
    path("<uuid:draft_id>/save/", draft_save, name="save"),
    path("<uuid:draft_id>/discard/", draft_discard, name="discard"),
    path("<uuid:draft_id>/attachment/", draft_attachment, name="attachment"),
    path("<uuid:draft_id>/recover/", draft_recover, name="recover"),
]
