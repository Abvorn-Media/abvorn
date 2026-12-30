"""Guard: published reaction pages must use the live Apps Script backend.

The site shipped with a retired deployment URL (HTTP 404, no CORS) on 1,303
pages and an empty APPS_SCRIPT_URL on 51 pages, so reaction buttons rendered
but every click failed silently. Every published page that declares
APPS_SCRIPT_URL must embed LIVE_APPS_SCRIPT_URL, no page may reference the
retired deployment or leave an unreplaced __APPS_SCRIPT_URL__ placeholder,
and every page with reaction controls must load the shared reaction script.
"""
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from src.deployment import LIVE_APPS_SCRIPT_URL, RETIRED_APPS_SCRIPT_URLS

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
RETIRED_APPS_SCRIPT_URLS = tuple(RETIRED_APPS_SCRIPT_URLS)
PLACEHOLDER = "__APPS" + "_SCRIPT_URL__"
URL_RE = re.compile(r'APPS_SCRIPT_URL\s*=\s*["\']([^"\']*)["\']')
REACTION_MARKUP_RE = re.compile(
    r'(?:data-reaction-key=|<button[^>]*\bclass=["\'][^"\']*\breaction-btn\b)',
    re.IGNORECASE,
)
REACTION_JS_MARKER = "abvorn_reactions_"


def _scan(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    retired_hit = any(u in text for u in RETIRED_APPS_SCRIPT_URLS)
    placeholder_hit = PLACEHOLDER in text
    urls = set(URL_RE.findall(text))
    has_markup = bool(REACTION_MARKUP_RE.search(text))
    has_js = REACTION_JS_MARKER in text
    return path, retired_hit, placeholder_hit, urls, has_markup, has_js


def test_published_reaction_pages_use_only_the_live_apps_script_endpoint():
    pages = sorted(DOCS.rglob("*.html"))
    assert len(pages) > 100, f"expected published HTML pages in {DOCS}, found {len(pages)}"
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(_scan, pages))

    problems = []
    retired = [p.relative_to(ROOT).as_posix() for p, r, _, _, _, _ in results if r]
    if retired:
        problems.append(f"retired endpoint on {len(retired)} page(s):\n" + "\n".join(retired[:20]))

    placeholders = [p.relative_to(ROOT).as_posix() for p, _, ph, _, _, _ in results if ph]
    if placeholders:
        problems.append(
            f"unreplaced placeholder on {len(placeholders)} page(s):\n" + "\n".join(placeholders[:20])
        )

    bad_urls = [
        f"{p.relative_to(ROOT).as_posix()}: {sorted(urls)}"
        for p, _, _, urls, _, _ in results
        if urls and urls != {LIVE_APPS_SCRIPT_URL}
    ]
    if bad_urls:
        problems.append(
            f"non-live APPS_SCRIPT_URL on {len(bad_urls)} page(s):\n" + "\n".join(bad_urls[:20])
        )

    no_js = [
        p.relative_to(ROOT).as_posix()
        for p, _, _, urls, has_markup, has_js in results
        if has_markup and (urls != {LIVE_APPS_SCRIPT_URL} or not has_js)
    ]
    if no_js:
        problems.append(
            f"reaction markup missing live endpoint or reaction JS on {len(no_js)} page(s):\n"
            + "\n".join(no_js[:20])
        )

    assert not problems, "\n\n".join(problems)
