"""Tests for the published-tree Apps Script endpoint backfill."""
import pytest

from scripts.backfill_apps_script_endpoint import backfill_page, run
from src.deployment import (
    LIVE_APPS_SCRIPT_URL,
    REACTIONS_JS,
    REACTIONS_JS_BODY,
    RETIRED_APPS_SCRIPT_URLS,
)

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


def test_replaces_placeholder_endpoint():
    page = 'const APPS_SCRIPT_URL = "__APPS_SCRIPT_URL__";'
    assert backfill_page(page) == f'const APPS_SCRIPT_URL = "{LIVE_APPS_SCRIPT_URL}";'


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


def test_backfill_preserves_surrounding_markup_and_accents():
    page = (
        '<html><body><p>Crème brûlée — naïve</p>\n'
        f'<script>const APPS_SCRIPT_URL = "{RETIRED}";</script>\n'
        '</body></html>'
    )
    out = backfill_page(page)
    assert "Crème brûlée — naïve" in out
    assert LIVE_APPS_SCRIPT_URL in out


def test_run_dry_run_does_not_write(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ABVORN_CONTENT_REVIEW", raising=False)
    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    retired_html = f'<script>const APPS_SCRIPT_URL = "{RETIRED}";</script>'
    (docs / "a.html").write_text(retired_html, encoding="utf-8")
    (docs / "sub" / "b.html").write_text("const APPS_SCRIPT_URL = '';", encoding="utf-8")
    (docs / "ok.html").write_text(
        f'const APPS_SCRIPT_URL = "{LIVE_APPS_SCRIPT_URL}";', encoding="utf-8"
    )
    (docs / "notes.txt").write_text(RETIRED, encoding="utf-8")

    changed = run(docs, apply=False)
    rels = sorted(p.relative_to(docs).as_posix() for p in changed)
    assert rels == ["a.html", "sub/b.html"]
    assert (docs / "a.html").read_text(encoding="utf-8") == retired_html
    assert (docs / "notes.txt").read_text(encoding="utf-8") == RETIRED


def test_run_apply_writes_live_endpoint_via_write_checked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ABVORN_CONTENT_REVIEW", raising=False)
    monkeypatch.setenv("ABVORN_COPYGUARD", "off")
    docs = tmp_path / "docs"
    docs.mkdir()
    page = docs / "a.html"
    page.write_text(
        f'<p>Crème brûlée — naïve</p><script>const APPS_SCRIPT_URL = "{RETIRED}";</script>',
        encoding="utf-8",
    )

    changed = run(docs, apply=True)
    assert [p.name for p in changed] == ["a.html"]
    text = page.read_text(encoding="utf-8")
    assert f'const APPS_SCRIPT_URL = "{LIVE_APPS_SCRIPT_URL}";' in text
    assert "Crème brûlée — naïve" in text
    assert RETIRED not in text
    # Second run is a no-op
    assert run(docs, apply=True) == []


def test_run_refuses_when_content_review_gate_is_on(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ABVORN_CONTENT_REVIEW", "1")
    docs = tmp_path / "docs"
    docs.mkdir()
    page = docs / "a.html"
    original = f'const APPS_SCRIPT_URL = "{RETIRED}";'
    page.write_text(original, encoding="utf-8")

    with pytest.raises(RuntimeError, match="review gate"):
        run(docs, apply=True)

    assert page.read_text(encoding="utf-8") == original
    assert not (tmp_path / "data" / "review_queue").exists()


def test_backfill_page_refreshes_stale_standalone_reaction_script():
    stale_body = (
        "(function(){\n"
        "// Shared interactive like/love counters for article bars, product cards and\n"
        "// review cards. Article bars and their first product card use the same key,\n"
        "// so their votes land in one tally.\n"
        "var URLS = 'old';\n"
        "})();"
    )
    page = (
        f'<script>const APPS_SCRIPT_URL = "{RETIRED}";</script>\n'
        f"<script>\n{stale_body}\n</script>\n"
    )
    out = backfill_page(page)
    assert REACTIONS_JS in out
    assert "var URLS = 'old';" not in out
    assert f'const APPS_SCRIPT_URL = "{LIVE_APPS_SCRIPT_URL}";' in out
    assert backfill_page(out) == out


def test_backfill_page_refreshes_embedded_reaction_script_preserving_sibling_js():
    stale_body = (
        "(function(){\n"
        "// Shared interactive like/love counters for article bars, product cards and\n"
        "// review cards.\n"
        "var oldOnly = true;\n"
        "})();"
    )
    page = (
        "<script>\n"
        f'const APPS_SCRIPT_URL = "{RETIRED}";\n'
        "const CATEGORY_SLUG = \"laptops\";\n"
        "(function() { window.__navInit = 1; })();\n"
        f"{stale_body}\n"
        "</script>"
    )
    out = backfill_page(page)
    assert "window.__navInit = 1" in out
    assert 'const CATEGORY_SLUG = "laptops";' in out
    assert REACTIONS_JS_BODY in out
    assert "var oldOnly = true;" not in out
    assert f'const APPS_SCRIPT_URL = "{LIVE_APPS_SCRIPT_URL}";' in out
    # Must not nest a <script> tag inside the combined <script> block.
    script_blocks = [s for s in out.split("<script") if "CATEGORY_SLUG" in s]
    assert len(script_blocks) == 1 and script_blocks[0].count("</script>") == 1
    assert backfill_page(out) == out
