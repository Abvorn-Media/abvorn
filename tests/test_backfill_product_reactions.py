"""Surgical backfill of published pages for shared reactions."""
import importlib.util
from pathlib import Path

from bs4 import BeautifulSoup

from src.deployment import REACTIONS_JS_BODY

_MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "backfill_product_reactions.py"
)
_spec = importlib.util.spec_from_file_location("backfill_product_reactions", _MODULE_PATH)
backfill = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backfill)


ARTICLE_PAGE = """<html><head><style>
.warm-product-card__summary{font-size:0.85rem;color:#5a5146;margin-bottom:6px}
.warm-product-card .cta-row{margin-top:auto;flex-wrap:wrap}
</style></head><body>
<h2 class="warm-grid-heading">Products Mentioned</h2><div class="warm-product-section"><div class="warm-product-card" data-description="Sharp video">
<div class="warm-product-card__media"><img src="https://m.media-amazon.com/images/I/test.jpg"></div>
<h3 class="warm-product-card__name">Test Webcam</h3>
<div class="warm-product-card__price">$19.99</div>
<p class="warm-product-card__summary">Sharp video</p>
<div class="cta-row"><a href="/compare.html?asin=B000000001&name=Test+Webcam">Compare</a></div>
</div></div>
<div class="reactions-bar" data-review="webcams"><button type="button" class="reaction-btn" data-type="like"><span class="reaction-count">0</span></button></div>
<script>
(function(){
// Interactive like/love on the review page. Records to the aggregate endpoint
var bar = document.querySelector('.reactions-bar[data-review]');
})();
</script>
</body></html>"""


NO_PRODUCT_PAGE = """<html><body>
<div class="reactions-bar" data-review="webcams"><button type="button" class="reaction-btn" data-type="like"><span class="reaction-count">0</span></button></div>
<script>
(function(){
// Interactive like/love on the review page. Records to the aggregate endpoint
var bar = document.querySelector('.reactions-bar[data-review]');
})();
</script>
</body></html>"""


HUB_PAGE = """<html><head><style>
.review-card__reactions .reaction-btn.is-counter { cursor:default; }
</style></head><body>
<div class="review-card__reactions" data-review="best-webcam">
    <span class="reaction-btn is-counter" data-type="like"><span class="reaction-icon">&#x1F44D;</span><span class="reaction-count">0</span></span>
    <span class="reaction-btn is-counter" data-type="love"><span class="reaction-icon">&#x2764;&#xFE0F;</span><span class="reaction-count">0</span></span>
</div>
<script>
(function(){
// Read-only aggregate like/love counters on review cards.
var boxes = document.querySelectorAll('.review-card__reactions[data-review]');
})();
</script>
</body></html>"""


def test_article_page_backfill_adds_product_reactions_and_rekeys_bar():
    updated = backfill.backfill_page(ARTICLE_PAGE)
    soup = BeautifulSoup(updated, "html.parser")

    box = soup.select_one(".warm-product-card__reactions")
    assert box is not None
    assert box.get("data-reaction-key") == "asin:B000000001"
    assert [b.get("data-type") for b in box.select("button.reaction-btn")] == [
        "like", "love"
    ]

    bar = soup.select_one(".reactions-bar")
    assert bar.get("data-reaction-key") == "asin:B000000001"
    assert bar.get("data-review") is None
    assert REACTIONS_JS_BODY in updated
    assert "// Interactive like/love on the review page." not in updated
    assert ".warm-product-card__reactions" in updated


def test_article_page_without_products_keeps_legacy_review_key():
    updated = backfill.backfill_page(NO_PRODUCT_PAGE)
    bar = BeautifulSoup(updated, "html.parser").select_one(".reactions-bar")
    assert bar.get("data-review") == "webcams"
    assert bar.get("data-reaction-key") is None
    assert REACTIONS_JS_BODY in updated


def test_hub_page_backfill_makes_review_counters_clickable():
    updated = backfill.backfill_page(HUB_PAGE)
    soup = BeautifulSoup(updated, "html.parser")

    box = soup.select_one(".review-card__reactions")
    assert box.get("data-reaction-key") == "best-webcam"
    assert [b.get("data-type") for b in box.select("button.reaction-btn")] == [
        "like", "love"
    ]
    assert not box.select(".is-counter")
    assert ".review-card__reactions .reaction-btn { cursor:pointer; }" in updated
    assert REACTIONS_JS_BODY in updated
    assert "// Read-only aggregate like/love counters on review cards." not in updated


