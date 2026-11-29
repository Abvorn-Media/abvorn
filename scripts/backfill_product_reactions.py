"""Surgically backfill published pages with shared like/love reactions.

No LLM regeneration: this script only adds reaction buttons, CSS and the shared
JavaScript already produced by the page builders. Dry-run is the default.
"""
import argparse
import html as html_mod
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.deployment import REACTIONS_JS, REACTIONS_JS_BODY, write_checked
from src.warm_editorial import WARM_PRODUCT_GRID_CSS, reaction_key

OLD_SCRIPT_MARKERS = (
    "Interactive like/love on the review page.",
    "Read-only aggregate like/love counters on review cards.",
)

HUB_BOX_RE = re.compile(
    r'(<div class="review-card__reactions" data-review="(?P<slug>[^"]+)">)\s*'
    r'<span class="reaction-btn is-counter" data-type="like">(?P<like>.*?)</span>\s*'
    r'(?=<span class="reaction-btn is-counter" data-type="love">)'
    r'<span class="reaction-btn is-counter" data-type="love">(?P<love>.*?)</span>\s*</div>',
    re.S,
)


def _product_reaction_markup(key):
    k = html_mod.escape(key, quote=True)
    return f'''<div class="warm-product-card__reactions" data-reaction-key="{k}">
<button type="button" class="reaction-btn" data-type="like" aria-label="Like this product"><span class="reaction-icon">&#x1F44D;</span><span class="reaction-count">0</span></button>
<button type="button" class="reaction-btn" data-type="love" aria-label="Love this product"><span class="reaction-icon">&#x2764;&#xFE0F;</span><span class="reaction-count">0</span></button>
</div>'''


def _product_reaction_css():
    lines = [
        line for line in WARM_PRODUCT_GRID_CSS.splitlines()
        if ".warm-product-card__reactions" in line
    ]
    return "\n".join(lines) + "\n"


def _product_key_from_html(fragment):
    # Production `reaction_key()` prefers product['asin'] over the URL, and
    # compare links carry that explicit ASIN as `asin=`. Prefer it here too;
    # `/dp/` is only the fallback when no explicit ASIN was recorded.
    match = re.search(r"asin=([A-Za-z0-9]{10})(?![A-Za-z0-9])", fragment, re.I)
    if match:
        return reaction_key({"asin": match.group(1).upper()})
    match = re.search(r"/dp/([A-Z0-9]{10})(?![A-Za-z0-9])", fragment, re.I)
    if match:
        return reaction_key({"asin": match.group(1).upper()})
    match = re.search(
        r'<h3 class="warm-product-card__name">(.*?)</h3>', fragment, re.S | re.I
    )
    if match:
        name = html_mod.unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()
        if name:
            return reaction_key({"name": name})
    return ""


def _insert_product_reactions(page):
    starts = [m.start() for m in re.finditer(r'<div class="warm-product-card"', page)]
    if not starts:
        return page
    pieces = []
    last = 0
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(page)
        fragment = page[start:end]
        cta = re.search(r'<div class="cta-row">', fragment)
        if not cta or "warm-product-card__reactions" in fragment[:cta.start()]:
            continue
        key = _product_key_from_html(fragment)
        if not key:
            continue
        insert_at = start + cta.start()
        pieces.append(page[last:insert_at])
        pieces.append(_product_reaction_markup(key))
        last = insert_at
    pieces.append(page[last:])
    return "".join(pieces)


def _rekey_existing_product_reactions(page):
    """Correct card keys written by an earlier backfill pass, if needed."""
    starts = [m.start() for m in re.finditer(r'<div class="warm-product-card"', page)]
    pieces = []
    last = 0
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(page)
        fragment = page[start:end]
        box = re.search(
            r'<div class="warm-product-card__reactions"[^>]*data-reaction-key="([^"]*)"',
            fragment,
        )
        if not box:
            continue
        key = _product_key_from_html(fragment)
        if not key or box.group(1) == key:
            continue
        escaped = html_mod.escape(key, quote=True)
        new_tag = re.sub(
            r'data-reaction-key="[^"]*"',
            f'data-reaction-key="{escaped}"',
            box.group(0),
            count=1,
        )
        pieces.append(page[last:start + box.start()])
        pieces.append(new_tag)
        last = start + box.end()
    pieces.append(page[last:])
    return "".join(pieces)


