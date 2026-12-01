"""Guard: every published product card must expose working reaction buttons.

PR #11 shipped the shared reactions JavaScript but its published docs backfill
was dropped during a branch rebuild, so cards had no buttons at all. This scans
the published tree itself, so that kind of code/docs divergence fails CI.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
REVIEW_PAGES = ROOT / "docs" / "reviews"
CARD_RE = re.compile(r'<div class="warm-product-card"')
BOX_RE = re.compile(
    r'<div class="warm-product-card__reactions"[^>]*data-reaction-key="([^"]+)"'
)
LIKE_RE = re.compile(r'<button[^>]*class="reaction-btn"[^>]*data-type="like"')
LOVE_RE = re.compile(r'<button[^>]*class="reaction-btn"[^>]*data-type="love"')


def _check_page(path):
    page = path.read_text(encoding="utf-8")
    starts = [match.start() for match in CARD_RE.finditer(page)]
    if not starts:
        return [], 0

    problems = []
    if "action:'reaction'" not in page or "abvorn_reactions_" not in page:
        problems.append(f"{path.relative_to(ROOT)}: shared reactions JS missing")
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(page)
        fragment = page[start:end]
        box = BOX_RE.search(fragment)
        if not box:
            problems.append(f"{path.relative_to(ROOT)}: product card has no reactions")
            continue
        if not box.group(1):
            problems.append(f"{path.relative_to(ROOT)}: reaction key is empty")
        if not LIKE_RE.search(fragment) or not LOVE_RE.search(fragment):
            problems.append(
                f"{path.relative_to(ROOT)}: product card lacks like/love buttons"
            )
    return problems, len(starts)


def test_published_product_cards_have_interactive_reactions():
    pages = sorted(REVIEW_PAGES.rglob("*.html"))
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(_check_page, pages))

    broken = [problem for problems, _ in results for problem in problems]
    card_count = sum(count for _, count in results)
    assert card_count > 0, "no published product cards found ΓÇö guard is miswired"
    assert not broken, "published cards without working reactions:\n" + "\n".join(broken[:30])
