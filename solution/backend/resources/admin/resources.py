import logging

from django import forms
from django.apps import apps
from django.contrib import admin, messages
from django.db.models import (
    F,
    Prefetch,
    Value,
)
from django.db.models.functions import Concat
from django.urls import reverse
from django.utils.html import format_html

from admin_drafts.mixins import DraftableAdminMixin
from common.admin import CustomAdminMixin
from common.filters import IndexPopulatedFilter
from resources.models import (
    AbstractCategory,
    AbstractCitation,
    AbstractInternalCategory,
    AbstractPublicCategory,
    AbstractResource,
    Act,
    ActCitation,
    UscCitation,
)
from resources.utils import (
    field_changed,
    get_support_link,
)

from . import actions
from .widgets import CustomCategoryChoiceField

logger = logging.getLogger(__name__)

# Abstract resource admin classes.
# Make changes that apply to all resource admin pages, or public or internal pages here.


class AbstractResourceAdmin(DraftableAdminMixin, CustomAdminMixin, admin.ModelAdmin):
    actions = [actions.mark_approved, actions.mark_not_approved, actions.extract_text]
    filter_horizontal = ["cfr_citations", "act_citations", "usc_citations", "subjects"]
    empty_value_display = "NONE"
    ordering = ["-updated_at"]

    list_filter = [
        "approved",
        IndexPopulatedFilter,
    ]

    manytomany_lookups = {
        "cfr_citations": lambda: AbstractCitation.objects.all().select_subclasses(),
        "act_citations": lambda: ActCitation.objects.prefetch_related(
            Prefetch("act", Act.objects.all()),
        ),
        "usc_citations": lambda: UscCitation.objects.all(),
    }

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .prefetch_related(
                Prefetch("category", AbstractCategory.objects.all().select_subclasses()),
            )
        )

    def save_model(self, request, obj, form, change, *args, **kwargs):
        # If the form is being saved with the "Save and extract text" button, set force_extract to True
        force_extract = kwargs.pop("force_extract", False) or form.cleaned_data.get("extract_text", False)

        super().save_model(request, obj, form, change, *args, **kwargs)

        # Return early if content search is not installed
        if not apps.is_installed("content_search"):
            return

        from content_search.models import ContentSearchConfiguration
        from content_search.utils import call_text_extractor_for_resources

        auto_extract = ContentSearchConfiguration.get_solo().auto_extract
        fields_changed = any([field_changed(form, field) for field in ["url", "file_type", "extract_url"]])
        if (auto_extract and (not change or fields_changed)) or force_extract:
            _, fail = call_text_extractor_for_resources(request, [obj])
            url = reverse('edit', args=[obj.pk])
            obj_str = str(obj)

            if fail:
                logger.error("Failed to invoke text extractor for resource with ID %i: %s", obj.pk, fail[0]["reason"])
                message = (
                    "Failed to request text extraction for {verbose_name} \"<a target=\"_blank\" href=\"{url}\">{obj_str}</a>\". "
                    "Please ensure the item has a valid URL or attached file, then "
                    f"{get_support_link('contact support')} for assistance if needed."
                )
                level = messages.WARNING
            else:
                message = (
                    "Text extraction requested for {verbose_name} \"<a target=\"_blank\" href=\"{url}\">{obj_str}</a>\"."
                )
                level = messages.SUCCESS

            self.message_user(
                request,
                format_html(
                    message,
                    verbose_name=obj._meta.verbose_name,
                    url=url,
                    obj_str=obj_str,
                ),
                level=level,
            )

    # This override allows the grouping post-save hook to work properly.
    # Normally Django saves the model before updating related fields, but this causes aggregates of citations etc to not
    # return the correct data. So we need to save after updating related fields.
    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        form.instance.save()


class AbstractPublicResourceAdmin(AbstractResourceAdmin):
    foreignkey_lookups = {
        "category": lambda: AbstractPublicCategory.objects.all().select_subclasses(),  # Only show public categories
    }


class AbstractInternalResourceAdmin(AbstractResourceAdmin):
    foreignkey_lookups = {
        "category": lambda: AbstractInternalCategory.objects.all().select_subclasses(),  # Only show internal categories
    }


# Abstract resource admin forms.
# Make changes to forms (widgets etc) for all resource admin pages, or public or internal pages here.


class AbstractResourceForm(forms.ModelForm):
    file_type = forms.CharField(
        max_length=32,
        required=False,
        widget=forms.TextInput(attrs={
            'size': '6',
        }),
        help_text=AbstractResource._meta.get_field('file_type').help_text,
    )

    extract_text = forms.BooleanField(
        required=False,
        help_text="If checked, text will be extracted from this resource after saving. This will occur even if the URL or file "
                  "type has not changed, and if automatic extraction is disabled.",
    )

    extract_url = forms.URLField(
        label="Text extraction URL",
        required=False,
        widget=forms.TextInput(attrs={
            'size': '60',
        }),
        help_text="The URL to extract text from, if different from the main URL. This is typically used for Federal Register "
                  "links, but can be used for any resource where the URL that the user visits is not the same as the URL that "
                  "the text extractor should use.",
    )


class AbstractPublicResourceForm(AbstractResourceForm):
    category = CustomCategoryChoiceField(
        queryset=AbstractPublicCategory.objects.annotate(sort_name=Concat(F("parent__name"), Value(" "), F("name")))
        .order_by("sort_name")
        .select_subclasses(),
        required=False,
    )


class AbstractInternalResourceForm(AbstractResourceForm):
    category = CustomCategoryChoiceField(
        queryset=AbstractInternalCategory.objects.annotate(sort_name=Concat(F("parent__name"), Value(" "), F("name")))
        .order_by("sort_name")
        .select_subclasses(),
        required=False,
    )
