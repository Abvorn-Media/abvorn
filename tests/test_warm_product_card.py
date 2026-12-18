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


def test_product_card_without_description_but_real_identity_gets_truthful_snippet():
    product = {
        "name": "Test Webcam",
        "price": "$19.99",
        "description": "",
        "image": "https://m.media-amazon.com/images/I/test.jpg",
        "url": "https://www.amazon.com/dp/B000000001",
    }
    html = warm_product_card_html(
        product,
        affiliate_url="https://example.com/buy",
        base="https://abvorn.com",
    )
    soup = BeautifulSoup(html, "html.parser")
    summary = soup.select_one("p.warm-product-card__summary")
    assert summary is not None
    text = summary.get_text(" ", strip=True)
    assert text != "Test Webcam"
    assert "Test Webcam" in text


def test_product_card_without_identity_or_copy_is_not_rendered():
    html = warm_product_card_html(
        {"name": "Mystery Thing", "price": "Check price", "description": ""},
        affiliate_url="",
        base="https://abvorn.com",
    )
    assert html == ""


def test_product_card_name_only_description_gets_real_snippet():
    card = _card("Test Webcam")
    summary = card.select_one("p.warm-product-card__summary")
    assert summary is not None
    text = summary.get_text(" ", strip=True)
    assert text != "Test Webcam"
    assert "Test Webcam" in text
    assert len(text) >= 30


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
