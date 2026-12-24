"""Guard: every published product card must show real copy and a real photo.

The snippet regression happened once through a generator change and again
because a backfill only covered the pages in its own branch tree. This test
checks the published tree itself, so a stale branch merge cannot ship cards
whose copy is still hidden in data-description, repeated from the product name,
corrupted, or whose image is a generic fallback.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import html as html_mod
import re

ROOT = Path(__file__).resolve().parents[1]
REVIEW_PAGES = ROOT / "docs" / "reviews"
CSS_MARKER = ".warm-product-card__summary{"
CARD_RE = re.compile(r'<div class="warm-product-card"')
DESC_RE = re.compile(r'\sdata-description="([^"]*)"')
NAME_RE = re.compile(r'<h3 class="warm-product-card__name">(.*?)</h3>', re.S)
SUMMARY_RE = re.compile(
    r'<p class="warm-product-card__summary">(.*?)</p>', re.S
)
IMAGE_RE = re.compile(
    r'<div class="warm-product-card__media"><img[^>]+src="([^"]+)"'
)
MOJIBAKE_SIGNATURES = ("\ufffd", "â€", "Ã¢", "Â")


def _normalized(text):
    return " ".join(html_mod.unescape(text).split())


def _name_only(desc, name):
    d = re.sub(r'[^a-z0-9]+', ' ', _normalized(desc).lower()).strip()
    n = re.sub(r'[^a-z0-9]+', ' ', _normalized(name).lower()).strip()
    return bool(d) and d == n


def _check_page(path):
    page = path.read_text(encoding="utf-8")
    if 'class="warm-product-card"' not in page:
        return [], 0
    problems = []
    if CSS_MARKER not in page:
        problems.append(f"{path.relative_to(ROOT)}: missing summary CSS")
    starts = [match.start() for match in CARD_RE.finditer(page)]
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(page)
        fragment = page[start:end]
        tag_end = fragment.find(">")
        opening_tag = fragment[: tag_end + 1] if tag_end >= 0 else fragment
        desc_match = DESC_RE.search(opening_tag)
        if not desc_match:
            problems.append(
                f"{path.relative_to(ROOT)}: card has no data-description"
            )
            continue
        description = _normalized(desc_match.group(1))
        name_match = NAME_RE.search(fragment)
        name = _normalized(name_match.group(1)) if name_match else ""
        if not description:
            # This is the shape that shipped 9 blank cards on 5 pages: a card
            # for a partial product payload (name only) has an empty
            # data-description and therefore no visible snippet.
            problems.append(
                f"{path.relative_to(ROOT)}: card has no product copy "
                "(empty data-description)"
            )
            continue
        if name and _name_only(description, name):
            problems.append(
                f"{path.relative_to(ROOT)}: card summary repeats product name "
                f"({name[:80]!r})"
            )
            continue
        if any(sig in description for sig in MOJIBAKE_SIGNATURES):
            problems.append(
                f"{path.relative_to(ROOT)}: card summary has encoding corruption"
            )
            continue
        summary = SUMMARY_RE.search(fragment)
        if summary is None:
            problems.append(f"{path.relative_to(ROOT)}: card has no visible summary")
        elif _normalized(summary.group(1)) != description:
            problems.append(
                f"{path.relative_to(ROOT)}: visible summary differs from "
                "data-description"
            )
        elif name and _name_only(summary.group(1), name):
            problems.append(
                f"{path.relative_to(ROOT)}: visible summary repeats product name "
                f"({name[:80]!r})"
            )
        image_match = IMAGE_RE.search(fragment)
        if not image_match:
            problems.append(f"{path.relative_to(ROOT)}: card has no product image")
        else:
            src = html_mod.unescape(image_match.group(1)).strip()
            if not src.lower().startswith(("http://", "https://")) or "/assets/" in src:
                problems.append(
                    f"{path.relative_to(ROOT)}: card uses generic/missing image {src[:80]!r}"
                )
    return problems, len(starts)


def test_published_product_cards_have_visible_summaries():
    pages = sorted(REVIEW_PAGES.rglob("*.html"))
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(_check_page, pages))

    broken = [problem for problems, _ in results for problem in problems]
    card_count = sum(count for _, count in results)
    assert card_count > 0, "no published product cards found — guard is miswired"
    assert not broken, "published cards with missing snippets:\n" + "\n".join(broken[:30])
