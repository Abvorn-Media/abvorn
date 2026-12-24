"""Regression: product-card copy must be visible, not hidden in an attribute."""
from bs4 import BeautifulSoup

import src.warm_editorial as warm_editorial
from src.warm_editorial import warm_product_card_html


def _card(description):
    product = {
        "name": "Test Webcam",
        "price": "$19.99",
        "description": description,
        "image": "https://m.media-amazon.com/images/I/test.jpg",
        "url": "https://www.amazon.com/dp/B000000001",
    }
    html = warm_product_card_html(
        product,
        affiliate_url="https://example.com/buy",
        base="https://abvorn.com",
    )
    return BeautifulSoup(html, "html.parser").select_one("div.warm-product-card")


def test_product_card_shows_description_as_visible_summary():
    """Commit f1d98bd0e moved the blurb to data-description and deleted the
    paragraph, so every rebuilt review page shipped cards with no visible copy.
    """
    card = _card("Sharp 1080p video with a privacy cover.")
    summary = card.select_one("p.warm-product-card__summary")
    assert summary is not None, "description is hidden in data-description only"
    assert summary.get_text(strip=True) == "Sharp 1080p video with a privacy cover."


def test_product_card_without_description_is_not_rendered():
    """A card with no snippet is not a card.

    Partial payloads (name only, sometimes a url) still reach the grid from
    stale state and legacy caches. The renderer used to emit them as a card with
    an empty data-description and a "Product" tile, which is how 9 cards on 5
    published pages shipped with no copy at all.
    """
    html = warm_product_card_html(
        {"name": "Soundcore by Anker Q20i", "price": "Check price"},
        affiliate_url="https://www.amazon.com/dp/B0C3HCD34R",
        base="https://abvorn.com",
    )
    assert html == ""


def test_product_card_with_whitespace_description_gets_truthful_snippet():
    """A verifiable product with no catalog copy still gets honest, non-duplicate
    copy instead of a blank card or a repeated product name."""
    html = warm_product_card_html(
        {
            "name": "Soundcore by Anker Q20i",
            "description": "   ",
            "image": "https://m.media-amazon.com/images/I/test.jpg",
            "url": "https://www.amazon.com/dp/B0C3HCD34R",
        },
        affiliate_url="https://www.amazon.com/dp/B0C3HCD34R",
        base="https://abvorn.com",
    )
    card = BeautifulSoup(html, "html.parser").select_one("div.warm-product-card")
    assert card is not None
    summary = card.select_one("p.warm-product-card__summary")
    assert summary is not None
    text = summary.get_text(" ", strip=True)
    assert text != "Soundcore by Anker Q20i"
    assert "Soundcore by Anker Q20i" in text
    assert "Amazon" in text


def test_build_article_page_omits_partial_product_cards():
    """The page builder must never ship a card the renderer would refuse."""
    from run_cycle import build_article_page

    products = [
        {
            "name": "Real Cam",
            "description": "Sharp 1080p video with a privacy cover.",
            "price": "$19.99",
            "image": "https://m.media-amazon.com/images/I/real.jpg",
            "url": "https://www.amazon.com/dp/B000000001",
        },
        {
            "name": "Ghost Cam",
            "price": "Check price",
            "url": "https://www.amazon.com/dp/B000000002",
        },
    ]
    html = build_article_page(
        "webcams", "Webcams", "Best Webcams 2026", "<p>Body</p>", "<p>Intro</p>",
        "Real Cam", "Meta", [], products=products,
    )
    soup = BeautifulSoup(html, "html.parser")
    names = [h.get_text(strip=True) for h in soup.select("h3.warm-product-card__name")]
    assert names == ["Real Cam"]
    assert 'data-description=""' not in html
    summaries = soup.select("p.warm-product-card__summary")
    assert len(summaries) == len(names)


def test_build_article_page_omits_products_section_when_no_card_can_render():
    from run_cycle import build_article_page

    html = build_article_page(
        "webcams", "Webcams", "Best Webcams 2026", "<p>Body</p>", "<p>Intro</p>",
        "Ghost Cam", "Meta", [],
        products=[{"name": "Ghost Cam", "price": "Check price"}],
    )
    assert '<div class="warm-product-section">' not in html
    assert '<h2 class="warm-grid-heading" id="products">' not in html


def test_reaction_key_uses_explicit_asin():
    key = warm_editorial.reaction_key({"asin": "b0abc12345", "name": "Ignored"})
    assert key == "asin:B0ABC12345"


def test_reaction_key_uses_asin_from_product_url():
    product = {"name": "Test Webcam", "url": "https://www.amazon.com/dp/B000000001"}
    assert warm_editorial.reaction_key(product) == "asin:B000000001"


def test_reaction_key_falls_back_to_normalized_name():
    product = {"name": "Test Webcam Pro!", "url": "https://example.com/product"}
    assert warm_editorial.reaction_key(product) == "name:test-webcam-pro"


def test_product_card_renders_clickable_reactions_keyed_to_product():
    card = _card("Sharp 1080p video with a privacy cover.")
    box = card.select_one("div.warm-product-card__reactions")
    assert box is not None, "product card has no reaction container"
    assert box.get("data-reaction-key") == "asin:B000000001"
    buttons = box.select("button.reaction-btn[data-type]")
    assert [b.get("data-type") for b in buttons] == ["like", "love"]
    assert all(b.get("type") == "button" for b in buttons)
    counts = [b.select_one(".reaction-count") for b in buttons]
    assert [c.get_text(strip=True) for c in counts] == ["0", "0"]


def test_product_card_name_only_description_gets_real_snippet():
    card = _card("Test Webcam")
    summary = card.select_one("p.warm-product-card__summary")
    assert summary is not None
    text = summary.get_text(" ", strip=True)
    assert text != "Test Webcam"
    assert "Test Webcam" in text
    assert len(text) >= 30
    assert "\ufffd" not in text and "â€" not in text
