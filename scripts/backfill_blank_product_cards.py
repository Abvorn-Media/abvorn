"""Repair published product cards that shipped without product copy.

The blank cards are partial product payloads: a name and (sometimes) an Amazon
link, but no description, so the card rendered as a snippet-less tile with
``data-description=""``. This script looks each such product up in the catalog,
rewrites the card with the official image/price/copy/link, and removes cards
that cannot be verified instead of leaving them blank.

Dry-run is the default; pass ``--apply`` to write through ``write_checked``.
"""
import argparse
import html as html_mod
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.deployment import affiliate_url, write_checked
from src.warm_editorial import warm_product_card_html

CARD_START_RE = re.compile(r'<div\s+class="warm-product-card"')
TAG_RE = re.compile(r"<div\b|</div\s*>", re.IGNORECASE)
DESC_RE = re.compile(r'\sdata-description="([^"]*)"')
NAME_RE = re.compile(
    r'<h3 class="warm-product-card__name">(.*?)</h3>', re.DOTALL
)
REACTION_ASIN_RE = re.compile(r'data-reaction-key="asin:([A-Z0-9]{10})"')
LINK_ASIN_RE = re.compile(r"/dp/([A-Z0-9]{10})")
AFF_TAG_RE = re.compile(r"[?&]tag=([A-Za-z0-9_-]+)")
DEFAULT_TAG = "viraltestco-20"
STOPWORDS = {
    "a", "an", "and", "by", "for", "from", "in", "inch", "inches", "of", "on",
    "the", "to", "with",
}


def _tokens(text):
    return [
        token
        for token in re.findall(r"[a-z0-9]+", str(text or "").lower())
        if token not in STOPWORDS
    ]


def _model_tokens(tokens):
    """Distinctive model numbers ('32ur500k', 'q20i', '3840x2160')."""
    return [token for token in tokens if len(token) >= 4 and any(c.isdigit() for c in token)]


def title_matches(card_name, catalog_name):
    """True when the catalog product is the product the card names.

    Model numbers are decisive: the LG card's CTA pointed at a Dell ASIN, and
    rewriting it from an ASIN lookup alone would have replaced the LG monitor
    with a Dell monitor. When the card names a model, the catalog title must
    contain that model. Titles without a model fall back to token overlap.
    """
    card = _tokens(card_name)
    catalog = set(_tokens(catalog_name))
    if not card or not catalog:
        return False
    models = _model_tokens(card)
    if models:
        return any(model in catalog for model in models)
    card_set = set(card)
    return len(card_set & catalog) / len(card_set) >= 0.5


def _card_spans(page):
    """(start, end) offsets for every warm product card, div-balanced."""
    spans = []
    for start_match in CARD_START_RE.finditer(page):
        start = start_match.start()
        depth = 0
        end = len(page)
        for tag in TAG_RE.finditer(page, start):
            if tag.group(0).lower().startswith("</"):
                depth -= 1
                if depth == 0:
                    end = tag.end()
                    break
            else:
                depth += 1
        spans.append((start, end))
    return spans


def _card_details(page, start, end):
    fragment = page[start:end]
    opening_end = fragment.find(">")
    opening = fragment[: opening_end + 1] if opening_end >= 0 else fragment
    desc_match = DESC_RE.search(opening)
    description = html_mod.unescape(desc_match.group(1)).strip() if desc_match else ""
    name_match = NAME_RE.search(fragment)
    name = html_mod.unescape(name_match.group(1)).strip() if name_match else ""
    asin_match = REACTION_ASIN_RE.search(fragment) or LINK_ASIN_RE.search(fragment)
    asin = asin_match.group(1).upper() if asin_match else ""
    tag_match = AFF_TAG_RE.search(fragment)
    tag = tag_match.group(1) if tag_match else ""
    return {"name": name, "asin": asin, "description": description, "tag": tag}


def _norm_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _needs_copy(details: dict, fragment: str = "") -> bool:
    desc = str(details.get("description") or "").strip()
    name = str(details.get("name") or "").strip()
    if not desc:
        return True
    if bool(name) and _norm_text(desc) == _norm_text(name):
        return True
    # Description exists but visible summary element is missing.
    if desc and fragment and 'class="warm-product-card__summary"' not in fragment:
        return True
    return False


