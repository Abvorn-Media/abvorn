import pytest, tempfile
from pathlib import Path
from unittest.mock import MagicMock
from abvorn.orchestrator.scheduler import Scheduler
from abvorn.agents.orchestrator import SiteDeployer


def _deployer():
    d = MagicMock()
    d.deploy_html.return_value = {"status": "success"}
    return d


def _published_article_html():
    """Minimal published review page: a real product and informative prose."""
    return (
        '<html><head><meta name="description" '
        'content="Hands-on review covering build quality, battery life, and value '
        'for money, with measured results and a clear verdict."></head>'
        '<body><h1>Published Review</h1>'
        '<a href="https://www.amazon.com/dp/B000000001?tag=viraltestco-20">Buy</a>'
        '<p>We tested the product in everyday conditions and compared it with '
        'the alternatives in this price range.</p></body></html>'
    )


def test_deploy_root_index_skips_when_empty_state():
    """With no niches or posts the daemon must not deploy a 'coming soon' homepage."""
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    assert sd.deploy_root_index(niches=[], posts=[]) is False
    deployer.deploy_html.assert_not_called()


def test_reviews_gates_phantom_post_cards():
    """A state post whose article page does not exist in the published remote
    tree (e.g. a stale 'coffee-grinder' row that 404s live) must not fabricate
    a homepage card. Real pages that exist must still be emitted."""
    class ExistenceDeployer:
        def __init__(self):
            self.existing = {
                "reviews/tv/index.html",
                "reviews/laptops/kindle-scribe.html",
            }
        def file_exists(self, rel):
            return rel.lstrip("/") in self.existing

        def read_file(self, rel):
            return _published_article_html() if self.file_exists(rel) else ""

    sd = SiteDeployer(ExistenceDeployer(), None)
    posts = [
        {"niche_slug": "tv", "title": "Budget 55-inch TV Guide",
         "filename": "index.html", "quality_score": 8.5,
         "image": "https://m.media-amazon.com/images/I/71TEST._AC_SL1500_.jpg"},
        {"niche_slug": "laptops", "title": "Coffee Grinder Buying Guide",
         "filename": "coffee-grinder.html", "quality_score": 10.0},
        {"niche_slug": "laptops", "title": "Kindle Scribe Review",
         "filename": "kindle-scribe.html", "quality_score": 9.0,
         "image": "https://m.media-amazon.com/images/I/71TEST._AC_SL1500_.jpg"},
    ]
    reviews = sd._reviews(["tv", "laptops"], posts)
    titles = [r["title"] for r in reviews]
    assert "Coffee Grinder Buying Guide" not in titles, "phantom post card must be dropped"
    assert "Kindle Scribe Review" in titles, "real review card must be kept"
    assert "Budget 55-inch TV Guide" in titles, "existing index card must be kept"


def test_reviews_skips_productless_state_pages(tmp_path):
    """A state row whose article page exists but carries no product must not
    render a card. scan_published_reviews() drops product-less pages, but the
    state-post fallback used to pass them through on file_exists() alone. The
    two TV 'first-time buyer' shells (no ASIN / product card / Amazon image)
    then got imageless cards showing the generic niche artwork.
    """
    class EverythingExists:
        def file_exists(self, rel):
            return True

    docs = tmp_path / "docs"
    page_dir = docs / "reviews" / "tv"
    page_dir.mkdir(parents=True)
    (page_dir / "thin.html").write_text(
        "<html><body><h1>Thin TV Guide</h1><p>No products here.</p></body></html>",
        encoding="utf-8",
    )
    real_image = "https://m.media-amazon.com/images/I/81TESTIMAGE._AC_SL1500_.jpg"
    (page_dir / "real.html").write_text(
        '<html><body><h1>Real TV Guide</h1>'
        '<aside class="hero-pick"><div class="hero-pick__media">'
        f'<img src="{real_image}" alt="TV"></div></aside>'
        '<a href="https://www.amazon.com/dp/B0TEST1234?tag=abvorn-20">Buy</a>'
        "</body></html>",
        encoding="utf-8",
    )

    sd = SiteDeployer(EverythingExists(), None, docs_dir=str(docs))
    posts = [
        {"niche_slug": "tv", "title": "Thin TV Guide", "filename": "thin.html",
         "quality_score": 9.4},
        {"niche_slug": "tv", "title": "Real TV Guide", "filename": "real.html",
         "quality_score": 9.0},
    ]
    reviews = sd._reviews(["tv"], posts)
    titles = [r["title"] for r in reviews]
    assert "Thin TV Guide" not in titles, "product-less page must not render a card"
    assert "Real TV Guide" in titles, "real published review must still render"
    card = next(r for r in reviews if r["title"] == "Real TV Guide")
    assert card["image"] == real_image, "card must use the product photo, not niche artwork"


