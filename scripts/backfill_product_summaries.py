"""Surgically restore visible product-card summaries on published pages.

No LLM regeneration: this script only adds the CSS rule and the visible
paragraph that mirror each card's existing data-description attribute.
Dry-run is the default.
"""
import argparse
import html as html_mod
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.deployment import write_checked
from src.warm_editorial import WARM_PRODUCT_GRID_CSS

SUMMARY_CSS_LINE = next(
    line
    for line in WARM_PRODUCT_GRID_CSS.splitlines()
    if "warm-product-card__summary" in line
)
CARD_START_RE = re.compile(r'<div class="warm-product-card"')
DESC_RE = re.compile(r'\sdata-description="([^"]*)"')
SUMMARY_RE = re.compile(r'<p class="warm-product-card__summary">')
CTA_RE = re.compile(r'<div class="cta-row">')


def _insert_summary_css(page):
    if ".warm-product-card__summary{" in page:
        return page
    anchor = re.search(r"(?m)^\s*\.warm-product-card__price\{[^\n]*\}\r?\n", page)
    if anchor:
        return page[: anchor.end()] + SUMMARY_CSS_LINE + "\n" + page[anchor.end() :]
    if "</style>" in page:
        return page.replace("</style>", SUMMARY_CSS_LINE + "\n</style>", 1)
    return page


def _restore_card_summaries(page):
    starts = [match.start() for match in CARD_START_RE.finditer(page)]
    if not starts:
        return page
    pieces = []
    last = 0
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(page)
        fragment = page[start:end]
        tag_end = fragment.find(">")
        opening_tag = fragment[: tag_end + 1] if tag_end >= 0 else fragment
        desc_match = DESC_RE.search(opening_tag)
        if not desc_match:
            continue
        description = html_mod.unescape(desc_match.group(1)).strip()
        if not description or SUMMARY_RE.search(fragment):
            continue
        cta = CTA_RE.search(fragment)
        if not cta:
            continue
        insert_at = start + cta.start()
        summary = (
            '<p class="warm-product-card__summary">'
            + html_mod.escape(description)
            + "</p>\n"
        )
        pieces.append(page[last:insert_at])
        pieces.append(summary)
        last = insert_at
    pieces.append(page[last:])
    return "".join(pieces)


def backfill_page(html):
    """Return the published page with visible card summaries restored."""
    if not CARD_START_RE.search(html):
        return html
    return _insert_summary_css(_restore_card_summaries(html))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write changes")
    parser.add_argument("--root", type=Path, default=Path("docs"))
    args = parser.parse_args(argv)

    changed = []
    for path in sorted(args.root.rglob("*.html")):
        if path.name == "console.html":
            continue
        original = path.read_text(encoding="utf-8")
        updated = backfill_page(original)
        if updated == original:
            continue
        changed.append(path)
        if args.apply:
            write_checked(path, updated, label=str(path))

    verb = "APPLIED" if args.apply else "DRY RUN"
    print(f"{verb}: {len(changed)} page(s)")
    for path in changed:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