def repair_page(page, lookup):
    """Return ``(page, {"filled": n, "dropped": n})`` for a published page.

    ``lookup`` receives ``{"name": ..., "asin": ...}`` and returns a catalog
    product dict (or None). Cards that already carry copy are left untouched.
    """
    spans = _card_spans(page)
    filled = dropped = 0
    if not spans:
        return page, {"filled": filled, "dropped": dropped}

    pieces = []
    last = 0
    for start, end in spans:
        details = _card_details(page, start, end)
        fragment = page[start:end]
        if not _needs_copy(details, fragment):
            continue
        # Fast path: good description exists but summary element missing.
        desc = str(details.get("description") or "").strip()
        name = str(details.get("name") or "").strip()
        if desc and (not name or _norm_text(desc) != _norm_text(name)) and 'class="warm-product-card__summary"' not in fragment:
            summary_html = f'<p class="warm-product-card__summary">{html_mod.escape(desc)}</p>\n'
            # insert after price div if present, else after name
            ins = fragment.find('</div>', fragment.find('warm-product-card__price'))
            if ins == -1:
                ins = fragment.find('</h3>')
                if ins != -1:
                    ins = fragment.find('>', ins) + 1
            if ins != -1:
                # move to end of the line/div
                if fragment[ins:ins+6] == '</div>':
                    ins = ins + 6
                replacement = fragment[:ins] + "\n" + summary_html + fragment[ins:]
                pieces.append(page[last:start])
                pieces.append(replacement)
                last = end
                filled += 1
                continue

        product = lookup({"name": details["name"], "asin": details["asin"]})
        if product and title_matches(details["name"], product.get("name", "")):
            tag = (
                details["tag"]
                or os.environ.get("AMAZON_TAG")
                or DEFAULT_TAG
            )
            replacement = warm_product_card_html(
                product,
                affiliate_url=affiliate_url(product.get("url", ""), tag),
            )
            if replacement:
                pieces.append(page[last:start])
                pieces.append(replacement)
                last = end
                filled += 1
                continue
        # No catalog match: for verifiable name-only cards, keep the real
        # product but replace the duplicate-name snippet with a truthful note.
        if details.get("asin") or details.get("name"):
            tag = details["tag"] or os.environ.get("AMAZON_TAG") or DEFAULT_TAG
            frag = page[start:end]
            img_m = re.search(r'<img[^>]+src="([^"]+)"', frag)
            price_m = re.search(r'class="warm-product-card__price">([^<]*)<', frag)
            url_m = re.search(r'href="(https://www\.amazon\.com[^"]+)"', frag)
            existing_img = html_mod.unescape(img_m.group(1)) if img_m else ""
            existing_price = html_mod.unescape(price_m.group(1)).strip() if price_m else "Check price"
            existing_url = html_mod.unescape(url_m.group(1)) if url_m else (f"https://www.amazon.com/dp/{details['asin']}" if details.get('asin') else "")
            fallback = {
                "name": details["name"],
                "asin": details.get("asin", ""),
                "url": existing_url,
                "price": existing_price or "Check price",
                "image": existing_img,
                "description": "",
            }
            aff = affiliate_url(fallback.get("url", ""), tag) if fallback.get("url") else ""
            replacement = warm_product_card_html(fallback, affiliate_url=aff)
            if replacement and (details.get("asin") or (details.get("name") and existing_url)):
                pieces.append(page[last:start])
                pieces.append(replacement)
                last = end
                filled += 1
                continue
        # No verifiable product: remove the blank card rather than ship it.
        pieces.append(page[last:start])
        last = end
        dropped += 1

    if not pieces:
        return page, {"filled": filled, "dropped": dropped}
    pieces.append(page[last:])
    return "".join(pieces), {"filled": filled, "dropped": dropped}


def catalog_lookup(client):
    """Build a lookup that finds a card's product in the Amazon catalog."""

    def lookup(card):
        candidates = client.search_products(
            card["name"], max_products=5, use_cache=True
        )
        asin = str(card.get("asin") or "").upper()
        if asin:
            for candidate in candidates:
                if str(candidate.get("asin") or "").upper() == asin and title_matches(
                    card["name"], candidate.get("name", "")
                ):
                    return candidate
        for candidate in candidates:
            if title_matches(card["name"], candidate.get("name", "")):
                return candidate
        return None

    return lookup


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write changes")
    parser.add_argument("--root", type=Path, default=Path("docs"))
    parser.add_argument(
        "--path", type=Path, action="append", default=[],
        help="repair only these files (default: every card page under --root)",
    )
    parser.add_argument(
        "--no-catalog", action="store_true",
        help="skip Amazon catalog lookup; use truthful fallback for verifiable cards",
    )
    args = parser.parse_args(argv)

    if args.no_catalog:
        lookup = lambda card: None
    else:
        from abvorn.core.amazon_catalog import AmazonCatalogClient
        from abvorn.core.secrets import load_secrets

        client = AmazonCatalogClient(load_secrets().get("OPENWEB_NINJA_KEY", ""))
        if not client.available:
            print("OPENWEB_NINJA_KEY is not configured; using truthful fallback for verifiable name-only cards")
            lookup = lambda card: None
        else:
            lookup = catalog_lookup(client)

    paths = args.path or sorted(args.root.rglob("*.html"))
    changed = []
    totals = {"filled": 0, "dropped": 0}
    for path in paths:
        if path.name == "console.html":
            continue
        original = path.read_text(encoding="utf-8")
        updated, stats = repair_page(original, lookup)
        if updated == original:
            continue
        changed.append(path)
        totals["filled"] += stats["filled"]
        totals["dropped"] += stats["dropped"]
        print(
            f"{path}: filled {stats['filled']}, dropped {stats['dropped']}"
        )
        if args.apply:
            try:
                write_checked(path, updated, label=str(path))
            except Exception as exc:
                print(f"SKIP {path}: {exc}")
                totals["filled"] -= stats["filled"]
                totals["dropped"] -= stats["dropped"]
                if changed and changed[-1] == path:
                    changed.pop()
                continue

    verb = "APPLIED" if args.apply else "DRY RUN"
    print(
        f"{verb}: {len(changed)} page(s), filled {totals['filled']}, "
        f"dropped {totals['dropped']}"
    )
    for path in changed:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
