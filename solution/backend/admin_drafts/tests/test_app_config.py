from django.apps import apps


def test_admin_drafts_app_has_human_readable_admin_label():
    assert apps.get_app_config("admin_drafts").verbose_name == "Admin Drafts"
