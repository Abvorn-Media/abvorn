"""Surgical restore of visible product-card summaries on published pages."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.backfill_product_summaries import backfill_page

CSS_LINE = ".warm-product-card__summary{font-size:0.85rem;color:#5a5146;margin-bottom:6px}"

PAGE = """<html><head><style>
.warm-product-card__price{color:#996015;font-weight:800;font-size:1.05rem;margin-bottom:0}
</style></head><body>
<div class="warm-product-card" data-description="Sharp 4K &amp; fast">
<h3 class="warm-product-card__name">Monitor</h3>
<div class="warm-product-card__price">$199</div>
<div class="cta-row"><a href="#">Buy</a></div>
</div>
<div class="warm-product-card" data-description="   ">
<h3 class="warm-product-card__name">Placeholder</h3>
<div class="warm-product-card__price">$1</div>
<div class="cta-row"><a href="#">Buy</a></div>
</div>
</body></html>"""


def test_backfill_restores_visible_summary_from_data_description():
    updated = backfill_page(PAGE)
    assert updated.count('class="warm-product-card__summary"') == 1
    assert "<p class=\"warm-product-card__summary\">Sharp 4K &amp; fast</p>" in updated
    assert updated.index("warm-product-card__price") < updated.index(
        "<p class=\"warm-product-card__summary\">"
    )
    assert updated.index("<p class=\"warm-product-card__summary\">") < updated.index(
        '<div class="cta-row">'
    )


def test_backfill_inserts_css_once_after_price_rule():
    updated = backfill_page(PAGE)
    assert updated.count(CSS_LINE) == 1
    assert updated.index(".warm-product-card__price{") < updated.index(CSS_LINE)


def test_blank_description_gets_no_empty_paragraph():
    updated = backfill_page(PAGE)
    placeholder = updated.split('<h3 class="warm-product-card__name">Placeholder</h3>')[1]
    assert "warm-product-card__summary" not in placeholder


def test_backfill_is_idempotent():
    once = backfill_page(PAGE)
    assert backfill_page(once) == once


def test_existing_summary_is_not_duplicated():
    already = PAGE.replace(
        '<div class="cta-row"><a href="#">Buy</a></div>',
        '<p class="warm-product-card__summary">Sharp 4K &amp; fast</p>\n'
        '<div class="cta-row"><a href="#">Buy</a></div>',
        1,
    )
    assert backfill_page(already).count('class="warm-product-card__summary"') == 1


def test_page_without_product_cards_is_untouched():
    page = "<html><head><style>.x{color:red}</style></head><body>No cards</body></html>"
    assert backfill_page(page) == page