def test_deploy_content_injects_ai_seo_dates_before_publish():
    """The daemon published pages straight from build_article_page, skipping the
    post-build AI-SEO injector that run_cycle.write_files() runs.

    Consequence: no Article JSON-LD and no <time datetime> wrapper on the
    visible dates. src.deployment._review_updated() could read nothing back, so
    every daemon-published page reported updated == "" -- 94 tv pages at once,
    all missing the same day. That field drives the homepage newest-first sort
    and the sitemap <lastmod>, so the freshness signal was gone site-wide.

    The injector is idempotent and pure (string in, string out), so it is safe
    to run here on the single page the daemon is about to push.
    """
    import re as _re

    class CapturingDeployer:
        def __init__(self):
            self.pages = {}
        def deploy_html(self, html, path):
            self.pages[path] = html
        def file_exists(self, rel):
            return True

    dep = CapturingDeployer()
    sd = SiteDeployer(dep, None)
    content = {
        "post_title": "2026 TV Buying Guide: Insignia vs LG",
        "article_html": "<p>Body copy that is long enough to look like a real review.</p>",
        "intro": "<p>Intro paragraph.</p>",
        "meta_description": "A meta description that is definitely long enough for the cap.",
        "products": [{"name": "Insignia 50 inch", "asin": "B0TESTASIN1",
                      "price": "$299", "image": "https://example.com/a.jpg",
                      "rating": 4.2, "blurb": "Cheap 4K."}],
    }
    sd.deploy_content("tv", content, all_categories=["tv", "laptops"],
                      article_filename="2026-tv-guide.html", require_products=True)

    html = dep.pages.get("reviews/tv/2026-tv-guide.html")
    assert html, "the page was never deployed"
    assert _re.search(r'"dateModified"\s*:\s*"\d{4}-\d{2}-\d{2}"', html), (
        "no Article dateModified -- the AI-SEO injector was skipped"
    )
    # And the consumer can actually read a date back out of what ships.
    from src.deployment import _review_updated
    assert _review_updated(html), "updated date is unreadable from the published html"


def test_reviews_skips_posts_with_no_article_page():
    """A state post with an empty filename, or an explicitly unpublished
    status, must not produce a card.

    Regression: the robot-vacuum 'hotel booking' rows had their filename
    cleared when their pages were deleted. The old code only ran the
    file_exists gate `if filename and ...`, so an empty filename skipped the
    gate entirely and still emitted a card - pointing at the niche hub while
    keeping the stale 'First-Time Hotel Booking' title. That is what kept the
    hotel cards on the live homepage and the niche landing page.
    """
    class EverythingExists:
        def file_exists(self, rel):
            return True

        def read_file(self, rel):
            return _published_article_html()

    sd = SiteDeployer(EverythingExists(), None)
    posts = [
        # soft-unpublished: page deleted, filename cleared
        {"niche_slug": "robot-vacuums",
         "title": "First-Time Hotel Booking Guide",
         "filename": "", "deployment_status": "unpublished",
         "quality_score": 10.0},
        # no filename at all, still "pending"
        {"niche_slug": "robot-vacuums",
         "title": "Another Draft Row", "filename": "",
         "deployment_status": "pending", "quality_score": 9.0},
        # explicitly removed
        {"niche_slug": "robot-vacuums",
         "title": "Deleted Robot Guide", "filename": "gone.html",
         "deployment_status": "deleted", "quality_score": 9.0},
        # the real guide: published, page exists -> must survive
        {"niche_slug": "robot-vacuums",
         "title": "Best Robot Vacuums 2026",
         "filename": "best-robot-vacuums-2026.html",
         "deployment_status": "deployed", "quality_score": 8.0,
         "image": "https://m.media-amazon.com/images/I/71TEST._AC_SL1500_.jpg"},
    ]
    reviews = sd._reviews(["robot-vacuums"], posts)
    titles = [r["title"] for r in reviews]
    for dropped in ("First-Time Hotel Booking Guide", "Another Draft Row",
                    "Deleted Robot Guide"):
        assert dropped not in titles, f"{dropped!r} must not render a card"
    assert "Best Robot Vacuums 2026" in titles, "the real published guide must render"
    card = next(r for r in reviews if r["title"] == "Best Robot Vacuums 2026")
    assert card["rel"] == "/reviews/robot-vacuums/best-robot-vacuums-2026.html"


def test_deploy_root_index_skips_when_no_posts():
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    assert sd.deploy_root_index(niches=["laptops"], posts=[]) is False
    deployer.deploy_html.assert_not_called()


def test_deploy_root_index_deploys_with_content():
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    assert sd.deploy_root_index(niches=["laptops"], posts=[{"title": "T", "slug": "laptops"}]) is True
    deployer.deploy_html.assert_called_once()


def test_deploy_category_page_skips_when_no_posts():
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    assert sd.deploy_category_page("laptops", posts=[]) is False
    deployer.deploy_html.assert_not_called()


def test_deploy_category_page_deploys_with_posts():
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    assert sd.deploy_category_page("laptops", posts=[{"title": "T", "slug": "laptops"}]) is True
    deployer.deploy_html.assert_called_once()


