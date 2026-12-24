"""Regression: cards must carry real product copy AND an actual product photo.

Generic niche artwork (/assets/<niche>.png, /assets/hero/<niche>.jpg) and
"Product" placeholder tiles were used whenever a state-post or cached catalog
entry lacked products[].image. Omit those cards instead of shipping a wrong
image.
"""
from bs4 import BeautifulSoup

from src.deployment import review_card, scan_published_reviews
from src.warm_editorial import (
    card_ready_products,
    card_summary,
    has_real_product_image,
    warm_product_card_html,
)

REAL_IMG = "https://m.media-amazon.com/images/I/71TESTIMAGE._AC_SL1500_.jpg"
GENERIC_IMGS = (
    "",
    "/assets/4k-monitors.png",
    "https://abvorn.com/assets/hero/tv.jpg",
    "https://abvorn.com/assets/hero-home.svg",
)


def _product(**overrides):
    product = {
        "name": "Test Webcam",
        "description": "Sharp 1080p video with a privacy cover.",
        "price": "$19.99",
        "image": REAL_IMG,
        "url": "https://www.amazon.com/dp/B000000001",
        "asin": "B000000001",
    }
    product.update(overrides)
    return product


def test_real_product_image_detects_generic_artwork():
    assert has_real_product_image(REAL_IMG)
    for img in GENERIC_IMGS:
        assert not has_real_product_image(img), img


def test_warm_card_omits_generic_or_missing_photo():
    for img in GENERIC_IMGS:
        assert warm_product_card_html(
            _product(image=img), affiliate_url="https://example.com/buy"
        ) == "", img


def test_card_ready_products_requires_copy_and_photo():
    good = _product()
    name_only = _product(name="Test Webcam", description="Test Webcam")
    no_photo = _product(image="")
    generic_photo = _product(image="https://abvorn.com/assets/tv.png")
    ready = card_ready_products([good, name_only, no_photo, generic_photo])
    assert ready == [good, name_only]
    # Name-only descriptions get an informative, non-duplicate snippet.
    assert card_summary(name_only) != "Test Webcam"
    assert "Test Webcam" in card_summary(name_only)
    assert all("\ufffd" not in card_summary(p) for p in ready)


def test_card_summary_never_repeats_name_or_contains_corruption():
    summary = card_summary(_product(description="Test Webcam", rating="4.6", price="$19.99"))
    assert summary != "Test Webcam"
    assert "Test Webcam" in summary
    assert "4.6" in summary
    assert "\ufffd" not in summary and "â€" not in summary


def test_review_card_omits_generic_artwork_and_uses_real_photo():
    item = {
        "slug": "tv",
        "name": "TV",
        "title": "2026 TV Buying Guide",
        "rel": "/reviews/tv/buy.html",
        "snippet": "Mini-LED beats OLED for HDR in a bright room.",
    }
    for img in GENERIC_IMGS:
        assert review_card(dict(item, image=img), "TV", "https://abvorn.com") == "", img
    html = review_card(dict(item, image=REAL_IMG), "TV", "https://abvorn.com")
    img = BeautifulSoup(html, "html.parser").select_one(".review-card__media img")
    assert img is not None and img["src"] == REAL_IMG


def test_scan_published_reviews_falls_back_to_product_card_photo(tmp_path):
    niche = tmp_path / "reviews" / "tv"
    niche.mkdir(parents=True)
    (niche / "guide.html").write_text(
        '<html><body><h1>2026 TV Buying Guide</h1>'
        f'<a href="https://www.amazon.com/dp/B000000001?tag=viraltestco-20">Buy</a>'
        '<div class="warm-product-card__media">'
        f'<img src="{REAL_IMG}" alt="LG C3"></div></body></html>',
        encoding="utf-8",
    )
    reviews = scan_published_reviews(str(tmp_path))
    assert len(reviews) == 1
    assert reviews[0]["image"] == REAL_IMG
