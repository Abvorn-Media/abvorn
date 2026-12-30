"""Unit tests for the shared Apps Script endpoint used by reaction JS."""
import pytest

import run_cycle
from src.deployment import (
    LIVE_APPS_SCRIPT_URL as LIVE,
    RETIRED_APPS_SCRIPT_URLS,
    build_categories_hub_page,
    build_category_listing_page,
    build_homepage,
    build_reviews_hub_page,
    reaction_endpoint,
)

RETIRED = next(iter(RETIRED_APPS_SCRIPT_URLS))


def _assignment(html):
    import re
    m = re.search(r'const APPS_SCRIPT_URL\s*=\s*"([^"]*)"', html)
    assert m is not None, "page must declare const APPS_SCRIPT_URL"
    return m.group(1)


def test_live_constant_matches_expected_deployment():
    assert LIVE == (
        "https://script.google.com/macros/s/"
        "AKfycbz5ig_KUJojrqoVK6M6vqx8IQHr6VnlOWf_FozrwkhB_5I9UVbCrvX3Wkrj7gUki4BB_g/exec"
    )


def test_empty_endpoint_falls_back_to_live_deployment():
    assert reaction_endpoint("") == LIVE


def test_whitespace_endpoint_falls_back_to_live_deployment():
    assert reaction_endpoint("   ") == LIVE


@pytest.mark.parametrize("value", ["__APPS_SCRIPT_URL__", "  __APPS_SCRIPT_URL__  "])
def test_placeholder_endpoint_falls_back_to_live_deployment(value):
    assert reaction_endpoint(value) == LIVE


def test_retired_endpoint_falls_back_to_live_deployment():
    assert reaction_endpoint(RETIRED) == LIVE


def test_live_endpoint_is_preserved():
    assert reaction_endpoint(LIVE) == LIVE


def test_other_explicit_endpoint_is_preserved():
    assert reaction_endpoint("https://example.invalid/apps-script") == (
        "https://example.invalid/apps-script"
    )


@pytest.mark.parametrize("form_url", ["", RETIRED, "__APPS_SCRIPT_URL__"])
def test_build_homepage_normalizes_form_url(form_url, monkeypatch):
    monkeypatch.delenv("APPS_SCRIPT_URL", raising=False)
    html = build_homepage(
        {"niches": [{"slug": "tv", "name": "TV"}]},
        form_url=form_url,
        reviews=[],
    )
    assert _assignment(html) == LIVE
    assert RETIRED not in html


def test_build_homepage_default_form_url_ignores_empty_or_retired_env(monkeypatch):
    for env_val in ("", RETIRED):
        monkeypatch.setenv("APPS_SCRIPT_URL", env_val)
        html = build_homepage(
            {"niches": [{"slug": "tv", "name": "TV"}]},
            reviews=[],
        )
        assert _assignment(html) == LIVE


@pytest.mark.parametrize("env_val", ["", RETIRED])
def test_hub_and_listing_builders_embed_live_endpoint(env_val, monkeypatch):
    monkeypatch.setenv("APPS_SCRIPT_URL", env_val)
    pages = [
        build_reviews_hub_page([], ["tv"]),
        build_categories_hub_page([], ["tv"]),
        build_category_listing_page("TV", "tv", [], ["tv"]),
        run_cycle.build_category_page("tv", "TV", [], ["tv"]),
    ]
    for html in pages:
        assert _assignment(html) == LIVE
        assert RETIRED not in html


@pytest.mark.parametrize("form_url", ["", RETIRED])
def test_article_page_embeds_live_endpoint(form_url):
    html = run_cycle.build_article_page(
        "webcams", "Webcams", "Test", "<p>Body</p>", "Intro", "Test", "Meta",
        [], products=[], form_url=form_url,
    )
    assert _assignment(html) == LIVE
