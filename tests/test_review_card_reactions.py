"""Hub review cards expose clickable, review-keyed reaction controls."""
from bs4 import BeautifulSoup

from src.deployment import review_card


def _card():
    item = {
        "slug": "best-webcam",
        "title": "Best Webcams",
        "name": "Test Webcam",
        "image": "https://m.media-amazon.com/images/I/71TEST._AC_SL1500_.jpg",
        "snippet": "We tested eight webcams in low light. The best pick balances sharp video with a clean microphone.",
    }
    html = review_card(item, "Webcams", "https://abvorn.com")
    return BeautifulSoup(html, "html.parser").select_one(".review-card__reactions")


def test_review_card_reactions_are_clickable_buttons():
    box = _card()
    buttons = box.select("button.reaction-btn[data-type]")
    assert [b.get("data-type") for b in buttons] == ["like", "love"]
    assert all(b.get("type") == "button" for b in buttons)
    assert not box.select(".is-counter")


def test_review_card_escapes_slug_in_reaction_attributes():
    item = {
        "slug": 'best"webcam',
        "title": "Best Webcams",
        "name": "Test Webcam",
        "image": "https://m.media-amazon.com/images/I/71TEST._AC_SL1500_.jpg",
        "snippet": "We tested eight webcams in low light. The best pick balances sharp video with a clean microphone.",
    }
    html = review_card(item, "Webcams", "https://abvorn.com")
    box = BeautifulSoup(html, "html.parser").select_one(".review-card__reactions")
    assert box.get("data-review") == 'best"webcam'
    assert box.get("data-reaction-key") == 'best"webcam'


def test_review_card_reactions_keep_review_slug_key():
    box = _card()
    assert box.get("data-reaction-key") == "best-webcam"
    assert box.get("data-review") == "best-webcam"
    counts = [
        b.select_one(".reaction-count").get_text(strip=True)
        for b in box.select("button.reaction-btn[data-type]")
    ]
    assert counts == ["0", "0"]
    icons = [
        b.select_one(".reaction-icon").get_text(strip=True)
        for b in box.select("button.reaction-btn[data-type]")
    ]
    assert icons == ["👍", "❤️"]