def test_deploy_category_page_links_article_file():
    """Read-full-review link must point at the article file when recorded."""
    deployer = _deployer()
    deployer.read_file.return_value = _published_article_html()
    sd = SiteDeployer(deployer, None)
    ok = sd.deploy_category_page("tv", posts=[{
        "title": "Insignia 50 Fire TV Review",
        "filename": "insignia-50-fire-tv.html",
        "product_name": "Insignia 50",
        "image": "https://m.media-amazon.com/images/I/71TEST._AC_SL1500_.jpg",
    }], all_categories=["tv"])
    assert ok is True
    html, path = deployer.deploy_html.call_args[0]
    assert path == "tv/index.html"
    assert "/reviews/tv/insignia-50-fire-tv.html" in html


def test_deploy_category_hub_writes_canonical_reviews_path():
    """Brand-new category hubs deploy at the canonical /reviews/<niche>/ location."""
    deployer = _deployer()
    deployer.read_file.return_value = _published_article_html()
    sd = SiteDeployer(deployer, None)
    ok = sd.deploy_category_hub("tv", posts=[{
        "title": "Insignia 50 Fire TV Review",
        "filename": "insignia-50-fire-tv.html",
        "product_name": "Insignia 50",
    }], all_categories=["tv", "smart-home"])
    assert ok == "reviews/tv/index.html"
    html, path = deployer.deploy_html.call_args[0]
    assert path == "reviews/tv/index.html"
    assert "smart-home" in html  # nav carries other categories


def test_deploy_category_hub_mirrors_newest_article():
    """A new-category hub after a content deploy mirrors that article, not a
    category listing, and keeps the /reviews/<niche>/ canonical."""
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    sd.deploy_content(
        "tv",
        {"post_title": "Insignia 50 Fire TV Review",
         "article_html": "<p>review</p>",
         "meta_description": "A first-time buyer guide.",
         "product_name": "Insignia 50"},
        all_categories=["tv"],
        article_filename="insignia-50-fire-tv.html",
    )
    ok = sd.deploy_category_hub("tv", posts=[
        {"title": "Insignia 50 Fire TV Review", "filename": "insignia-50-fire-tv.html"}
    ], all_categories=["tv"])
    assert ok == "reviews/tv/index.html"
    html, path = deployer.deploy_html.call_args[0]
    assert path == "reviews/tv/index.html"
    assert 'rel="canonical" href="https://abvorn.com/reviews/tv/"' in html


def test_deploy_content_article_filename_write_path():
    """Opportunity articles write at their own dated URL and self-canonicalize."""
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    ok = sd.deploy_content(
        "tv",
        {"post_title": "Insignia 50 Fire TV Review",
         "article_html": "<p>review</p>",
         "meta_description": "A first-time buyer guide.",
         "product_name": "Insignia 50"},
        all_categories=["tv", "4k-monitors"],
        article_filename="insignia-50-fire-tv.html",
    )
    assert ok == "reviews/tv/insignia-50-fire-tv.html"
    html, path = deployer.deploy_html.call_args[0]
    assert path == "reviews/tv/insignia-50-fire-tv.html"
    assert 'rel="canonical" href="https://abvorn.com/reviews/tv/insignia-50-fire-tv.html"' in html
    assert "4k-monitors" in html  # nav built from all_categories


def test_deploy_content_defaults_to_index():
    """Without an article_filename, behaviour is unchanged."""
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    sd.deploy_content("laptops", {"post_title": "Laptop Buying Guide 2026",
                                  "article_html": "<p>x</p>"})
    html, path = deployer.deploy_html.call_args[0]
    assert path == "reviews/laptops/index.html"


def test_repoint_hub_canonical_keeps_hub_url():
    """The hub mirror must advertise /reviews/<slug>/, never the dated file."""
    from run_cycle import _repoint_hub_canonical
    html = ('<link rel="canonical" href="https://abvorn.com/reviews/tv/x-2026-09-29.html">'
            '<meta property="og:url" content="https://abvorn.com/reviews/tv/x-2026-09-29.html">')
    out = _repoint_hub_canonical(html, "tv")
    assert '<link rel="canonical" href="https://abvorn.com/reviews/tv/">' in out
    assert '<meta property="og:url" content="https://abvorn.com/reviews/tv/">' in out


def test_build_article_page_self_canonical_for_dated_article():
    """A dated article canonicalizes to its own file URL, not the hub."""
    from run_cycle import build_article_page
    html = build_article_page(
        "tv", "TV", "Insignia 50 Review", "<p>x</p>", "", "Insignia 50",
        "desc", ["tv"], amazon_tag="viraltestco-20",
        canonical_url="https://abvorn.com/reviews/tv/insignia-50-2026-09-29.html",
    )
    assert ('<link rel="canonical" href='
            '"https://abvorn.com/reviews/tv/insignia-50-2026-09-29.html">') in html
    assert ('<meta property="og:url" content='
            '"https://abvorn.com/reviews/tv/insignia-50-2026-09-29.html">') in html


