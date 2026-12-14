"""Guard: published reaction pages must use the live Apps Script backend.

The site shipped with a retired deployment URL in the local secret store, so
1,476 published pages loaded reaction buttons that could never POST. The live
deployment lives at LIVE_APPS_SCRIPT_URL and returns CORS-enabled JSON.
"""
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
LIVE_APPS_SCRIPT_URL = (
    "https://script.google.com/macros/s/"
    "AKfycbz5ig_KUJojrqoVK6M6vqx8IQHr6VnlOWf_FozrwkhB_5I9UVbCrvX3Wkrj7gUki4BB_g/exec"
)
RETIRED_APPS_SCRIPT_URL = (
    "https://script.google.com/macros/s/"
    "AKfycbxtu2kQ_OeFLE9Kz6cFUBsuqbLQEy_WiYBQaWALSNqsTtRqOM8s_7lL1pGYBK-LA2wL/exec"
)
URL_RE = re.compile(r'APPS_SCRIPT_URL\s*=\s*["\']([^"\']*)["\']')
REACTION_MARKUP_RE = re.compile(
    r'(?:data-reaction-key=|<button[^>]*\bclass=["\'][^"\']*\breaction-btn\b)',
    re.IGNORECASE,
)


def _scan(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    retired = RETIRED_APPS_SCRIPT_URL in text
    needs_endpoint = bool(REACTION_MARKUP_RE.search(text))
    urls = set(URL_RE.findall(text)) if needs_endpoint else set()
    return path, retired, needs_endpoint, urls


def test_published_reaction_pages_use_only_the_live_apps_script_endpoint():
    pages = sorted(DOCS.rglob("*.html"))
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(_scan, pages))

    retired = [
        path.relative_to(ROOT).as_posix() for path, had_retired, _, _ in results if had_retired
    ]
    bad_endpoint = [
        f"{path.relative_to(ROOT).as_posix()}: {sorted(urls) or 'no endpoint'}"
        for path, _, needs_endpoint, urls in results
        if needs_endpoint and urls != {LIVE_APPS_SCRIPT_URL}
    ]
    problems = []
    if retired:
        problems.append("retired endpoint:\n" + "\n".join(retired[:20]))
    if bad_endpoint:
        problems.append("reaction pages with a non-live endpoint:\n" + "\n".join(bad_endpoint[:20]))
    assert not problems, "\n\n".join(problems)
