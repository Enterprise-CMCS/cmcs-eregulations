from django.contrib import admin
from django.urls import reverse
from django.utils.http import urlencode


def draft_resume_url(draft):
    model = draft.content_type.model_class()
    if model not in admin.site._registry:
        return None
    route = "change" if draft.target_object_id else "add"
    name = f"admin:{draft.content_type.app_label}_{draft.content_type.model}_{route}"
    args = [draft.target_object_id] if draft.target_object_id else []
    return f"{reverse(name, args=args)}?{urlencode({'draft': str(draft.pk)})}"