def test_build_article_page_defaults_to_hub_canonical():
    """Without canonical_url the page keeps the /reviews/<slug>/ hub canonical."""
    from run_cycle import build_article_page
    html = build_article_page(
        "tv", "TV", "Insignia 50 Review", "<p>x</p>", "", "Insignia 50",
        "desc", ["tv"], amazon_tag="viraltestco-20",
    )
    assert '<link rel="canonical" href="https://abvorn.com/reviews/tv/">' in html


def test_deployer_hub_canonical_delegate():
    """The src.deployment re-point delegate must re-point both tags.

    The deployer writes the newest dated article to both <file>.html and
    index.html; only the hub copy may claim the directory URL.
    """
    from src.deployment import _repoint_hub_canonical as deploy_repoint
    html = (
        '<link rel="canonical" '
        'href="https://abvorn.com/reviews/tv/insignia-50-2026-09-29.html">'
        '<meta property="og:url" '
        'content="https://abvorn.com/reviews/tv/insignia-50-2026-09-29.html">'
    )
    out = deploy_repoint(html, "tv")
    assert '<link rel="canonical" href="https://abvorn.com/reviews/tv/">' in out
    assert ('<meta property="og:url" content="https://abvorn.com/reviews/tv/">'
            in out)
    assert "insignia-50-2026-09-29.html" not in out


def test_product_placeholder_detection():
    """A product with no ASIN is not buyable; 'Top <niche> Pick' is the stub
    shape research_niche used to fabricate when every lookup failed."""
    from abvorn.agents.orchestrator import _product_is_placeholder, _products_are_placeholder
    stub = {"name": "Top tv Pick", "price": "Check Price",
            "url": "?tag=viraltestco-20"}
    real = {"name": "Roku 40-inch Select Series",
            "url": "https://www.amazon.com/dp/B0F1GF1KFC?tag=viraltestco-20",
            "image": "https://m.media-amazon.com/images/I/71abc._AC_SL1500_.jpg"}
    assert _product_is_placeholder(stub) is True
    assert _product_is_placeholder(real) is False
    assert _product_is_placeholder({"name": "", "url": ""}) is True
    # ASIN in the name is enough even when the link form differs.
    assert _product_is_placeholder(
        {"name": "Roku 40 B0F1GF1KFC", "url": "https://www.amazon.com/s?k=roku",
         "image": "https://m.media-amazon.com/images/I/71abc._AC_SL1500_.jpg"}
    ) is False
    assert _products_are_placeholder([stub]) is True
    assert _products_are_placeholder([stub, real]) is False
    # No products at all is not a placeholder payload: those are category pages
    # and they have always been deployable.
    assert _products_are_placeholder([]) is False


def test_deploy_content_refuses_placeholder_products():
    """The tv hub shipped one invented product and zero ASINs because a failed
    research run was published anyway. A product set with no ASIN anywhere must
    be refused at the deploy boundary, keeping the live page untouched."""
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    ok = sd.deploy_content(
        "tv",
        {"post_title": "2026 TV Buying Guide",
         "article_html": "<p>guide</p>",
         "products": [{"name": "Top tv Pick", "price": "Check Price",
                       "url": "?tag=viraltestco-20", "category": "best_overall"}]},
        all_categories=["tv"],
    )
    assert ok == ""
    deployer.deploy_html.assert_not_called()


def test_productless_payload_never_becomes_the_hub_mirror():
    """A refused product-less publish must not leave a product-less mirror behind.

    deploy_category_hub() installs reviews/<niche>/index.html from _last_content.
    That assignment happens only after the products checks pass, so a refused
    payload can never become the hub page. The three product-less tv pages that
    shipped (zero ASINs, cards falling back to assets/tv.svg) predate the gate
    in 79a52210; this locks the invariant that stops them recurring.
    """
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    ok = sd.deploy_content(
        "tv",
        {"post_title": "2026 TV Buying Guide",
         "article_html": "<p>guide</p>",
         "products": []},
        all_categories=["tv"],
        require_products=True,
    )
    assert ok == ""
    assert sd._last_content is None, "a refused payload must not be cached for mirroring"
    assert sd._last_niche is None
    deployer.deploy_html.assert_not_called()

    # With a real ASIN-backed product the mirror is installed as before.
    ok = sd.deploy_content(
        "tv",
        {"post_title": "2026 TV Buying Guide",
         "article_html": "<p>guide</p>",
         "products": [{"name": "Roku 40-inch Select Series",
                       "url": "https://www.amazon.com/dp/B0F1GF1KFC?tag=viraltestco-20",
                        "image": "https://m.media-amazon.com/images/I/71abc._AC_SL1500_.jpg"}]},
        all_categories=["tv"],
    )
    assert ok == "reviews/tv/index.html"
    assert sd._last_content is not None