CONFLICTING_ASIN_CARD = """<html><body>
<div class="warm-product-card" data-description="Dell monitor">
<h3 class="warm-product-card__name">Dell 27 Monitor</h3>
<div class="cta-row">
<a class="btn btn--accent" href="https://www.amazon.com/dp/B0DS2TCW9L?tag=viraltestco-20">Check Price</a>
<a class="btn btn--ghost" href="/compare.html?asin=B0F1GFD44G&amp;name=Dell+27+Monitor">Compare</a>
</div></div>
<div class="reactions-bar" data-reaction-key="asin:B0DS2TCW9L"><button type="button" class="reaction-btn" data-type="like"><span class="reaction-count">0</span></button></div>
</body></html>"""


def test_backfill_prefers_explicit_asin_over_amazon_link():
    updated = backfill.backfill_page(CONFLICTING_ASIN_CARD)
    soup = BeautifulSoup(updated, "html.parser")
    box = soup.select_one(".warm-product-card__reactions")
    assert box.get("data-reaction-key") == "asin:B0F1GFD44G"
    # Article bar must follow the first card's production key.
    assert soup.select_one(".reactions-bar").get("data-reaction-key") == "asin:B0F1GFD44G"


def test_backfill_rekeys_an_existing_card_and_bar():
    page = CONFLICTING_ASIN_CARD.replace(
        '<div class="cta-row">',
        '<div class="warm-product-card__reactions" data-reaction-key="asin:B0DS2TCW9L"></div>\n<div class="cta-row">',
    )
    updated = backfill.backfill_page(page)
    soup = BeautifulSoup(updated, "html.parser")
    assert soup.select_one(".warm-product-card__reactions").get(
        "data-reaction-key"
    ) == "asin:B0F1GFD44G"
    assert soup.select_one(".reactions-bar").get("data-reaction-key") == "asin:B0F1GFD44G"
    assert backfill.backfill_page(updated) == updated


def test_backfill_replaces_old_script_embedded_in_larger_script():
    page = """<html><body>
<div class="review-card__reactions" data-review="best-webcam">
    <span class="reaction-btn is-counter" data-type="like"><span class="reaction-count">0</span></span>
    <span class="reaction-btn is-counter" data-type="love"><span class="reaction-count">0</span></span>
</div>
<script>
const APPS_SCRIPT_URL = "";
const CATEGORY_SLUG = "webcams";
(function() {
    console.log('category page setup');
})();
(function(){
// Read-only aggregate like/love counters on review cards.
var boxes = document.querySelectorAll('.review-card__reactions[data-review]');
if (!boxes.length || !APPS_SCRIPT_URL) return;
})();
</script>
</body></html>"""
    updated = backfill.backfill_page(page)
    assert "// Read-only aggregate like/love counters on review cards." not in updated
    assert "console.log('category page setup');" in updated
    assert updated.count(REACTIONS_JS_BODY) == 1
    assert "<script><script>" not in updated
    assert backfill.backfill_page(updated) == updated


def test_backfill_is_idempotent():
    for page in (ARTICLE_PAGE, NO_PRODUCT_PAGE, HUB_PAGE):
        assert backfill.backfill_page(backfill.backfill_page(page)) == backfill.backfill_page(page)


def test_cli_dry_run_writes_nothing_and_apply_uses_write_checked(tmp_path, monkeypatch):
    page = tmp_path / "article.html"
    page.write_text(ARTICLE_PAGE, encoding="utf-8")
    written = []
    monkeypatch.setattr(
        backfill, "write_checked",
        lambda path, text, label, state=None: written.append((path, text, label)),
    )

    assert backfill.main(["--root", str(tmp_path)]) == 0
    assert written == []

    assert backfill.main(["--apply", "--root", str(tmp_path)]) == 0
    assert len(written) == 1
    assert written[0][0] == page
    assert "warm-product-card__reactions" in written[0][1]
    assert written[0][2] == str(page)
