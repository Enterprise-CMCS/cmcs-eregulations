#!/usr/bin/env python
"""Lambda entry point for scheduled Admin draft expiration."""

import logging
import os

logger = logging.getLogger(__name__)


def handler(event, context):
    """Run the Admin draft expiration management command."""

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "cmcs_regulations.settings.deploy")
    import django

    django.setup()

    from django.core.management import call_command
    from django.db import connection

    connection.ensure_connection()
    if not connection.is_usable():
        raise RuntimeError("database is unreachable")

    call_command("expire_admin_drafts")
    logger.info("Admin draft expiration completed")
    return {"status": "ok"}