def test_deploy_content_allows_real_products():
    """The same page with a real, ASIN-backed product set still deploys."""
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    ok = sd.deploy_content(
        "tv",
        {"post_title": "2026 TV Buying Guide",
         "article_html": "<p>guide</p>",
         "products": [{"name": "Roku 40-inch Select Series",
                       "url": "https://www.amazon.com/dp/B0F1GF1KFC?tag=viraltestco-20",
                        "image": "https://m.media-amazon.com/images/I/71abc._AC_SL1500_.jpg"}]},
        all_categories=["tv"],
    )
    assert ok == "reviews/tv/index.html"


def test_deploy_content_refuses_off_topic_title():
    """A real product set is not enough when the title is about something else.

    "Solar Panels Buying Guide" shipped under reviews/laptops/ and
    "First-Time Hotel Booking Guide" under reviews/robot-vacuums/ -- both with
    a real laptop/vacuum product set, both self-canonical. The products check
    cannot see this, because the payload genuinely had products; only the
    title's relationship to the niche can.
    """
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    ok = sd.deploy_content(
        "laptops",
        {"post_title": "Solar Panels Buying Guide for First-Time Buyers",
         "article_html": "<p>guide</p>",
         "products": [{"name": "Lenovo ThinkPad X1 Carbon",
                       "url": "https://www.amazon.com/dp/B0F1GF1KFC?tag=viraltestco-20",
                        "image": "https://m.media-amazon.com/images/I/71abc._AC_SL1500_.jpg"}]},
        all_categories=["laptops"],
    )
    assert ok == ""
    deployer.deploy_html.assert_not_called()
    # The refused payload must not become the hub mirror either.
    assert sd._last_content is None
    assert sd._last_niche is None


def test_deploy_content_allows_on_topic_title_despite_no_slug_word():
    """The guard must not fire when the title is on-topic but never names the
    niche. 'Echo Show 5' says nothing about 'smart-home', yet the page belongs
    there; rejecting it would trade this bug for a worse one."""
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    ok = sd.deploy_content(
        "smart-home",
        {"post_title": "First-Time Buyer Guide: Echo Show 5 Review & Best Deal",
         "article_html": "<p>guide</p>",
         "products": [{"name": "Echo Show 5",
                       "url": "https://www.amazon.com/dp/B0F1GF1KFC?tag=viraltestco-20",
                        "image": "https://m.media-amazon.com/images/I/71abc._AC_SL1500_.jpg"}]},
        all_categories=["smart-home"],
    )
    assert ok == "reviews/smart-home/index.html"

    html, path = deployer.deploy_html.call_args[0]
    assert path == "reviews/smart-home/index.html"
    assert "B0F1GF1KFC" in html


def test_scheduler_queue():
    """Should return the highest-priority item from queue."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "state.db"
        sched = Scheduler(state_db=str(db))
        sched.state.add_opportunity("test niche", score=0.9, search_volume=5000)
        sched.state.add_opportunity("low niche", score=0.2, search_volume=100)
        next_item = sched.get_next_opportunity()
        assert next_item is not None
        assert next_item["niche"] == "test niche"
        sched.state.close()


def test_scheduler_empty_queue():
    """Should return None when queue is empty."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "state.db"
        sched = Scheduler(state_db=str(db))
        assert sched.get_next_opportunity() is None
        sched.state.close()