def _insert_product_css(page):
    if (
        'class="warm-product-card__reactions"' not in page
        or ".warm-product-card__reactions{" in page
    ):
        return page
    css = _product_reaction_css()
    summary = re.search(r"(?m)^(\.warm-product-card__summary\{[^\n]*\}\n)", page)
    if summary:
        return page[:summary.end()] + css + page[summary.end():]
    return page.replace("</style>", css + "</style>", 1)


def _rekey_article_bar(page):
    tag = re.search(r'<div class="reactions-bar"[^>]*>', page)
    if not tag:
        return page
    first = re.search(
        r'<div class="warm-product-card__reactions"[^>]*data-reaction-key="([^"]+)"',
        page,
    )
    if not first:
        return page
    key = html_mod.escape(html_mod.unescape(first.group(1)), quote=True)
    new_tag = re.sub(r'\sdata-review="[^"]*"', "", tag.group(0))
    if "data-reaction-key=" in new_tag:
        new_tag = re.sub(
            r'data-reaction-key="[^"]*"',
            f'data-reaction-key="{key}"',
            new_tag,
            count=1,
        )
    else:
        new_tag = new_tag[:-1] + f' data-reaction-key="{key}">'
    return page[:tag.start()] + new_tag + page[tag.end():]


def _backfill_hub_cards(page):
    def replace(match):
        slug = html_mod.escape(match.group("slug"), quote=True)
        return (
            f'<div class="review-card__reactions" data-review="{slug}" '
            f'data-reaction-key="{slug}">\n'
            f'    <button type="button" class="reaction-btn" data-type="like" '
            f'aria-label="Like this review">{match.group("like")}</button>\n'
            f'    <button type="button" class="reaction-btn" data-type="love" '
            f'aria-label="Love this review">{match.group("love")}</button>\n'
            f'</div>'
        )

    return HUB_BOX_RE.sub(replace, page)


def _update_hub_css(page):
    page = page.replace(
        ".review-card__reactions .reaction-btn.is-counter { cursor:default; }",
        ".review-card__reactions .reaction-btn { cursor:pointer; }",
    )
    page = page.replace(
        ".review-card__reactions .reaction-btn.is-counter {{ cursor:default; }}",
        ".review-card__reactions .reaction-btn {{ cursor:pointer; }}",
    )
    return page


def _replace_old_scripts(page):
    for marker in OLD_SCRIPT_MARKERS:
        # Standalone script block: replace it wholesale with the shared script.
        standalone = re.compile(
            r"<script>\s*\(function\(\)\{\s*//\s*"
            + re.escape(marker)
            + r".*?</script>",
            re.S,
        )
        page = standalone.sub(lambda _match: REACTIONS_JS, page)
        # Hub/category pages append the old IIFE to a larger script block.
        # Replace just the IIFE with the shared body, preserving the other JS.
        embedded = re.compile(
            r"(?ms)^[ \t]*\(function\(\)\{[ \t]*\r?\n[ \t]*//\s*"
            + re.escape(marker)
            + r".*?^[ \t]*\}\)\(\);"
        )
        page = embedded.sub(lambda _match: REACTIONS_JS_BODY, page)
    return page


def backfill_page(html):
    """Return the published page with all reaction backfills applied."""
    page = _rekey_existing_product_reactions(html)
    page = _insert_product_reactions(page)
    page = _insert_product_css(page)
    page = _backfill_hub_cards(page)
    page = _update_hub_css(page)
    page = _rekey_article_bar(page)
    return _replace_old_scripts(page)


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
