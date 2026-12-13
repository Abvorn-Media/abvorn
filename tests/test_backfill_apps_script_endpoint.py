"""Tests for the published-tree Apps Script endpoint backfill."""
from scripts.backfill_apps_script_endpoint import backfill_page
from src.deployment import LIVE_APPS_SCRIPT_URL, RETIRED_APPS_SCRIPT_URLS

RETIRED = next(iter(RETIRED_APPS_SCRIPT_URLS))


def test_replaces_retired_endpoint():
    page = f'<script>\nconst APPS_SCRIPT_URL = "{RETIRED}";\n</script>'
    assert backfill_page(page) == (
        f'<script>\nconst APPS_SCRIPT_URL = "{LIVE_APPS_SCRIPT_URL}";\n</script>'
    )


def test_replaces_empty_endpoint():
    page = "<script>\nconst APPS_SCRIPT_URL = '';\n</script>"
    assert backfill_page(page) == (
        f"<script>\nconst APPS_SCRIPT_URL = '{LIVE_APPS_SCRIPT_URL}';\n</script>"
    )


def test_preserves_live_endpoint():
    page = f'const APPS_SCRIPT_URL = "{LIVE_APPS_SCRIPT_URL}";'
    assert backfill_page(page) == page


def test_preserves_unrelated_endpoint():
    page = 'const APPS_SCRIPT_URL = "https://example.invalid/apps-script";'
    assert backfill_page(page) == page


def test_backfill_is_idempotent():
    page = f'const APPS_SCRIPT_URL = "{RETIRED}";'
    once = backfill_page(page)
    assert backfill_page(once) == once