def test_mark_complete():
    """Should mark an opportunity as completed."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "state.db"
        sched = Scheduler(state_db=str(db))
        sched.state.add_opportunity("test", 0.9)
        opp = sched.get_next_opportunity()
        assert opp is not None
        sched.mark_complete(opp["id"])
        assert sched.get_next_opportunity() is None
        sched.state.close()


# ── unpictured-product regression (tv + robot-vacuums, 2026-09-30) ─────────
# The live tv hub shipped three product cards whose media was a <span>Product</span>
# text tile, not a photo, and the robot-vacuums hub shipped no product grid at
# all. Both niches were absent from the OpenWebNinja cache, so research_niche
# fell through to its pure-LLM branch, which emits no image and no ASIN. The old
# detector only flagged names matching "Top ... Pick", so real-sounding invented
# models sailed through.

def test_product_without_asin_and_image_is_placeholder():
    """No ASIN *and* no photo is the pure-LLM shape, whatever the name says."""
    from abvorn.agents.orchestrator import _product_is_placeholder

    # Verbatim from the live tv hub -- reads real, is unbuyable and unpictured.
    assert _product_is_placeholder({
        "name": 'Sony Bravia XR90A9 65" OLED TV',
        "price": "Check Price",
        "url": "https://www.amazon.com/s?k=tv&tag=viraltestco-20",
        "image": "",
        "description": "Ultra-high-definition 4K OLED with quantum HDR 400.",
    }) is True
    # A photo is mandatory. An ASIN on its still ships an imageless card: the
    # homepage falls back to the flat blue tv.jpg when products[].image is "".
    assert _product_is_placeholder({
        "name": "Sony Bravia XR90A9 65\" OLED TV",
        "image": "https://m.media-amazon.com/images/I/71abc._AC_SL1500_.jpg",
    }) is False
    assert _product_is_placeholder({
        "name": "Sony Bravia XR90A9 65\" OLED TV",
        "asin": "B0CX23V2ZK",
        "image": "",
    }) is True


def test_deploy_content_refuses_unpictured_llm_products():
    """The exact live tv payload must be refused at the deploy boundary."""
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    ok = sd.deploy_content(
        "tv",
        {"post_title": "2026 TV Buying Guide",
         "article_html": "<p>guide</p>",
         "products": [
             {"name": 'Sony Bravia XR90A9 65" OLED TV', "price": "Check Price",
              "url": "https://www.amazon.com/s?k=tv&tag=viraltestco-20", "image": ""},
             {"name": 'Samsung QN90B 55" Neo-QLED TV', "price": "Check Price",
"url": "https://www.amazon.com/s?k=tv&tag=viraltestco-20", "image": ""},
           ]},
          all_categories=["tv"],
      )
    assert ok == ""
    deployer.deploy_html.assert_not_called()


def test_deploy_content_require_products_blocks_productless_fresh_article():
    """robot-vacuums shipped a hub with no product grid at all. The fresh-publish
    path opts into require_products; the state-redeploy path must still work."""
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    ok = sd.deploy_content(
        "robot-vacuums",
        {"post_title": "2026 Robot Vacuum Buying Guide",
         "article_html": "<p>guide</p>",
         "products": []},
        all_categories=["robot-vacuums"],
        require_products=True,
    )
    assert ok == ""
    deployer.deploy_html.assert_not_called()

    # Without the opt-in (state redeploy) the same payload is still deployable.
    deployer2 = _deployer()
    sd2 = SiteDeployer(deployer2, None)
    assert sd2.deploy_content(
            "laptops", {"post_title": "Laptop Buying Guide 2026",
                        "article_html": "<p>x</p>"},
            all_categories=["laptops"],
        ) == "reviews/laptops/index.html"


def test_fresh_payload_with_empty_products_is_refused_without_opt_in():
    """The daemon's ContentPipeline payload carries a ``products`` key.

    It did not pass ``require_products=True``, so a failed research run (empty
    products) still shipped an imageless page whose card fell back to tv.jpg.
    Any payload that declares products must carry at least one; the state
    redeploy path omits the key entirely and keeps working.
    """
    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    assert sd.deploy_content(
        "tv",
        {"post_title": "2026 TV Buying Guide", "article_html": "<p>guide</p>",
         "products": []},
        all_categories=["tv"],
    ) == ""
    deployer.deploy_html.assert_not_called()


def test_overlay_without_product_image_is_skipped(monkeypatch):
    """A fresh product-less article must not become a hub card with generic art.

    _reviews() overlays _last_content unconditionally. When the article ships
    with no products, _overlay_review() returns image="", so review_card()
    substitutes assets/hero/<niche>.jpg -- the "random TV image" that appeared
    on the Samsung M70H card on /tv/ and the homepage. scan_published_reviews()
    and the state-post path both gate on products; the overlay path must too.
    """
    monkeypatch.setattr("src.deployment.scan_published_reviews", lambda *a, **k: [])

    sd = SiteDeployer(_deployer(), None)
    sd._last_content = {
        "post_title": "First-Time Buyer's Guide: Samsung 65-inch M70H Mini-LED 4K TV",
        "intro": "<p>Been burned by a bad TV purchase? You're not alone.</p>",
        "meta_description": "",
        "article_html": "<p>This guide shows why the Samsung M70H eliminates that risk.</p>",
        "products": [],
    }
    sd._last_niche = "tv"

    out = sd._reviews(["tv"], [])
    assert out == [], "product-less overlay must not render a card with generic hero art"


def test_overlay_never_blanks_out_a_published_snippet(monkeypatch, tmp_path):
    """The newest article must not lose its description to the overlay.

    A freshly generated article whose intro and meta description are both
    unusable (here: an opening question, which the cleaner rejects) yields an
    empty overlay snippet. The published page already had good copy, so the
    overlay has to defer to it -- otherwise every cycle shipped the newest
    review as a card with no snippet at all.
    """
    import abvorn.agents.orchestrator as orch

    page = tmp_path / "reviews" / "tv" / "guide.html"
    page.parent.mkdir(parents=True)
    page.write_text(
        '<html><body><p>The LG C3 leads the category on panel brightness. '
        'It wins on HDR tone mapping.</p></body></html>',
        encoding="utf-8",
    )
    scanned = [{
        "slug": "tv",
        "title": "2026 TV Buying Guide",
        "rel": "/reviews/tv/guide.html",
        "snippet": "The LG C3 leads the category on panel brightness.",
        "image": "", "score": 8.0, "label": "Great", "breakdown": {},
        "product_name": "LG C3", "updated": "2026-10-01",
    }]
    monkeypatch.setattr(orch, "scan_published_reviews", lambda *a, **k: scanned,
                        raising=False)
    monkeypatch.setattr("src.deployment.scan_published_reviews",
                        lambda *a, **k: scanned)

    deployer = _deployer()
    sd = SiteDeployer(deployer, None)
    sd._last_content = {
        "post_title": "2026 TV Buying Guide",
        "intro": "<p>Looking for the best TV in 2026?</p>",
        "meta_description": "",
        "article_html": "<p>Looking for the best TV in 2026?</p>",
        # Product-ful so the overlay path is exercised; a product-less overlay
        # is now skipped outright by test_overlay_without_product_image_is_skipped.
        "products": [{"name": "LG C3", "image": "https://example.com/lg-c3.jpg"}],
    }
    sd._last_niche = "tv"

    out = sd._reviews(["tv"], [])
    assert len(out) == 1
    assert out[0]["snippet"].strip(), "overlay blanked the published snippet"
    assert out[0]["snippet"] == scanned[0]["snippet"]


def test_state_post_merges_into_scanned_card_instead_of_duplicating(monkeypatch):
    """A state row must not become a second, copyless card for a page the
    scanner already found.

    State titles drift from the page's own <h1>, so the (slug, title) key missed
    and the row was appended with snippet="". Because niche pages sort by date,
    those duplicates landed at the top of the page: live /tv/ rendered 4 of 10
    cards with no description while every one of those articles had good copy
    in the scan.
    """
    import abvorn.agents.orchestrator as orch

    scanned = [{
        "slug": "tv",
        "name": "Tv",
        "title": "2026 TV Buying Guide: Insignia vs LG \u2013 Which Fits Your Room?",
        "updated": "2026-10-05",
        "rel": "/reviews/tv/insignia-vs-lg.html",
        "snippet": "Choosing the right TV in 2026 hinges on screen size and budget.",
        "image": "", "score": None, "breakdown": {}, "label": "",
        "product_name": "",
    }]
    monkeypatch.setattr("src.deployment.scan_published_reviews",
                        lambda *a, **k: scanned)

    class Deployer:
        def file_exists(self, rel):
            return rel.lstrip("/") == "reviews/tv/insignia-vs-lg.html"

    sd = SiteDeployer(Deployer(), None)
    # Same page, different title string, plus the metadata only state has.
    posts = [{"niche_slug": "tv",
              "title": "2026 TV Buying Guide: Insignia vs LG - Which Fits Your Room",
              "filename": "insignia-vs-lg.html",
              "quality_score": 9.2,
              "image": "https://example.com/p.jpg",
              "product_name": "Insignia 50 inch",
              "created_at": "2026-10-05T10:00:00"}]

    out = sd._reviews(["tv"], posts)
    assert len(out) == 1, "state row duplicated an already-scanned page"
    assert out[0]["snippet"].strip(), "merged card lost its copy"
    assert out[0]["score"] == 9.2
    assert out[0]["image"] == "https://example.com/p.jpg"
    assert out[0]["product_name"] == "Insignia 50 inch"


def test_two_state_posts_for_one_page_produce_one_card(monkeypatch):
    """Two state rows sharing a filename must render one homepage card.

    Posts #351/#356 both point at insignia-55-inch-...html but carry different
    titles, so the (slug, title) dedup missed them and the Computing & Monitors
    rail showed the same blue fallback twice. The page path is the card's
    identity; a second row for it may only enrich the existing card.
    """
    monkeypatch.setattr("src.deployment.scan_published_reviews", lambda *a, **k: [])

    class Deployer:
        def file_exists(self, rel):
            return True

        def read_file(self, rel):
            return _published_article_html()

    sd = SiteDeployer(Deployer(), None)
    posts = [
        {"niche_slug": "tv", "title": "Insignia 55 F50 Smart TV Buyer Guide",
         "filename": "insignia-55.html", "created_at": "2026-11-16T07:37:55",
         "image": ""},
        {"niche_slug": "tv", "title": "Insignia 55-inch F50 First-Time Buyer Guide",
         "filename": "insignia-55.html", "created_at": "2026-11-17T07:37:55",
         "image": "https://example.com/insignia.jpg"},
    ]

    out = sd._reviews(["tv"], posts)

    assert len(out) == 1, "duplicate state rows minted two cards for one page"
    assert out[0]["rel"] == "/reviews/tv/insignia-55.html"
    assert out[0]["image"] == "https://example.com/insignia.jpg"


def test_state_post_snippet_is_read_from_remote_article(monkeypatch):
    """A state-only review card must carry real copy from its published page.

    The daemon pushes HTML straight to GitHub, so docs/ on the VPS lags behind.
    When a state post points at a remote page that is not in the local scan,
    _reviews() used to append it with snippet="" -- and review_card() then
    rendered a name-only tile on the live homepage and hub.
    """
    monkeypatch.setattr("src.deployment.scan_published_reviews", lambda *a, **k: [])

    article = (
        '<html><head><meta name="description" '
        'content="Compare the Insignia 55-inch F50 and LG 55-inch smart TVs on '
        'HDR brightness, gaming latency, and value for money."></head>'
        '<body><h1>Insignia 55 F50 Smart TV Review</h1>'
        '<a href="https://www.amazon.com/dp/B000000001?tag=viraltestco-20">Buy</a>'
        '<div class="warm-product-card__media"><img '
        'src="https://m.media-amazon.com/images/I/71TEST._AC_SL1500_.jpg"></div>'
        '<p>We measured input lag and peak brightness in a bright living room. '
        'The F50 holds its price well for budget buyers.</p></body></html>'
    )

    class Deployer:
        def __init__(self):
            self.read = []

        def file_exists(self, rel):
            return True

        def read_file(self, rel):
            self.read.append(rel)
            return article

    deployer = Deployer()
    sd = SiteDeployer(deployer, None)
    posts = [{
        "niche_slug": "tv",
        "title": "Insignia 55 F50 Smart TV Buyer Guide",
        "filename": "insignia-55.html",
        "image": "https://m.media-amazon.com/images/I/71TEST._AC_SL1500_.jpg",
        "created_at": "2026-12-26T07:37:55",
    }]

    out = sd._reviews(["tv"], posts)
    assert len(out) == 1
    assert deployer.read == ["reviews/tv/insignia-55.html"]
    assert out[0]["snippet"].strip(), "card has no snippet"
    assert "Insignia" in out[0]["snippet"]
    from src.deployment import review_card
    html = review_card(out[0], "Computing & Monitors", "https://abvorn.com")
    assert '<p class="review-card__snippet">' in html


def test_reviews_drops_local_pages_missing_from_remote_tree(tmp_path):
    """Local docs/ never updates when daemon deploys via GitHub API. A page
    still on local disk but deleted on the remote published tree must not
    reappear as a homepage/hub card; API errors must fail open (keep card)."""
    real_img = "https://m.media-amazon.com/images/I/81TESTIMAGE._AC_SL1500_.jpg"
    docs = tmp_path / "docs"
    d = docs / "reviews" / "tv"
    d.mkdir(parents=True)
    for name, title in [("gone.html", "Deleted Remote TV Review"), ("kept.html", "Still Live TV Review")]:
        (d / name).write_text(
            f'<html><head><meta name="description" content="Measured picture quality, input lag, and HDR performance compared across rivals."></head>'
            f'<body><h1>{title}</h1><img src="{real_img}">'
            f'<a href="https://www.amazon.com/dp/B0TEST1234">Buy</a></body></html>',
            encoding="utf-8",
        )

    class PartialRemote:
        def file_exists(self, rel):
            return rel.lstrip("/") == "reviews/tv/kept.html"

        def read_file(self, rel):
            return ""

    sd = SiteDeployer(PartialRemote(), None, docs_dir=str(docs))
    reviews = sd._reviews(["tv"], [])
    titles = [r["title"] for r in reviews]
    assert "Still Live TV Review" in titles
    assert "Deleted Remote TV Review" not in titles

    class DownRemote(PartialRemote):
        def file_exists(self, rel):
            raise RuntimeError("github api unavailable")

    sd_down = SiteDeployer(DownRemote(), None, docs_dir=str(docs))
    titles_down = [r["title"] for r in sd_down._reviews(["tv"], [])]
    assert "Deleted Remote TV Review" in titles_down


def test_reviews_prefers_remote_html_over_stale_local_page(tmp_path):
    """When local docs/ holds a stale stub and the live remote page has the real
    product and copy, _reviews() must judge and describe the remote page."""
    real_img = "https://m.media-amazon.com/images/I/81TESTIMAGE._AC_SL1500_.jpg"
    docs = tmp_path / "docs"
    d = docs / "reviews" / "tv"
    d.mkdir(parents=True)
    (d / "item.html").write_text(
        "<html><body><h1>Stale Stub</h1><p>Coming soon</p></body></html>",
        encoding="utf-8",
    )
    remote_html = (
        '<html><head><meta name="description" content="Fresh remote verdict on OLED contrast, input lag, and HDMI 2.1 gaming."></head>'
        f'<body><h1>Live Item Review</h1><aside class="hero-pick"><img src="{real_img}"></aside>'
        '<a href="https://www.amazon.com/dp/B0TEST1234">Buy</a></body></html>'
    )

    class RemoteDeployer:
        def file_exists(self, rel):
            return rel.lstrip("/") == "reviews/tv/item.html"

        def read_file(self, rel):
            return remote_html if rel.lstrip("/") == "reviews/tv/item.html" else ""

    sd = SiteDeployer(RemoteDeployer(), None, docs_dir=str(docs))
    posts = [{
        "niche_slug": "tv", "title": "Live Item Review", "filename": "item.html",
        "quality_score": 8.7, "image": real_img, "created_at": "2026-12-01T00:00:00",
    }]
    reviews = sd._reviews(["tv"], posts)
    match = [r for r in reviews if r.get("rel") == "/reviews/tv/item.html" or r["title"] == "Live Item Review"]
    assert match, f"expected live remote review card to be present, got {reviews}"
    assert "Fresh remote verdict" in (match[0].get("snippet") or "")
