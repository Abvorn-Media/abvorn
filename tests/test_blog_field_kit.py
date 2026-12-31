"""Field-kit product placement regression tests for The Abvorn Dispatch.

Every blog post must carry a Field kit card with a real, tagged product link,
and the product must match what the post/blurb promises (e.g. a smart bulb,
not an Echo Show smart display).
"""

import json
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from src.blog_site import _field_kit, build_blog_post_page  # noqa: E402
from src.deployment import affiliate_url  # noqa: E402


def _posts() -> dict:
    return json.loads((REPO / "data" / "blog" / "posts.json").read_text(encoding="utf-8"))


def _kit_anchor_attrs(kit_html: str) -> tuple[str, dict]:
    m = re.search(r'<a class="dsp-kit__cta" href="([^"]+)"[^>]*>(.*?)</a>', kit_html, re.S)
    assert m, f"No field-kit CTA in: {kit_html[:300]}"
    return m.group(1), parse_qs(urlparse(m.group(1)).query)


def test_every_blog_post_has_a_fitting_tagged_field_kit(monkeypatch):
    monkeypatch.delenv("AMAZON_TAG", raising=False)
    posts = _posts()
    assert posts, "posts.json must not be empty"

    for slug, post in posts.items():
        kit = _field_kit(post)
        assert kit, f"{slug}: missing field-kit card"
        href, q = _kit_anchor_attrs(kit)
        assert href.startswith("https://www.amazon.com/dp/"), f"{slug}: bad href {href}"
        assert q.get("tag") == ["viraltestco-20"], f"{slug}: bad/missing affiliate tag {q}"

        # Blurb must be present and non-empty.
        bm = re.search(r'<p class="dsp-kit__blurb">([^<]*)</p>', kit)
        assert bm and bm.group(1).strip(), f"{slug}: empty field-kit blurb"


def test_lighting_and_quiet_corner_products_match_copy():
    posts = _posts()

    lighting_kit = _field_kit(posts["lighting-is-the-whole-mood-in-a-small-flat"])
    assert "bulb" in lighting_kit.lower()
    assert "B09B7NQT2K" in lighting_kit
    assert "Echo Show" not in lighting_kit

    quiet_kit = _field_kit(posts["crafting-a-quiet-work-corner-in-a-non-office-room"])
    assert "Headphones" in quiet_kit
    assert "B0H69PVMKC" in quiet_kit


def test_full_page_renders_field_kit_without_touching_links():
    posts = _posts()
    html = build_blog_post_page(posts["crafting-a-quiet-work-corner-in-a-non-office-room"], posts)
    assert '<aside class="dsp-kit"' in html
    assert "amazon.com/dp/B0H69PVMKC?tag=viraltestco-20" in html


def test_field_kit_href_does_not_duplicate_tag(monkeypatch):
    monkeypatch.setenv("AMAZON_TAG", "viraltestco-20")
    url = "https://www.amazon.com/dp/B09B7NQT2K?tag=viraltestco-20"
    kit = _field_kit({
        "cross_sell_niche": "smart-home",
        "cross_sell_name": "Smart Light Bulbs",
        "cross_sell_blurb": "Dim from your seat.",
        "cross_sell_product": {"name": "Govee Smart Light Bulbs", "price": "$32.99", "url": url},
    })
    assert "tag=viraltestco-20&tag=" not in kit
    assert kit.count("tag=") == 1


def test_affiliate_url_never_stacks_tags():
    url = "https://www.amazon.com/dp/B0GR1JTFP8?tag=viraltestco-20"
    assert affiliate_url(url, "viraltestco-20") == url


def test_pick_field_kit_product_prefers_blurb_product_type():
    import build_blog

    candidates = [
        {"name": "Amazon Echo Show 15", "description": "Full HD smart display"},
        {"name": "Govee Smart Light Bulbs", "description": "A19 dimmable LED bulb"},
    ]
    post = {
        "cross_sell_niche": "smart-home",
        "cross_sell_name": "Smart Light Bulbs",
        "cross_sell_blurb": "Look for a simple smart bulb you can dim from your seat.",
    }
    chosen = build_blog._pick_field_kit_product(post, candidates)
    assert chosen["name"] == "Govee Smart Light Bulbs"


def test_attach_product_preserves_specific_label(monkeypatch):
    import build_blog

    monkeypatch.setattr(
        "run_cycle.research_products",
        lambda niche: [{"name": "Govee Smart Light Bulbs", "url": "https://www.amazon.com/dp/B09B7NQT2K"}],
    )
    post = {
        "cross_sell_niche": "smart-home",
        "cross_sell_name": "Smart Light Bulbs",
        "cross_sell_blurb": "A simple dimmable smart bulb.",
    }
    build_blog.attach_product(post)
    assert post["cross_sell_name"] == "Smart Light Bulbs"
    assert post["cross_sell_product"]["name"] == "Govee Smart Light Bulbs"
