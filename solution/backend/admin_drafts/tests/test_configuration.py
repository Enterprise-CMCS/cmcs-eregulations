import pytest
from django.core.exceptions import ValidationError

from admin_drafts.models import AdminDraftConfiguration


@pytest.mark.django_db
def test_admin_draft_configuration_defaults():
    config = AdminDraftConfiguration.get_solo()

    assert config.drafts_enabled is True
    assert config.retention_days == 90
    assert config.max_attachment_size_mb == 10


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["retention_days", "max_attachment_size_mb"])
def test_admin_draft_configuration_rejects_zero_values(field):
    config = AdminDraftConfiguration.get_solo()
    setattr(config, field, 0)

    with pytest.raises(ValidationError):
        config.full_clean()


@pytest.mark.django_db
def test_admin_draft_configuration_rejects_values_above_limits():
    config = AdminDraftConfiguration.get_solo()
    config.retention_days = 3651

    with pytest.raises(ValidationError):
        config.full_clean()

    config.retention_days = 90
    config.max_attachment_size_mb = 1025

    with pytest.raises(ValidationError):
        config.full_clean()
