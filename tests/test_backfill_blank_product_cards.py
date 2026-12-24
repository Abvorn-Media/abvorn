"""Repair published product cards that shipped without product copy.

The 9 blank cards on 5 live pages are partial product payloads: the page knows
the product name and (sometimes) an Amazon link, but no description. This
script looks the product up in the catalog, rewrites the card with the official
image/price/copy/link, and drops cards that cannot be verified.
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.backfill_blank_product_cards import repair_page, title_matches

GOOD_CARD = """<div class="warm-product-card" data-description="Sharp 1080p video.">
<div class="warm-product-card__media"><img src="https://m.media-amazon.com/images/I/good.jpg" alt="Good Cam" loading="lazy" width="400" height="400"></div>
<h3 class="warm-product-card__name">Good Cam</h3>
<div class="warm-product-card__price">$19.99</div>
<p class="warm-product-card__summary">Sharp 1080p video.</p>
<div class="warm-product-card__reactions" data-reaction-key="asin:B000000001">
<button type="button" class="reaction-btn" data-type="like" aria-label="Like this product"><span class="reaction-icon">&#x1F44D;</span><span class="reaction-count">0</span></button>
<button type="button" class="reaction-btn" data-type="love" aria-label="Love this product"><span class="reaction-icon">&#x2764;&#xFE0F;</span><span class="reaction-count">0</span></button>
</div>
<div class="cta-row">
<a class="btn btn--accent" href="https://www.amazon.com/dp/B000000001?tag=viraltestco-20" target="_blank" rel="sponsored" data-track="value">Check Price on Amazon &rarr;</a>
</div>
</div>"""

BLANK_CARD = """<div class="warm-product-card" data-description="">
<div class="warm-product-card__media"><span style="color:var(--clr-mid-gray);font-size:.8rem;text-align:center;padding:20px">Product</span></div>
<h3 class="warm-product-card__name">Soundcore by Anker Q20i Hybrid Active Noise Cancelling Headphones</h3>
<div class="warm-product-card__price">Check price</div>
<div class="warm-product-card__reactions" data-reaction-key="asin:B0C3HCD34R">
<button type="button" class="reaction-btn" data-type="like" aria-label="Like this product"><span class="reaction-icon">&#x1F44D;</span><span class="reaction-count">0</span></button>
</div>
<div class="cta-row">
<a class="btn btn--accent" href="https://www.amazon.com/dp/B0C3HCD34R?tag=viraltestco-20" target="_blank" rel="sponsored" data-track="value">Check Price on Amazon &rarr;</a>
</div>
</div>"""

BLANK_CARD_WITH_IMAGE = BLANK_CARD.replace(
    '<div class="warm-product-card__media"><span style="color:var(--clr-mid-gray);font-size:.8rem;text-align:center;padding:20px">Product</span></div>',
    '<div class="warm-product-card__media"><img src="https://m.media-amazon.com/images/I/q20i.jpg" alt="Soundcore by Anker Q20i Hybrid Active Noise Cancelling Headphones" loading="lazy" width="400" height="400"></div>',
)

PAGE = (
    "<html><head><style>.warm-product-card__summary{color:#5a5146}</style></head><body>"
    '<div class="warm-product-section">\n'
    + GOOD_CARD
    + "\n"
    + BLANK_CARD
    + "\n</div><footer>site footer</footer></body></html>"
)

PAGE_WITH_IMAGE = (
    "<html><head><style>.warm-product-card__summary{color:#5a5146}</style></head><body>"
    '<div class="warm-product-section">\n'
    + GOOD_CARD
    + "\n"
    + BLANK_CARD_WITH_IMAGE
    + "\n</div><footer>site footer</footer></body></html>"
)

CATALOG_PRODUCT = {
    "name": "Soundcore by Anker Q20i Hybrid Active Noise Cancelling Headphones",
    "description": "Hybrid ANC, 40H playtime and Hi-Res audio for the money.",
    "price": "$39.99",
    "image": "https://m.media-amazon.com/images/I/soundcore.jpg",
    "url": "https://www.amazon.com/dp/B0C3HCD34R",
    "asin": "B0C3HCD34R",
}


def _never(_card):
    raise AssertionError("lookup must not run for cards that already have copy")


def test_blank_card_is_rewritten_with_official_product_data():
    seen = []

    def lookup(card):
        seen.append(card)
        return CATALOG_PRODUCT

    updated, stats = repair_page(PAGE, lookup)

    assert seen and seen[0]["asin"] == "B0C3HCD34R"
    assert seen[0]["name"].startswith("Soundcore by Anker Q20i")
    assert stats == {"filled": 1, "dropped": 0}
    assert 'data-description="Hybrid ANC, 40H playtime and Hi-Res audio for the money."' in updated
    assert ('<p class="warm-product-card__summary">'
            "Hybrid ANC, 40H playtime and Hi-Res audio for the money.</p>") in updated
    assert 'src="https://m.media-amazon.com/images/I/soundcore.jpg"' in updated
    assert '<div class="warm-product-card__price">$39.99</div>' in updated
    assert 'data-reaction-key="asin:B0C3HCD34R"' in updated
    assert ('href="https://www.amazon.com/dp/B0C3HCD34R?tag=viraltestco-20"'
            in updated), "the affiliate tag must survive the repair"
    assert updated.count('class="warm-product-card"') == 2
    assert 'data-description=""' not in updated


def test_unverifiable_card_with_identity_gets_truthful_fallback_not_dropped():
    updated, stats = repair_page(PAGE_WITH_IMAGE, lambda card: None)

    assert stats == {"filled": 1, "dropped": 0}
    assert "Soundcore by Anker Q20i" in updated
    assert 'data-description=""' not in updated
    # Must not repeat the name as the visible snippet.
    assert 'class="warm-product-card__summary"' in updated
    # The real product identity/CTA must survive.
    assert 'B0C3HCD34R' in updated
    assert updated.count('class="warm-product-card"') == 2
    assert "site footer" in updated


def test_unverifiable_card_without_identity_is_removed():
    page = '''<html><body><div class="warm-product-section">
<div class="warm-product-card" data-description="">
<h3 class="warm-product-card__name">Mystery Thing</h3>
<div class="warm-product-card__price">Check price</div>
</div>
</div></body></html>'''
    updated, stats = repair_page(page, lambda card: None)
    assert stats == {"filled": 0, "dropped": 1}
    assert "Mystery Thing" not in updated


def test_cards_with_copy_are_untouched_and_repair_is_idempotent():
    good_page = (
        "<html><body><div class=\"warm-product-section\">\n"
        + GOOD_CARD
        + "\n</div></body></html>"
    )
    updated, stats = repair_page(good_page, _never)
    assert stats == {"filled": 0, "dropped": 0}
    assert updated == good_page

    repaired, _ = repair_page(PAGE, lambda card: CATALOG_PRODUCT)
    again, stats = repair_page(repaired, _never)
    assert again == repaired
    assert stats == {"filled": 0, "dropped": 0}


def test_page_without_cards_is_returned_unchanged():
    page = "<html><body>No cards</body></html>"
    assert repair_page(page, _never) == (page, {"filled": 0, "dropped": 0})


def test_title_matches_rejects_a_different_product_behind_the_same_asin():
    """The LG card's CTA pointed at a Dell ASIN; an ASIN lookup alone would
    rewrite the card into the wrong product."""
    lg = ("LG 32UR500K-B Ultrafine 32-inch 4K UHD (3840x2160) Computer Monitor "
          "HDR10 Built-in Speaker OnScreen Control Borderless Design")
    dell = "Dell 32 Monitor S3225QS, 4K UHD VA, 120Hz, FreeSync Premium"
    assert title_matches(lg, dell) is False
    assert title_matches(
        lg, "LG 32UR500K-B Ultrafine 32-inch 4K UHD Computer Monitor HDR10"
    ) is True
