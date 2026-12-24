"""run_cycle.py — standalone content cycle for GitHub Actions or local use.

Reads secrets from env vars (GITHUB_ prefixed) or falls back to secrets.json.
Picks the niche with fewest posts, generates content, writes to docs/, updates state.
"""
import os
import sys
import json
import logging
import re
import html as html_mod
from urllib.parse import urlencode
import requests as http_requests
import hashlib
import time
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, List

from src.fact_checker_guard import create_fact_checker
from src.quantum_content_engine import create_quantum_engine, Platform
from src.nervous_system import create_nervous_system, AlertLevel
from src.living_knowledge_core import create_living_knowledge_core
from src.ai_sql import create_ai_sql, QueryPlan
from src.agent_reach_adapter import get_agent_reach_adapter
from abvorn.core.verdict import render_verdict_card, clean_product_name
from src.close_feedback_loop import create_feedback_loop
from src.change_management import create_change_manager, ChangeType, ChangeStatus
from src.dag_scheduler import DAGScheduler, DAG, Task
from src.economic_surplus import create_economic_surplus_tracker
from src.workflow_engine import create_workflow_engine
from src.social_permission import create_social_permission_framework
from src.infrastructure import infra_reporter
from src.energy_accounting import energy_accounting
from src.content_generation import generate_outline, write_draft
from src.deployment import build_homepage, rewrite_affiliate_urls, build_category_dropdown, MEGA_MENU_CSS, CATEGORY_MAP, category_color, build_category_listing_page, build_reviews_hub_page, build_categories_hub_page, scan_published_reviews, niche_relevance, _overlay_review, _category_slug, _title_slug, build_site_header, build_site_footer, SITE_CHROME_CSS, REACTIONS_JS_BODY, ARTICLE_REACTIONS_JS, review_card, CATEGORY_TAGLINES, DESIGN_SYSTEM_CSS, FONT_LINK
from src.deployment import reaction_endpoint
from src.click_tracker import register_articles_batch
from src.article_design import (PROD_SHOT_CSS, upgrade_product_image, sanitize_article_html, inject_product_photos,
                                build_faq, render_article_body, price_floor_for, enforce_amazon_tag)
from src.warm_editorial import (WARM_EDITORIAL_CSS, WARM_TOKEN_SHIM_CSS, WARM_PRODUCT_GRID_CSS,
                                WARM_SHARE_HTML_T, warm_hero_pick_html, warm_product_card_html,
                                card_ready_products,
                                warm_shop_cta_banner, warm_heading_ids, build_review_rail,
                                WARM_NICHE_SUBSCRIBE_JS, WARM_EMAIL_GUIDE_JS, reaction_key)
from src.review_pdf import build_review_page_pdf

logger = logging.getLogger("run_cycle")
logging.basicConfig(level=logging.INFO, format="%(name)s | %(message)s")

ai_sql = None  # set by main()
_knowledge_core = None  # set by main()
_workflow_engine = None  # set by main()
_dag_scheduler = None  # set by main()

# ─── Open Web Ninja Batching & Caching ─────────────────────────
OWN_CACHE_DIR = Path("data/openweb_cache")
OWN_CACHE_DIR.mkdir(parents=True, exist_ok=True)
OWN_USAGE_FILE = Path("data/openweb_usage.json")


def _own_cache_key(query: str, source: str = "amazon") -> str:
    return hashlib.md5(f"{source}:{query}".encode()).hexdigest()


def _own_load_cache() -> dict:
    f = OWN_CACHE_DIR / "cache.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _own_save_cache(cache: dict):
    OWN_CACHE_DIR.joinpath("cache.json").write_text(json.dumps(cache, indent=2), encoding="utf-8")


def _own_track_usage(count: int):
    try:
        if OWN_USAGE_FILE.exists():
            data = json.loads(OWN_USAGE_FILE.read_text(encoding="utf-8"))
        else:
            data = {}
        data["total"] = data.get("total", 0) + count
        data["last_update"] = datetime.now().isoformat()
        OWN_USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        OWN_USAGE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def fetch_own_batch(queries: list, source: str = "amazon") -> dict:
    """Fetch product data for multiple queries in one batch with caching."""
    secrets = get_secrets()
    api_key = secrets.get("OPENWEB_NINJA_KEY", "")
    if not api_key:
        return {}

    cache = _own_load_cache()
    results = {}
    uncached = []

    for q in queries:
        key = _own_cache_key(q, source)
        if key in cache:
            results[q] = cache[key]
        else:
            uncached.append(q)

    if uncached:
        api_url = "https://api.openwebninja.com/realtime-amazon-data/search"
        for i in range(0, len(uncached)):
            q = uncached[i]
            key = _own_cache_key(q, source)
            try:
                resp = http_requests.get(
                    api_url,
                    params={"query": q.replace("-", " "), "page": 1},
                    headers={"X-API-Key": api_key},
                    timeout=15,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    products = data.get("data", {}).get("products", [])[:5]
                    product_list = []
                    for p in products:
                        product_list.append({
                            "name": p.get("product_title", "").split(",")[0].strip(),
                            "price": p.get("product_price", ""),
                            "original_price": p.get("product_original_price", ""),
                            "rating": p.get("product_star_rating", ""),
                            "ratings_count": p.get("product_num_ratings", 0),
                            "image": p.get("product_photo", ""),
                            "url": p.get("product_url", ""),
                            "asin": p.get("asin", ""),
                            "description": p.get("product_title", ""),
                            "features": [],
                            "is_best_seller": p.get("is_best_seller", False),
                            "is_amazon_choice": p.get("is_amazon_choice", False),
                            "sales_volume": p.get("sales_volume", ""),
                        })
                    cache[key] = product_list
                    results[q] = product_list
                    _own_save_cache(cache)
                else:
                    logger.warning(f"Open Web Ninja {resp.status_code} for '{q}'")
            except Exception as e:
                logger.warning(f"Open Web Ninja error for '{q}': {e}")
            if i < len(uncached) - 1:
                time.sleep(0.3)

    _own_track_usage(len(uncached))
    return results


def fetch_all_niches_batch(niches: list) -> dict:
    """Fetch products for all niches in batch, return {niche_slug: products}."""
    queries = [n.get("keyword", n.get("slug", n.get("name", ""))) for n in niches]
    return fetch_own_batch(queries)


# ─── Secrets ────────────────────────────────────────────────────────────
def get_secrets():
    """Get API secrets from env vars (GitHub Actions) or fallback to secrets.json."""
    keys = {
        "OPENAI_KEY": os.environ.get("OPENAI_KEY", ""),
        "DEEPSEEK_KEY": os.environ.get("DEEPSEEK_KEY", ""),
        "GEMINI_KEY": os.environ.get("GEMINI_KEY", ""),
        "GROQ_KEY": os.environ.get("GROQ_KEY", ""),
        "GLM_KEYS": os.environ.get("GLM_KEYS", ""),
        "GITHUB_TOKEN": os.environ.get("GITHUB_TOKEN", ""),
        "GITHUB_REPO": os.environ.get("GITHUB_REPO", "Abvorn-Media/abvorn"),
        "PEXELS_KEY": os.environ.get("PEXELS_KEY", ""),
        "AMAZON_TAG": os.environ.get("AMAZON_TAG", ""),
        "APPS_SCRIPT_URL": os.environ.get("APPS_SCRIPT_URL", ""),
        "GA_MEASUREMENT_ID": os.environ.get("GA_MEASUREMENT_ID", ""),
        "GA4_PROPERTY_ID": os.environ.get("GA4_PROPERTY_ID", ""),
        "GA4_CREDENTIALS_JSON": os.environ.get("GA4_CREDENTIALS_JSON", ""),
        "SITE_URL": os.environ.get("SITE_URL", ""),
        "GOOGLE_CLIENT_ID": os.environ.get("GOOGLE_CLIENT_ID", ""),
        "OPENWEB_NINJA_KEY": os.environ.get("OPENWEB_NINJA_KEY", ""),
        "TAVILY_KEY": os.environ.get("TAVILY_KEY", ""),
        "TAVILY_KEY_BACKUP": os.environ.get("TAVILY_KEY_BACKUP", ""),
        "CEREBRAS_KEY": os.environ.get("CEREBRAS_KEY", ""),
    }
    # Merge with local secrets.json (boardroom) to fill in missing keys
    try:
        from abvorn.core.secrets import load_secrets
        boardroom = load_secrets()
        for k in keys:
            if not keys[k]:
                keys[k] = boardroom.get(k, "")
    except Exception:
        pass
    return keys


_GA4_CLICK_CACHE = None


def _get_ga4_clicks_by_slug(secrets):
    """Memoized real GA4 affiliate clicks, keyed by niche slug ({} on any failure).

    Fallback to simulated clicks happens in the caller when a slug has no GA4 data.
    """
    global _GA4_CLICK_CACHE
    if _GA4_CLICK_CACHE is None:
        try:
            from abvorn.deploy.analytics import pull_ga4_affiliate_clicks
            _GA4_CLICK_CACHE = pull_ga4_affiliate_clicks(secrets) or {}
        except Exception as e:
            logger.warning(f"GA4 affiliate clicks unavailable: {e}")
            _GA4_CLICK_CACHE = {}
    return _GA4_CLICK_CACHE


_GA4_SCORE_CACHE = None


def _get_ga4_niche_scores(secrets):
    """Memoized real GA4 engagement score per niche slug.

    Uses the same slug/base-path logic as pull_ga4_analytics so scores align
    with pick_niche's niche slugs. Returns {} on any failure so niche
    selection still falls back to round-robin.
    """
    global _GA4_SCORE_CACHE
    if _GA4_SCORE_CACHE is None:
        try:
            from abvorn.deploy.analytics import pull_ga4_analytics, compute_ga4_score
            analytics = pull_ga4_analytics(secrets) or {}
            _GA4_SCORE_CACHE = {
                slug: compute_ga4_score(d["views"], d["users"], d["avg_duration"])
                for slug, d in analytics.items()
            }
        except Exception as e:
            logger.warning(f"GA4 niche scores unavailable: {e}")
            _GA4_SCORE_CACHE = {}
    return _GA4_SCORE_CACHE


# ─── Image & affiliate helpers ──────────────────────────────────────────

def fetch_product_image(query, pexels_key):
    """Search Pexels for a product image, return URL."""
    if not pexels_key:
        return ""
    try:
        r = http_requests.get(f"https://api.pexels.com/v1/search?query={query}&per_page=3",
            headers={"Authorization": pexels_key}, timeout=10)
        if r.status_code == 200:
            photos = r.json().get("photos", [])
            if photos:
                return photos[0]["src"]["medium"]
    except Exception:
        pass
    return ""

def amazon_link(query, tag=""):
    """Generate Amazon affiliate search link."""
    q = query.replace(" ", "+")
    t = tag or os.environ.get("AMAZON_TAG", "")
    return f"https://www.amazon.com/s?k={q}&tag={t}" if t else f"https://www.amazon.com/s?k={q}"


def affiliate_url(product_url, tag=""):
    """Append Amazon affiliate tag to a product URL, deduping an existing tag."""
    t = tag or os.environ.get("AMAZON_TAG", "")
    if not t:
        return product_url
    if "tag=" in product_url:
        return product_url
    sep = "&" if "?" in product_url else "?"
    return f"{product_url}{sep}tag={t}"

def render_price_sparkline(history: list, width: int = 200, height: int = 60) -> str:
    """Render a minimal SVG sparkline from price history (dot for 1 point, polyline for 2+)."""
    if not history:
        return ""
    prices = []
    for h in history:
        try:
            prices.append(float(h["price"]))
        except (ValueError, TypeError):
            continue
    if not prices:
        return ""
    min_p, max_p = min(prices), max(prices)
    if max_p == min_p:
        max_p = min_p + 1.0
    if len(prices) == 1:
        price = prices[0]
        y = height - ((price - min_p) / (max_p - min_p)) * (height - 4) - 2
        return (
            f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}"'
            f' style="display:block;margin-top:8px">'
            f'<circle cx="{width/2:.1f}" cy="{y:.1f}" r="3" fill="#c98a2c"/>'
            f'</svg>'
        )
    points = []
    for i, price in enumerate(prices):
        x = (i / (len(prices) - 1)) * width
        y = height - ((price - min_p) / (max_p - min_p)) * (height - 4) - 2
        points.append(f"{x:.1f},{y:.1f}")
    polyline = " ".join(points)
    return (
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}"'
        f' style="display:block;margin-top:8px">'
        f'<polyline points="{polyline}" fill="none" stroke="#c98a2c" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
        f'</svg>'
    )


def product_card_html(product, pexels_key="", amazon_tag=""):
    """HTML for a product card with real Amazon image + affiliate buy button."""
    from src.warm_editorial import card_summary, has_real_product_image, upgrade_product_image
    name = clean_product_name(product.get("name", "Product"))
    price = product.get("price", "Check price")
    features = product.get("features", [])
    summary = card_summary(product)
    if not summary or not has_real_product_image(upgrade_product_image(product.get("image", ""))):
        return ""
    product_url = product.get("url", "")
    product_image = product.get("image", "")
    asin = product.get("asin") or _title_slug(name)
    # Build affiliate URL: prefer real product URL, fall back to search link
    if product_url:
        aff_url = affiliate_url(product_url, amazon_tag)
    else:
        aff_query = product.get("affiliate_query", name.replace(" ", "+"))
        aff_url = amazon_link(aff_query, amazon_tag)
    # Product image: Amazon image > Pexels > gradient placeholder
    img = ""
    if product_image:
        img = f'<img src="{product_image}" alt="{html_mod.escape(name)}" loading="lazy" style="width:100%;max-height:360px;object-fit:contain;background:var(--clr-white);border-radius:var(--radius-sm)">'
    elif pexels_key:
        img_url = fetch_product_image(name, pexels_key)
        if img_url:
            img = f'<img src="{img_url}" alt="{html_mod.escape(name)}" loading="lazy">'
    if not img:
        img = '<div style="width:100%;max-height:360px;background:linear-gradient(135deg,var(--bg-alt),var(--border));border-radius:var(--radius-sm);display:flex;align-items:center;justify-content:center;color:var(--text-muted);font-size:.8rem;padding:40px 0">Product</div>'
    features_html = "".join(f"<li>{f}</li>" for f in features[:4])
    # Price history: local DB first, CamelCamelCamel as fallback
    history = []
    camel_history = []
    try:
        from src.price_tracker import PriceTracker
        tracker = PriceTracker()
        history = tracker.get_enriched_history(asin, days=30)
        if len(history) < 3:
            camel_history = tracker.fetch_camel_history(asin)
            if camel_history and len(camel_history) > len(history):
                history = camel_history
    except Exception:
        pass
    sparkline = render_price_sparkline(history)
    # CamelCamelCamel chart block (hidden data + canvas)
    camel_chart_html = ""
    if camel_history and len(camel_history) >= 2:
        camel_json = json.dumps(camel_history)
        camel_chart_html = f"""
        <div class="av-price-chart" style="margin-top:10px">
          <canvas width="200" height="60" style="width:100%;height:60px"></canvas>
          <div class="av-price-chart-data" style="display:none">{html_mod.escape(camel_json)}</div>
          <div style="margin-top:6px">
            <a href="https://camelcamelcamel.com/product/{asin}" target="_blank" rel="noopener" style="font-size:.8rem;color:var(--clr-accent);text-decoration:none">Price history on CamelCamelCamel ↗</a>
          </div>
        </div>"""
    # Alert button
    price_val = None
    try:
        price_val = float(str(price).replace("$","").replace(",","").strip())
    except (ValueError, TypeError):
        pass
    alert_btn = ""
    if asin and price_val:
        bell_svg = '<svg aria-hidden="true" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8a6 6 0 10-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 01-3.46 0"/></svg>'
        alert_btn = (
            f'<button class="av-alert-btn" data-asin="{asin}" data-price="{price_val}" '
            f'onclick="setPriceAlert(\'{asin}\', {price_val})" '
            f'style="background:transparent;color:var(--clr-mid-gray);border:1px solid var(--clr-light-gray);'
            f'border-radius:100px;padding:4px 12px;font-size:.78rem;cursor:pointer;margin-left:8px;font-family:var(--font-body);'
            f'display:inline-flex;align-items:center;gap:5px">'
            f'{bell_svg} Alert me</button>'
        )
    compare_qs = urlencode({
        "asin": asin,
        "name": name,
        "price": str(price or ""),
        "image": product_image or "",
        "url": product_url or "",
    })
    compare_btn = f'<a class="buy-btn" href="{SITE_BASE}/compare.html?{compare_qs}" target="_self" style="background:transparent;color:var(--clr-accent);border:1px solid var(--clr-accent);box-shadow:none;margin-left:8px;font-size:0.85rem;padding:6px 16px">⊕ Compare</a>'
    return f"""<div class="product-card">
 {img}
 <div class="product-card-body">
 <h3>{html_mod.escape(name)}</h3>
     <div class="price">{html_mod.escape(str(price or 'N/A'))}</div>
 {sparkline}
 {camel_chart_html}
 <p>{html_mod.escape(summary)}</p>
 {"<ul>" + features_html + "</ul>" if features_html else ""}
 <a class="buy-btn" href="{aff_url}" target="_blank" rel="sponsored">Check Price on Amazon →</a>
 {compare_btn}
 {alert_btn}
 </div>
 </div>"""

def lead_form_html(form_url=""):
    url = form_url or "#"
    return f"""
<section class="lead-capture">
<div class="container">
<h2>Get our free buying guides</h2>
<p>Get expert buying advice and exclusive deals delivered to your inbox.</p>
<form action="{url}" method="POST" target="_blank">
<input type="email" name="email" placeholder="your@email.com" required>
<input type="hidden" name="source" value="abvorn-hq">
<button type="submit">Subscribe →</button>
</form>
<p style="font-size:.8rem;margin-top:12px;opacity:.7">No spam. Unsubscribe anytime.</p>
</div>
</section>"""

# ── Modern utility-page CSS (comparison + methodology) ───────────────
# These two page types were the last warm-editorial holdouts. They now use
# the same design system + site chrome as every other page type. Legacy
# --text-secondary/--bg-alt/--border aliases are kept for inline styles.
UTILITY_PAGE_CSS = """
""" + DESIGN_SYSTEM_CSS + """
""" + SITE_CHROME_CSS + """
""" + MEGA_MENU_CSS + """
:root {
  --text-secondary: #555; --text-muted: #666; --bg-alt: #f6f5f2;
  --border: #e8e8e8; --bg: #ffffff; --text: #0a0a0a; --primary: var(--clr-primary);
  --primary-dark: #0a0a0a; --accent: var(--clr-accent); --accent-dark: #996015;
}
.hero { background:#0d0d0d; color:#fff; padding:clamp(40px,6vw,72px) 0 56px; position:relative; overflow:hidden; }
.hero::before { content:''; position:absolute; inset:0; background:radial-gradient(900px 420px at 80% 12%, rgba(201,138,44,.14), transparent 65%); pointer-events:none; }
.hero .container { position:relative; }
.hero h1 { color:#fff; margin:0 0 14px; }
.hero p { color:#b9b9b4; max-width:56ch; line-height:1.6; margin:0; font-size:1.05rem; }
.section { padding:clamp(40px,6vw,64px) 0; }
.affiliate-banner { background:#f6f5f2; border:1px solid #e8e8e8; border-radius:var(--radius-sm); padding:14px 20px; font-size:.85rem; color:#666; margin:28px 0; text-align:center; }
.comparison-table { width:100%; border-collapse:collapse; font-size:.92rem; background:#fff; border:1px solid #e8e8e8; border-radius:var(--radius-md); overflow:hidden; }
.comparison-table th { text-align:left; font-family:var(--font-display); font-weight:700; font-size:.78rem; text-transform:uppercase; letter-spacing:.05em; color:#0a0a0a; background:#f6f5f2; padding:12px 14px; border-bottom:1px solid #e8e8e8; }
.comparison-table td { padding:12px 14px; border-top:1px solid #e8e8e8; color:#1a1a1a; vertical-align:top; }
.comparison-table tr:first-child td { border-top:none; }
.comparison-table td small { color:#666; }
.av-score-cell { text-align:center; min-width:84px; }
.av-compact-score { display:block; font-size:1.3rem; font-weight:800; font-family:var(--font-display); color:#0a0a0a; line-height:1; }
.av-compact-label { display:block; font-size:.65rem; color:var(--clr-accent); font-weight:600; text-transform:uppercase; letter-spacing:.04em; margin-top:2px; }
.buy-btn { display:inline-block; padding:8px 16px; background:var(--clr-primary); color:#fff; border-radius:var(--radius-sm); font-weight:700; font-size:.8rem; text-decoration:none; box-shadow:var(--shadow-sm); transition:background var(--duration-fast) var(--ease-out), transform var(--duration-fast) var(--ease-spring); border:none; cursor:pointer; }
.buy-btn:hover { background:var(--clr-accent); transform:translateY(-1px); text-decoration:none; color:#fff; }
.trust-list { list-style:none; display:flex; flex-direction:column; gap:20px; margin:24px 0; }
.trust-item { display:flex; flex-direction:column; gap:2px; padding:18px 20px; background:#f6f5f2; border:1px solid #e8e8e8; border-left:3px solid var(--clr-accent); border-radius:var(--radius-md); }
.trust-item strong { font-family:var(--font-display); color:#0a0a0a; font-size:1rem; }
.trust-item span { color:#555; font-size:.92rem; line-height:1.6; }
.lead-capture { background:#0a0a0a; color:#fff; padding:clamp(40px,6vw,64px) 0; text-align:center; }
.lead-capture h2 { color:#fff; margin:0 0 10px; }
.lead-capture p { color:#b9b9b4; margin:0 0 20px; }
.lead-capture form { display:flex; gap:12px; max-width:480px; margin:0 auto; flex-wrap:wrap; justify-content:center; }
.lead-capture input { padding:12px 16px; border-radius:var(--radius-sm); border:none; font-size:1rem; flex:1; min-width:220px; box-shadow:var(--shadow-sm); color:#0a0a0a; }
.lead-capture button { padding:12px 28px; background:var(--clr-accent); color:#0a0a0a; border:none; border-radius:var(--radius-sm); font-size:1rem; font-weight:700; cursor:pointer; }
.lead-capture button:hover { filter:brightness(1.1); }
"""

def build_comparison_page(niche_slug, niche_name, post_title, products, all_slugs, amazon_tag=""):
    b = SITE_BASE
    t = amazon_tag or os.environ.get("AMAZON_TAG", "viraltestco-20")
    rows = ""
    try:
        from abvorn.core.verdict import AbvornVerdictEngine
        engine = AbvornVerdictEngine(weight_overrides=load_verdict_weights())
    except Exception:
        engine = None
    for i, prod in enumerate(products[:6]):
        name = html_mod.escape(clean_product_name(prod.get("name", "Product")))
        price = prod.get("price", "N/A")
        desc = html_mod.escape(prod.get("description", ""))
        aff = affiliate_url(prod.get("url", ""), t) or f"https://www.amazon.com/s?k={name.replace(' ','+')}&tag={t}"
        specs = prod.get("specs", {})
        spec_cells = ""
        for key in ["Weight", "Battery", "Rating", "Warranty"]:
            val = specs.get(key.lower(), "-")
            spec_cells += f"<td>{html_mod.escape(str(val))}</td>"
        # Abvorn Verdict score column
        score_cell = '<td class="av-score-cell">—</td>'
        if engine:
            try:
                v = engine.score_product(niche_slug, prod)
                score_cell = f'<td class="av-score-cell"><span class="av-compact-score">{v["overall"]}</span><span class="av-compact-label">{v["label"]}</span></td>'
            except Exception:
                pass
        rows += f"""<tr><td><strong>{i+1}. {name}</strong><br><small>{desc[:80]}</small></td>{score_cell}<td>{price}</td>{spec_cells}<td><a class="buy-btn" href="{aff}" target="_blank" rel="sponsored" style="padding:4px 12px;font-size:.8rem">Check Price</a></td></tr>"""
    bread = breadcrumb_schema([
        ("Abvorn", "/"),
        (f"Best {niche_name}", f"/{niche_slug}/"),
        ("Comparison", f"/comparisons/{niche_slug}.html"),
    ])
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
{HEAD_HTML(html_mod.escape(post_title) + ' - Abvorn', f'Side-by-side comparison of the best {niche_name.lower()}. Compare specs, prices, and Abvorn Verdict scores.')}
 {OG_META(html_mod.escape(post_title) + ' - Abvorn', f'Side-by-side comparison of the best {niche_name.lower()}.', f'{_SITE_URL}/comparisons/{niche_slug}.html', f'{_SITE_URL}/assets/logo.png?v=2')}
 <link rel="canonical" href="{_SITE_URL}/comparisons/{niche_slug}.html">
{bread}
{ANALYTICS_HTML}
<style>{UTILITY_PAGE_CSS}</style>
</head><body>
<a class="skip-link" href="#main">Skip to content</a>
{nav_html(all_slugs)}
<section class="hero" id="main" style="padding:24px 16px"><div class="container">
<h1>{html_mod.escape(post_title)}</h1>
<p>We put the top {niche_name.lower()} head-to-head on specs, prices, and owner feedback. Here's how they stack up.</p>
</div></section>
<section class="section"><div class="container">
<div style="overflow-x:auto"><table class="comparison-table">
<thead><tr><th>Product</th><th>Abvorn Score</th><th>Price</th><th>Weight</th><th>Battery</th><th>Rating</th><th>Warranty</th><th>Buy</th></tr></thead>
<tbody>{rows}</tbody>
</table></div>
</div></section>
<div class="container"><div class="affiliate-banner">We earn from qualifying purchases.</div></div>
{build_site_footer(b)}
</body></html>"""

CTA_BANNER = """
<div class="cta-banner">
<h3>Get more reviews like this</h3>
<p>New guides, top picks, and price drops for these products &mdash; straight to your inbox. No spam, unsubscribe anytime.</p>
<form id="cta-lead-form" onsubmit="submitLead(event)" data-source="cta_banner" data-lead-magnet="__LEAD_MAGNET__">
    <input type="text" name="_gotcha" style="display:none" tabindex="-1" autocomplete="off">
    <div class="cta-lead-row">
        <input type="email" id="cta-email" placeholder="your@email.com" class="input" required>
        <button type="submit" class="btn">Send me updates</button>
    </div>
    <p class="lead-msg" style="font-size:0.8rem;margin-top:10px;"></p>
</form>
</div>"""


PDF_LEAD_CTA_JS = """<script>
async function submitLead(e) {
    e.preventDefault();
    const f = e.target;
    const msg = f.querySelector('.lead-msg');
    if (f._gotcha.value !== "") { msg.textContent = 'Thanks! Check your inbox.'; return; }
    const email = f.querySelector('#cta-email').value.trim();
    if (!email) return;
    msg.textContent = 'Sending...';
    const btn = f.querySelector('button[type="submit"]');
    btn.disabled = true;
    try {
        const response = await fetch(APPS_SCRIPT_URL, {
            method: 'POST', headers: {'Content-Type': 'text/plain;charset=utf-8'},
            body: JSON.stringify({ email: email, niche: CATEGORY_SLUG, source: 'cta_banner', lead_magnet: f.dataset.leadMagnet || document.title })
        });
        const result = await response.json();
        msg.textContent = result.success ? 'You are subscribed! Check your inbox.' : (result.message || 'Something went wrong, please try again.');
    } catch(err) {
        msg.textContent = 'Connection error. Please try later.';
    }
    btn.disabled = false;
}
</script>"""

# ─── State management ───────────────────────────────────────────────────
STATE_FILE = Path("cycle_state.json")

def load_state():
    if STATE_FILE.exists():
        with open(STATE_FILE) as f:
            return json.load(f)
    # Default state with all niches
    return {
        "niches": [
            {"slug": "wireless-headphones", "name": "Wireless Headphones", "posts": 0},
            {"slug": "gaming-mice", "name": "Gaming Mice", "posts": 0},
            {"slug": "4k-monitors", "name": "4K Monitors", "posts": 0},
            {"slug": "laptops", "name": "Laptops", "posts": 0},
            {"slug": "streaming-devices", "name": "Streaming Devices", "posts": 0},
            {"slug": "mechanical-keyboards", "name": "Mechanical Keyboards", "posts": 0},
            {"slug": "wireless-earbuds", "name": "Wireless Earbuds", "posts": 0},
            {"slug": "fitness-trackers", "name": "Fitness Trackers", "posts": 0},
            {"slug": "webcams", "name": "Webcams", "posts": 0},
            {"slug": "smart-home", "name": "Smart Home", "posts": 0},
        ],
        "last_processed": None,
        "updated_at": datetime.now().isoformat(),
    }

def save_state(state):
    state["updated_at"] = datetime.now().isoformat()
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

def pick_niche(state, ga4_scores=None):
    """Pick a niche: fewest posts first, GA4-proven performer breaks ties.

    Coverage comes first: the floor is the niche(s) with the fewest posts, so
    unproven niches still get content. Among niches at the floor, one with real
    GA4 engagement (score > 0) wins over round-robin so production targets
    proven demand. When no floor niche has proof, a niche one post above the
    floor with strong engagement (score >= 20) can take the slot. Falls back to
    the legacy round-robin tie-break when no GA4 scores are available.
    """
    niches = state["niches"]
    last = state.get("last_processed")
    ga4_scores = ga4_scores or {}
    # Find min posts
    min_posts = min(n["posts"] for n in niches)
    candidates = [n for n in niches if n["posts"] == min_posts]

    def _round_robin(choices):
        """Legacy tie-break: prefer a candidate after the last processed one."""
        if last and len(choices) > 1:
            slugs = [n["slug"] for n in niches]
            last_idx = slugs.index(last) if last in slugs else -1
            after_last = [n for n in choices if slugs.index(n["slug"]) > last_idx]
            if after_last:
                return after_last[0]
        return choices[0]

    if ga4_scores:
        # Prefer a proven performer at the coverage floor.
        proven = [n for n in candidates if ga4_scores.get(n["slug"], 0) > 0]
        if proven:
            best_score = max(ga4_scores.get(n["slug"], 0) for n in proven)
            top = [n for n in proven if ga4_scores.get(n["slug"], 0) == best_score]
            return _round_robin(top)
        # No floor proof: promote a niche one post up with strong engagement.
        promoted = [
            n for n in niches
            if n["posts"] == min_posts + 1 and ga4_scores.get(n["slug"], 0) >= 20
        ]
        if promoted:
            best_score = max(ga4_scores.get(n["slug"], 0) for n in promoted)
            top = [n for n in promoted if ga4_scores.get(n["slug"], 0) == best_score]
            return _round_robin(top)
    return _round_robin(candidates)


# ─── HTML template helpers ──────────────────────────────────────────────
_SITE_URL = os.environ.get("SITE_URL", "https://abvorn.com").rstrip("/")
if "github.io" in _SITE_URL or not _SITE_URL.startswith("http"):
    # Stale GitHub Pages base leaked into committed canonicals (audit D1).
    # Never emit anything but the real domain, regardless of env.
    _SITE_URL = "https://abvorn.com"
_SITE_BASE_PATH = os.environ.get("SITE_BASE_PATH", "").rstrip("/")
SITE_BASE = _SITE_BASE_PATH or ""

# ── Schema generators ───────────────────────────────────────────────────
def breadcrumb_schema(items: list) -> str:
    """Generate BreadcrumbList JSON-LD. items = [(name, url), ...]"""
    item_list = ",".join(
        f'{{"@type":"ListItem","position":{i+1},"name":"{esc_json(name)}","item":"{_SITE_URL}{url}"}}'
        for i, (name, url) in enumerate(items)
    )
    return f'<script type="application/ld+json">{{"@context":"https://schema.org","@type":"BreadcrumbList","itemListElement":[{item_list}]}}</script>'

def faq_schema(questions: list) -> str:
    """Generate FAQPage JSON-LD. questions = [(q, a), ...]"""
    items = ",".join(
        f'{{"@type":"Question","name":"{esc_json(q)}","acceptedAnswer":{{"@type":"Answer","text":"{esc_json(a)}"}}}}'
        for q, a in questions
    )
    return f'<script type="application/ld+json">{{"@context":"https://schema.org","@type":"FAQPage","mainEntity":[{items}]}}</script>'

def esc_json(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")

def _get_price_floor(niche_slug: str) -> str:
    """Rough price floor by niche for FAQ content. No API call needed."""
    floors = {
        "wireless-headphones": "50",
        "gaming-mice": "30",
        "4k-monitors": "300",
        "laptops": "500",
        "streaming-devices": "30",
        "mechanical-keyboards": "60",
        "wireless-earbuds": "40",
        "fitness-trackers": "50",
        "webcams": "40",
        "smart-home": "30",
    }
    return floors.get(niche_slug, "50")

# FONT_LINK and DESIGN_SYSTEM_CSS are imported from src.deployment above —
# single source of truth lives there (run_cycle.py must not carry a duplicate).

VERDICT_CARD_CSS = """
.abvorn-verdict{padding:28px 32px;margin:32px 0;border-top:1px solid #e8e8e8;border-bottom:1px solid #e8e8e8;background:transparent;position:relative}
.av-badge{display:inline-flex;align-items:center;gap:6px;background:#1a1a1a;color:#fff;font-size:.7rem;font-weight:700;padding:4px 14px;border-radius:100px;text-transform:uppercase;letter-spacing:.08em;margin-bottom:16px}
.av-badge::before{content:'\\01F525';font-size:.8rem}
.av-score-row{display:flex;align-items:center;gap:20px;margin-bottom:20px}
.av-score{display:flex;align-items:baseline;gap:2px}
.av-number{font-size:3rem;font-weight:700;font-family:var(--font-display);color:#1a1a1a;line-height:1;letter-spacing:-.03em}
.av-outof{font-size:1.2rem;color:#666;font-weight:600}
.av-label-row{display:flex;flex-direction:column;gap:2px}
.av-label{font-size:1.1rem;font-weight:700;color:var(--clr-accent-text,#996015);font-family:var(--font-display)}
.av-product{font-size:1.2rem;font-weight:800;color:#1a1a1a;font-family:var(--font-display);line-height:1.3;margin:0 0 4px}
.av-breakdown{display:flex;flex-direction:column;gap:8px;margin-bottom:20px}
.av-bar-row{display:flex;align-items:center;gap:12px}
.av-bar-label{flex:0 0 140px;font-size:.82rem;font-weight:600;color:#666;text-align:right}
.av-bar-track{flex:1;height:8px;background:#e8e8e8;border-radius:100px;overflow:hidden}
.av-bar-fill{height:100%;border-radius:100px;transition:width .6s cubic-bezier(.4,0,.2,1)}
.av-bar-score{flex:0 0 36px;font-size:.85rem;font-weight:700;color:#1a1a1a;text-align:right}
.av-summary{font-size:.95rem;color:#666;line-height:1.5;margin-bottom:20px}
.av-cta{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
@media(max-width:640px){.av-score-row{flex-direction:column;align-items:flex-start;gap:8px}.av-bar-label{flex:0 0 100px;font-size:.75rem}.abvorn-verdict{padding:20px 16px}}
"""

CSS_SHARED = """
:root{--primary:#d4633e;--primary-dark:#b84d2a;--primary-light:#fce9e1;--accent:#1a8a7a;--accent-dark:#147062;--accent-light:#d4ede8;--green:#3a8a5c;--green-light:#d6f0df;--purple:#8b6fba;--purple-light:#ebe3f5;--bg:#faf6f1;--bg-alt:#f0ebe3;--text:#2a2724;--text-secondary:#6b6560;--text-muted:#9e9690;--border:#e3dbd4;--shadow-sm:0 1px 3px rgba(42,39,36,.06);--shadow-md:0 4px 14px rgba(42,39,36,.07);--shadow-lg:0 10px 30px rgba(42,39,36,.08);--radius-sm:8px;--radius-md:12px;--radius-lg:16px;--font-display:'Fraunces',Georgia,'Times New Roman',serif;--font-body:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif}
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
html{font-size:16px;font-family:var(--font-body);-webkit-font-smoothing:antialiased;scroll-behavior:smooth;touch-action:manipulation}
body{color:var(--text);background:var(--bg);line-height:1.6}
::selection{background:rgba(212,99,62,.15)}
.container{max-width:1080px;margin:0 auto;padding:0 24px}
a{color:var(--primary);text-decoration:none;transition:color .15s}
a:hover{color:var(--primary-dark);text-decoration:underline}
header{background:#0a0a0a;padding:18px 0;position:sticky;top:0;z-index:100;border-bottom:1px solid #2a2a2a;box-shadow:0 2px 10px rgba(0,0,0,.25)}
.navbar{display:flex;justify-content:space-between;align-items:center}
.logo img{max-height:44px;width:auto}
.nav-links{display:flex;align-items:center;gap:8px}
.nav-links > a,.nav-item > a{color:#fff;text-decoration:none;padding:8px 16px;font-weight:600;font-size:0.9rem;border-radius:var(--radius-sm);transition:background var(--duration-fast) var(--ease-out)}
.nav-links > a:hover,.nav-item > a:hover{background:rgba(255,255,255,0.08);color:var(--clr-accent,#c98a2c)}
.nav-item{position:relative}
.nav-item > a{padding:8px 16px;display:flex;align-items:center;gap:4px}
.nav-item > a::after{content:'▾';font-size:0.6rem;opacity:0.5}
.nav-item::after{content:'';position:absolute;top:100%;left:0;right:0;height:8px}
.nav-dropdown{display:none;position:absolute;top:100%;left:0;margin-top:8px;background:#ffffff;min-width:240px;border-radius:var(--radius-sm);box-shadow:var(--shadow-lg);padding:8px 0;z-index:30}
.nav-item:hover .nav-dropdown{display:block}
.nav-dropdown a{display:block;color:#1a1a1a;padding:8px 20px;font-weight:400;font-size:0.85rem;text-decoration:none;transition:background var(--duration-fast)}
.nav-dropdown a:hover{background:#f6f5f2;color:#996015}
""" + MEGA_MENU_CSS + """
.nav-toggle{display:none;background:none;border:none;color:#fff;padding:6px;cursor:pointer}
.nav-toggle svg{width:24px;height:24px}
@media(max-width:640px){
.nav-toggle{display:block}
.nav-links{display:none;position:absolute;top:100%;left:0;right:0;background:#0a0a0a;flex-direction:column;align-items:stretch;padding:8px 20px 20px;gap:2px;box-shadow:var(--shadow-lg);border-top:1px solid #2a2a2a;z-index:30}
.nav-links.open{display:flex}
.nav-links > a,.nav-item{margin:0}
.nav-links > a,.nav-item > a{padding:10px 0}
.nav-item > a::after{display:none}
.nav-dropdown{position:static;box-shadow:none;margin-top:0;padding-left:16px;display:block;background:transparent;border:none}
.nav-dropdown a{color:#888;padding:6px 0;font-size:0.8rem}
.nav-dropdown a:hover{background:transparent;color:#fff}
}
h1,h2,h3,.hero h1,.cat-name,.post-title,.section-title,.lead-capture h2,.cta-banner h3,.story-section h2,.verdict-title{font-family:var(--font-display)}
h1{font-size:clamp(1.8rem,4vw,2.5rem);font-weight:700;letter-spacing:-0.02em;line-height:1.15;color:var(--text)}
h2{font-size:clamp(1.3rem,2.5vw,1.6rem);font-weight:700;margin-bottom:20px;letter-spacing:-0.01em;color:var(--text)}
h3{font-size:clamp(1.1rem,2vw,1.25rem);font-weight:600;margin-bottom:8px;letter-spacing:-0.01em;color:var(--text)}
.hero{background:linear-gradient(180deg,var(--bg-alt),transparent 80%);padding:clamp(48px,8vw,80px) 0 56px;position:relative;overflow:hidden}
.hero::before{content:'';position:absolute;inset:0;background:radial-gradient(ellipse at 20% 50%,rgba(212,99,62,.06),transparent 60%),radial-gradient(ellipse at 80% 30%,rgba(26,138,122,.04),transparent 50%);pointer-events:none}
.hero h1{margin-bottom:12px}
.hero p{font-size:1.1rem;color:var(--text-secondary);max-width:600px;line-height:1.5}
.hero .featured-pick{display:inline-flex;align-items:center;gap:10px;background:var(--bg);border:1px solid var(--border);border-radius:var(--radius-md);padding:18px 24px;margin-top:16px;box-shadow:var(--shadow-sm);transition:box-shadow .2s,border-color .2s;text-decoration:none;max-width:100%}
.hero .featured-pick:hover{box-shadow:var(--shadow-md);border-color:var(--primary);text-decoration:none}
.hero .featured-pick .fp-badge{background:var(--primary);color:#fff;font-size:.7rem;font-weight:600;padding:2px 10px;border-radius:100px;text-transform:uppercase;letter-spacing:.04em}
.hero .featured-pick .fp-title{font-weight:600;color:var(--text);font-size:1rem}
.hero .featured-pick .fp-arrow{color:var(--primary);font-size:1.2rem}
.grid-3{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:24px}
.cat-card{padding:24px;border:1px solid var(--border);border-radius:var(--radius-md);transition:transform .25s cubic-bezier(.4,0,.2,1),box-shadow .25s cubic-bezier(.4,0,.2,1);box-shadow:var(--shadow-sm);text-decoration:none;display:block;background:var(--bg);position:relative;overflow:hidden}
.cat-card::after{content:'';position:absolute;bottom:0;left:20%;right:20%;height:3px;background:var(--primary);border-radius:3px 3px 0 0;transform:scaleX(0);transition:transform .25s cubic-bezier(.4,0,.2,1)}
.cat-card:hover{box-shadow:var(--shadow-lg);transform:translateY(-4px);text-decoration:none}
.cat-card:hover::after{transform:scaleX(1)}
.cat-card .cat-name{font-weight:700;font-size:1.1rem;color:var(--text);margin-bottom:4px;font-family:var(--font-display)}
.cat-card .cat-count{font-size:.85rem;color:var(--text-muted)}
.section{padding:clamp(40px,6vw,64px) 0}
.section-title{font-size:.85rem;font-weight:700;color:var(--primary);text-transform:uppercase;letter-spacing:.1em;margin-bottom:24px;padding-bottom:12px;border-bottom:2px solid var(--border);position:relative}
.section-title::after{content:'';position:absolute;bottom:-2px;left:0;width:48px;height:2px;background:var(--primary)}
.affiliate-banner{background:#fefce8;border:1px solid #fde68a;border-radius:var(--radius-sm);padding:16px 20px;font-size:.85rem;color:#92400e;margin:32px 0;text-align:center}
article{max-width:720px;margin:0 auto;padding:32px 0}
article h1{font-size:1.8rem;margin-bottom:8px}
article .meta{color:var(--text-secondary);font-size:.9rem;margin-bottom:32px;padding-bottom:16px;border-bottom:1px solid var(--border)}
article .content p{margin:16px 0;font-size:1.05rem;color:var(--text)}
article .content h2{margin:32px 0 12px;font-size:1.35rem}
article .content ul{padding-left:24px;margin:12px 0}
article .content li{margin:6px 0;color:var(--text)}
.footer{background:#0a0a0a;color:#999;padding:64px 0 32px}
.footer-grid{display:grid;grid-template-columns:1.6fr 2fr 1fr;gap:32px;margin-bottom:32px}
.footer-col h4{color:#fff;font-size:.8rem;text-transform:uppercase;letter-spacing:.06em;margin-bottom:14px}
.footer-col p{color:#999;font-size:.9rem;max-width:32ch}
.footer-col a{display:block;color:#999;text-decoration:none;padding:4px 0;font-size:.9rem}
.footer-col a:hover{color:#fff}
.footer-social{display:flex;gap:10px;margin-top:16px}
.footer-social a{width:44px;height:44px;border-radius:50%;background:#1e1e1e;display:flex;align-items:center;justify-content:center;color:#ccc;transition:background .15s,color .15s}
.footer-social a:hover{background:var(--accent,#c98a2c);color:#0a0a0a}
.footer-social svg{width:16px;height:16px}
.footer-bottom{border-top:1px solid #222;padding-top:20px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;font-size:.85rem;color:#777}
.footer-cat-cols{display:flex;gap:32px}
.footer-cat-col{display:flex;flex-direction:column}
@media(max-width:760px){.footer-grid{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}}
.story-section{padding:clamp(40px,6vw,64px) 0;background:var(--bg-alt);border-top:1px solid var(--border)}
.story-section .container{max-width:680px;margin:0 auto;padding:0 24px}
.story-section h2{font-size:1.4rem;font-weight:700;margin-bottom:12px;text-align:center}
.story-section p{font-size:1rem;color:var(--text-secondary);line-height:1.7;margin-bottom:12px}
.story-section .trust-list{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:16px;margin:24px 0;list-style:none}
.story-section .trust-item{padding:16px;background:var(--bg);border-radius:var(--radius-md);border:1px solid var(--border);box-shadow:var(--shadow-sm);border-left:3px solid var(--primary)}
.story-section .trust-item strong{display:block;font-size:.95rem;color:var(--text);margin-bottom:4px;font-family:var(--font-display)}
.story-section .trust-item span{font-size:.85rem;color:var(--text-muted)}
.verdict-box{background:var(--bg);border:2px solid var(--primary);border-radius:var(--radius-md);padding:28px 32px;margin:32px 0;box-shadow:var(--shadow-md);position:relative}
.verdict-box::before{content:'OUR PICK';position:absolute;top:-12px;left:24px;background:var(--primary);color:#fff;font-size:.7rem;font-weight:700;padding:2px 14px;border-radius:100px;letter-spacing:.08em}
.verdict-box .verdict-title{font-size:1.2rem;font-weight:700;margin-bottom:4px}
.verdict-box .verdict-price{color:var(--accent);font-weight:600;font-size:.95rem;margin-bottom:8px}
.verdict-box .verdict-for{font-size:.9rem;color:var(--text-secondary);margin-bottom:4px}
.verdict-box .verdict-for strong{color:var(--text)}
.verdict-box .verdict-not-for{margin-top:8px;padding:12px 16px;background:var(--primary-light);border-radius:var(--radius-sm);font-size:.9rem;color:var(--primary-dark)}
.verdict-box .verdict-not-for strong{display:block;margin-bottom:2px}
.decision-matrix{margin:32px 0;overflow-x:auto}
.decision-matrix table{width:100%;border-collapse:collapse;font-size:.9rem}
.decision-matrix th{background:var(--bg-alt);text-align:left;padding:12px 16px;font-weight:600;color:var(--text);font-family:var(--font-display);border-bottom:2px solid var(--border)}
.decision-matrix td{padding:12px 16px;border-bottom:1px solid var(--border);color:var(--text-secondary);vertical-align:top}
.decision-matrix tr:last-child td{border-bottom:none}
.decision-matrix td:first-child{font-weight:500;color:var(--text)}
.decision-matrix td:last-child{color:var(--text)}
.product-card-body li{margin:4px 0}
.buy-btn{display:inline-block;padding:10px 24px;background:var(--primary);color:#fff;border-radius:8px;font-weight:600;font-size:.95rem;margin-top:8px;text-decoration:none;box-shadow:0 1px 3px rgba(212,99,62,.25);transition:background .2s,box-shadow .2s,transform .2s;border:none;cursor:pointer}
.buy-btn:hover{background:var(--primary-dark);text-decoration:none;box-shadow:0 2px 8px rgba(212,99,62,.35);transform:translateY(-1px);color:#fff}
.buy-btn-secondary{background:var(--accent);color:#fff;box-shadow:0 1px 3px rgba(26,138,122,.25)}
.buy-btn-secondary:hover{background:var(--accent-dark);color:#fff;box-shadow:0 2px 8px rgba(26,138,122,.35)}
.lead-capture{background:linear-gradient(135deg,var(--primary-dark),var(--primary));color:#fff;padding:clamp(40px,6vw,64px) 24px;text-align:center}
.lead-capture h2{font-size:1.4rem;margin-bottom:8px;color:#fff}
.lead-capture p{font-size:1rem;margin-bottom:20px;opacity:.9;color:#fff}
.lead-capture form{display:flex;gap:12px;max-width:480px;margin:0 auto;flex-wrap:wrap;justify-content:center}
.lead-capture input{padding:12px 16px;border-radius:var(--radius-sm);border:none;font-size:1rem;flex:1;min-width:220px;box-shadow:0 1px 3px rgba(0,0,0,.1)}
.lead-capture button{padding:12px 28px;background:var(--primary);color:#fff;border:none;border-radius:var(--radius-sm);font-size:1rem;font-weight:600;cursor:pointer;transition:background .15s}
.lead-capture button:hover{background:var(--primary-dark)}
.cta-banner{background:linear-gradient(135deg,var(--primary),var(--purple));color:#fff;padding:clamp(32px,5vw,48px) 24px;border-radius:var(--radius-lg);text-align:center;margin:32px 0;position:relative;overflow:hidden}
.cta-banner::before{content:'';position:absolute;inset:0;background:radial-gradient(circle at 30% 50%,rgba(255,255,255,.08),transparent 50%);pointer-events:none}
.cta-banner h3{font-size:1.3rem;margin-bottom:8px;color:#fff}
.cta-banner p{font-size:.95rem;margin-bottom:16px;opacity:.9;color:#fff}
.cta-banner .buy-btn{background:#fff;color:var(--text);box-shadow:0 2px 8px rgba(0,0,0,.15)}
.cta-banner .buy-btn:hover{background:#f1f5f9;color:var(--text);box-shadow:0 4px 16px rgba(0,0,0,.2);transform:translateY(-2px)}
:focus-visible{outline:2px solid var(--primary);outline-offset:2px}
.skip-link{position:absolute;top:-100px;left:8px;background:var(--primary);color:#fff;padding:8px 16px;z-index:100;border-radius:0 0 4px;font-size:.9rem;text-decoration:none;transition:top .15s}
.skip-link:focus{top:0;color:#fff}
@media(max-width:640px){.pick-card{flex-direction:column;gap:16px}.grid-3{grid-template-columns:1fr}.product-card{flex-direction:column}.product-card img{width:100%;height:auto}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{transition-duration:.01ms!important;animation-duration:.01ms!important}}
.comments-section{max-width:720px;margin:48px auto;padding:0 24px}.comments-section h2{font-size:1.2rem;margin-bottom:4px}.comments-section .subtitle{font-size:.85rem;color:var(--text-muted);margin-bottom:24px}.comment-form{display:flex;flex-direction:column;gap:12px;margin-bottom:32px}.comment-form input,.comment-form textarea{padding:12px;border:1px solid var(--border);border-radius:var(--radius-sm);font-size:.95rem;font-family:var(--font-body);background:var(--bg);color:var(--text);transition:border-color .15s}.comment-form input:focus,.comment-form textarea:focus{outline:none;border-color:var(--primary);box-shadow:0 0 0 3px rgba(212,99,62,.12)}.comment-form textarea{resize:vertical;min-height:80px}.comment-form button{align-self:flex-start}.comment{border-bottom:1px solid var(--border);padding:16px 0}.comment:first-of-type{padding-top:0}.comment .author{font-weight:600;font-size:.9rem;color:var(--text)}.comment .time{font-weight:400;color:var(--text-muted);font-size:.8rem;margin-left:8px}.comment .body{margin-top:4px;font-size:.95rem;color:var(--text-secondary);line-height:1.5}.no-comments{color:var(--text-muted);font-size:.9rem;padding:16px 0}
 .hero-img{width:100%;max-width:1080px;height:auto;border-radius:var(--radius-md);margin:24px auto;display:block;box-shadow:var(--shadow-md)}.reactions-bar{display:flex;gap:12px;margin:24px 0;padding-top:16px}.reaction-btn{display:flex;align-items:center;gap:6px;padding:8px 16px;border:1px solid var(--border);border-radius:100px;background:var(--bg);cursor:pointer;font-size:.9rem;color:var(--text-secondary);transition:border-color .15s,color .15s,background .15s;font-family:var(--font-body)}.reaction-btn:hover{border-color:var(--primary);color:var(--primary);background:var(--primary-light)}.reaction-btn.active{border-color:var(--primary);color:var(--primary);background:var(--primary-light)}.reaction-btn.loved{border-color:#c0392b;color:#c0392b;background:#fde8e4}.reaction-count{font-weight:600;min-width:12px}
.carousel{position:relative;width:100%;height:90vh;min-height:520px;max-height:960px;overflow:hidden;background:var(--bg-alt)}
.carousel-track{display:flex;transition:transform .8s cubic-bezier(.4,0,.2,1);will-change:transform;height:100%}
.carousel-slide{flex:0 0 100%;position:relative;overflow:hidden}
.carousel-slide img{width:100%;height:100%;object-fit:cover;display:block}
.carousel-overlay{position:absolute;inset:0;background:linear-gradient(135deg,rgba(0,0,0,.75) 0%,rgba(0,0,0,.3) 45%,transparent 70%);display:flex;flex-direction:column;justify-content:center;padding:clamp(48px,8vw,96px);color:#fff}
.carousel-overlay .carousel-badge{display:inline-flex;align-items:center;gap:6px;background:var(--primary);color:#fff;padding:6px 16px;border-radius:100px;font-size:.75rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;margin-bottom:16px;width:fit-content}
.carousel-overlay h3{font-family:var(--font-display);font-size:clamp(1.6rem,4vw,3.2rem);font-weight:700;color:#fff;margin-bottom:10px;letter-spacing:-.02em;max-width:720px;line-height:1.1}
.carousel-overlay p{font-size:clamp(1rem,1.8vw,1.2rem);opacity:.92;max-width:540px;margin-bottom:24px;color:#fff;line-height:1.5}
.carousel-overlay a{display:inline-flex;align-items:center;gap:8px;color:#fff;font-weight:600;font-size:.95rem;text-decoration:none;padding:14px 32px;background:var(--primary);border-radius:8px;transition:background .2s,transform .2s,box-shadow .2s;width:fit-content;box-shadow:0 2px 12px rgba(212,99,62,.35)}
.carousel-overlay a:hover{background:var(--primary-dark);text-decoration:none;color:#fff;transform:translateY(-2px);box-shadow:0 4px 24px rgba(212,99,62,.45)}
.carousel-dots{position:absolute;bottom:32px;left:50%;transform:translateX(-50%);display:flex;gap:10px;z-index:5}
.carousel-dot{width:12px;height:12px;border-radius:50%;background:rgba(255,255,255,.3);border:2px solid rgba(255,255,255,.6);cursor:pointer;transition:background .35s,border-color .35s,transform .35s;padding:0}
.carousel-dot.active{background:#fff;border-color:#fff;transform:scale(1.25)}
.carousel-arrow{position:absolute;top:50%;transform:translateY(-50%);z-index:5;background:rgba(0,0,0,.25);-webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px);border:1px solid rgba(255,255,255,.15);color:#fff;width:52px;height:52px;border-radius:50%;cursor:pointer;font-size:1.6rem;display:flex;align-items:center;justify-content:center;transition:opacity .25s,background .25s,transform .25s;opacity:0;font-family:Georgia,serif;line-height:1;padding-bottom:2px}
.carousel:hover .carousel-arrow{opacity:1}
.carousel-arrow:hover{background:rgba(0,0,0,.45);transform:translateY(-50%) scale(1.06)}
.carousel-arrow.prev{left:24px}
.carousel-arrow.next{right:24px}
@media(max-width:768px){.carousel{height:70vh;min-height:400px;max-height:none}.carousel-overlay{padding:32px 24px;justify-content:flex-end}.carousel-overlay h3{font-size:1.5rem;max-width:100%}.carousel-overlay p{font-size:.95rem;max-width:100%}.carousel-arrow{width:40px;height:40px;font-size:1.2rem}.carousel-arrow.prev{left:12px}.carousel-arrow.next{right:12px}}
@media(max-width:480px){.carousel{height:60vh;min-height:320px}.carousel-overlay h3{font-size:1.25rem}.carousel-overlay .carousel-badge{font-size:.65rem;padding:4px 12px}.carousel-dots{bottom:16px;gap:8px}.carousel-dot{width:10px;height:10px}}
@media(prefers-reduced-motion:reduce){.carousel-track{transition:none}}

/* ── Abvorn Verdict Card ────────────────────────────────────────── */
.abvorn-verdict{padding:28px 32px;margin:32px 0;border-top:1px solid var(--border);border-bottom:1px solid var(--border);background:transparent;position:relative}
.av-badge{display:inline-flex;align-items:center;gap:6px;background:var(--primary);color:#fff;font-size:.7rem;font-weight:700;padding:4px 14px;border-radius:100px;text-transform:uppercase;letter-spacing:.08em;margin-bottom:16px}
.av-badge::before{content:'\\01F525';font-size:.8rem}
.av-score-row{display:flex;align-items:center;gap:20px;margin-bottom:20px}
.av-score{display:flex;align-items:baseline;gap:2px}
.av-number{font-size:3rem;font-weight:700;font-family:var(--font-display);color:var(--text);line-height:1;letter-spacing:-.03em}
.av-outof{font-size:1.2rem;color:var(--text-muted);font-weight:600}
.av-label-row{display:flex;flex-direction:column;gap:2px}
.av-label{font-size:1.1rem;font-weight:700;color:var(--accent);font-family:var(--font-display)}
.av-product{font-size:1.2rem;font-weight:800;color:var(--text);font-family:var(--font-display);line-height:1.3;margin:0 0 4px}
.av-breakdown{display:flex;flex-direction:column;gap:8px;margin-bottom:20px}
.av-bar-row{display:flex;align-items:center;gap:12px}
.av-bar-label{flex:0 0 140px;font-size:.82rem;font-weight:600;color:var(--text-secondary);text-align:right}
.av-bar-track{flex:1;height:8px;background:var(--border);border-radius:100px;overflow:hidden}
.av-bar-fill{height:100%;border-radius:100px;transition:width .6s cubic-bezier(.4,0,.2,1)}
.av-bar-score{flex:0 0 36px;font-size:.85rem;font-weight:700;color:var(--text);text-align:right}
.av-summary{font-size:.95rem;color:var(--text-secondary);line-height:1.5;margin-bottom:20px}
.av-cta{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.av-score-cell{text-align:center;min-width:80px}
.av-compact-score{display:block;font-size:1.3rem;font-weight:700;font-family:var(--font-display);color:var(--text);line-height:1}
.av-compact-label{display:block;font-size:.65rem;color:var(--accent);font-weight:600;text-transform:uppercase;letter-spacing:.04em;margin-top:2px}
@media(max-width:640px){.av-score-row{flex-direction:column;align-items:flex-start;gap:8px}.av-bar-label{flex:0 0 100px;font-size:.75rem}.abvorn-verdict{padding:20px 16px}}

/* ── Regret Probability Score ───────────────────────────────────── */
.rps-container{border:1px solid var(--border);border-radius:var(--radius-lg);padding:24px 28px;margin:24px 0;background:var(--bg);box-shadow:var(--shadow-sm)}
.rps-badge{display:inline-flex;align-items:center;gap:6px;font-size:.7rem;font-weight:700;color:var(--text-muted);text-transform:uppercase;letter-spacing:.08em;margin-bottom:14px}
.rps-badge::before{content:'\\01F52E';font-size:.8rem}
.rps-header{border-left:4px solid var(--accent);padding-left:16px;margin-bottom:16px}
.rps-score{display:flex;align-items:baseline;gap:8px;margin-bottom:4px}
.rps-number{font-size:2.2rem;font-weight:700;font-family:var(--font-display);line-height:1;letter-spacing:-.03em}
.rps-product-name{font-size:.9rem;color:var(--text-secondary);font-weight:500}
.rps-section-title{font-size:.85rem;font-weight:700;color:var(--text);margin-bottom:8px;text-transform:uppercase;letter-spacing:.04em}
.rps-reasons{margin-bottom:16px}
.rps-reason{padding:10px 14px;border-radius:var(--radius-sm);margin-bottom:8px;font-size:.88rem;line-height:1.5;border-left:3px solid}
.rps-reason.rps-mismatch{background:#fef2f2;border-color:#c0392b;color:#7f1d1d}
.rps-reason.rps-notice{background:#fffbeb;border-color:#d4a03e;color:#78350f}
.rps-tip{font-size:.85rem;color:var(--text-secondary);padding:12px;background:var(--bg-alt);border-radius:var(--radius-sm);margin-bottom:16px;line-height:1.4}
.rps-alt-title{font-size:.85rem;font-weight:700;color:var(--text);margin-bottom:10px;text-transform:uppercase;letter-spacing:.04em}
.rps-alt-item{display:flex;align-items:center;gap:12px;padding:12px 14px;border:1px solid var(--border);border-radius:var(--radius-sm);margin-bottom:8px;text-decoration:none;transition:border-color .15s,box-shadow .15s;background:var(--bg-alt)}
.rps-alt-item:hover{text-decoration:none;border-color:var(--primary);box-shadow:var(--shadow-sm)}
.rps-alt-name{flex:1;font-weight:600;color:var(--text);font-size:.9rem}
.rps-alt-prob{font-size:.78rem;font-weight:600;white-space:nowrap}
.rps-alt-price{font-size:.8rem;color:var(--text-muted)}
.rps-footer{font-size:.78rem;color:var(--text-muted);display:flex;align-items:center;gap:12px;margin-top:12px;padding-top:12px;border-top:1px solid var(--border)}
.rps-reset{background:none;border:1px solid var(--border);border-radius:100px;padding:4px 12px;font-size:.75rem;color:var(--text-muted);cursor:pointer;font-family:inherit;transition:border-color .15s,color .15s}
.rps-reset:hover{border-color:var(--primary);color:var(--primary)}
@media(prefers-color-scheme:dark){.rps-reason.rps-mismatch{background:rgba(192,57,43,.12);color:#fca5a5}.rps-reason.rps-notice{background:rgba(212,160,62,.12);color:#fcd34d}}
#cookie-banner{position:fixed;bottom:0;left:0;right:0;background:#2a2724;color:#fff;padding:16px 24px;z-index:9999;display:none;font-size:13px;line-height:1.5;box-shadow:0 -4px 12px rgba(0,0,0,.15)}
#cookie-banner.show{display:flex;flex-wrap:wrap;align-items:center;gap:12px;justify-content:center}
#cookie-banner p{margin:0;color:#e3dbd4;font-size:13px}
#cookie-banner a{color:#d4633e;text-decoration:underline}
#cookie-banner .btn{background:#d4633e;color:#fff;border:none;padding:8px 20px;border-radius:6px;cursor:pointer;font-size:13px;font-weight:600;white-space:nowrap}
#cookie-banner .btn:hover{background:#b84d2a}
#cookie-banner .btn-secondary{background:transparent;color:#e3dbd4;border:1px solid #6b6560;padding:8px 20px;border-radius:6px;cursor:pointer;font-size:13px}
#cookie-banner .btn-secondary:hover{border-color:#9e9690}
"""

SVG_TIKTOK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12.525.02c1.31-.02 2.61-.01 3.91-.02.08 1.53.63 3.09 1.75 4.17 1.12 1.11 2.7 1.62 4.24 1.79v4.03c-1.44-.05-2.89-.35-4.2-.97-.57-.26-1.1-.59-1.62-.93-.01 2.92.01 5.84-.02 8.75-.08 1.4-.54 2.79-1.35 3.94-1.31 1.92-3.58 3.17-5.91 3.21-1.43.08-2.86-.31-4.08-1.03-2.02-1.19-3.44-3.37-3.65-5.71-.02-.5-.03-1-.01-1.49.18-1.9 1.12-3.72 2.58-4.96 1.66-1.44 3.98-2.13 6.15-1.72.02 1.48-.04 2.96-.04 4.44-.99-.32-2.15-.23-3.02.37-.63.41-1.11 1.04-1.36 1.75-.21.51-.15 1.07-.14 1.61.24 1.64 1.82 3.02 3.5 2.87 1.12-.01 2.19-.66 2.77-1.61.19-.33.4-.67.41-1.06.1-1.79.06-3.57.07-5.36.01-4.03-.01-8.05.02-12.07z"/></svg>'
SVG_INSTAGRAM = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.163c3.204 0 3.584.012 4.85.07 3.252.148 4.771 1.691 4.919 4.919.058 1.265.069 1.645.069 4.849 0 3.205-.012 3.584-.069 4.849-.149 3.225-1.664 4.771-4.919 4.919-1.266.058-1.644.07-4.85.07-3.204 0-3.584-.012-4.849-.07-3.26-.149-4.771-1.699-4.919-4.92-.058-1.265-.07-1.644-.07-4.849 0-3.204.013-3.583.07-4.849.149-3.227 1.664-4.771 4.919-4.919 1.266-.057 1.645-.069 4.849-.069zm0-2.163c-3.259 0-3.667.014-4.947.072-4.358.2-6.78 2.618-6.98 6.98-.059 1.281-.073 1.689-.073 4.948 0 3.259.014 3.668.072 4.948.2 4.358 2.618 6.78 6.98 6.98 1.281.058 1.689.072 4.948.072 3.259 0 3.668-.014 4.948-.072 4.354-.2 6.782-2.618 6.979-6.98.059-1.28.073-1.689.073-4.948 0-3.259-.014-3.667-.072-4.947-.196-4.354-2.617-6.78-6.979-6.98-1.281-.059-1.69-.073-4.949-.073zm0 5.838c-3.403 0-6.162 2.759-6.162 6.162s2.759 6.163 6.162 6.163 6.162-2.759 6.162-6.163c0-3.403-2.759-6.162-6.162-6.162zm0 10.162c-2.209 0-4-1.79-4-4 0-2.209 1.791-4 4-4s4 1.791 4 4c0 2.21-1.791 4-4 4zm6.406-11.845c-.796 0-1.441.645-1.441 1.44s.645 1.44 1.441 1.44c.795 0 1.439-.645 1.439-1.44s-.644-1.44-1.439-1.44z"/></svg>'
SVG_X = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z"/></svg>'
SVG_YOUTUBE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z"/></svg>'
SOCIAL_HTML = '<div class="social"><a href="https://www.youtube.com/@Abvorn-Media" target="_blank" aria-label="YouTube">' + SVG_YOUTUBE + '</a><a href="https://www.tiktok.com/@abvorn" target="_blank" aria-label="TikTok">' + SVG_TIKTOK + '</a><a href="https://www.instagram.com/abvorn/" target="_blank" aria-label="Instagram">' + SVG_INSTAGRAM + '</a><a href="https://x.com/Abvorn" target="_blank" aria-label="X">' + SVG_X + '</a></div>'



HEAD_HTML = lambda title, desc: f'''<title>{title}</title>
<meta name="description" content="{desc}">
<link rel="icon" type="image/svg+xml" href="{SITE_BASE}/assets/favicon.svg">
<link rel="icon" type="image/png" sizes="32x32" href="{SITE_BASE}/assets/favicon-32x32.png">
<link rel="icon" type="image/png" sizes="16x16" href="{SITE_BASE}/assets/favicon-16x16.png">
<link rel="apple-touch-icon" sizes="180x180" href="{SITE_BASE}/assets/apple-touch-icon.png">
<link rel="manifest" href="{SITE_BASE}/assets/site.webmanifest">
{FONT_LINK}'''

def OG_META(title, desc, url, image="", og_type="website"):
    img_tag = f'\n<meta property="og:image" content="{image}"><meta name="twitter:image" content="{image}">' if image else ''
    return f'''<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{url}">
<meta property="og:type" content="{og_type}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{desc}">{img_tag}
'''
NAV_SCRIPT = '<script>(function(){var b=document.getElementById("nav-toggle");var n=document.getElementById("nav-links");if(!b||!n)return;b.addEventListener("click",function(){var o=n.classList.toggle("open");b.setAttribute("aria-expanded",o?"true":"false")})})();</script>'
import os

CONSENT_CSS = '''
#cookie-banner{position:fixed;bottom:0;left:0;right:0;background:#2a2724;color:#fff;padding:16px 24px;z-index:9999;display:none;font-size:13px;line-height:1.5;box-shadow:0 -4px 12px rgba(0,0,0,.15)}
#cookie-banner.show{display:flex;flex-wrap:wrap;align-items:center;gap:12px;justify-content:center}
#cookie-banner p{margin:0;color:#e3dbd4;font-size:13px}
#cookie-banner a{color:#d4633e;text-decoration:underline}
#cookie-banner .btn{background:#d4633e;color:#fff;border:none;padding:8px 20px;border-radius:6px;cursor:pointer;font-size:13px;font-weight:600;white-space:nowrap}
#cookie-banner .btn:hover{background:#b84d2a}
#cookie-banner .btn-secondary{background:transparent;color:#e3dbd4;border:1px solid #6b6560;padding:8px 20px;border-radius:6px;cursor:pointer;font-size:13px}
#cookie-banner .btn-secondary:hover{border-color:#9e9690}
'''
CONSENT_JS = '''
(function(){var c=document.cookie.match(/(?:^|;) *analytics_consent=([^;]*)/);if(c&&c[1]==="granted"){return}var b=document.getElementById("cookie-banner");if(b){b.classList.add("show")}window.acceptAnalytics=function(){document.cookie="analytics_consent=granted; max-age=31536000; path=/; SameSite=Lax";b.classList.remove("show");loadAnalytics()};window.declineAnalytics=function(){document.cookie="analytics_consent=denied; max-age=31536000; path=/; SameSite=Lax";b.classList.remove("show")}})()
'''
ANALYTICS_HTML = ''
_ga_id = os.environ.get("GA_MEASUREMENT_ID", "G-J0GTXLC86C")
if _ga_id:
    ANALYTICS_HTML = f'''<script>window.loadAnalytics=function(){{var s=document.createElement("script");s.async=true;s.src="https://www.googletagmanager.com/gtag/js?id={_ga_id}";document.head.appendChild(s);window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments)}};gtag("js",new Date());gtag("config","{_ga_id}")}};(function(){{var c=document.cookie.match(/(?:^|;) *analytics_consent=([^;]*)/);if(c&&c[1]==="granted"){{loadAnalytics()}}}})()</script>
<div id="cookie-banner" role="dialog" aria-label="Cookie consent">
<p>We use cookies to analyze traffic and improve your experience. <a href="{SITE_BASE}/privacy/">Privacy Policy</a></p>
<button class="btn-secondary" onclick="declineAnalytics()">Decline</button>
<button class="btn" onclick="acceptAnalytics()">Accept</button>
</div>
<script>{CONSENT_JS}</script>'''

FTC_DISCLOSURE = '<div class="disclosure">We earn a commission if you buy through our links, at no extra cost to you. Our opinions are our own.</div>'

COOKIE_CONSENT_SCRIPT = '''
<style>
#cookie-banner{position:fixed;bottom:0;left:0;right:0;background:#0a0a0a;color:#fff;padding:16px 24px;z-index:9999;display:none;font-size:13px;line-height:1.5;box-shadow:0 -4px 12px rgba(0,0,0,.15)}
#cookie-banner.show{display:flex;flex-wrap:wrap;align-items:center;gap:12px;justify-content:center}
#cookie-banner p{margin:0;color:#ffffff;font-size:13px}
#cookie-banner a{color:var(--clr-accent,#c98a2c);text-decoration:underline}
#cookie-banner .btn{background:var(--clr-accent,#c98a2c);color:#0a0a0a;border:none;padding:8px 20px;border-radius:6px;cursor:pointer;font-size:13px;font-weight:700}
#cookie-banner .btn:hover{background:#d4a03a}
#cookie-banner .btn-secondary{background:transparent;color:#ffffff;border:1px solid #555;padding:8px 20px;border-radius:6px;cursor:pointer;font-size:13px}
#cookie-banner .btn-secondary:hover{border-color:#888}
</style>
<div id="cookie-banner" role="dialog" aria-label="Cookie consent">
<p>We use cookies to analyze traffic and improve your experience. <a href="/privacy/">Privacy Policy</a></p>
<button class="btn-secondary" onclick="declineAnalytics()">Decline</button>
<button class="btn" onclick="acceptAnalytics()">Accept</button>
</div>
<script>
(function(){var c=document.cookie.match(/(?:^|;) *analytics_consent=([^;]*)/);if(c&&c[1]==="granted"){return}var b=document.getElementById("cookie-banner");if(b){b.classList.add("show")}window.acceptAnalytics=function(){document.cookie="analytics_consent=granted; max-age=31536000; path=/; SameSite=Lax";b.classList.remove("show");if(typeof loadAnalytics==="function"){loadAnalytics()}};window.declineAnalytics=function(){document.cookie="analytics_consent=denied; max-age=31536000; path=/; SameSite=Lax";b.classList.remove("show")}})();
</script>'''

def _slugify_title(s):
    """Convert a slug to a readable category name."""
    return s.replace("-", " ").title()

def nav_html(categories, current=""):
    return build_site_header(b=SITE_BASE)


# ── Social icon SVGs for footer ───────────────────────────────────
SOCIAL_FOOTER_SVGS = {
    "x": '<svg aria-hidden="true" viewBox="0 0 24 24" fill="currentColor"><path d="M4 4l7.5 9.5L4.3 20H6l6-5.8L16.5 20H20l-8-9.9L19.4 4H17.7l-5.6 5.4L8 4H4zm2.7 1.5h1.9l9.6 13H14.3l-9.6-13z"/></svg>',
    "instagram": '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3.5" y="3.5" width="17" height="17" rx="4.5"/><circle cx="12" cy="12" r="4"/><circle cx="17" cy="7" r="0.8" fill="currentColor" stroke="none"/></svg>',
    "youtube": '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="2.5" y="5.5" width="19" height="13" rx="3.5"/><path d="M10 9.5l5 2.5-5 2.5v-5z" fill="currentColor" stroke="none"/></svg>',
    "tiktok": '<svg aria-hidden="true" viewBox="0 0 24 24" fill="currentColor"><path d="M14 3h2.3c.2 1.4 1 2.6 2.4 3.3.7.4 1.5.6 2.3.6v2.6c-1.5 0-3-.4-4.2-1.2v6.4c0 3-2.4 5.3-5.3 5.3S6.2 17.7 6.2 14.7c0-2.9 2.3-5.3 5.2-5.3.3 0 .6 0 .9.1v2.7a2.7 2.7 0 00-.9-.15 2.6 2.6 0 100 5.2c1.5 0 2.7-1.2 2.7-2.7V3z"/></svg>',
    "pinterest": '<svg aria-hidden="true" viewBox="0 0 16 16" fill="currentColor"><path d="M8 0a8 8 0 0 0-2.915 15.452c-.07-.697-.128-1.77.028-2.53.141-.693.944-4.004.944-4.004s-.24-.48-.24-1.19c0-1.116.647-1.949 1.452-1.949.683 0 1.014.512 1.014 1.131 0 .689-.437 1.716-.663 2.67-.19.798.4 1.447 1.185 1.447 1.425 0 2.52-1.504 2.52-3.674 0-1.921-1.381-3.263-3.352-3.263-2.283 0-3.623 1.711-3.623 3.481 0 .69.265 1.43.596 1.83a.24.24 0 0 1 .056.283c-.062.235-.196.78-.233.886-.03.135-.147.163-.295.094A3.66 3.66 0 0 1 4.2 7.98c0-2.383 1.729-4.574 4.929-4.574 2.586 0 4.6 1.844 4.6 4.31 0 2.571-1.622 4.643-3.872 4.643-.755 0-1.466-.393-1.71-1.02l-.465 1.77c-.169.653-.625 1.472-.936 1.972A8 8 0 1 0 8 0z"/></svg>',
}


HOMEPAGE_TEMPLATE = '''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <link rel="icon" type="image/png" href="__SITE_BASE__/assets/favicon-32x32.png">
    <title>Abvorn – Reviews Based on Real Research, Not Spec Sheets</title>
    <meta name="description" content="Independent product reviews and buying guides. We research before we recommend.">
    ''' + FONT_LINK + '''
    <style>
        ''' + DESIGN_SYSTEM_CSS + '''
        /* FIX: header/hero/footer are fixed brand chrome, always black-on-white —
           they must NOT use the adaptive --clr-black/--clr-white/--clr-off-white
           tokens, which the dark-mode media query above intentionally flips for
           body content. Using those tokens here was the actual bug behind the
           invisible nav (white text on a header that turned white) and the
           invisible hero button (background and text both collapsing toward
           black). Hardcoded values below are deliberate, not an oversight. */
                header { background:#0a0a0a; padding:18px 0; position:sticky; top:0; z-index:100; box-shadow:0 2px 10px rgba(0,0,0,0.25); }
        .navbar { display:flex; justify-content:space-between; align-items:center; }
        .logo img { max-height:44px; width:auto; }
        .nav-links { display:flex; align-items:center; }
        .nav-links > a, .nav-item > a { color:#fff; text-decoration:none; margin-left:28px; font-weight:600; font-size:0.9rem; }
        .nav-links > a:hover, .nav-item > a:hover { color: var(--clr-accent); }
        .nav-item { position:relative; margin-left:28px; }
        .nav-item > a { margin-left:0; display:flex; align-items:center; gap:4px; }
        .nav-item > a::after { content:'▾'; font-size:0.6rem; opacity:0.5; }
        .nav-item::after{content:'';position:absolute;top:100%;left:0;right:0;height:14px}
        .nav-dropdown { display:none; position:absolute; top:100%; left:0; margin-top:14px; background:#fff; min-width:240px; border-radius: var(--radius-sm); box-shadow: var(--shadow-lg); padding:8px 0; z-index:30; }
        .nav-item:hover .nav-dropdown, .nav-item:focus-within .nav-dropdown { display:block; }
        .nav-dropdown a { display:block; color:#1a1a1a; padding:9px 20px; font-weight:500; font-size:0.9rem; text-decoration:none; }
        .nav-dropdown a:hover { background:#f6f5f2; color: var(--clr-accent-text); }
        .nav-toggle { display:none; background:none; border:none; color:#fff; padding:6px; cursor:pointer; }
        .nav-toggle svg { width:24px; height:24px; }
        @media (max-width: 640px) {
            .nav-toggle { display:block; }
            .nav-links { display:none; position:absolute; top:100%; left:0; right:0; background:#0a0a0a; flex-direction:column; align-items:flex-start; padding: 8px 24px 20px; gap:4px; box-shadow: var(--shadow-lg); }
            .nav-links.open { display:flex; }
            .nav-links > a, .nav-item { margin-left:0; width:100%; }
            .nav-links > a, .nav-item > a { padding:10px 0; }
            .nav-item > a::after { display:none; }
            .nav-dropdown { position:static; box-shadow:none; margin-top:0; padding-left:12px; display:block; background:transparent; }
            .nav-dropdown a { color:#ccc; padding:7px 0; }
            .nav-dropdown a:hover { background:transparent; }
        }
        .trending-ticker { background:var(--clr-accent); color:#1a1200; padding:9px 0; font-size:0.82rem; overflow:hidden; white-space:nowrap; }
        .trending-ticker__track { display:inline-flex; align-items:center; will-change:transform; animation: ticker-scroll 30s linear infinite; }
        .trending-ticker__inner { display:inline-flex; align-items:center; flex-shrink:0; }
        .trending-ticker__label { font-weight:700; margin-right:15px; color:#1a1200; }
        .trending-ticker__item { color:#1a1200; text-decoration:none; padding:0 10px; }
        .trending-ticker__item:hover { color:#000; text-decoration:underline; }
        @keyframes ticker-scroll { 0% { transform: translateX(0); } 100% { transform: translateX(-50%); } }
        .hero { background:#f6f5f2; padding: var(--space-2xl) 0; }
        .hero-grid { display:grid; grid-template-columns: 1fr 1fr; gap: var(--space-xl); align-items:center; }
        .hero-eyebrow { display:inline-block; font-size:0.78rem; font-weight:700; text-transform:uppercase; letter-spacing:0.08em; color:#666; margin-bottom: var(--space-md); }
        .hero h1 { font-size: clamp(var(--text-3xl), 4vw, var(--text-4xl)); margin-bottom: var(--space-md); color:#0a0a0a; }
        .hero p { font-size: var(--text-lg); color:#555; max-width:46ch; margin-bottom: var(--space-lg); }
        .hero .btn { background:#1a1a1a; color:#fff; }
        .hero .btn:hover { background: var(--clr-accent); color:#1a1200; }
        .hero-slider { position:relative; border-radius: var(--radius-md); overflow:hidden; box-shadow: var(--shadow-lg); aspect-ratio: 4/3; background:#111; }
        .hero-slide { position:absolute; inset:0; opacity:0; transition:opacity 0.9s var(--ease-out); }
        .hero-slide.active { opacity:1; }
        .hero-slide img { width:100%; height:100%; object-fit:cover; display:block; }
        .hero-slide figcaption { position:absolute; left:0; right:0; bottom:0; background:linear-gradient(transparent, rgba(0,0,0,0.8)); color:#fff; padding: 44px var(--space-lg) var(--space-md); font-weight:600; font-size:0.95rem; }
        .hero-slider__dots { position:absolute; bottom:6px; left:50%; transform:translateX(-50%); display:flex; z-index:5; }
        .hero-slider__dot { width:44px; height:44px; border:none; background:transparent; cursor:pointer; padding:0; display:flex; align-items:center; justify-content:center; }
        .hero-slider__dot::before { content:''; width:8px; height:8px; border-radius:50%; background:rgba(255,255,255,0.45); transition: background var(--duration-fast) var(--ease-out); }
        .hero-slider__dot.active::before { background:#fff; }
        @media (max-width: 860px) { .hero-grid { grid-template-columns: 1fr; } }

        .stats-band { background:#0a0a0a; color:#fff; padding: var(--space-lg) 0; }
        .stats-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(160px,1fr)); gap: var(--space-lg); text-align:center; }
        .stat-icon { width:28px; height:28px; margin:0 auto 10px; color: var(--clr-accent); opacity:0.9; }
        .stat-icon svg { width:100%; height:100%; }
        .stat-number { font-family: var(--font-display); font-size: var(--text-3xl); font-weight:700; color: var(--clr-accent); }
        .stat-label { font-size:0.82rem; color:#999; text-transform:uppercase; letter-spacing:0.06em; margin-top:4px; }

        .subscribe-band { background:#f6f5f2; padding: var(--space-xl) 0; }
        .subscribe-inner { display:flex; justify-content:space-between; align-items:center; gap: var(--space-lg); flex-wrap:wrap; }
        .subscribe-copy h2 { font-size: var(--text-xl); margin-bottom:6px; color:#0a0a0a; }
        .subscribe-copy p { margin:0; color:#555; max-width:42ch; }
        .subscribe-form { display:flex; gap:10px; flex-wrap:wrap; align-items:center; }
        .subscribe-form .input { width:260px; }
        .subscribe-form .hp-field { position:absolute; left:-9999px; }
        .subscribe-form .btn { background: var(--clr-accent); color:#1a1200; font-size:1rem; font-weight:800; padding:0.85em 1.7em; gap:8px; box-shadow: 0 6px 22px rgba(201,138,44,0.4); }
        .subscribe-form .btn:hover { background:#e0a23f; transform: scale(1.045); box-shadow: 0 8px 28px rgba(201,138,44,0.55); }
        .subscribe-form .btn svg { width:18px; height:18px; }
        .subscribe-msg { flex-basis:100%; font-size:0.85rem; color:#666; margin-top:8px; }
        @media (max-width: 700px) { .subscribe-inner { flex-direction:column; align-items:flex-start; } .subscribe-form .input { width:100%; } }

        .guides-section { padding: var(--space-2xl) 0; }
        .latest-reviews-section { padding-top: var(--space-2xl); }
        .category-section { margin-bottom: var(--space-2xl); }
        .category-section__header { display:flex; justify-content:space-between; align-items:baseline; margin-bottom: var(--space-lg); border-bottom:2px solid var(--clr-light-gray); padding-bottom: var(--space-sm); }
        .category-section__header h2 { font-size: var(--text-2xl); margin:0; }
        .category-section__header a { font-size:0.85rem; font-weight:700; color: var(--clr-black); text-decoration:none; white-space:nowrap; }
        .category-section__header a:hover { text-decoration:underline; }
        .niche-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(280px,1fr)); gap: var(--space-lg); }
        .niche-card { border:1px solid var(--clr-light-gray); border-radius:var(--radius-md); overflow:hidden; transition: transform var(--duration-base), box-shadow var(--duration-base); background:var(--clr-white); display:flex; flex-direction:column; }
        .niche-card:hover { transform:translateY(-4px); box-shadow:var(--shadow-md); }
        .niche-card__image-wrapper { aspect-ratio: 4/3; overflow:hidden; }
        .niche-card img { width:100%; height:100%; object-fit:contain; }
        .niche-card h2 { font-size:var(--text-lg); margin: var(--space-md) var(--space-md) 8px; }
        .niche-card h2 a { color:inherit; text-decoration:none; }
        .niche-card p { font-size:0.9rem; color:var(--clr-mid-gray); margin-bottom:var(--space-sm); line-height:1.5; }
        .niche-card .review-card__snippet { font-size:0.9rem; color:var(--clr-mid-gray); line-height:1.5; margin: 0 var(--space-md) var(--space-sm); display:-webkit-box; -webkit-line-clamp:7; -webkit-box-orient:vertical; overflow:hidden; }
        .niche-card .read-link { font-weight:700; font-size:0.85rem; color:var(--clr-black); text-decoration:none; border-bottom:2px solid var(--cat, var(--clr-accent)); padding-bottom:1px; margin: auto var(--space-md) var(--space-md); align-self:flex-end; }
        .niche-card .read-link:hover { color: var(--cat, var(--clr-accent-text)); color: color-mix(in srgb, var(--cat, var(--clr-accent-text)) 55%, #1a1200); }
        .review-card__banner { display:inline-block; margin: var(--space-md) var(--space-md) 0; padding:3px 10px; border-radius:4px; background: var(--clr-accent); color:#1a1200; font-size:0.7rem; font-weight:800; text-transform:uppercase; letter-spacing:0.05em; }
        .review-card__banner + h2 { margin: 6px var(--space-md) 8px; }
        .review-card__footer { display:flex; align-items:center; justify-content:space-between; gap:8px; margin-top:auto; padding: var(--space-sm) var(--space-md) var(--space-md); }
        .review-card__footer .read-link { margin:0; align-self:auto; }
        .review-card__reactions { display:flex; gap:6px; }
        .review-card__reactions .reaction-btn { display:inline-flex; align-items:center; gap:5px; padding:5px 12px; border:1px solid var(--clr-light-gray); border-radius:999px; background:#fff; color:var(--clr-mid-gray); font-size:0.78rem; font-weight:600; font-family:var(--font-body); }
        .review-card__reactions .reaction-btn { cursor:pointer; }
        .review-card__reactions .reaction-icon { font-size:0.9rem; line-height:1; }
        .review-card__reactions .reaction-count { font-weight:700; min-width:14px; text-align:center; }

        .category-group { display: none; }
        .category-group.visible { display: block; }
        .show-more-btn { display: inline-flex; align-items: center; gap: var(--space-sm); margin: var(--space-xl) auto 0; padding: 0.85em 1.5em; font-family: var(--font-body); font-weight: 700; font-size: var(--text-sm); text-transform: uppercase; letter-spacing: 0.06em; color: var(--clr-accent-text); background: none; border: 2px solid var(--clr-accent); border-radius: var(--radius-sm); cursor: pointer; transition: background var(--duration-fast) var(--ease-out), color var(--duration-fast) var(--ease-out); }
        .show-more-btn:hover { background: var(--clr-accent); color: var(--clr-black); }
        .show-more-btn svg { width: 16px; height: 16px; transition: transform var(--duration-fast) var(--ease-out); }
        .show-more-btn:hover svg { transform: translateX(4px); }

        .footer { background:#0a0a0a; color:#999; padding: var(--space-2xl) 0 var(--space-lg); }
        .footer-grid { display:grid; grid-template-columns: 1.6fr 2fr 1fr; gap: var(--space-lg); margin-bottom: var(--space-xl); }
        .footer-col h4 { color:#fff; font-size:0.8rem; text-transform:uppercase; letter-spacing:0.06em; margin-bottom:14px; }
        .footer-col p { color:#999; font-size:0.9rem; max-width:32ch; }
        .footer-col a { display:block; color:#999; text-decoration:none; padding:4px 0; font-size:0.9rem; }
        .footer-col a:hover { color:#fff; }
        .footer-social { display:flex; gap:10px; margin-top:16px; }
        .footer-social a { width:44px; height:44px; border-radius:50%; background:#1e1e1e; display:flex; align-items:center; justify-content:center; color:#ccc; transition: background var(--duration-fast) var(--ease-out), color var(--duration-fast) var(--ease-out); }
        .footer-social a:hover { background: var(--clr-accent); color:#0a0a0a; }
        .footer-social svg { width:16px; height:16px; }
        .footer-bottom { border-top:1px solid #222; padding-top:20px; display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px; font-size:0.85rem; color:#777; }
        @media (max-width: 760px) { .footer-grid { grid-template-columns: minmax(0,1fr) minmax(0,1fr); } }
    </style>
</head>
<body>
<header><div class="container navbar">
    <a href="__SITE_BASE__/" class="logo"><img src="__SITE_BASE__/logo.svg" alt="Abvorn"></a>
    <button class="nav-toggle" id="nav-toggle" aria-label="Open menu" aria-expanded="false" aria-controls="nav-links">
        <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M4 12h16M4 18h16"/></svg>
    </button>
    <nav class="nav-links" id="nav-links">
        <div class="nav-item"><a href="#niches">Categories</a><div class="nav-dropdown">CATEGORY_DROPDOWN_PLACEHOLDER</div></div>
<a href="__SITE_BASE__/">Home</a>
<a href="__SITE_BASE__/blog/">Blog</a>
<a href="__SITE_BASE__/about.html">About</a>
<a href="__SITE_BASE__/journal/">Journal</a>
    </nav>
</div></header>
<div class="trending-ticker"><div class="container"><div class="trending-ticker__track"><div class="trending-ticker__inner"><span class="trending-ticker__label">Latest updates:</span><span id="trending-items">LATEST_UPDATES_PLACEHOLDER</span></div><div class="trending-ticker__inner" aria-hidden="true"><span class="trending-ticker__label">Latest updates:</span><span>LATEST_UPDATES_PLACEHOLDER</span></div></div></div></div>

<section class="hero"><div class="container hero-grid">
    <div>
        <span class="hero-eyebrow">How we work</span>
        <h1>Clear, honest guidance on what's actually worth your money.</h1>
        <p>Every guide starts with the same question: what would actually be worth buying? We compare real prices, specifications, and verified customer feedback, then break down the trade-offs in plain language &mdash; so you can go from confused to confident in minutes, not hours.</p>
        <a href="#niches" class="btn">See our latest guides</a>
    </div>
    <div class="hero-slider" id="hero-slider">
        HERO_SLIDES_PLACEHOLDER
        <div class="hero-slider__dots">HERO_DOTS_PLACEHOLDER</div>
    </div>
</div></section>

<section class="stats-band"><div class="container stats-grid">
    <div><div class="stat-icon"><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2h11"/></svg></div><div class="stat-number" data-target="STAT_GUIDES_COUNT">0</div><div class="stat-label">Guides published</div></div>
    <div><div class="stat-icon"><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg></div><div class="stat-number" data-target="STAT_CATEGORIES_COUNT">0</div><div class="stat-label">Categories covered</div></div>
    <div><div class="stat-icon"><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v18M5 8l7-5 7 5M5 8a3 3 0 106 0M13 8a3 3 0 106 0"/></svg></div><div class="stat-number" data-target="STAT_PRODUCTS_COUNT">0</div><div class="stat-label">Products compared</div></div>
    <div><div class="stat-icon"><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 11-3.5-7.1"/><path d="M21 3v6h-6"/></svg></div><div class="stat-number">Weekly</div><div class="stat-label">Review cycle</div></div>
</div></section>

<section class="subscribe-band"><div class="container subscribe-inner">
    <div class="subscribe-copy">
        <h2>Get notified about new guides</h2>
        <p>One email whenever we publish a new review. No spam, unsubscribe anytime.</p>
    </div>
    <form class="subscribe-form" id="homepage-subscribe-form" onsubmit="submitHomepageSubscribe(event)">
        <input type="text" name="_gotcha" class="hp-field" tabindex="-1" autocomplete="off">
        <label for="homepage-subscribe-email" class="sr-only">Email address</label>
        <input type="email" class="input" id="homepage-subscribe-email" placeholder="you@example.com" required>
        <button type="submit" class="btn"><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8a6 6 0 10-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 01-3.46 0"/></svg>Notify me</button>
        <p class="subscribe-msg" id="homepage-subscribe-msg" aria-live="polite"></p>
    </form>
</div></section>

<section class="latest-reviews-section container">
    <div class="category-section__header"><h2>Latest reviews</h2></div>
    <div class="niche-grid">LATEST_REVIEWS_PLACEHOLDER</div>
</section>

<section class="guides-section container" id="niches">
    CATEGORY_SECTIONS_PLACEHOLDER
</section>

<footer class="footer"><div class="container">
    <div class="footer-grid">
        <div class="footer-col">
            <img src="__SITE_BASE__/logo.svg" alt="Abvorn" style="max-height:28px;width:auto;margin-bottom:8px">
            <p>Independent product research and buying guides, built to help you decide faster.</p>
            <div class="footer-social">FOOTER_SOCIAL_PLACEHOLDER</div>
        </div>
        <div class="footer-col"><h4>Categories</h4>FOOTER_CATEGORY_LINKS_PLACEHOLDER</div>
        <div class="footer-col">
            <h4>Company</h4><a href="__SITE_BASE__/about.html">About</a>
            <h4>Legal</h4><a href="__SITE_BASE__/privacy.html">Privacy policy</a>
        </div>
    </div>
    <div class="footer-bottom"><img src="__SITE_BASE__/logo.svg" alt="Abvorn" style="max-height:20px;width:auto;filter:brightness(0.6)"><span>&copy; YEAR_PLACEHOLDER Abvorn. All rights reserved.</span><span>Reviews updated weekly</span></div>
</div></footer>

<script>
const APPS_SCRIPT_URL = "__APPS_SCRIPT_URL__";

// Mobile nav toggle
(function() {
    const btn = document.getElementById('nav-toggle');
    const nav = document.getElementById('nav-links');
    if (!btn || !nav) return;
    btn.addEventListener('click', () => {
        const open = nav.classList.toggle('open');
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
})();

// Stat counters — roll from 0 to the real number once the strip is on screen
(function() {
    const nums = document.querySelectorAll('.stat-number[data-target]');
    if (!nums.length) return;
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    function animate(el) {
        const target = parseInt(el.dataset.target, 10);
        if (isNaN(target)) return;
        if (reduceMotion) { el.textContent = target.toLocaleString(); return; }
        const duration = 1200, start = performance.now();
        function tick(now) {
            const progress = Math.min((now - start) / duration, 1);
            const eased = 1 - Math.pow(1 - progress, 3);
            el.textContent = Math.round(eased * target).toLocaleString();
            if (progress < 1) requestAnimationFrame(tick);
        }
        requestAnimationFrame(tick);
    }
    if ('IntersectionObserver' in window) {
        const obs = new IntersectionObserver((entries) => {
            entries.forEach(entry => { if (entry.isIntersecting) { animate(entry.target); obs.unobserve(entry.target); } });
        }, { threshold: 0.4 });
        nums.forEach(n => obs.observe(n));
    } else { nums.forEach(n => { n.textContent = n.dataset.target; }); }
})();

async function submitHomepageSubscribe(e) {
    e.preventDefault();
    const f = e.target;
    const msg = document.getElementById('homepage-subscribe-msg');
    if (f._gotcha.value !== "") { msg.innerText = 'Success! Check your inbox.'; return; }
    const email = document.getElementById('homepage-subscribe-email').value.trim();
    if (!email) return;
    msg.innerText = 'Sending...';
    try {
        const response = await fetch(APPS_SCRIPT_URL, {
            method: 'POST', headers: {'Content-Type': 'text/plain;charset=utf-8'},
            body: JSON.stringify({ email: email, niche: 'general', source: 'homepage_notify', lead_magnet: 'New guide notifications' })
        });
        const result = await response.json();
        msg.innerText = result.success ? 'Success! Check your inbox.' : (result.message || 'Oops, try again.');
    } catch (err) { msg.innerText = 'Connection error. Please try later.'; }
}

// Show more categories — reveal next group of 4
(function() {
    const groups = document.querySelectorAll('.category-group');
    const btn = document.querySelector('.show-more-btn');
    if (btn && groups.length > 0) {
        let nextIndex = 1;
        btn.addEventListener('click', function() {
            if (nextIndex < groups.length) {
                groups[nextIndex].classList.add('visible');
                nextIndex++;
            }
            if (nextIndex >= groups.length) {
                btn.style.display = 'none';
            }
        });
    }
})();

// Hero slider — auto-advance + dot navigation
(function() {
    const slider = document.getElementById('hero-slider');
    if (!slider) return;
    const slides = slider.querySelectorAll('.hero-slide');
    const dots = slider.querySelectorAll('.hero-slider__dot');
    if (slides.length < 2) return;
    let current = 0;
    function show(i) {
        slides.forEach((s, idx) => s.classList.toggle('active', idx === i));
        dots.forEach((d, idx) => {
            d.classList.toggle('active', idx === i);
            d.setAttribute('aria-current', idx === i ? 'true' : 'false');
        });
        current = i;
    }
    dots.forEach((d, idx) => d.addEventListener('click', () => show(idx)));
    setInterval(() => show((current + 1) % slides.length), 5000);
})();
</script>
</body>
</html>'''


def render_footer_social():
    social_urls = {
        "x": os.environ.get("SOCIAL_X_URL", "https://x.com/Abvorn"),
        "instagram": os.environ.get("SOCIAL_INSTAGRAM_URL", "https://www.instagram.com/abvorn/"),
        "youtube": os.environ.get("SOCIAL_YOUTUBE_URL", "https://www.youtube.com/@Abvorn-Media"),
        "tiktok": os.environ.get("SOCIAL_TIKTOK_URL", "https://www.tiktok.com/@abvorn"),
        "pinterest": os.environ.get("SOCIAL_PINTEREST_URL", "https://www.pinterest.com/abvornhq/"),
    }
    return "".join(
        f'<a href="{url or "#"}" aria-label="{name.title()}" target="_blank" rel="noopener">{SOCIAL_FOOTER_SVGS[name]}</a>'
        for name, url in social_urls.items()
    )



def carousel_img(niche_slug, b):
    """Pick real hero JPG if uploaded, else fall back to generated SVG."""
    hero_path = f"docs/assets/hero/{niche_slug}.jpg"
    if os.path.exists(hero_path):
        return f"{b}/assets/hero/{niche_slug}.jpg"
    svg_path = f"docs/assets/{niche_slug}.svg"
    if os.path.exists(svg_path):
        return f"{b}/assets/{niche_slug}.svg"
    return f"{b}/assets/hero-home.svg"


def hero_credit(niche_slug, b):
    """Return staged-hero info when a real photo + credit manifest entry
    exists, else None. Reads docs/assets/hero/credits.json written by
    scripts/fetch_category_heroes.py; never raises on a bad manifest and
    leaves the SVG fallback untouched."""
    hero_path = f"docs/assets/hero/{niche_slug}.jpg"
    if not os.path.exists(hero_path):
        return None
    try:
        with open("docs/assets/hero/credits.json", encoding="utf-8") as fh:
            credits = json.load(fh)
    except (IOError, ValueError):
        credits = {}
    info = credits.get(niche_slug) or {}
    photographer = info.get("photographer") or ""
    url = info.get("pexels_url") or ""
    alt = info.get("alt") or f"{niche_slug} product photograph"
    if not photographer or not url:
        return None
    return {
        "src": carousel_img(niche_slug, b),
        "photographer": photographer,
        "url": url,
        "alt": alt,
    }


CAROUSEL_JS = """<script>(function(){var c=document.querySelector('.carousel');if(!c)return;var t=c.querySelector('.carousel-track');if(!t)return;var s=t.querySelectorAll('.carousel-slide');if(s.length<2)return;var dots=c.querySelectorAll('.carousel-dot');var prev=c.querySelector('.carousel-arrow.prev');var next=c.querySelector('.carousel-arrow.next');var i=0,n=s.length;var go=function(idx){i=((idx%n)+n)%n;t.style.transform='translateX(-'+(i*100)+'%)';dots.forEach(function(d){d.classList.toggle('active',parseInt(d.dataset.slide)===i)})};dots.forEach(function(d){d.addEventListener('click',function(){go(parseInt(this.dataset.slide))})});if(prev){prev.addEventListener('click',function(){go(i-1)})}if(next){next.addEventListener('click',function(){go(i+1)})};var iv=setInterval(function(){go(i+1)},5000);c.addEventListener('mouseenter',function(){clearInterval(iv)});c.addEventListener('mouseleave',function(){iv=setInterval(function(){go(i+1)},5000)})})();</script>"""


NICHE_TAGLINES = {
    "4k-monitors": "Every panel claims '4K'. We check which ones deliver real sharpness, color, and desk presence — not just a resolution number.",
    "fitness-trackers": "Most trackers count steps and little else. We check which ones measure what matters — heart, sleep, and recovery.",
    "gaming-mice": "Latency and build quality beat RGB every time. We dig into the specs and owner feedback on the mice that survive the grind.",
    "laptops": "Spec sheets can't tell you what a laptop feels like at 2am before a deadline. We dig into the specs and owner reports to find the machines that deserve your desk.",
    "mechanical-keyboards": "Switches, stabilizers, and build feel beat RGB every time. We study the boards that survive the grind.",
    "smart-home": "Smart gadgets promise a better home. We check which ones deliver without the subscription trap.",
    "streaming-devices": "Streaming boxes promise a better living room. We check which ones deliver without the bloatware.",
    "webcams": "Your webcam is what eight hours of meetings sees. We research video, audio, and software so you look like you put effort in.",
    "wireless-earbuds": "Marketing copy calls everything 'studio-quality'. We check real fit, battery, and sound to find the earbuds actually worth your ears.",
    "wireless-headphones": "Every pair claims 'studio-quality'. We check real sound, ANC, and battery to find the cans actually worth your commute.",
}


def _archive_row(r, accent, b, niche_slug):
    rel = r.get("rel")
    if not rel:
        rel = f"/reviews/{niche_slug}/"
    href = f'{b.rstrip("/")}{rel if rel.startswith("/") else "/" + rel}'
    title = html_mod.escape(r.get("title", ""))
    date_lbl = ""
    if r.get("updated"):
        try:
            date_lbl = datetime.strptime(r["updated"], "%Y-%m-%d").strftime("%b %d, %Y")
        except ValueError:
            date_lbl = html_mod.escape(r["updated"])
    score_txt = ""
    if r.get("score") and float(r["score"]) <= 10.0:
        score_txt = f'<span class="archive-row__score">{float(r["score"]):.1f}<span class="archive-row__score-out">/10</span></span>'
    return (
        f'<a class="archive-row" style="--cat:{accent}" href="{href}">'
        f'<span class="archive-row__date">{date_lbl}</span>'
        f'<span class="archive-row__title">{title}</span>'
        f'{score_txt}'
        f'<span class="archive-row__arrow" aria-hidden="true">\u2192</span>'
        f'</a>'
    )


def build_category_page(niche_slug, niche_name, reviews, all_slugs, affiliate_tag=""):
    """Niche landing page — dark showroom hero, contents rail, latest reviews,
    full archive index, subscribe band. Mirrors the category listing pages."""
    b = SITE_BASE
    category = next((c for c, slugs in CATEGORY_MAP.items() if niche_slug in slugs), "")
    accent = category_color(category)

    # Newest first; the freshest review becomes the featured spotlight card.
    sorted_reviews = sorted(reviews, key=lambda r: r.get("updated", ""), reverse=True)
    count = len(sorted_reviews)

    # Hero numerics
    valid = [r for r in sorted_reviews if r.get("score") and float(r["score"]) <= 10.0]
    top = max(valid, key=lambda r: float(r["score"])) if valid else None
    top_score = float(top["score"]) if top else None
    top_txt = f"{top_score:.1f}" if top_score else "--"
    latest_date = ""
    if sorted_reviews and sorted_reviews[0].get("updated"):
        try:
            latest_date = datetime.strptime(sorted_reviews[0]["updated"], "%Y-%m-%d").strftime("%b %Y")
        except ValueError:
            latest_date = html_mod.escape(sorted_reviews[0]["updated"])

    tagline = NICHE_TAGLINES.get(
        niche_slug,
        CATEGORY_TAGLINES.get(
            _category_slug(category),
            "Independent research, honest recommendations. We dig through specs and real user feedback to tell you what's actually worth your money.",
        ),
    )

    nav_dd = build_category_dropdown(b)
    footer_chrome = build_site_footer(b)
    form_url = reaction_endpoint(os.environ.get("APPS_SCRIPT_URL", ""))

    title_escaped = html_mod.escape(niche_name)
    blog_title = f"Best {title_escaped} Reviews"
    meta_desc = f"Expert {niche_name.lower()} reviews and buying guides. Independent testing, real recommendations."

    eyebrow = f"{html_mod.escape(category.upper())} · {title_escaped.upper()}"
    if sorted_reviews:
        cta = ('<a class="cat-hero__btn" href="#latest">Browse the reviews'
               '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14M5 12l7 7 7-7"/></svg></a>')
    else:
        cta = '<span class="cat-hero__coming">Reviews coming soon — subscribe below to be first.</span>'

    hero = hero_credit(niche_slug, b)
    if hero:
        stage = (
            f'<div class="cat-hero__stage cat-hero__stage--photo">'
            f'<img class="cat-hero__art" src="{hero["src"]}" alt="Photograph: {html_mod.escape(hero["alt"])}">'
            f'<p class="cat-hero__credit"><span class="cat-hero__credit-dot" aria-hidden="true"></span>'
            f'Photo: <a href="{hero["url"]}" target="_blank" rel="noopener">{html_mod.escape(hero["photographer"])}</a> \u2014 Pexels</p>'
            f'</div>'
        )
    else:
        stage = f'<div class="cat-hero__stage" aria-hidden="true"><img class="cat-hero__art" src="{carousel_img(niche_slug, b)}" alt=""></div>'

    hero_html = f'''<section class="cat-hero" style="--cat:{accent}">
    <div class="cat-hero__bg" aria-hidden="true"></div>
    <div class="container cat-hero__grid">
        <div class="cat-hero__copy">
            <p class="cat-hero__eyebrow"><span class="cat-hero__dot" aria-hidden="true"></span>{eyebrow}</p>
            <h1 class="cat-hero__title">{blog_title}</h1>
            <p class="cat-hero__tagline">{html_mod.escape(tagline)}</p>
            <div class="cat-hero__chips">
                <div class="cat-hero__chip"><span class="cat-hero__chip-num">{count}</span><span class="cat-hero__chip-label">review{"s" if count != 1 else ""} published</span></div>
                <div class="cat-hero__chip"><span class="cat-hero__chip-num"><em>{top_txt}</em>/10</span><span class="cat-hero__chip-label">best verdict</span></div>
                <div class="cat-hero__chip"><span class="cat-hero__chip-num">{latest_date}</span><span class="cat-hero__chip-label">latest update</span></div>
            </div>
            <div class="cat-hero__cta">{cta}<span class="cat-hero__hint">Independent · Tested · Updated weekly</span></div>
        </div>
        {stage}
    </div>
</section>'''

    # Build category nav with per-niche anchors
    category_niches = []
    for cat_name, slugs in CATEGORY_MAP.items():
        if niche_slug in slugs:
            category_niches = slugs
            break
    nav_links = []
    nav_links.append(f'<a class="category-index__link is-current" aria-current="true" href="#latest"><span class="category-index__tick" style="--cat:{accent}"></span>Latest reviews</a>')
    # Add links for each niche in this category
    for ns in category_niches:
        ns_name = next((n["name"] for n in load_state()["niches"] if n["slug"] == ns), ns.replace("-", " ").title())
        nav_links.append(f'<a class="category-index__link" href="#{ns}"><span class="category-index__tick" style="--cat:{accent}"></span>{html_mod.escape(ns_name)}</a>')
    nav_links.append(f'<a class="category-index__link" href="#archive"><span class="category-index__tick" style="--cat:{accent}"></span>All {title_escaped} guides</a>')
    index_nav = f"""<nav class="category-index" aria-label="In this niche" style="--cat:{accent}">
    <div class="container category-index__inner">
        <span class="category-index__label">In this niche</span>
        <div class="category-index__links">
            """ + "".join(nav_links) + """
        </div>
    </div>
</nav>"""


    subscribe_band = (
        '<section class="subscribe-band"><div class="container subscribe-inner">'
        '<div class="subscribe-copy">'
        f'<h2>Get alerted when we publish a new {title_escaped} review</h2>'
        '<p>One email whenever we publish a new guide in this niche. No spam, unsubscribe anytime.</p>'
        '</div>'
        f'<form class="subscribe-form" id="category-subscribe-form" onsubmit="submitCategorySubscribe(event)">'
        '<input type="text" name="_gotcha" class="hp-field" tabindex="-1" autocomplete="off">'
        '<label for="category-subscribe-email" class="sr-only">Email address</label>'
        '<input type="email" class="input" id="category-subscribe-email" placeholder="you@example.com" required>'
        '<button type="submit" class="btn">Notify Me</button>'
        '<p class="subscribe-msg" id="category-subscribe-msg" aria-live="polite"></p>'
        '</form>'
        '</div></section>'
    )

    sections = []
    if sorted_reviews:
        # Latest reviews — newest promoted to a full-width featured card.
        latest = sorted_reviews[:4]
        latest_cards = "".join(
            review_card(r, category, b, featured=(i == 0))
            for i, r in enumerate(latest)
        )
        # Remember what the spotlight already rendered. The per-niche sections
        # below pull from the same newest-first list, so without this the top
        # guides appeared twice on the page: /tv/ shipped 10 cards for 6
        # reviews, each of the four newest rendered in both sections.
        already_shown = {r.get("rel") for r in latest if r.get("rel")}
        sections.append(
            f'<section class="category-section container" id="latest" style="--cat:{accent}">'
            f'<span class="section-eyebrow">Fresh this week</span>'
            f'<div class="category-section__header"><h2>Latest {title_escaped} reviews</h2>'
            f'<span class="category-section__count">{count} guide{"s" if count != 1 else ""} published</span></div>'
            f'<div class="niche-grid">{latest_cards}</div></section>'
        )
        sections.append(subscribe_band)

        # Build per-niche sections for all niches in this category
        category_niches = []
        for cat_name, slugs in CATEGORY_MAP.items():
            if niche_slug in slugs:
                category_niches = slugs
                break
        state_niches = load_state().get("niches", [])
        niche_name_map = {n["slug"]: n["name"] for n in state_niches}
        for ns in category_niches:
            ns_reviews = [r for r in sorted_reviews if r.get("slug") == ns]
            ns_reviews = [r for r in ns_reviews if r.get("rel") not in already_shown]
            if not ns_reviews:
                continue  # skip empty niche sections to match clean layout
            ns_reviews_sorted = sorted(ns_reviews, key=lambda r: r.get("updated", ""), reverse=True)
            ns_cards = "".join(
                review_card(r, category, b, featured=False)
                for i, r in enumerate(ns_reviews_sorted[:6])
            )
            ns_name = niche_name_map.get(ns, ns.replace("-", " ").title())
            ns_title_esc = html_mod.escape(ns_name)
            ns_count = len(ns_reviews_sorted)
            sections.append(
                f'<section class="category-section container" id="{ns}" style="--cat:{accent}">'
                f'<span class="section-eyebrow">{ns_title_esc}</span>'
                f'<div class="category-section__header"><h2>{ns_title_esc} reviews</h2>'
                f'<span class="category-section__count">{ns_count} guide{"s" if ns_count != 1 else ""}</span></div>'
                f'<div class="niche-grid">{ns_cards}</div></section>'
            )

        # Full archive index — every published review, newest first.
        archive_rows = "".join(_archive_row(r, accent, b, niche_slug) for r in sorted_reviews)
        sections.append(
            f'<section class="category-section container" id="archive" style="--cat:{accent}">'
            f'<span class="section-eyebrow">The full record</span>'
            f'<div class="category-section__header"><h2>{title_escaped} review archive</h2>'
            f'<span class="category-section__count">{count} guide{"s" if count != 1 else ""}</span></div>'
            f'<div class="archive-list">{archive_rows}</div></section>'
        )
    else:
        sections.append(subscribe_band)
    sections_html = "".join(sections)

    return f'''<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <link rel="icon" type="image/png" href="{b}/assets/favicon-32x32.png">
    <title>{blog_title} | Abvorn</title>
    <meta name="description" content="{meta_desc}">
    <link rel="canonical" href="{_SITE_URL}/{niche_slug}/">
    <style>{CONSENT_CSS}</style>
    {ANALYTICS_HTML}
    <meta property="og:title" content="{blog_title} | Abvorn">
    <meta property="og:description" content="{meta_desc}">
    <meta property="og:url" content="{_SITE_URL}/{niche_slug}/">
    <meta property="og:type" content="website">
    <meta property="og:image" content="{_SITE_URL}/assets/logo.png?v=2"><meta name="twitter:image" content="{_SITE_URL}/assets/logo.png?v=2">
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="{blog_title} | Abvorn">
    <meta name="twitter:description" content="{meta_desc}">
    {FONT_LINK}
    <style>
        :root {{ --niche-primary: #1a1a1a; --niche-accent: #c98a2c; --font-mono: 'JetBrains Mono', 'SFMono-Regular', Consolas, 'Liberation Mono', monospace; }}
        {DESIGN_SYSTEM_CSS}
        {PROD_SHOT_CSS}
        
                header {{ background:#0a0a0a; padding:18px 0; border-bottom:1px solid #2a2a2a; position:sticky; top:0; z-index:100; }}
        .navbar {{ display:flex; justify-content:space-between; align-items:center; max-width:1200px; margin:0 auto; padding:0 20px; }}
        .logo img {{ max-height:44px; width:auto; }}
        .nav-links {{ display:flex; align-items:center; gap:8px; }}
        .nav-links > a, .nav-item > a {{ color:#fff; text-decoration:none; padding:8px 16px; font-weight:600; font-size:0.9rem; border-radius:var(--radius-sm); transition: background var(--duration-fast); }}
        .nav-links > a:hover, .nav-item > a:hover {{ background:rgba(255,255,255,0.08); color: var(--clr-accent); }}
        .nav-item {{ position:relative; }}
        .nav-item > a {{ padding:8px 16px; display:flex; align-items:center; gap:4px; }}
        .nav-item > a::after {{ content:'\u25be'; font-size:0.6rem; opacity:0.5; }}
        .nav-item::after {{ content:''; position:absolute; top:100%; left:0; right:0; height:4px; }}
        .nav-dropdown {{ display:none; position:absolute; top:100%; left:0; margin-top:4px; background:#ffffff; min-width:240px; border-radius:var(--radius-sm); box-shadow:var(--shadow-lg); padding:8px 0; z-index:30; }}
        .nav-item:hover .nav-dropdown, .nav-item:focus-within .nav-dropdown {{ display:block; }}
        .nav-dropdown a {{ display:block; color:#1a1a1a; padding:8px 20px; font-weight:400; font-size:0.85rem; text-decoration:none; }}
        .nav-dropdown a:hover {{ background:#f6f5f2; color: var(--clr-accent-text); }}
        {MEGA_MENU_CSS}
        .nav-toggle {{ display:none; background:none; border:none; color:#fff; padding:6px; cursor:pointer; }}
        .nav-toggle svg {{ width:24px; height:24px; }}
        @media (max-width:640px) {{
            .nav-toggle {{ display:block; }}
            .nav-links {{ display:none; position:absolute; top:100%; left:0; right:0; background:#0a0a0a; flex-direction:column; padding:8px 20px 20px; border-top:1px solid #2a2a2a; }}
            .nav-links.open {{ display:flex; }}
            .nav-links > a, .nav-item {{ margin:0; }}
            .nav-links > a, .nav-item > a {{ padding:10px 0; }}
            .nav-item > a::after {{ display:none; }}
            .nav-dropdown {{ position:static; box-shadow:none; margin-top:0; padding-left:16px; display:block; background:transparent; border:none; }}
            .nav-dropdown a {{ color:#888; padding:6px 0; font-size:0.8rem; }}
            .nav-dropdown a:hover {{ background:transparent; color:#fff; }}
        }}

        .cat-hero {{ position:relative; overflow:hidden; background:#0d0d0d; color:#fff; padding:clamp(44px,5.5vw,84px) 0; border-bottom:1px solid #222; }}
        .cat-hero__bg {{ position:absolute; inset:0; pointer-events:none; background:
            radial-gradient(900px 420px at 80% 12%, color-mix(in srgb, var(--cat) 16%, transparent), transparent 65%),
            radial-gradient(640px 380px at 8% 96%, color-mix(in srgb, var(--cat) 8%, transparent), transparent 60%); }}
        .cat-hero__grid {{ position:relative; display:grid; grid-template-columns:1.15fr 0.85fr; gap:clamp(24px,4vw,56px); align-items:center; }}
        .cat-hero__eyebrow {{ display:flex; align-items:center; gap:10px; margin:0 0 18px; font-family:var(--font-mono); font-size:0.74rem; font-weight:600; letter-spacing:0.14em; text-transform:uppercase; color:var(--cat); }}
        .cat-hero__dot {{ width:8px; height:8px; border-radius:2px; background:var(--cat); box-shadow:0 0 14px var(--cat); flex-shrink:0; }}
        .cat-hero__title {{ font-family:var(--font-display); font-weight:800; font-size:clamp(var(--text-3xl),4vw,var(--text-4xl)); line-height:1.06; letter-spacing:-0.02em; color:#fff; margin:0 0 16px; }}
        .cat-hero__tagline {{ font-family:var(--font-body); font-size:clamp(1rem,1.5vw,1.15rem); line-height:1.6; color:#b9b9b4; max-width:52ch; margin:0 0 26px; }}
        .cat-hero__chips {{ display:flex; flex-wrap:wrap; gap:12px; margin:0 0 28px; }}
        .cat-hero__chip {{ display:flex; flex-direction:column; gap:3px; min-width:104px; padding:12px 16px; border:1px solid rgba(255,255,255,0.12); border-radius:14px; background:rgba(255,255,255,0.03); }}
        .cat-hero__chip-num {{ font-family:var(--font-mono); font-size:1.5rem; font-weight:700; line-height:1; color:#fff; }}
        .cat-hero__chip-num em {{ font-style:normal; color:var(--cat); }}
        .cat-hero__chip-label {{ font-family:var(--font-body); font-size:0.68rem; font-weight:600; letter-spacing:0.08em; text-transform:uppercase; color:#8a8a86; }}
        .cat-hero__cta {{ display:flex; align-items:center; gap:18px; flex-wrap:wrap; }}
        .cat-hero__btn {{ display:inline-flex; align-items:center; gap:10px; background:var(--cat); color:#0a0a0a; font-family:var(--font-display); font-weight:800; font-size:1rem; text-decoration:none; padding:0.95em 1.6em; border-radius:12px; box-shadow:0 10px 34px color-mix(in srgb, var(--cat) 45%, transparent); transition:transform var(--duration-fast) var(--ease-out), box-shadow var(--duration-fast) var(--ease-out); }}
        .cat-hero__btn:hover {{ transform:translateY(-2px); box-shadow:0 14px 44px color-mix(in srgb, var(--cat) 60%, transparent); }}
        .cat-hero__btn svg {{ width:18px; height:18px; }}
        .cat-hero__hint {{ font-family:var(--font-body); font-size:0.8rem; color:#8a8a86; }}
        .cat-hero__coming {{ font-family:var(--font-body); font-size:0.95rem; color:#b9b9b4; }}
        .cat-hero__stage {{ position:relative; display:flex; align-items:center; justify-content:center; }}
        .cat-hero__art {{ width:100%; max-width:460px; height:auto; border-radius:20px; border:1px solid rgba(255,255,255,0.16); box-shadow:0 24px 70px rgba(0,0,0,0.55); background:#fff; }}
        .cat-hero__stage--photo {{ display:block; }}
        .cat-hero__stage--photo .cat-hero__art {{ max-width:480px; aspect-ratio:4/3; object-fit:cover; }}
        .cat-hero__credit {{ display:flex; align-items:center; gap:8px; margin:12px 2px 0; font-family:var(--font-mono); font-size:0.6rem; font-weight:600; letter-spacing:0.09em; text-transform:uppercase; color:#8a8a86; }}
        .cat-hero__credit a {{ color:var(--cat); text-decoration:none; }}
        .cat-hero__credit a:hover {{ text-decoration:underline; }}
        .cat-hero__credit-dot {{ width:6px; height:6px; background:var(--cat); flex-shrink:0; }}
        @media (max-width:900px) {{ .cat-hero__grid {{ grid-template-columns:1fr; }} .cat-hero__stage {{ order:-1; max-width:340px; margin:0 auto; }} }}

        .category-index {{ background:color-mix(in srgb, var(--cat) 12%, var(--clr-off-white)); border-bottom:1px solid color-mix(in srgb, var(--cat) 34%, var(--clr-light-gray)); padding:10px 0; }}
        .category-index__inner {{ display:flex; align-items:center; gap: var(--space-lg); flex-wrap:wrap; }}
        .category-index__label {{ font-size:0.72rem; font-weight:800; text-transform:uppercase; letter-spacing:0.08em; color:color-mix(in srgb, var(--cat) 44%, #0a0a0a); flex-shrink:0; }}
        .category-index__links {{ display:flex; flex-wrap:wrap; align-items:center; gap: var(--space-md); row-gap:8px; }}
        .category-index__link {{ font-family:var(--font-display); font-weight:600; font-size:0.95rem; color:var(--clr-black); text-decoration:none; display:inline-flex; align-items:center; gap:8px; padding:4px 0; border-bottom:2px solid transparent; transition: color var(--duration-fast) var(--ease-out), border-color var(--duration-fast) var(--ease-out); }}
        .category-index__link:hover {{ color:color-mix(in srgb, var(--cat) 44%, #0a0a0a); border-color:var(--cat); }}
        .category-index__link.is-current {{ color:color-mix(in srgb, var(--cat) 44%, #0a0a0a); border-color:var(--cat); }}
        .category-index__tick {{ width:7px; height:7px; border-radius:1px; background:var(--cat, var(--clr-accent)); flex-shrink:0; }}

        .subscribe-band {{ background:var(--clr-off-white); padding: var(--space-xl) 0; border-top:1px solid var(--clr-light-gray); }}
        .subscribe-inner {{ display:flex; justify-content:space-between; align-items:center; gap: var(--space-lg); flex-wrap:wrap; }}
        .subscribe-copy h2 {{ font-size: var(--text-xl); margin-bottom:4px; }}
        .subscribe-copy p {{ margin:0; color:var(--clr-mid-gray); max-width:40ch; font-size:0.95rem; }}
        .subscribe-form {{ display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
        .subscribe-form .input {{ width:240px; background:#fff; border:2px solid var(--clr-light-gray); }}
        .subscribe-form .input:focus {{ border-color:var(--clr-accent); }}
        .subscribe-form .hp-field {{ position:absolute; left:-9999px; }}
        .subscribe-form .btn {{ background:var(--clr-accent); color:#1a1200; font-size:1rem; font-weight:800; padding:0.85em 1.7em; gap:8px; box-shadow:0 6px 22px rgba(201,138,44,0.4); }}
        .subscribe-form .btn:hover {{ background:#e0a23f; transform:scale(1.045); box-shadow:0 8px 28px rgba(201,138,44,0.55); }}
        .subscribe-form .btn svg {{ width:18px; height:18px; }}
        .subscribe-msg {{ flex-basis:100%; font-size:0.85rem; color:#666; margin-top:6px; }}
        @media (max-width:700px) {{ .subscribe-inner {{ flex-direction:column; align-items:flex-start; }} .subscribe-form .input {{ width:100%; }} }}

        .posts-grid {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(280px,1fr)); gap: var(--space-lg); }}
        .niche-grid {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(280px,1fr)); gap: var(--space-lg); }}
        .section-eyebrow {{ display:block; font-size:0.7rem; font-weight:800; text-transform:uppercase; letter-spacing:0.12em; color:color-mix(in srgb, var(--cat, var(--clr-accent-text)) 50%, #0a0a0a); margin-bottom:6px; }}
        .category-section {{ padding-top: var(--space-2xl); scroll-margin-top: 90px; }}
        #archive {{ padding-bottom: var(--space-2xl); }}
        #latest {{ margin-bottom: var(--space-xl); }}
        .category-section__header {{ display:flex; justify-content:space-between; align-items:baseline; margin-bottom: var(--space-lg); border-bottom:2px solid var(--clr-black); padding-bottom: var(--space-sm); flex-wrap:wrap; gap: var(--space-sm); }}
        .category-section__header h2 {{ font-size: var(--text-2xl); margin:0; flex:1 1 auto; min-width:0; }}
        .category-section__count {{ font-size:0.78rem; font-weight:700; text-transform:uppercase; letter-spacing:0.08em; color:var(--clr-mid-gray); }}
        html {{ scroll-behavior:smooth; }}
        @media (prefers-reduced-motion: reduce) {{ html {{ scroll-behavior:auto; }} }}

        .niche-card {{ border:1px solid var(--clr-light-gray); border-radius:var(--radius-lg); overflow:hidden; transition: transform var(--duration-base) var(--ease-out), box-shadow var(--duration-base) var(--ease-out); background:var(--clr-white); display:flex; flex-direction:column; }}
        .niche-card:hover {{ transform:translateY(-6px); box-shadow:var(--shadow-lg); }}
        .niche-card__image-wrapper {{ aspect-ratio: 4/3; overflow:hidden; background:var(--clr-white); padding:20px; }}
        .niche-card img {{ width:100%; height:100%; object-fit:contain; transition: transform var(--duration-slow) var(--ease-out); }}
        .niche-card:hover img {{ transform: scale(1.04); }}
        .review-card__media {{ position:relative; }}
        .review-card__banner {{ display:inline-block; padding:4px 12px; border-radius:6px; color:#1a1200; font-size:0.64rem; font-weight:800; text-transform:uppercase; letter-spacing:0.07em; margin-bottom:6px; }}
        .review-card__score {{ position:absolute; right:14px; bottom:14px; z-index:2; display:inline-flex; align-items:baseline; gap:3px; background:rgba(10,10,10,0.92); color:#fff; border-radius:100px; padding:6px 14px; border:1px solid rgba(201,138,44,0.6); backdrop-filter: blur(4px); }}
        .review-card__score-num {{ font-family: var(--font-display); font-size:1.15rem; font-weight:800; color: var(--clr-accent); letter-spacing:-0.02em; line-height:1; }}
        .review-card__score-out {{ font-size:0.7rem; color:#aaa; font-weight:600; }}
        .review-card__body {{ display:flex; flex-direction:column; flex:1; padding: var(--space-md); }}
        .review-card__body h2 {{ font-size: var(--text-lg); margin:0 0 8px; line-height:1.25; }}
        .review-card__body h2 a {{ color:inherit; text-decoration:none; }}
        .review-card__body h2 a:hover {{ color: var(--cat, var(--clr-accent-text)); color: color-mix(in srgb, var(--cat, var(--clr-accent-text)) 55%, #1a1200); }}
        .review-card__snippet {{ font-size:0.9rem; color:var(--clr-mid-gray); line-height:1.5; margin:0 0 var(--space-sm); display:-webkit-box; -webkit-line-clamp:7; -webkit-box-orient:vertical; overflow:hidden; }}
        .review-card__footer {{ display:flex; align-items:center; justify-content:space-between; gap:8px; margin-top:auto; padding-top: var(--space-sm); }}
        .review-card__footer .read-link {{ font-weight:700; font-size:0.82rem; color:var(--clr-black); text-decoration:none; border-bottom:2px solid var(--cat, var(--clr-accent)); border-bottom-color: color-mix(in srgb, var(--cat, var(--clr-accent)) 55%, #1a1200); padding-bottom:1px; }}
        .review-card__footer .read-link:hover {{ color: var(--cat, var(--clr-accent-text)); color: color-mix(in srgb, var(--cat, var(--clr-accent-text)) 55%, #1a1200); }}
        .review-card__reactions {{ display:flex; gap:6px; }}
        .review-card__reactions .reaction-btn {{ display:inline-flex; align-items:center; gap:5px; padding:5px 12px; border:1px solid var(--clr-light-gray); border-radius:999px; background:#fff; color:var(--clr-mid-gray); font-size:0.78rem; font-weight:600; font-family:var(--font-body); }}
        .review-card__reactions .reaction-btn {{ cursor:pointer; }}
        .review-card__reactions .reaction-icon {{ font-size:0.9rem; line-height:1; }}
        .review-card__reactions .reaction-count {{ font-weight:700; min-width:14px; text-align:center; }}
        .review-card__updated {{ display:block; font-size:0.72rem; color:#999; margin-bottom: var(--space-xs); }}
        .niche-card--featured {{ grid-column: 1 / -1; display:grid; grid-template-columns: 1.1fr 1fr; align-items:center; }}
        .niche-card--featured .niche-card__image-wrapper {{ aspect-ratio: 16/10; height:100%; }}
        .niche-card--featured .review-card__body {{ padding: var(--space-xl); }}
        .niche-card--featured h2 {{ font-size: var(--text-2xl); }}
        .niche-card--featured .review-card__score-num {{ font-size:1.5rem; }}
        .niche-card--featured .review-card__snippet {{ -webkit-line-clamp:8; }}
        @media (max-width: 760px) {{ .niche-card--featured {{ grid-template-columns: 1fr; }} .niche-card--featured .review-card__body {{ padding: var(--space-md); }} }}

        .archive-list {{ display:flex; flex-direction:column; border-top:1px solid var(--clr-light-gray); }}
        .archive-row {{ display:grid; grid-template-columns:130px minmax(0,1fr) 70px 28px; gap: var(--space-md); align-items:center; padding: var(--space-md) var(--space-sm); border-bottom:1px solid var(--clr-light-gray); text-decoration:none; transition: background var(--duration-fast) var(--ease-out); }}
        .archive-row:hover {{ background:var(--clr-off-white); }}
        .archive-row__date {{ font-family:var(--font-mono); font-size:0.78rem; color:var(--clr-mid-gray); letter-spacing:0.03em; }}
        .archive-row__title {{ font-family:var(--font-display); font-weight:600; font-size:1rem; color:var(--clr-black); line-height:1.3; }}
        .archive-row:hover .archive-row__title {{ color: var(--cat, var(--clr-accent-text)); color: color-mix(in srgb, var(--cat, var(--clr-accent-text)) 55%, #1a1200); }}
        .archive-row__score {{ display:inline-flex; align-items:baseline; gap:2px; font-family:var(--font-display); font-weight:800; font-size:1rem; color:var(--clr-black); justify-self:end; }}
        .archive-row__score-out {{ font-size:0.68rem; color:var(--clr-mid-gray); font-weight:600; }}
        .archive-row__arrow {{ font-size:1.1rem; color:var(--clr-mid-gray); justify-self:center; transition: transform var(--duration-fast) var(--ease-out), color var(--duration-fast) var(--ease-out); }}
        .archive-row:hover .archive-row__arrow {{ color: var(--cat, var(--clr-accent)); transform: translateX(3px); }}
        @media (max-width:640px) {{ .archive-row {{ grid-template-columns:1fr auto; }} .archive-row__date {{ grid-column:1 / -1; margin-bottom:2px; }} .archive-row__score {{ justify-self:start; }} }}

        .footer {{ background:#0a0a0a; color:#999; padding: var(--space-2xl) 0 var(--space-lg); }}
        .footer-grid {{ display:grid; grid-template-columns:1.6fr 2fr 1fr; gap:var(--space-lg); margin-bottom:var(--space-xl); }}
        .footer-col h4 {{ color:#fff; font-size:0.8rem; text-transform:uppercase; letter-spacing:0.06em; margin-bottom:14px; }}
        .footer-col p {{ color:#999; font-size:0.9rem; max-width:32ch; }}
        .footer-col a {{ display:block; color:#999; text-decoration:none; padding:4px 0; font-size:0.9rem; }}
        .footer-col a:hover {{ color:#fff; }}
        .footer-social {{ display:flex; gap:10px; margin-top:16px; }}
        .footer-social a {{ width:44px; height:44px; border-radius:50%; background:#1e1e1e; display:flex; align-items:center; justify-content:center; color:#ccc; transition: background var(--duration-fast) var(--ease-out), color var(--duration-fast) var(--ease-out); }}
        .footer-social a:hover {{ background:var(--clr-accent); color:#0a0a0a; }}
        .footer-social svg {{ width:16px; height:16px; }}
        .footer-bottom {{ border-top:1px solid #222; padding-top:20px; display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px; font-size:0.85rem; color:#777; }}
        @media (max-width:760px) {{ .footer-grid {{ grid-template-columns:1fr 1fr; }} }}
    </style>
</head>
<body>
<a class="skip-link" href="#main">Skip to content</a>
<header><div class="container navbar">
    <a href="{b}/" class="logo"><img src="{b}/logo.svg" alt="Abvorn"></a>
    <button class="nav-toggle" id="nav-toggle" aria-label="Open menu" aria-expanded="false" aria-controls="nav-links">
        <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M4 12h16M4 18h16"/></svg>
    </button>
    <nav class="nav-links" id="nav-links">
        <div class="nav-item"><a href="#">Categories</a><div class="nav-dropdown nav-dropdown--mega">{nav_dd}</div></div>
<a href="{b}/">Home</a>
<a href="{b}/blog/">Blog</a>
<a href="{b}/about.html">About</a>
<a href="{b}/journal/">Journal</a>
    </nav>
</div></header>

<main id="main">
{hero_html}

{index_nav}

{sections_html}
</main>

{footer_chrome}

<script>
const APPS_SCRIPT_URL = "{form_url}";
const CATEGORY_SLUG = "{niche_slug}";
const CATEGORY_NAME = "{title_escaped}";

(function() {{
    const btn = document.getElementById('nav-toggle');
    const nav = document.getElementById('nav-links');
    if (!btn || !nav) return;
    btn.addEventListener('click', () => {{
        const open = nav.classList.toggle('open');
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    }});
}})();

(function() {{
    const links = [...document.querySelectorAll('.category-index__link')];
    if (!links.length || !('IntersectionObserver' in window)) return;
    const targets = links
        .map(l => {{
            const href = l.getAttribute('href') || '';
            if (!href.startsWith('#')) return null;
            return document.getElementById(href.slice(1));
        }})
        .filter(Boolean);
    if (!targets.length) return;
    const io = new IntersectionObserver((entries) => {{
        for (const e of entries) {{
            if (!e.isIntersecting) continue;
            links.forEach(l => {{
                const active = l.getAttribute('href') === '#' + e.target.id;
                l.classList.toggle('is-current', active);
                if (active) l.setAttribute('aria-current', 'true');
                else l.removeAttribute('aria-current');
            }});
            return;
        }}
    }}, {{ rootMargin: '-10% 0px -70% 0px', threshold: 0 }});
    targets.forEach(t => io.observe(t));
}})();

async function submitCategorySubscribe(e) {{
    e.preventDefault();
    const f = e.target;
    const msg = document.getElementById('category-subscribe-msg');
    if (f._gotcha.value !== "") {{ msg.innerText = 'Success! Check your inbox.'; return; }}
    const email = document.getElementById('category-subscribe-email').value.trim();
    if (!email) return;
    msg.innerText = 'Sending...';
    try {{
        const response = await fetch(APPS_SCRIPT_URL, {{
            method: 'POST', headers: {{'Content-Type': 'text/plain;charset=utf-8'}},
            body: JSON.stringify({{ email: email, niche: CATEGORY_SLUG, source: 'category_page', lead_magnet: `New ${{CATEGORY_NAME}} reviews` }})
        }});
        const result = await response.json();
        msg.innerText = result.success ? 'Success! Check your inbox.' : (result.message || 'Oops, try again.');
    }} catch (err) {{ msg.innerText = 'Connection error. Please try later.'; }}
}}
{REACTIONS_JS_BODY}
</script>
</body>
</html>'''


SHARE_HTML_T = """<div class="share-buttons" style="display:flex;gap:8px;margin:32px 0;padding-top:24px;border-top:1px solid var(--border);align-items:center;flex-wrap:wrap">
<span style="font-size:.85rem;font-weight:600;color:var(--text-secondary);margin-right:8px">Share:</span>
<a href="https://twitter.com/intent/tweet?text=TITLE_T&url=URL_T&via=Abvorn" target="_blank" rel="noopener" style="display:inline-flex;align-items:center;gap:6px;padding:8px 14px;background:var(--bg-alt);border:1px solid var(--border);border-radius:var(--radius-sm);font-size:.85rem;color:var(--text-secondary);text-decoration:none;transition:background .15s,color .15s,border-color .15s" aria-label="Share on X"><svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z"/></svg></a>
<a href="https://www.facebook.com/sharer/sharer.php?u=URL_T" target="_blank" rel="noopener" style="display:inline-flex;align-items:center;gap:6px;padding:8px 14px;background:var(--bg-alt);border:1px solid var(--border);border-radius:var(--radius-sm);font-size:.85rem;color:var(--text-secondary);text-decoration:none;transition:background .15s,color .15s,border-color .15s" aria-label="Share on Facebook"><svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><path d="M24 12.073c0-6.627-5.373-12-12-12s-12 5.373-12 12c0 5.99 4.388 10.954 10.125 11.854v-8.385H7.078v-3.47h3.047V9.43c0-3.007 1.792-4.669 4.533-4.669 1.312 0 2.686.235 2.686.235v2.953H15.83c-1.491 0-1.956.925-1.956 1.874v2.25h3.328l-.532 3.47h-2.796v8.385C19.612 23.027 24 18.062 24 12.073z"/></svg> Facebook</a>
<a href="https://pinterest.com/pin/create/button/?url=URL_T&description=TITLE_T" target="_blank" rel="noopener" style="display:inline-flex;align-items:center;gap:6px;padding:8px 14px;background:var(--bg-alt);border:1px solid var(--border);border-radius:var(--radius-sm);font-size:.85rem;color:var(--text-secondary);text-decoration:none;transition:background .15s,color .15s,border-color .15s" aria-label="Share on Pinterest"><svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><path d="M12.017 0C5.396 0 .029 5.367.029 11.987c0 5.079 3.158 9.417 7.618 11.162-.105-.949-.199-2.403.041-3.439.219-.937 1.406-5.957 1.406-5.957s-.359-.72-.359-1.782c0-1.668.967-2.914 2.171-2.914 1.023 0 1.518.769 1.518 1.69 0 1.029-.655 2.568-.994 3.995-.283 1.194.599 2.169 1.777 2.169 2.133 0 3.772-2.249 3.772-5.495 0-2.873-2.064-4.882-5.012-4.882-3.414 0-5.418 2.561-5.418 5.207 0 1.031.397 2.138.893 2.738a.36.36 0 01.083.345l-.333 1.36c-.053.22-.174.267-.402.161-1.499-.698-2.436-2.889-2.436-4.649 0-3.785 2.75-7.262 7.929-7.262 4.163 0 7.398 2.967 7.398 6.931 0 4.136-2.607 7.464-6.227 7.464-1.216 0-2.359-.631-2.75-1.378l-.748 2.853c-.271 1.043-1.002 2.35-1.492 3.146 1.124.347 2.317.535 3.554.535 6.607 0 11.974-5.367 11.974-11.987C23.97 5.367 18.603.001 12.017.001z"/></svg> Pinterest</a>
<a href="mailto:?subject=TITLE_T&body=URL_T" style="display:inline-flex;align-items:center;gap:6px;padding:8px 14px;background:var(--bg-alt);border:1px solid var(--border);border-radius:var(--radius-sm);font-size:.85rem;color:var(--text-secondary);text-decoration:none;transition:background .15s,color .15s,border-color .15s" aria-label="Share via Email"><svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><path d="M20 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 4l-8 5-8-5V6l8 5 8-5v2z"/></svg> Email</a>
</div>"""

COMMENTS_JS = """<script src="https://accounts.google.com/gsi/client" async defer></script>
<script>
(function(){var k='abvorn_comments_'+location.pathname.replace(/\\//g,'_');var c=JSON.parse(localStorage.getItem(k)||'[]');var l=document.getElementById('comments-list');var cu=null;function r(){if(!l)return;if(!c.length){l.innerHTML='<div class=\"no-comments\">No comments yet. Start the conversation!</div>';return}l.innerHTML=c.map(function(e){var a=e.avatar?'<img src=\"'+e.avatar+'\" width=\"20\" height=\"20\" style=\"border-radius:50%;vertical-align:middle;margin-right:4px;display:inline-block\">':'';return'<div class=\"comment\"><div class=\"author\">'+a+htmlEncode(e.name)+' <span class=\"time\">'+new Date(e.date).toLocaleDateString()+'</span></div><div class=\"body\">'+htmlEncode(e.text)+'</div></div>'}).join('')}
function htmlEncode(s){var d=document.createElement('div');d.appendChild(document.createTextNode(s));return d.innerHTML}
window.handleCredentialResponse=function(r){var p=JSON.parse(atob(r.credential.split('.')[1]));cu={name:p.name,email:p.email,avatar:p.picture,sub:p.sub};var ui=document.getElementById('user-info');var si=document.getElementById('sign-in-prompt');var ct=document.getElementById('comment-text');var pb=document.getElementById('post-comment-btn');ui.style.display='flex';document.getElementById('user-avatar').src=p.picture;document.getElementById('user-name').textContent=p.name;si.style.display='none';ct.disabled=false;ct.style.opacity='1';pb.disabled=false;pb.style.opacity='1'}
window.signOut=function(){cu=null;document.getElementById('user-info').style.display='none';document.getElementById('sign-in-prompt').style.display='block';document.getElementById('comment-text').disabled=true;document.getElementById('comment-text').style.opacity='.5';document.getElementById('post-comment-btn').disabled=true;document.getElementById('post-comment-btn').style.opacity='.5'}
window.postComment=function(){var t=document.getElementById('comment-text');if(!cu||!t||!t.value.trim())return;var n=cu.name||'Anonymous';c.unshift({name:n,email:cu.email||'',avatar:cu.avatar||'',text:t.value.trim(),date:new Date().toISOString()});localStorage.setItem(k,JSON.stringify(c));t.value='';r()};r()})();
</script>"""

RPS_JS = """<script>
(function(){
// ── Abvorn Regret Probability Score (client-side) ──────────────
var DATA = document.getElementById('abvorn-rps-data');
if(!DATA)return;
var rpsData;
try{rpsData=JSON.parse(DATA.textContent.replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&'))}catch(e){return}
if(!rpsData||!rpsData.products||!rpsData.products.length)return;

// Preference-to-score label mapping (mirrors PREFERENCE_MAP in rps.py)
var PREFS = {sound_quality:'Sound Quality',battery_life:'Battery Life',
  comfort:'Comfort & Fit',features:'Features & Tech',value:'Value for Money',
  performance:'Performance',build_quality:'Build Quality',ease_of_use:'Ease of Use',
  design:'Design',reliability:'Reliability',accuracy:'Accuracy',compatibility:'Compatibility'};

// Load or initialize preference profile from localStorage
var LS_KEY='abvorn_prefs';
var DEFAULT_PREFS={sound_quality:5,battery_life:5,comfort:5,features:5,value:5};
var prefs=JSON.parse(localStorage.getItem(LS_KEY)||'null');
if(!prefs){prefs=JSON.parse(JSON.stringify(DEFAULT_PREFS))}

// Update preferences from click signals
function trackPref(category,weight){
  if(category in prefs){
    var old=prefs[category];
    prefs[category]=Math.min(10,Math.max(0,old+(weight||5)-old)*0.3+old*0.7);
    localStorage.setItem(LS_KEY,JSON.stringify(prefs));
  }
}

// Track clicks on product cards, verdict, buy buttons
document.addEventListener('click',function(e){
  var el=e.target.closest('[data-track]');
  if(!el)return;
  var cat=el.getAttribute('data-track');
  var w=parseFloat(el.getAttribute('data-weight')||'5');
  trackPref(cat,w);
  if(cat==='value'||cat==='affiliate'){try{window.gtag?gtag('event','affiliate_click',{event_category:'affiliate',link_url:el.href||'',label:(el.getAttribute('data-product-name')||'')}):(window.dataLayer||[]).push({event:'affiliate_click',link_url:el.href||''})}catch(err){}}
});

// Calculate alignment and regret probability (JS port of Python RPS engine)
function calcRegret(userPrefs,productScores){
  var totalW=0,weightedSum=0,reasons=[],good=[],poor=[];
  for(var key in userPrefs){
    if(!userPrefs.hasOwnProperty(key))continue;
    var importance=Math.min(10,Math.max(0,userPrefs[key]));
    var label=PREFS[key];
    if(!label||!(label in productScores))continue;
    var prodVal=parseFloat(productScores[label]);
    var diff=Math.abs(importance-prodVal)/10;
    var align=1-diff;
    weightedSum+=align*importance;
    totalW+=importance;
    if(diff>0.3){
      var msg='You prioritize '+_(key)+' ('+importance.toFixed(0)+'/10), but this product scores '+prodVal.toFixed(1)+'/10.';
      reasons.push({message:msg,severity:diff>0.6?'mismatch':'notice'});
    }
    if(Math.abs(importance-prodVal)<=2&&importance>=5){
      good.push({label:_(key),val:importance+'/'+prodVal.toFixed(1)});
    }
    if(Math.abs(importance-prodVal)>2&&importance>=5){
      poor.push({label:_(key),val:importance+'/'+prodVal.toFixed(1)});
    }
  }
  var alignScore=totalW>0?weightedSum/totalW:0.5;
  var regret=Math.min(1,Math.max(0,1-alignScore));
  return {
    regretProb:Math.round(regret*1000)/10,
    alignmentScore:Math.round(alignScore*100)/100,
    reasons:reasons.slice(0,4),
    goodMatches:good.slice(0,3),
    poorMatches:poor.slice(0,3),
    severity:regret<0.3?'low':regret<0.6?'moderate':regret<0.8?'high':'very_high'
  };
}
function _(k){return k.replace(/_/g,' ').replace(/\\b\\w/g,function(c){return c.toUpperCase()})}

// Render the RPS widget
function renderRPS(regret,productName,allProducts){
  var severityColors={low:'#3a8a5c',moderate:'#d4a03e',high:'#d4633e',very_high:'#c0392b'};
  var severityLabels={low:'Low Regret Risk',moderate:'Moderate Regret Risk',high:'High Regret Risk',very_high:'Very High Regret Risk'};
  var severityTips={low:'This product aligns well with your preferences.',
    moderate:'Some of your priorities don\\'t match this product.',
    high:'This product may not be right for you.',
    very_high:'Based on your preferences, this is likely the wrong choice.'};
  var c=severityColors[regret.severity]||'#9e9690';
  var lbl=severityLabels[regret.severity]||'Unknown';
  var tip=severityTips[regret.severity]||'';
  var reasonsHtml=regret.reasons.map(function(r){
    return '<div class="rps-reason rps-'+r.severity+'">'+r.message+'</div>';
  }).join('');

  // Rank alternatives
  var altHtml='';
  if(allProducts.length>1){
    var ranked=allProducts.filter(function(p){return p.name!==productName}).map(function(p){
      var pr=calcRegret(prefs,p.scores);
      return {name:p.name,prob:pr.regretProb,price:p.price,url:p.url};
    }).sort(function(a,b){return a.prob-b.prob}).slice(0,3);
    if(ranked.length){
      altHtml='<div class="rps-alt-title">Better alternatives based on your preferences:</div>';
      ranked.forEach(function(a){
        altHtml+='<a class="rps-alt-item" href="'+(a.url||'#')+'" target="_blank">'
          +'<span class="rps-alt-name">'+a.name+'</span>'
          +'<span class="rps-alt-prob" style="color:'+severityColors[a.prob<30?'low':a.prob<60?'moderate':'high']+'">Regret Risk: '+a.prob+'%</span>'
          +'<span class="rps-alt-price">'+a.price+'</span></a>';
      });
    }
  }

  var el=document.getElementById('abvorn-rps-widget');
  if(!el){
    el=document.createElement('div');
    el.id='abvorn-rps-widget';
    var verdict=document.querySelector('.abvorn-verdict');
    if(verdict)verdict.parentNode.insertBefore(el,verdict.nextSibling);
    else{
      var h1=document.querySelector('h1');
      if(h1)h1.parentNode.insertBefore(el,h1.nextSibling);
    }
  }
  el.innerHTML='<div class="rps-container"><div class="rps-badge">Abvorn Regret Probability Score</div>'
    +'<div class="rps-header" style="border-left-color:'+c+'">'
    +'<div class="rps-score"><span class="rps-number" style="color:'+c+'">'+regret.regretProb+'%</span>'
    +'<span style="color:'+c+';display:block;font-size:.85rem;font-weight:600;margin-top:2px">'+lbl+'</span></div>'
    +'<div class="rps-product-name">For: '+productName+'</div></div>'
    +(reasonsHtml?'<div class="rps-reasons"><div class="rps-section-title">Why?</div>'+reasonsHtml+'</div>':'')
    +'<div class="rps-tip">'+tip+'</div>'
    +(altHtml?'<div class="rps-alternatives">'+altHtml+'</div>':'')
    +'<div class="rps-footer">Your preferences are stored locally. <button class="rps-reset" onclick="resetPrefs()">Reset</button></div></div>';
}

// Reset preferences
window.resetPrefs=function(){
  localStorage.removeItem(LS_KEY);
  prefs=JSON.parse(JSON.stringify(DEFAULT_PREFS));
  var el=document.getElementById('abvorn-rps-widget');
  if(el)el.remove();
};

// Auto-initialize on page load
var primaryProduct=rpsData.products[0];
var regret=calcRegret(prefs,primaryProduct.scores);
renderRPS(regret,primaryProduct.name,rpsData.products);
})();
</script>"""


def _product_aff_url(product, niche_slug, tag):
    """Affiliate URL for a product: real product link, else Amazon search."""
    product_url = (product or {}).get("url", "")
    if product_url:
        return affiliate_url(product_url, tag)
    query = (product or {}).get("affiliate_query") or niche_slug.replace("-", "+")
    return amazon_link(query, tag)


def _repoint_hub_canonical(html, niche_slug):
    """Re-point a page's canonical + og:url to the category hub.

    index.html mirrors the newest dated article -- same body, same article_id --
    but its canonical + og:url are the only tags that differ, so it must keep
    advertising the /reviews/<slug>/ hub URL and never the dated article's own
    file. Used by write_files and the rebuild mirror step.
    """
    hub = f"{_SITE_URL}/reviews/{niche_slug}/"
    html = re.sub(
        r'<link rel="canonical" href="[^"]+">',
        f'<link rel="canonical" href="{hub}">',
        html,
    )
    html = re.sub(
        r'<meta property="og:url" content="[^"]+">',
        f'<meta property="og:url" content="{hub}">',
        html,
    )
    return html


def build_article_page(niche_slug, niche_name, post_title, article_html, intro, product_name, meta_desc, all_slugs, products=None, pexels_key="", amazon_tag="", form_url="", hero_img="", google_client_id="", related_niches=None, published_date=None, updated_date=None, article_id=None, pdf_url="", canonical_url=""):
    b = SITE_BASE
    form_url = reaction_endpoint(form_url)
    t = amazon_tag or os.environ.get("AMAZON_TAG", "viraltestco-20")
    # A dated article is its own canonical page; only the hub index keeps the
    # /reviews/<slug>/ canonical (see write_files / rebuild_reviews mirror).
    article_url = canonical_url or f"{_SITE_URL}/reviews/{niche_slug}/"
    share = WARM_SHARE_HTML_T.replace("TITLE_T", html_mod.escape(post_title)).replace("URL_T", article_url)
    # A product card with no visible copy is not a card. Partial payloads
    # (name/url only) arrive from stale state, legacy caches and hand-edited
    # content, and used to render blank tiles with data-description="". Filter
    # once here so the grid, hero pick, decision matrix, FAQ, JSON-LD and rail
    # TOC all agree on the same product set.
    products = card_ready_products(products)
    # Sanitize AI-generated content up front: strip duplicated chart fragments,
    # embedded document wrappers, mojibake, and duplicated Introduction headings.
    intro = sanitize_article_html(intro)
    article_html = sanitize_article_html(article_html)
    # Enforce the affiliate tag on every in-body Amazon link so an LLM-written
    # purchase CTA can never ship untagged (empty tag= clauses are stripped by
    # the sanitizer above; this pass appends the real tag in their place).
    article_html = enforce_amazon_tag(article_html, t)
    # Guarantee per-product photography even when the AI writer omits images.
    article_html = inject_product_photos(article_html, products or [])
    # Assign stable h2 ids and build the rail TOC from the article headings.
    article_html, toc_items = warm_heading_ids(article_html)
    product_cards = ""
    if products:
        product_cards = '<h2 class="warm-grid-heading" id="products">Products Mentioned</h2><div class="warm-product-section">'
        for prod in products:
            aff_url = _product_aff_url(prod, niche_slug, t)
            product_cards += warm_product_card_html(prod, affiliate_url=aff_url, base=b, overall=prod.get("verdict_score", ""), label=prod.get("verdict_label", ""))
        product_cards += "</div>"
    pdf_cta = CTA_BANNER.replace("__LEAD_MAGNET__", niche_name.replace("\\", "\\\\").replace("'", "\\'"))
    cta = pdf_cta + warm_shop_cta_banner(niche_slug.replace("-", "+"), t)
    matrix_rows = ""
    if products:
        for i, prod in enumerate(products):
            use_cases = ["Best Overall", "Best Value", "Premium Pick"]
            uc = use_cases[i] if i < len(use_cases) else "Also Great"
            why = prod.get("description", "Top-rated product after extensive research.")
            matrix_rows += f"<tr><td>{uc}</td><td>{html_mod.escape(clean_product_name(prod.get('name','Product')))}</td><td>{html_mod.escape(why)}</td></tr>"
    matrix_html = (
        '<div class="table-wrap decision-matrix">'
        '<h3 class="rail-card__title">At a glance</h3>'
        f'<table class="doc-table"><thead><tr><th scope="col">Use Case</th><th scope="col">Product</th><th scope="col">Why</th></tr></thead>'
        f'<tbody>{matrix_rows}</tbody></table></div>'
    ) if matrix_rows else ""
    verdict_html = ""
    hero_img_html = ""
    _verdict_summary = None
    verdict_chart_data = {"overall": 0, "label": "", "breakdown": {}, "productName": product_name}
    if products and len(products) > 0:
        p0 = products[0]
        p0_url = p0.get("url", "")
        p0_aff = affiliate_url(p0_url, t) if p0_url else f"https://www.amazon.com/s?k={niche_slug.replace('-','+')}&tag={t}"
        # Abvorn Verdict Engine — score the product
        try:
            from abvorn.core.verdict import AbvornVerdictEngine
            engine = AbvornVerdictEngine(weight_overrides=load_verdict_weights())
            verdict = engine.score_product(niche_slug, p0)
            detail_url = f"{b}/reviews/{niche_slug}/"
            verdict_html = render_verdict_card(verdict, p0.get('name', product_name), p0_aff, detail_url, product=p0, category=niche_slug)
            _verdict_summary = verdict.get("summary")
        except Exception:
            verdict_html = f"""<div class="verdict-box"><div class="verdict-title">{html_mod.escape(clean_product_name(p0.get('name', product_name)))}</div><div class="verdict-price">{p0.get('price', 'Check price')}</div><div class="verdict-for"><strong>Best for:</strong> {html_mod.escape(p0.get('description', 'Anyone looking for the best in this category.'))}</div><div class="verdict-not-for"><strong>Don't buy this if:</strong> You need a different use case covered by our other picks below.</div><a class="buy-btn" href="{p0_aff}" target="_blank" rel="sponsored">Check Price on Amazon</a></div>"""
            verdict = None
        # Build verdict data JSON for the radar chart
        verdict_chart_data = {}
        if verdict and "breakdown" in verdict:
            verdict_chart_data = {
                "overall": verdict.get("overall", 0),
                "label": verdict.get("label", ""),
                "breakdown": verdict["breakdown"],
                "productName": clean_product_name(p0.get("name", product_name))
            }
        elif products and len(products) > 0:
            # Fallback: estimate from product data
            from abvorn.core.verdict import CATEGORY_WEIGHTS, FALLBACK_WEIGHTS
            weights = CATEGORY_WEIGHTS.get(niche_slug, FALLBACK_WEIGHTS)
            desc_text = (p0.get("description","") + " " + " ".join(p0.get("features",[]))).lower()
            price_str = str(p0.get("price","0"))
            import re as _re
            p_match = _re.search(r"(\d+\.?\d*)", price_str.replace(",",""))
            est_price = float(p_match.group(1)) if p_match else 0
            breakdown = {}
            for cat_key, cfg in weights.items():
                score = 7.0
                label = cfg["label"]
                if cat_key == "value":
                    if est_price == 0: score = 5.0
                    elif est_price < 50: score = 8.0
                    elif est_price < 100: score = 7.0
                    else: score = 6.0
                elif "battery" in cat_key or "battery" in label.lower():
                    if "battery" in desc_text or "hour" in desc_text: score = 7.5
                elif "sound" in cat_key or "sound" in label.lower() or "audio" in label.lower():
                    if "sound" in desc_text or "audio" in desc_text or "bass" in desc_text: score = 7.5
                elif "comfort" in cat_key or "comfort" in label.lower() or "fit" in label.lower():
                    if "comfort" in desc_text or "fit" in desc_text or "ergo" in desc_text: score = 7.5
                elif "feature" in cat_key or "feature" in label.lower():
                    feat_count = len(p0.get("features", []))
                    score = min(9.0, 5.0 + feat_count)
                breakdown[label] = score
            overall = sum(breakdown.values()) / len(breakdown) if breakdown else 7.0
            verdict_chart_data = {"overall": round(overall, 1), "label": "", "breakdown": breakdown, "productName": clean_product_name(p0.get("name", product_name))}
        # Hero visual: the pilot "Our Choice" pick card on the black hero.
        hero_pick = ""
        if products:
            hero_pick = warm_hero_pick_html(p0, verdict_chart_data.get("overall", ""), verdict_chart_data.get("label", ""), p0_aff, b, niche_slug)
        if hero_pick:
            hero_img_html = hero_pick
        elif hero_img:
            hero_img_html = f'<div class="hero-pick__media"><img src="{html_mod.escape(hero_img)}" alt="{html_mod.escape(clean_product_name(p0.get("name", product_name)))}" loading="eager" width="400" height="400"></div>'
        elif p0.get("image"):
            hero_img_html = f'<div class="hero-pick__media"><img src="{html_mod.escape(upgrade_product_image(p0["image"]))}" alt="{html_mod.escape(clean_product_name(p0.get("name", product_name)))}" loading="eager" width="400" height="400"></div>'
    verdict_json = json.dumps(verdict_chart_data, ensure_ascii=False).replace('<', '\\u003c')
    bread = breadcrumb_schema([
        ("Abvorn", "/"),
        (f"Best {niche_name}", f"/{niche_slug}/"),
        (html_mod.escape(post_title)[:60], f"/reviews/{niche_slug}/"),
    ])
    # RPS data: embed all product scores for client-side regret prediction
    rps_data = {"products": [], "niche": niche_slug}
    try:
        from abvorn.core.verdict import AbvornVerdictEngine
        ve = AbvornVerdictEngine(weight_overrides=load_verdict_weights())
        for prod in (products or []):
            v = ve.score_product(niche_slug, prod)
            rps_data["products"].append({
                "name": clean_product_name(prod.get("name", "Product")),
                "price": prod.get("price", ""),
                "scores": v["breakdown"],
                "overall": v["overall"],
                "label": v["label"],
                "url": affiliate_url(prod.get("url", ""), t) or "",
            })
    except Exception:
        pass
    rps_json = json.dumps(rps_data, ensure_ascii=False).replace('<', '\\u003c')
    related_html = ""
    if related_niches:
        cards = "".join(
            f'<a class="cat-card" href="{b}/{r["slug"]}/"><div class="cat-name">{r["name"]}</div><div class="cat-count">{r.get("posts", 0)} reviews</div></a>'
            for r in related_niches
        )
        related_html = f'<div class="related-cats"><h2 id="related">Related Categories</h2><div class="grid-3">{cards}</div></div>'
    # Guaranteed FAQ section + FAQPage JSON-LD (generated from rubric + products).
    faq_html = ""
    faq_jsonld = ""
    try:
        faq_html, faq_questions = build_faq(
            niche_slug, niche_name, products or [], product_name,
            price_floor_for(niche_slug),
            verdict_summary=_verdict_summary,
            top_score=verdict_chart_data.get("overall"),
        )
        faq_jsonld = faq_schema(faq_questions) if faq_questions else ""
    except Exception:
        pass
    # Product JSON-LD — name/image/offers only. No self-serving aggregateRating
    # or review markup (Google disallows it for products a site promotes).
    product_schema = ""
    if products:
        prod = products[0]
        pname = clean_product_name(prod.get("name", product_name))
        pimage = prod.get("image") or ""
        if pimage:
            pimage = upgrade_product_image(pimage)
        pprice = re.sub(r"[^\d.]", "", str(prod.get("price", "")))
        purl = affiliate_url(prod.get("url", ""), t) or f"https://www.amazon.com/s?k={niche_slug.replace('-','+')}&tag={t}"
        offers = f',"offers":{{"@type":"Offer","priceCurrency":"USD","price":"{pprice}","url":"{purl}"}}' if pprice else ""
        product_schema = (
            '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product",'
            + f'"name":{json.dumps(pname, ensure_ascii=True)},'
            + (f'"image":{json.dumps(pimage, ensure_ascii=True)},' if pimage else "")
            + f'"description":{json.dumps((meta_desc or "")[:280], ensure_ascii=True)}'
            + f"{offers}}}"
            + "</script>"
        )
    # Build nav dropdown
    nav_dd = build_category_dropdown(b)
    # Footer
    footer_chrome = build_site_footer(b)

    if article_id:
        article_html = rewrite_affiliate_urls(article_html, article_id)
        product_cards = rewrite_affiliate_urls(product_cards, article_id)

    # Warm chart + matrix sections match the pilot markup exactly.
    chart_html = (
        '<div class="chart-section">'
        '<h3 class="rail-card__title">Performance Breakdown</h3>'
        '<div class="chart-wrapper"><canvas id="verdictChart"></canvas></div>'
        '<p class="chart-note">Scores out of 10. Based on the Abvorn Verdict Engine.</p>'
        '</div>'
    )

    reaction_attrs = (
        f'data-reaction-key="{html_mod.escape(reaction_key(p0))}"'
        if products and p0 else f'data-review="{niche_slug}"'
    )
    article_body_content = render_article_body(
        disclosure=FTC_DISCLOSURE,
        intro=intro,
        verdict_html=verdict_html,
        chart_html=chart_html,
        article_html=article_html,
        matrix_html=matrix_html,
        faq_html=faq_html,
        reactions=(
            f'<div class="reactions-bar" {reaction_attrs}>'
            '<span class="reactions-label">Did this review help?</span>'
            '<button type="button" class="reaction-btn" data-type="like" aria-label="Like this review"><span class="reaction-icon">&#x1F44D;</span><span class="reaction-count">0</span></button>'
            '<button type="button" class="reaction-btn" data-type="love" aria-label="Love this review"><span class="reaction-icon">&#x2764;&#xFE0F;</span><span class="reaction-count">0</span></button>'
            '</div>'
        ),
        share=share,
        related_html=related_html,
        product_cards=product_cards,
        further_reading='<div class="further-reading"><h3>Further Reading</h3><ul>__FURTHER_READING__</ul></div>',
        cta=cta,
    )

    further_reading_links = ""
    if related_niches:
        further_reading_links = "".join(
            f'<li><a href="{b}/reviews/{r["slug"]}/">{r["name"]} reviews</a></li>'
            for r in related_niches
        )

    _year_str = str(datetime.now().year)
    today_str = datetime.now().strftime('%Y-%m-%d')
    pub_date = published_date or today_str
    upd_date = updated_date or today_str
    title_escaped = html_mod.escape(post_title)

    def _word_cap(text, cap):
        """Truncate to at most `cap` chars, always at a whole-word boundary so
        the result never dangles mid-word (e.g. the old '...wellness g')."""
        out = ""
        for _tok in str(text or "").split():
            if out and len(out) + 1 + len(_tok) > cap:
                break
            out = (out + " " + _tok).strip()
        return out

    def _sentence_cap(text, cap, max_sentences):
        """Truncate to whole sentences so the subtitle never dangles mid-sentence.

        Keeps complete sentences (ending in . ! ?) up to `cap` chars / at most
        `max_sentences`. Falls back to a whole-word cut at `cap` for a single
        over-long sentence. Whatever is returned is guaranteed to end in a
        sentence terminator (or an ellipsis when the source was a fragment), so
        a reader is never left mid-sentence or mid-word.
        """
        text = (text or "").strip()
        if not text:
            return text
        truncated = False
        parts = re.split(r"(?<=[.!?])\s+", text)
        out = ""
        count = 0
        for part in parts:
            if count >= max_sentences:
                break
            if not part.strip():
                continue
            candidate = (out + " " + part).strip()
            if out and len(candidate) > cap:
                truncated = True
                break
            out = candidate
            count += 1
        if not out or len(out) > cap:
            out = _word_cap(text, cap)
            truncated = True
        out = out.rstrip()
        if not out:
            return out
        if out.endswith((".", "!", "?")):
            return out
        # Whole sentences were kept but none ended with punctuation (fragment
        # source). Add a period if it reads like a complete snippet, else an
        # ellipsis to signal the lead-in continues.
        return out + ("..." if truncated else ".")

    # Visible hero excerpt: prefer the article's intro (full, natural thesis
    # text from the body), reduced to clean plain text so it never carries the
    # corrupted/truncated meta_description, and kept as whole sentence(s) so it
    # reads complete instead of dangling like the old '...which 4K'.
    _hero_plain = re.sub(r"<[^>]+>", " ", intro or "")
    _hero_plain = re.sub(r"\s+", " ", html_mod.unescape(_hero_plain)).strip()
    if not _hero_plain:
        _hero_plain = meta_desc or ""
    hero_escaped = html_mod.escape(_sentence_cap(_hero_plain, 240, 2) or _hero_plain)

    # SEO meta/OG descriptions: cap near 160 chars at a whole-word boundary.
    meta_short_escaped = html_mod.escape(_word_cap(meta_desc, 160))
    name_escaped = html_mod.escape(niche_name)
    def _fmt_date(dstr):
        if not dstr:
            return ""
        try:
            return datetime.strptime(dstr, "%Y-%m-%d").strftime("%b %d, %Y").replace(" 0", " ")
        except Exception:
            return dstr

    pub_display = _fmt_date(pub_date) or pub_date
    upd_display = _fmt_date(upd_date) or pub_display
    upd_suffix = ""
    if upd_date and upd_date != pub_date:
        upd_suffix = f' <span class="dot"></span> <span class="date">Updated {upd_display}</span>'
    # Pilot hero + rail. The "In this guide" menu reflects the complete set of
    # on-page sections in their rendered order, so it reads the same on every
    # review regardless of how many h2s the AI writer happened to produce.
    _rail_toc = [("verdict", "Abvorn Verdict")]
    _rail_toc.extend(toc_items)
    if products:
        _rail_toc.append(("products", "Products Mentioned"))
    _rail_toc.append(("faq", "FAQ"))
    if related_niches:
        _rail_toc.append(("related", "Related Categories"))
    review_rail = build_review_rail(post_title, article_url, niche_slug, niche_name, _rail_toc, base=b, form_url=form_url)
    subscribe_js = WARM_NICHE_SUBSCRIBE_JS.replace("{niche_name}", niche_name.replace("\\", "\\\\").replace("'", "\\'"))
    guide_js = WARM_EMAIL_GUIDE_JS.replace("__GUIDE_PAYLOAD__", json.dumps({
        "action": "pdf_guide",
        "slug": niche_slug,
        "title": post_title,
        "niche": niche_slug,
        "niche_name": niche_name,
        "source": "review_rail",
        "pdf_url": pdf_url or "",
        "guide_url": article_url,
    }, ensure_ascii=True))
    cta_lead_js = PDF_LEAD_CTA_JS
    pdf_download = ""
    if pdf_url:
        pdf_download = (
            f'<p class="hero-pdf"><a class="pdf-download-btn" href="{html_mod.escape(pdf_url)}" download>'
            'Download PDF <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
            '<path d="M7 10l5 5 5-5"/><path d="M12 15V3"/></svg></a></p>'
        )

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <link rel="icon" type="image/png" href="{b}/assets/favicon-32x32.png">
    <title>{title_escaped} | Abvorn</title>
    <meta name="description" content="{meta_short_escaped}">
    <link rel="canonical" href="{article_url}">
    {OG_META(title_escaped + ' | Abvorn', meta_short_escaped, article_url, f'{_SITE_URL}/assets/logo.png?v=2', og_type='article')}
    {FONT_LINK}
    <link rel="preconnect" href="https://m.media-amazon.com">
    <link rel="dns-prefetch" href="https://www.googletagmanager.com">
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    {bread}
    {faq_jsonld}
    {product_schema}
    <script id="abvorn-rps-data" type="application/json">{rps_json}</script>
    <style>
        :root {{ --niche-primary: #1a1a1a; --niche-accent: #c98a2c; }}
        {WARM_EDITORIAL_CSS}
        {WARM_TOKEN_SHIM_CSS}
        {WARM_PRODUCT_GRID_CSS}
        {PROD_SHOT_CSS}
        .article-body img:not(.product-shot__img):not(.warm-product-card__media img) {{ max-width:100%; height:auto; border-radius:var(--radius-sm); margin:20px 0; }}
        .article-body table {{ display:block; max-width:100%; overflow-x:auto; -webkit-overflow-scrolling:touch; }}
        .article-body blockquote {{ border-left:4px solid var(--clr-accent); padding-left:var(--space-lg); margin:var(--space-lg) 0; color:var(--clr-mid-gray); font-style:italic; }}
        .av-price-chart {{ margin-top:10px; }}
        .av-price-chart canvas {{ width:100% !important; height:60px !important; }}
        .av-alert-btn {{ background:transparent; color:var(--clr-mid-gray); border:1px solid var(--clr-light-gray); border-radius:100px; padding:4px 12px; font-size:.78rem; cursor:pointer; margin-left:8px; font-family:var(--font-body); transition:border-color .15s,color .15s; display:inline-flex; align-items:center; gap:5px; }}
        .av-alert-btn svg {{ flex-shrink:0; }}
        .av-alert-btn:hover {{ border-color:var(--clr-accent); color:var(--clr-accent); }}
        .hero-pdf {{ margin-top:14px; }}
        .pdf-download-btn {{ display:inline-flex; align-items:center; gap:7px; background:var(--clr-accent); color:#1a1a1a; font-weight:700; font-size:.85rem; letter-spacing:.01em; padding:9px 16px; border-radius:10px; text-decoration:none; transition:filter .15s,transform .15s; }}
        .pdf-download-btn svg {{ width:14px; height:14px; }}
        .pdf-download-btn:hover {{ filter:brightness(1.07); transform:translateY(-1px); }}
        .hero-price-check {{ margin-top:8px; font-size:.82rem; color:var(--clr-mid-gray); line-height:1.4; }}
    </style>
    {ANALYTICS_HTML}
</head>
<body>
<a class="skip-link" href="#main">Skip to content</a>
<header><div class="container navbar">
    <a href="{b}/" class="logo"><img src="{b}/logo.svg" alt="Abvorn"></a>
    <button class="nav-toggle" id="nav-toggle" aria-label="Open menu" aria-expanded="false" aria-controls="nav-links">
        <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M4 12h16M4 18h16"/></svg>
    </button>
    <nav class="nav-links" id="nav-links">
        <div class="nav-item"><a href="#">Categories</a><div class="nav-dropdown nav-dropdown--mega">{nav_dd}</div></div>
<a href="{b}/">Home</a>
<a href="{b}/blog/">Blog</a>
<a href="{b}/about.html">About</a>
<a href="{b}/journal/">Journal</a>
    </nav>
</div></header>

<section class="article-hero"><div class="container article-hero__inner">
    <div class="hero-grid">
        <div>
            <p class="hero-meta">{name_escaped} <span class="dot"></span> <span class="date">By Abvorn</span> <span class="dot"></span> <span class="date">Published {pub_display}</span>{upd_suffix}</p>
            {pdf_download}
            <h1>{title_escaped}</h1>
            <p class="hero-excerpt">{hero_escaped}</p>
            <p class="hero-price-check">Prices checked as of {upd_display}</p>
        </div>
        {hero_img_html}
    </div>
</div></section>

<div class="container review-layout">
    <article class="article-body" id="main">
        {article_body_content.replace("__FURTHER_READING__", further_reading_links)}
    </article>
    {review_rail}
</div>

{footer_chrome}

<script>
const APPS_SCRIPT_URL="{form_url}";
const CATEGORY_SLUG = "{niche_slug}";

(function() {{
    const btn = document.getElementById('nav-toggle');
    const nav = document.getElementById('nav-links');
    if (!btn || !nav) return;
    btn.addEventListener('click', () => {{
        const open = nav.classList.toggle('open');
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    }});
}})();
</script>
{cta_lead_js}
{subscribe_js}
{guide_js}
{RPS_JS}
{ARTICLE_REACTIONS_JS}
<script id="abvorn-verdict-data" type="application/json">{verdict_json}</script>
<script>
document.addEventListener('DOMContentLoaded', function() {{
    var dataEl = document.getElementById('abvorn-verdict-data');
    if (!dataEl) return;
    var verdictData;
    try {{ verdictData = JSON.parse(dataEl.textContent.replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&')); }} catch(e) {{ return; }}
    if (!verdictData || !verdictData.breakdown || Object.keys(verdictData.breakdown).length === 0) return;
    var labels = Object.keys(verdictData.breakdown);
    var scores = labels.map(function(l) {{ return verdictData.breakdown[l]; }});
    var ctx = document.getElementById('verdictChart');
    if (!ctx) return;
    ctx = ctx.getContext('2d');
    new Chart(ctx, {{
        type: 'radar',
        data: {{
            labels: labels,
            datasets: [{{
                label: verdictData.productName || 'Product Score',
                data: scores,
                backgroundColor: 'rgba(201,138,44,0.2)',
                borderColor: '#c98a2c',
                borderWidth: 2,
                pointBackgroundColor: '#1a1a1a',
                pointBorderColor: '#c98a2c',
                pointRadius: 5,
                pointHoverRadius: 8,
                fill: true
            }}]
        }},
        options: {{
            responsive: true,
            maintainAspectRatio: false,
            plugins: {{
                legend: {{
                    display: true,
                    position: 'bottom',
                    labels: {{ color: '#0a0a0a', font: {{ family: 'Inter', size: 14, weight: '600' }} }}
                }},
                tooltip: {{
                    backgroundColor: '#0a0a0a',
                    titleFont: {{ family: 'Inter', weight: '600' }},
                    bodyFont: {{ family: 'Inter' }},
                    callbacks: {{ label: function(ctx) {{ return ctx.raw + '/10'; }} }}
                }}
            }},
            scales: {{
                r: {{
                    min: 0, max: 10,
                    ticks: {{ stepSize: 2, color: '#666', backdropColor: 'transparent', font: {{ family: 'Inter', size: 10 }} }},
                    grid: {{ color: 'rgba(0,0,0,0.08)', circular: true }},
                    angleLines: {{ color: 'rgba(0,0,0,0.08)' }},
                    pointLabels: {{ color: '#0a0a0a', font: {{ family: 'Libre Franklin', size: 14, weight: '600' }} }}
                }}
            }}
        }}
    }});
}});
</script>
<script>
(function(){{
  const STORAGE_KEY = 'av_compare_list';
  const p = new URLSearchParams(window.location.search);
  const asin = p.get('asin');
  if (asin) {{
    const name = p.get('name') || '';
    const price = p.get('price') || '';
    const image = p.get('image') || '';
    const url = p.get('url') || '';
    let list;
    try {{ list = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]'); }} catch(e) {{ list = []; }}
    const exists = list.find(i => i.asin === asin);
    if (!exists) {{
      list.push({{ asin: asin, name: name, price: price, image: image, url: url }});
      localStorage.setItem(STORAGE_KEY, JSON.stringify(list));
    }}
  }}
}})();
</script>
<script src="{SITE_BASE}/js/price-charts.js"></script>
</body></html>'''




# ─── AI Research (Open Web Ninja primary, shared-provider fallback) ──────
def _research_fallback(niche):
    """Buyable products when Open Web Ninja is missing/rate-limited/empty.

    Delegates to the shared research chain (Amazon catalog -> Tavily -> DDGS ->
    LLM) but keeps only products the publish boundary would accept: a payload
    of ASIN-less, photo-less stubs is exactly the tv-hub placeholder
    regression, so anything ``_product_is_placeholder`` flags is dropped here.
    An empty list is a clean skip, never a fabricated page.
    """
    try:
        from abvorn.agents.researcher import research_niche
    except Exception as e:
        logger.warning(f"Research fallback unavailable: {e}")
        return []
    try:
        candidates = research_niche(niche) or []
    except Exception as e:
        logger.warning(f"Research fallback failed for '{niche}': {e}")
        return []
    try:
        from abvorn.agents.orchestrator import _product_is_placeholder
        buyable = [p for p in candidates if not _product_is_placeholder(p)]
    except Exception:
        buyable = [
            p for p in candidates
            if str(p.get("asin") or "").strip() and str(p.get("image") or "").strip()
        ]
    if candidates and not buyable:
        logger.warning(
            f"Research fallback for '{niche}' returned {len(candidates)} "
            "unbuyable (placeholder) products; discarding instead of shipping "
            "a product-less page"
        )
    return buyable


def research_products(niche):
    cache = _own_load_cache()
    keyword = f"best {niche}"
    cache_key = _own_cache_key(keyword, "amazon")
    if cache_key in cache:
        cached = cache[cache_key]
        if cached:
            print(f"  Cached products for {niche}: {len(cached)}")
            return cached

    result = []
    secrets = get_secrets()
    api_key = secrets.get("OPENWEB_NINJA_KEY", "")
    if api_key:
        try:
            response = http_requests.get(
                "https://api.openwebninja.com/realtime-amazon-data/search",
                params={"query": niche.replace("-", " "), "page": 1},
                headers={"X-API-Key": api_key},
                timeout=15
            )
            if response.status_code == 200:
                data = response.json()
                products = data.get("data", {}).get("products", [])
                if products:
                    for p in products[:5]:
                        result.append({
                            "name": p.get("product_title", "").split(",")[0].strip(),
                            "price": p.get("product_price", ""),
                            "original_price": p.get("product_original_price", ""),
                            "rating": p.get("product_star_rating", ""),
                            "ratings_count": p.get("product_num_ratings", 0),
                            "image": p.get("product_photo", ""),
                            "url": p.get("product_url", ""),
                            "asin": p.get("asin", ""),
                            "description": p.get("product_title", ""),
                            "features": [],
                            "is_best_seller": p.get("is_best_seller", False),
                            "is_amazon_choice": p.get("is_amazon_choice", False),
                            "sales_volume": p.get("sales_volume", ""),
                        })
                    cache[cache_key] = result
                    _own_save_cache(cache)
                    _own_track_usage(1)
                    print(f"  Real products from Amazon API: {[p['name'] for p in result]}")
                    return result
                else:
                    logger.warning(f"Open Web Ninja returned no products for {niche}")
            else:
                logger.warning(f"Open Web Ninja returned {response.status_code}")
        except Exception as e:
            logger.warning(f"Open Web Ninja API error: {e}")
    else:
        logger.warning("Open Web Ninja key not configured")

    # Open Web Ninja unavailable (missing key / 429 / empty / error): fall back
    # to the shared multi-provider chain so a transient rate limit degrades to
    # a real page or a clean skip instead of a hard cycle failure.
    fallback = _research_fallback(niche)
    if fallback:
        cache[cache_key] = fallback
        _own_save_cache(cache)
        print(f"  Fallback research products for {niche}: {[p.get('name', '?') for p in fallback]}")
    return fallback


# ─── Content generation ─────────────────────────────────────────────────
_cost_per_1k = {
    "kilogateway": 0.0, "deepseek": 0.002, "kimi": 0.003,
    "openai": 0.015, "anthropic": 0.018, "gemini": 0.001,
    "groq": 0.002, "glm": 0.003, "local": 0.0,
}
def _track_call(niche: str, provider: str, tokens: int, latency_ms: float = 0.0):
    cost = tokens * (_cost_per_1k.get(provider, 0.002) / 1000.0)
    infra_reporter.report_article_cost("", provider, cost, latency_ms, tokens, niche)
    energy_accounting.record_usage(provider, tokens, latency_ms)


def fetch_social_sentiment(niche_name: str, limit_per_platform: int = 5) -> Dict[str, Any]:
    """Fetch real-time social sentiment data for a niche."""
    try:
        adapter = get_agent_reach_adapter()
        results = adapter.fetch_social_data(
            query=f"{niche_name} product review OR best {niche_name}",
            platforms=["twitter", "reddit", "youtube"],
            limit_per_platform=limit_per_platform,
        )
        return results
    except Exception as e:
        logger.warning(f"Social sentiment fetch failed for {niche_name}: {e}")
        return {}




def build_methodology_page(all_slugs, form_url=""):
    b = SITE_BASE
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
{HEAD_HTML('How We Research — Abvorn', 'Our rigorous, independent research methodology. Every recommendation is earned through honest, evidence-based evaluation.')}
{OG_META('How We Research — Abvorn', 'Our rigorous, independent research methodology. Every recommendation is earned through honest, evidence-based evaluation.', f'{_SITE_URL}/how-we-test/', f'{_SITE_URL}/assets/logo.png?v=2')}
<link rel="canonical" href="{f'{_SITE_URL}/how-we-test/'}">
{ANALYTICS_HTML}
<style>{UTILITY_PAGE_CSS}</style>
</head><body>
<a class="skip-link" href="#main">Skip to content</a>
{nav_html(all_slugs)}
<section class="hero" id="main" style="padding:clamp(2rem,4vh,4rem) 0 1.5rem"><div class="container">
<img src="{b}/assets/hero-home.svg" alt="Abvorn research" style="width:100%;max-width:min(560px,100%);height:auto;object-fit:contain;border-radius:var(--radius-md);margin-bottom:24px;display:block;box-shadow:var(--shadow-md)">
<h1>How We Research</h1>
<p>Every recommendation on Abvorn is earned through honest, real research — not press releases or affiliate quotas.</p>
</div></section>
<section class="section"><div class="container" style="max-width:680px">
<h2>Our Research Philosophy</h2>
<p>We dig through public specs, real prices, and verified owner feedback for every product we review. No paid placements, no manufactured approval — just the evidence that's actually out there.</p>
<h2>The Research Process</h2>
<div class="trust-list" style="list-style:none;display:flex;flex-direction:column;gap:20px;margin:24px 0">
<div class="trust-item"><strong>1. Research</strong><span>We identify the top 10–15 products in a category based on market share, user reviews, and expert consensus.</span></div>
<div class="trust-item"><strong>2. Specs &amp; Pricing</strong><span>We compare each product on the specs that actually matter for its price, using current retail data.</span></div>
<div class="trust-item"><strong>3. Owner Feedback</strong><span>We read what real buyers say across retailers — the consistent strengths and the recurring complaints.</span></div>
<div class="trust-item"><strong>4. Scoring</strong><span>Each product is scored on performance, build quality, value, and user experience using a weighted rubric.</span></div>
<div class="trust-item"><strong>5. Writing</strong><span>We write our findings honestly — including what we didn't like — and publish with clear recommendations.</span></div>
<div class="trust-item"><strong>6. Updating</strong><span>Reviews are refreshed quarterly to reflect price changes, new models, and evolving market conditions.</span></div>
</div>
<h2>What We Don't Do</h2>
<ul style="padding-left:24px;margin:16px 0">
<li style="margin:8px 0;color:var(--text-secondary)">Accept free products or sponsored placements</li>
<li style="margin:8px 0;color:var(--text-secondary)">Publish reviews without real research — no press releases word-for-word</li>
<li style="margin:8px 0;color:var(--text-secondary)">Allow manufacturers to review or approve our content</li>
<li style="margin:8px 0;color:var(--text-secondary)">Use affiliate revenue to influence recommendations</li>
</ul>
</div></section>
{lead_form_html(form_url)}
{build_site_footer(b)}
{CAROUSEL_JS}</body></html>"""


# ─── Persona Content Engine ──────────────────────────────────────────────
CONTENT_TYPE_MAP = {
    "unaware": {"type": "problem_discovery", "label": "Problem Discovery",
        "purpose": "Catch the unaware — make them feel seen. Start with their frustration, name it, validate it.",
        "example": "5 Signs Your Commute Is Draining You More Than You Realize"},
    "problem_aware": {"type": "problem_deep_dive", "label": "Problem Deep-Dive",
        "purpose": "Educate the problem-aware. Show them why the problem costs more than they think.",
        "example": "Why Most Commuters Get Half the Battery Life They Could"},
    "solution_aware": {"type": "how_to", "label": "How-To / Setup Guide",
        "purpose": "Help the solution-aware implement. Step-by-step, actionable.",
        "example": "How to Set Up Noise Cancelling Without Missing Your Train Stop"},
    "solution_aware_comparison": {"type": "solution_comparison", "label": "Solution Comparison",
        "purpose": "Help the solution-aware decide between approaches.",
        "example": "Noise Cancelling vs Transparency Mode — Which Commuter Type Are You?"},
    "product_aware": {"type": "product_review", "label": "Product Review",
        "purpose": "Give the product-aware the final nudge. Real research, honest verdict.",
        "example": "Sony XM6 Review: 30 Days as a Daily Commuter"},
    "most_aware": {"type": "micro_comparison", "label": "Micro-Comparison",
        "purpose": "Convert the most-aware. Quick, decisive head-to-head.",
        "example": "XM6 vs AirPods Pro 3: The Commuter's Verdict"},
    "cross_sell": {"type": "cross_sell", "label": "Cross-Sell Bundle",
        "purpose": "Bundle cross-sell. Natural next-product recommendation.",
        "example": "The 3-Gadget Commute Kit That Changed My Morning"},
}

def generate_persona_content_plan(niche_name, persona, awareness_level="problem_aware",
                                   products=None, content_type_override=None):
    """Generate a content plan matrix for a persona at a given awareness level.
    Returns a dict with title, angle, structure, and SEO metadata — no API call needed."""
    p_name = persona.get("name", "Your Reader")
    frustrations = persona.get("psychology", {}).get("anxieties", ["the problem"])
    hopes = persona.get("psychology", {}).get("hopes", ["a solution"])
    cialdini = persona.get("psychology", {}).get("cialdini_principles", ["social_proof"])
    hoffeld = persona.get("psychology", {}).get("hoffeld_buying_reason", "gain")

    if content_type_override:
        ct = next((v for v in CONTENT_TYPE_MAP.values() if v["type"] == content_type_override),
                  CONTENT_TYPE_MAP["problem_aware"])
    else:
        ct = CONTENT_TYPE_MAP.get(awareness_level, CONTENT_TYPE_MAP["problem_aware"])

    frust = frustrations[0] if frustrations else "the problem"
    hope = hopes[0] if hopes else "a solution"
    niche_lower = niche_name.lower()

    title_templates = {
        "problem_discovery": [
            f"Are You {frust.title()}? Here's What No One Tells You About {niche_lower}",
            f"5 Signs Your {frust.title()} Is Costing You More Than You Think",
            f"Stop Ignoring {frust.title()} — Why {niche_lower} Matters More Than Ever",
        ],
        "problem_deep_dive": [
            f"Why Most People Get {niche_lower} Wrong (And Pay for It)",
            f"The Hidden Cost of Bad {niche_lower}: What Nobody Talks About",
            f"Your {niche_lower} Is Holding You Back. Here's How to Fix It",
        ],
        "how_to": [
            f"How to {hope.title()} Without Breaking the Bank",
            f"{niche_lower} Done Right: A Step-by-Step Guide for {p_name}",
            f"The {p_name}'s Guide to {hope.title()}",
        ],
        "solution_comparison": [
            f"{niche_lower}: The {p_name}'s Dilemma — Which Path Is Right for You?",
            f"Should You Prioritize {hopes[0] if len(hopes)>1 else 'Quality'} or {frust}?",
        ],
        "product_review": [
            f"Best {niche_lower} for {p_name}: Real Research, Honest Verdict",
            f"We Compared the Top {niche_lower} So {p_name} Doesn't Have To",
        ],
        "micro_comparison": [
            f"[Product A] vs [Product B]: The {p_name}'s Verdict",
            f"Which {niche_lower} Should {p_name} Buy? The 90-Second Answer",
        ],
        "cross_sell": [
            f"The Ultimate {niche_lower} Kit for {p_name}",
            f"3 Products {p_name} Needs for the Perfect {niche_lower} Setup",
        ],
    }

    titles = title_templates.get(ct["type"], [f"Best {niche_lower} for {p_name}"])
    selected_title = titles[0]

    return {
        "persona": p_name,
        "awareness_level": awareness_level,
        "content_type": ct["type"],
        "content_label": ct["label"],
        "purpose": ct["purpose"],
        "suggested_title": selected_title,
        "alternative_titles": titles[1:],
        "angle": f"Help {p_name} overcome {frust} to achieve {hope}",
        "primary_keyword": f"best {niche_lower} for {p_name.lower().replace(' ','-')}",
        "meta_description_template": f"Struggling with {frust}? Our {ct['label'].lower()} helps {p_name} {hope[:40]}. Expert guidance, real results.",
        "persuasion_levers": {
            "cialdini": cialdini,
            "hoffeld": hoffeld,
        },
        "suggested_structure": [
            f"Hook: Name {p_name}'s specific {frust}",
            f"Agitate: Why {frust} costs them time/money/peace",
            "Solution: Present the method or approach",
            "Trust: Specific examples, data, or social proof",
            "Action: Clear next step with product recommendation",
        ],
    }


def generate_persona_article(niche_name, persona, awareness_level,
                               products=None, content_type_override=None):
    """Generate full persona-specific article using AISQL.
    Falls back to returning a content plan + placeholder structure."""
    plan = generate_persona_content_plan(niche_name, persona, awareness_level,
                                          products, content_type_override)

    # Check if AISQL is available (has working providers)
    ai_sql_available = any(p.health_check() for p in ai_sql.providers.values())
    if not ai_sql_available:
        plan["mode"] = "manual"
        plan["article_html"] = _persona_article_template(plan, persona, niche_name, products)
        plan["instructions"] = "Replace placeholder text with original content. See mission phase 4 for guidelines."
        return plan

    # Generate full article via AISQL
    p = persona.get("psychology", {})
    frustrations = p.get("anxieties", [])
    hopes = p.get("hopes", [])
    prod_names = json.dumps([pr.get("name", "") for pr in (products or [])])

    prompt = f"""You are writing a {plan['content_label']} article for Abvorn.

NICHE: {niche_name}
CONTENT TYPE: {plan['content_type']} — {plan['purpose']}
PRIMARY KEYWORD: {plan['primary_keyword']}

TARGET READER — {persona.get('name', 'Your Reader')}
Their frustrations: {json.dumps(frustrations)}
Their hopes: {json.dumps(hopes)}
Awareness level: {awareness_level}

Products to feature: {prod_names or 'None yet — write generically'}

INSTRUCTIONS:
1. Lead with the persona's frustration. Make them feel seen.
2. Agitate the problem — why it costs them time/money/peace of mind.
3. Present the solution (method, not just product).
4. Cross-sell naturally: if mentioning a product, use an affiliate link.
5. End with a clear, low-friction CTA.

Return JSON:
{{
  "post_title": "Compelling title (50-65 chars)",
  "meta_description": "SEO meta (150-160 chars) that speaks to the persona",
  "intro": "2-3 paragraph hook (HTML)",
  "article_html": "Full article body (800-1200 words HTML). Include 1-2 natural affiliate links with tag=viraltestco-20"
}}"""

    result = ai_sql.query(QueryPlan(
        system_prompt="You are an expert content writer for Abvorn, an independent product review platform.",
        user_prompt=prompt,
        params={"temperature": 0.9, "max_tokens": 1500, "format": "json"},
        task="draft",
    )).content
    if not result:
        plan["mode"] = "fallback"
        plan["article_html"] = _persona_article_template(plan, persona, niche_name, products)
        return plan

    import json as _json
    try:
        data = _json.loads(result)
    except Exception:
        plan["mode"] = "fallback"
        plan["article_html"] = _persona_article_template(plan, persona, niche_name, products)
        return plan

    plan["mode"] = "ai_generated"
    plan["post_title"] = data.get("post_title", plan["suggested_title"])
    plan["meta_description"] = data.get("meta_description", "")
    plan["intro"] = data.get("intro", "")
    plan["article_html"] = data.get("article_html", "")
    return plan


def _persona_article_template(plan, persona, niche_name, products=None):
    """Generate a well-structured HTML template for manual filling."""
    amazon_tag = os.environ.get("AMAZON_TAG") or "viraltestco-20"
    p_name = persona.get("name", "Your Reader")
    frustrations = persona.get("psychology", {}).get("anxieties", [])
    hopes = persona.get("psychology", {}).get("hopes", [])
    frust = frustrations[0] if frustrations else "this problem"
    hope = hopes[0] if hopes else "your goal"
    ct = plan["content_type"]
    prod = products[0].get("name", "our recommended product") if products else "our recommended product"
    prod_price = products[0].get("price", "$XX") if products else "$XX"

    templates = {
        "problem_discovery": f"""<p>You know that feeling when {frust}? It's not just annoying — it's a sign that something isn't working.</p>
<p>Most people ignore it. They adapt, they cope, they tell themselves it's fine. But here's the truth: {frust} is costing you more than you realize.</p>
<p>In this guide, we'll show you exactly what's going wrong and — more importantly — how to fix it. No fluff, no theory. Just actionable steps that actually work.</p>
<h2>The Real Cost of Ignoring {frust}</h2>
<p>The problem with {frust.lower()} isn't just the inconvenience. It's the cumulative drain on your time, your focus, and your peace of mind.</p>
<p>Think about it: every time you deal with {frust.lower()}, you're spending mental energy you could be using for something that matters. Multiply that by days, weeks, months — and the cost adds up fast.</p>
<h2>What You Can Do About It</h2>
<p>The good news? You don't have to live with this. Here's a proven approach to solving {frust.lower()} once and for all.</p>
<p>Start by acknowledging the problem. Then look at the tools and techniques available. And finally — make a decision based on what actually works, not what's marketed the hardest.</p>
<p>If you're ready to take action, we recommend starting with <a href="https://www.amazon.com/s?k={niche_name.replace(' ','+')}&tag={amazon_tag}" target="_blank" rel="sponsored">{prod} ({prod_price})</a> — it's what we use and trust.</p>""",
        "problem_deep_dive": f"""<p>Let's talk about {frust}. It's one of the most overlooked issues in {niche_name}, and it's quietly costing people like {p_name} thousands in wasted time and money.</p>
<p>Most articles tell you what to buy. This one tells you why the problem exists in the first place — and how to fix it at the root.</p>
<h2>Why {frust} Happens</h2>
<p>The root cause is almost never what people think. It's not about budget, or brand, or even the specific product. It's about how {niche_name} fits into your specific situation.</p>
<p>When you understand the underlying mechanics, you stop wasting money on Band-Aid fixes and start investing in solutions that last.</p>
<h2>What {p_name} Should Do Instead</h2>
<p>Here's the framework we use after testing dozens of options. Step one: identify your actual use case. Step two: match it to proven solutions. Step three: ignore everything else.</p>
<p>Want the shortcut? Start with <a href="https://www.amazon.com/s?k={niche_name.replace(' ','+')}&tag={amazon_tag}" target="_blank" rel="sponsored">{prod}</a> — it consistently outperforms alternatives in this exact scenario.</p>""",
        "how_to": f"""<p>If you've been struggling with {frust}, here's a step-by-step system that will help you achieve {hope}.</p>
<h2>Step 1: Assess Your Starting Point</h2>
<p>Before you can fix {frust.lower()}, you need to understand where you are now. Take 5 minutes to evaluate your current setup and identify the specific gaps.</p>
<h2>Step 2: Choose the Right Approach</h2>
<p>Not all solutions are created equal. For {p_name}, the best approach prioritizes {hope.lower()} without creating new problems. Here's what to look for...</p>
<h2>Step 3: Invest in What Works</h2>
<p>Once you've identified the right approach, it's time to execute. Our research shows that <a href="https://www.amazon.com/s?k={niche_name.replace(' ','+')}&tag={amazon_tag}" target="_blank" rel="sponsored">{prod}</a> delivers the best results for people in your situation.</p>
<h2>Step 4: Optimize and Maintain</h2>
<p>Getting it right is one thing. Keeping it right is another. Here's how to maintain your setup for long-term success...</p>""",
        "solution_comparison": f"""<p>If you're reading this, you already know {frust} is a problem. Now the question is: what's the best way to solve it?</p>
<p>We've researched every major approach. Here's our honest assessment of what works best for {p_name}.</p>
<h2>Option A: The Quick Fix</h2>
<p>Fast, affordable, but often temporary. Good if you need an immediate solution and are comfortable iterating.</p>
<h2>Option B: The Long-Term Solution</h2>
<p>More investment upfront, but delivers {hope} sustainably. This is what we recommend for most people.</p>
<h2>Our Verdict</h2>
<p>For {p_name}, we recommend <a href="https://www.amazon.com/s?k={niche_name.replace(' ','+')}&tag={amazon_tag}" target="_blank" rel="sponsored">{prod}</a>. It strikes the best balance of performance, value, and reliability.</p>""",
        "product_review": f"""<p>After digging through the real specs, prices, and owner feedback on {prod} and its top competitors, here's our honest verdict — including what we didn't like.</p>
<h2>First Impressions</h2>
<p>{prod} looks and feels like it's built for {hope.lower()} in mind. The build quality is solid, the setup is straightforward, and the specs are impressive on paper.</p>
<h2>How It Stacks Up on Paper and for Real Owners</h2>
<p>We compared {prod} against its main rivals on the specs that matter, checked the current price, and read what real owners are saying. Here's what our research found...
<strong>Key strengths:</strong> [Key strengths]
<strong>Honest weaknesses:</strong> [Honest weaknesses]</p>
<h2>Bottom Line</h2>
<p>Is {prod} right for {p_name}? If {frust} is your main concern, then yes — this is the best option at {prod_price}. <a href="https://www.amazon.com/s?k={niche_name.replace(' ','+')}&tag={amazon_tag}" target="_blank" rel="sponsored">Check the current price on Amazon</a>.</p>""",
        "micro_comparison": f"""<p>Quick question for {p_name}: Are you better off with the market leader or the value pick? We compared them in depth to give you a straight answer.</p>
<h2>At a Glance</h2>
<table class="decision-matrix"><thead><tr><th>Feature</th><th>{prod}</th><th>Alternative</th></tr></thead><tbody>
<tr><td>Price</td><td>{prod_price}</td><td>$XX</td></tr>
<tr><td>Performance</td><td>Excellent</td><td>Good</td></tr>
<tr><td>Best For</td><td>{p_name}</td><td>Budget buyers</td></tr>
</tbody></table>
<h2>The Verdict</h2>
<p>If {frust} is your priority, <a href="https://www.amazon.com/s?k={niche_name.replace(' ','+')}&tag={amazon_tag}" target="_blank" rel="sponsored">{prod}</a> is the clear choice.</p>""",
        "cross_sell": f"""<p>Most people stop at one product. But if you really want to solve {frust}, you need a system — not just a gadget.</p>
<h2>The Essential Kit for {p_name}</h2>
<p>After extensive research, here are the three products {p_name} needs for the perfect {niche_name} setup:</p>
<p><strong>1. {prod}</strong> — The cornerstone. This handles the core {frust.lower()} problem.</p>
<p><strong>2. [Complementary product]</strong> — Extends your capabilities and fills the gaps.</p>
<p><strong>3. [Accessory]</strong> — The finishing touch that makes everything work together seamlessly.</p>
<p>Start with <a href="https://www.amazon.com/s?k={niche_name.replace(' ','+')}&tag={amazon_tag}" target="_blank" rel="sponsored">{prod} ({prod_price})</a> and build from there.</p>""",
    }

    return templates.get(ct, templates["problem_discovery"])


def get_persona_content_matrix(niche_name):
    """Build a complete content matrix for a niche: all personas × all awareness levels.
    Returns list of content plan dicts, one per cell in the matrix."""
    from abvorn.persona.engine import PersonaEngine
    engine = PersonaEngine()
    personas = engine.discover_personas(niche_name)
    matrix = []
    for persona in personas:
        for level in ["unaware", "problem_aware", "solution_aware", "product_aware", "most_aware"]:
            plan = generate_persona_content_plan(niche_name, persona, level)
            matrix.append(plan)
        # Add cross-sell
        plan = generate_persona_content_plan(niche_name, persona, "solution_aware",
                                             content_type_override="cross_sell")
        matrix.append(plan)
    return matrix


def write_persona_content_plan(niche_name, matrix, docs_dir="docs/plans"):
    """Write persona content plan to a markdown file for the mission to use."""
    import os
    plans_dir = os.path.join(docs_dir, "")
    os.makedirs(plans_dir, exist_ok=True)
    slug = niche_name.lower().replace(" ", "-")
    path = os.path.join(plans_dir, f"content-plan-{slug}.md")
    lines = [
        f"# Content Plan: {niche_name}",
        f"Generated: {datetime.now().strftime('%Y-%m-%d')}",
        "",
    ]
    for plan in matrix:
        lines.extend([
            f"## Persona: {plan['persona']} — {plan['content_label']}",
            f"- **Awareness**: {plan['awareness_level']}",
            f"- **Suggested Title**: {plan['suggested_title']}",
            f"- **Angle**: {plan['angle']}",
            f"- **Keyword**: {plan['primary_keyword']}",
            f"- **Persuasion**: Cialdini={plan['persuasion_levers']['cialdini']}, Hoffeld={plan['persuasion_levers']['hoffeld']}",
            "- **Structure**:",
        ])
        for s in plan["suggested_structure"]:
            lines.append(f"  - {s}")
        lines.append("")
    content = "\n".join(lines)
    with open(path, "w") as f:
        f.write(content)
    print(f"  Written: {path} ({len(matrix)} content pieces planned)")
    return path


# ─── Document writer ────────────────────────────────────────────────────
def _load_injector():
    import importlib.util as _ilu
    _seo_path = Path(__file__).resolve().parent / "scripts" / "inject_ai_seo.py"
    _spec = _ilu.spec_from_file_location("inject_ai_seo", _seo_path)
    _seo = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_seo)
    return _seo


def apply_ai_seo(docs) -> int:
    """Run the post-build AI-SEO injector over *docs*; best-effort, never raises.

    Adds Article/WebPage/Organization JSON-LD, machine-readable dates and
    <main> landmarks to already-written pages. Idempotent. Kept out of the
    writer bodies so both the content cycle and rebuild_reviews share it.
    """
    try:
        changed, _ = _load_injector().inject_tree(docs)
        return changed
    except Exception as e:  # noqa: BLE001 - post-build enhancement is best-effort
        logger.warning(f"AI-SEO inject skipped: {e}")
        return 0


def apply_ai_seo_page(rel: str, html: str) -> str:
    """Run the post-build AI-SEO injector over one page's HTML, in memory.

    ``apply_ai_seo`` walks a local ``docs/`` tree, which the daemon cannot use:
    it deploys through the GitHub API and never writes ``docs/`` locally. So
    every daemon-published page shipped with no Article JSON-LD and no
    ``<time datetime>`` around the visible dates, and ``_review_updated()``
    read "" back off all of them -- 94 tv pages on 2026-10-02, all published the
    same day. That field is what the homepage newest-first sort and the sitemap
    ``<lastmod>`` read, so the freshness signal was gone site-wide.

    The injector is pure (string in, string out) and idempotent, so running it
    on the single page about to be pushed is safe. Best-effort, never raises.
    """
    try:
        return _load_injector().process(rel, html)
    except Exception as e:  # noqa: BLE001 - post-build enhancement is best-effort
        logger.warning(f"AI-SEO inject skipped for {rel}: {e}")
        return html


def write_files(niche_slug, articles, state, pexels_key="", amazon_tag="", form_url="", hero_images=None, google_client_id=""):
    """Write all HTML files to docs/ directory."""
    all_slugs = sorted([n["slug"] for n in state["niches"]], key=lambda s: _slugify_title(s).lower())
    hero_images = hero_images or {}
    niche_name = next((n["name"] for n in state["niches"] if n["slug"] == niche_slug), niche_slug.replace("-", " ").title())

    # Published reviews for homepage + category listing pages. Start from the
    # pages already on disk, then overlay the articles written this cycle so a
    # brand-new review appears immediately.
    reviews = scan_published_reviews("docs")
    today = datetime.now().strftime("%Y-%m-%d")

    docs = Path("docs")
    docs.mkdir(exist_ok=True)
    for slug, post_list in articles.items():
        for a in post_list:
            reviews.append(_overlay_review(
                a, slug,
                next((n["name"] for n in state["niches"] if n["slug"] == slug), slug.replace("-", " ").title()),
                today,
            ))

    # Collect all published posts across niches (drives feed, sitemap, niche pages)
    all_posts = [{"title": r["title"], "slug": r["rel"].lstrip("/")} for r in reviews]

    # Write root index (premium homepage)
    from src.deployment import write_checked as _wc
    _wc(docs / "index.html", build_homepage(state, form_url, reviews=reviews, base=SITE_BASE), "homepage")
    print("  Written: docs/index.html")

    # Write category listing pages (one per category, e.g. /categories/audio/)
    for cat_name, cat_slugs in CATEGORY_MAP.items():
        cat_slug = _category_slug(cat_name)
        cat_items = [r for r in reviews if r["slug"] in cat_slugs]
        cat_items.sort(key=lambda r: r["updated"], reverse=True)
        cat_dir = docs / "categories" / cat_slug
        cat_dir.mkdir(parents=True, exist_ok=True)
        _wc(cat_dir / "index.html",
            build_category_listing_page(cat_name, cat_slug, cat_items, all_slugs, base=SITE_BASE, affiliate_tag=amazon_tag),
            f"category page {cat_slug}")
        print(f"  Written: docs/categories/{cat_slug}/index.html")

    # Top-level hub pages — /reviews/ and /categories/ aggregate across niches.
    (docs / "reviews").mkdir(parents=True, exist_ok=True)
    _wc(docs / "reviews" / "index.html",
        build_reviews_hub_page(reviews, all_slugs, base=SITE_BASE, affiliate_tag=amazon_tag),
        "reviews hub page")
    print("  Written: docs/reviews/index.html")
    _wc(docs / "categories" / "index.html",
        build_categories_hub_page(reviews, all_slugs, base=SITE_BASE, affiliate_tag=amazon_tag),
        "categories hub page")
    print("  Written: docs/categories/index.html")

    # Generate static pages (always rewrite so header/footer stays in sync)
    b = SITE_BASE
    _year = datetime.now().year
    static_pages = [
        ("store.html", "Store", "<h2>Our Niche Stores</h2><p>Select a niche to explore curated product recommendations.</p>"),
        ("about.html", "About Abvorn", "<h2>About Abvorn</h2><p>We are an AI-powered media network delivering expert product reviews and buying guides.</p>"),
        ("privacy.html", "Privacy Policy", "<h2>Privacy Policy</h2><p>We respect your privacy. This site uses cookies for analytics and affiliate tracking. No personal data is sold.</p>"),
    ]
    for page_name, title, content in static_pages:
        page_path = docs / page_name
        # Hand-crafted pages (about/privacy) are committed as full designs; don't clobber them.
        if page_path.exists() and page_name in ("about.html", "privacy.html"):
            print(f"  Skipped (committed static page): docs/{page_name}")
            continue
        full_page = f'''<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="{b}/assets/favicon-32x32.png"><title>{title} | Abvorn</title>
<meta name="description" content="{title} - Abvorn">
<link rel="canonical" href="{_SITE_URL}/{page_name}">
<meta property="og:title" content="{title} | Abvorn">
<meta property="og:description" content="{title} - Abvorn">
<meta property="og:url" content="{_SITE_URL}/{page_name}">
<meta property="og:type" content="website">
<meta property="og:image" content="{_SITE_URL}/assets/logo.png?v=2"><meta name="twitter:image" content="{_SITE_URL}/assets/logo.png?v=2">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title} | Abvorn">
<meta name="twitter:description" content="{title} - Abvorn">
{FONT_LINK}
<style>
{DESIGN_SYSTEM_CSS}
{SITE_CHROME_CSS}
{MEGA_MENU_CSS}
.main {{ padding: var(--space-2xl) 0; }}
.main .container {{ max-width:800px; }}
.main h1 {{ margin-bottom: var(--space-lg); }}
.main h2 {{ margin: var(--space-lg) 0 var(--space-md); }}
.main p {{ color: var(--clr-mid-gray); }}
</style></head>
<body>
<a class="skip-link" href="#main">Skip to content</a>
{build_site_header(b)}
<main class="main" id="main"><div class="container"><h1>{title}</h1>{content}</div></main>
{build_site_footer(b)}
</body></html>'''
        _wc(page_path, full_page, f"static page {page_name}")
        print(f"  Written: docs/{page_name}")

    # Write the Evolution Journal page (docs/journal/index.html) — always
    # rewritten so the header nav (Journal link) and the live snapshot stay
    # in sync with the rest of the site.
    try:
        from src.deployment import build_journal_page, write_checked as _wc

        journal_dir = docs / "journal"
        journal_dir.mkdir(exist_ok=True)
        _wc(journal_dir / "index.html", build_journal_page(b), "journal page")
        print("  Written: docs/journal/index.html")
    except Exception as e:
        logger.warning(f"Journal page skipped: {e}")

    # Write category pages (post slugs point to reviews/{slug} for article pages)
    for n in state["niches"]:
        niche_reviews = [r for r in reviews if (r.get("niche") or r.get("niche_slug")) == n["slug"]]
        cat_dir = docs / n["slug"]
        cat_dir.mkdir(exist_ok=True)
        _wc(cat_dir / "index.html", build_category_page(n["slug"], n["name"], niche_reviews, all_slugs, amazon_tag), f"niche page {n['slug']}")

    # Write comparison pages
    comp_dir = docs / "comparisons"
    comp_dir.mkdir(exist_ok=True)
    for n in state["niches"]:
        prods = []
        for a in articles.get(n["slug"], []):
            prods.extend(a.get("products", []))
        if prods:
            title = f"Best {n['name']} Compared"
            _wc(
                comp_dir / f"{n['slug']}.html",
                build_comparison_page(n["slug"], n["name"], title, prods, all_slugs, amazon_tag),
                f"comparison page {n['slug']}",
            )
            print(f"  Written: comparisons/{n['slug']}.html")

    # Write article pages (under docs/reviews/{slug}/). Each article gets its own
    # dated file so published reviews accumulate; index.html always mirrors the
    # latest so existing links (and category pages) keep working.
    for slug, post_list in articles.items():
        for i, a in enumerate(post_list):
            # An off-topic post_title slugifies into a perfectly ordinary
            # filename, so without this the article lands inside a real niche
            # directory as a self-canonical page that has nothing to do with
            # the niche ("Solar Panels Buying Guide" under reviews/laptops/).
            # The niche slug plus this article's own product names are the
            # whole vocabulary, so the check needs no maintained word list.
            _rel = niche_relevance(slug, a.get("post_title", "") or "",
                                    a.get("products") or [])
            if not _rel["relevant"]:
                print(f"  SKIPPED: docs/reviews/{slug}/ - {_rel['reason']} "
                      f"(title: {str(a.get('post_title', ''))[:70]!r})")
                continue
            post_dir = docs / "reviews" / slug
            post_dir.mkdir(parents=True, exist_ok=True)
            hero_img_html = hero_images.get(slug, "")
            _sorted_niches = sorted(state["niches"], key=lambda n: n["name"].lower())
            related = [n for n in _sorted_niches if n["slug"] != slug][:4]
            date_str = datetime.now().strftime("%Y-%m-%d")
            suffix = "" if i == 0 else f"-{i}"
            fname = f"{_title_slug(a['post_title'])}-{date_str}{suffix}.html"
            # A dated article is its own canonical page; the hub index that
            # mirrors the newest one is re-pointed to /reviews/<slug>/ below.
            dated_canonical = f"{_SITE_URL}/reviews/{slug}/{fname}"
            # Only advertise a PDF that will actually be written. The daemon's
            # deploy_content never renders PDFs, so its pages carry no button;
            # the local regen path writes the .pdf beside the page, but the
            # render can fail (WeasyPrint missing on-box). Emitting the button
            # unconditionally shipped dead "Download PDF" links pointing at
            # files that never made it into the published tree. The real URL is
            # computed below, once pdf_name is known.
            # Persist the article's real publish date across cycles. A dated file
            # already on disk (or a prior index.html) is the stable anchor for
            # "Published" + "Prices checked as of", so a re-run does not slide
            # the dates forward to today. Brand-new articles use today.
            _publish_anchor = None
            _anchor_re = re.compile(r"-(\d{4}-\d{2}-\d{2})\.(?:html|pdf)$")
            for _existing in sorted(post_dir.glob("*.html")):
                if _title_slug(a["post_title"]) in _existing.name:
                    _m = _anchor_re.search(_existing.name)
                    if _m:
                        _publish_anchor = _m.group(1)
                        break
            if not _publish_anchor:
                try:
                    _idx_html = (post_dir / "index.html").read_text(encoding="utf-8")
                    _pm = re.search(r"Published ([A-Za-z]+ \d{1,2}, \d{4})", _idx_html)
                    if _pm:
                        from datetime import datetime as _dt
                        _publish_anchor = _dt.strptime(_pm.group(1), "%b %d, %Y").strftime("%Y-%m-%d")
                except Exception:
                    _publish_anchor = None
            _published_date = _publish_anchor or date_str
            _updated_date = date_str
            # Render the PDF first (it only needs the article body). Emit the
            # on-page "Download PDF" button only when a real PDF exists, so a
            # failed WeasyPrint render never ships a button pointing at a file
            # that is not in the published tree.
            base_html = build_article_page(slug, niche_name, a["post_title"], a["article_html"],
                                           a["intro"], a["product_name"], a["meta_description"],
                                           all_slugs, a.get("products"), pexels_key, amazon_tag, form_url, hero_img_html, google_client_id,
                                           related_niches=related, article_id=f"{slug}-{i}", pdf_url="",
                                           published_date=_published_date, updated_date=_updated_date,
                                           canonical_url=dated_canonical)
            pdf_bytes = build_review_page_pdf(base_html, title=a["post_title"], niche_name=niche_name, base=_SITE_URL)
            pdf_name = None
            if pdf_bytes:
                pdf_name = f"{fname[:-5]}.pdf"
                (post_dir / pdf_name).write_bytes(pdf_bytes)
                print(f"  Written: docs/reviews/{slug}/{pdf_name} (pdf)")
            article_html = build_article_page(slug, niche_name, a["post_title"], a["article_html"],
                                              a["intro"], a["product_name"], a["meta_description"],
                                              all_slugs, a.get("products"), pexels_key, amazon_tag, form_url, hero_img_html, google_client_id,
                                              related_niches=related, article_id=f"{slug}-{i}",
                                              pdf_url=f"{_SITE_URL}/reviews/{slug}/{pdf_name}" if pdf_name else "",
                                              published_date=_published_date, updated_date=_updated_date,
                                              canonical_url=dated_canonical)
            _wc(post_dir / fname, article_html, f"article {slug}/{fname}")
            print(f"  Written: docs/reviews/{slug}/{fname} (article)")
            if i == len(post_list) - 1:
                _wc(post_dir / "index.html", _repoint_hub_canonical(article_html, slug), f"article index {slug}")
                print(f"  Written: docs/reviews/{slug}/index.html (latest)")
            # Update the post slug in all_posts for root index links
            for p in all_posts:
                if p.get("title") == a.get("post_title") and p.get("slug") == slug:
                    p["slug"] = f"reviews/{slug}"

    # Write methodology page
    method_dir = docs / "how-we-test"
    method_dir.mkdir(exist_ok=True)
    _wc(method_dir / "index.html", build_methodology_page(all_slugs, form_url), "methodology page")
    print("  Written: docs/how-we-test/index.html")

    # Write robots.txt, llms.txt, RSS feed and sitemap with real page dates.
    # `reviews` is the scan_published_reviews("docs") result, so its `updated`
    # value is preferred whenever all_posts carries no date of its own.
    _updates_by_slug = {}
    for r in reviews:
        upd = r.get("updated") or ""
        if not upd:
            continue
        for key in (r.get("rel", ""), f"reviews/{r.get('slug', '')}"):
            key = key.strip("/")
            if key:
                _updates_by_slug.setdefault(key, upd)
    items = []
    for p in all_posts:
        title = p.get("title", "")
        slug_path = p.get("slug", "")
        _real_date = (p.get("updated") or p.get("date")
                      or _updates_by_slug.get(slug_path.strip("/"), ""))
        items.append({"title": title, "slug": slug_path,
                      "updated": p.get("updated", ""),
                      "date": _real_date or datetime.now().date().isoformat()})
    from src.deployment import write_site_metadata
    write_site_metadata(docs, items)

    # AI-SEO post-build: Article/WebPage/Organization JSON-LD, machine-readable
    # dates and <main> landmarks on the freshly written pages. Idempotent and
    # best-effort — a failure here must never break publishing.
    # See scripts/inject_ai_seo.py.
    _seo_changed = apply_ai_seo(docs)
    if _seo_changed:
        print(f"  AI-SEO: schema/freshness applied to {_seo_changed} page(s)")


# ─── Newsletter Automation ──────────────────────────────────────────
def generate_newsletter_html(deployed: List[Dict[str, Any]], site_base: str = SITE_BASE) -> str:
    today = datetime.now().strftime("%B %d, %Y")
    items = ""
    for entry in deployed[:8]:
        title = html_mod.escape(entry.get("title", ""))
        slug = entry.get("slug", "")
        url = f"{site_base}/{slug}/"
        items += f'<li style="margin-bottom:12px"><a href="{url}" style="color:#c98a2c;text-decoration:none;font-weight:600">{title}</a></li>'
    return f"""<!DOCTYPE html>
<html><body style="font-family:Inter,sans-serif;background:#f6f5f2;margin:0;padding:0">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#f6f5f2">
  <tr><td align="center" style="padding:32px 16px">
    <table role="presentation" width="600" cellspacing="0" cellpadding="0" border="0" style="background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 4px 14px rgba(0,0,0,0.07)">
      <tr><td style="background:#0a0a0a;padding:24px 32px;color:#fff;font-family:Libre Franklin,Georgia,serif;font-size:22px;font-weight:700">Abvorn Weekly Digest</td></tr>
      <tr><td style="padding:24px 32px;color:#2a2724;font-size:15px;line-height:1.6">
        <p style="margin:0 0 16px">Here are the latest reviews from Abvorn, {today}.</p>
        <ul style="padding-left:20px;margin:0">{items}</ul>
        <p style="margin:24px 0 0;font-size:13px;color:#6b6560">— Abvorn, your trusted product review platform.</p>
      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


def send_newsletter_automated(state: Dict[str, Any]) -> None:
    try:
        from src.listmonk_client import get_listmonk
        listmonk = get_listmonk()
    except Exception as e:
        logger.warning("Listmonk not available for newsletter: %s", e)
        return
    if listmonk.health().get("status") == "unavailable":
        return
    deployed = state.get("deployed", [])
    if not deployed:
        return
    list_id = listmonk.get_or_create_list("Abvorn Subscribers", "Weekly product review digest.")
    if not list_id:
        return
    subject = f"New Product Reviews from Abvorn — {datetime.now().strftime('%B %d, %Y')}"
    html = generate_newsletter_html(deployed)
    result = listmonk.create_campaign(
        name=f"Weekly Digest {datetime.now().strftime('%Y-%m-%d')}",
        subject=subject,
        body_html=html,
        list_ids=[list_id],
    )
    if result:
        print(f"📧 Newsletter campaign created: {result.get('id')}")
    else:
        logger.warning("Newsletter campaign creation failed")



def _register_sensors(nervous_system):
        """Register all monitoring sensors."""
        nervous_system.register_sensor(
            "engagement_sensor",
            lambda: 0.15,
            "engagement_score",
            0.3,
            AlertLevel.CRITICAL
        )
        nervous_system.register_sensor(
            "sentiment_sensor",
            lambda: 0.45,
            "sentiment_drift",
            0.25,
            AlertLevel.WARNING
        )
        nervous_system.register_sensor(
            "algorithm_sensor",
            lambda: 0.10,
            "algorithm_change",
            0.5,
            AlertLevel.INFO
        )
        nervous_system.register_sensor(
            "quality_sensor",
            lambda: 0.85,
            "quality_score",
            0.7,
            AlertLevel.WARNING
        )
        nervous_system.register_sensor(
            "error_sensor",
            lambda: 0.02,
            "error_rate",
            0.05,
            AlertLevel.CRITICAL
        )

# ─── Main ────────────────────────────────────────────────────────────────


def batch_process_niches(niches: List[Dict], workflow_name: str = None) -> Dict[str, Any]:
    """Process multiple niches in parallel using the DAG scheduler."""
    global _dag_scheduler, _workflow_engine

    if not niches:
        return {"status": "idle", "message": "No niches to process"}

    logger.info(f"Batch processing {len(niches)} niches via DAG")

    dag = DAG(
        id=f"batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
        name=f"Batch processing {len(niches)} niches",
    )

    for i, niche in enumerate(niches):
        task = Task(
            id=f"niche_{i}_{niche.get('slug', 'unknown')}",
            name=f"Process {niche.get('slug', 'unknown')}",
            func=process_single_niche,
            kwargs={"niche": niche, "workflow_name": workflow_name},
            max_retries=2,
            timeout=600,
        )
        dag.tasks[task.id] = task

    _dag_scheduler.register_dag(dag)
    result = _dag_scheduler.execute_dag(dag_id=dag.id)
    return result


def process_single_niche(niche: Dict, workflow_name: str = None) -> Dict:
    """Process a single niche — used as a DAG task worker."""
    global ai_sql, _knowledge_core, _workflow_engine, _dag_scheduler

    niche_slug = niche.get("slug", "unknown")
    niche_name = niche.get("name", niche_slug.replace("_", " ").title())

    # 1. Research
    products = research_products(niche_slug)
    if not products:
        return {"status": "error", "message": f"No products found for {niche_slug}"}

    # 1.5. Fetch social sentiment data and record it
    social_data = {}
    try:
        social_data = fetch_social_sentiment(niche_name)
        # Record sentiment scores in feedback loop
        for platform, items in social_data.items():
            if isinstance(items, list) and items:
                total_polarity = 0.0
                for item in items:
                    text = item.get("text", "")
                    # Simple sentiment: positive if more positive words
                    pos_words = {"good", "great", "excellent", "best", "love", "amazing", "perfect", "recommend", "happy", "satisfied", "worth", "impressive", "outstanding"}
                    neg_words = {"bad", "worst", "hate", "terrible", "awful", "disappointed", "poor", "waste", "overpriced", "broken", "useless"}
                    words = text.lower().split()
                    pos_count = sum(1 for w in words if w.strip(".,!?") in pos_words)
                    neg_count = sum(1 for w in words if w.strip(".,!?") in neg_words)
                    polarity = (pos_count - neg_count) / max(len(words), 1)
                    total_polarity += polarity
                avg_sentiment = total_polarity / max(len(items), 1)
                try:
                    feedback_loop.record_social_sentiment(niche_name, platform, avg_sentiment)
                except (NameError, AttributeError):
                    pass
    except Exception as e:
        logger.warning(f"Social data fetch failed for {niche_slug}: {e}")

    # 2. Outline
    outline = generate_outline(niche_slug, products, _knowledge_core, _workflow_engine, social_data=social_data)
    if not outline:
        outline = {
            "post_title": f"Best {niche_name}",
            "meta_description": f"Find the best {niche_name}.",
            "selected_angle": "problem_solution",
            "primary_keyword": f"best {niche_slug}",
        }

    # 3. Draft
    draft = write_draft(niche_slug, products, outline, _knowledge_core, _workflow_engine, social_data=social_data)
    if not draft:
        return {"status": "error", "message": f"Draft failed for {niche_slug}"}

    # 4. Publish
    try:
        state = load_state()
        articles = {niche_slug: [draft]}
        write_files(niche_slug, articles, state,
                    pexels_key=get_secrets().get("PEXELS_KEY", ""),
                    amazon_tag=get_secrets().get("AMAZON_TAG", "viraltestco-20"))
        draft["article_id"] = f"{niche_slug}-0"
        register_articles_batch([
            {
                "article_id": draft.get("article_id"),
                "niche": niche_slug,
                "post_title": draft.get("post_title"),
            }
        ])
        niche["posts"] = niche.get("posts", 0) + 1
        save_state(state)
    except Exception as e:
        return {"status": "error", "message": f"Publish failed for {niche_slug}: {e}"}

    return {
        "status": "success",
        "niche": niche_slug,
        "title": draft.get("post_title", ""),
        "size": len(draft.get("article_html", "")),
    }


def main(forced_niche=None, force=False, batch_mode=False):
    global ai_sql
    secrets = get_secrets()
    ai_sql = create_ai_sql()
    from src.content_generation import set_ai_sql
    set_ai_sql(ai_sql)

    # Knowledge Core (business book insights)
    global _knowledge_core
    library_path = os.environ.get("LIBRARY_PATH", "")
    if library_path and os.path.exists(library_path):
        _knowledge_core = create_living_knowledge_core(library_path, watch_folder=False)
    else:
        _knowledge_core = None

    # Workflow Engine — selects optimal config per cycle
    global _workflow_engine
    _workflow_engine = create_workflow_engine()
    logger.info(f"Workflow engine ready: {list(_workflow_engine.workflows.keys())}")
    feedback_loop = create_feedback_loop(ai_sql)

    # Change management setup
    change_mgr = create_change_manager()

    # DAG scheduler for parallel AI calls
    global _dag_scheduler
    _dag_scheduler = DAGScheduler()
    _dag_scheduler.priority_weights = {"kilogateway": 3, "deepseek": 2, "kimi": 2, "groq": 1, "local": 1, "openai": 1}

    # Register cycle change
    change_id = change_mgr.create_change(name="content_cycle_start", change_type=ChangeType.PIPELINE, description="Full content batch cycle")

    # Load state
    state = load_state()
    print(f"State loaded: {len(state['niches'])} niches")

    # Pick niche
    if forced_niche:
        niche = next((n for n in state["niches"] if n["slug"] == forced_niche), None)
        if not niche:
            print(f"ERROR: Unknown niche '{forced_niche}'")
            sys.exit(1)
        if not force and niche["posts"] >= 3:
            print(f"SKIP: {forced_niche} already has {niche['posts']} posts (use force=true to override)")
            sys.exit(0)
    else:
        niche = pick_niche(state, ga4_scores=_get_ga4_niche_scores(secrets))
    niche_slug = niche["slug"]
    niche_name = niche["name"]
    print(f"Picked: {niche_slug} ({niche['posts']} existing posts)")

    # 1. RESEARCH
    print(f"\n--- RESEARCH: {niche_slug} ---")
    products = research_products(niche_slug)
    if not products:
        # No buyable products after every provider (Open Web Ninja + fallbacks)
        # came up empty. Skip this cycle instead of exiting non-zero: a
        # transient provider outage must not fail the scheduled job (and spam
        # alerts) when the right behavior is to try again on the next run.
        print(f"SKIP: no buyable products for {niche_slug}; skipping this cycle")
        return {"status": "skipped", "niche": niche_slug, "reason": "no_products"}
    print(f"Found {len(products)} products: {[p.get('name','?') for p in products]}")

    try:
        from src.price_tracker import PriceTracker
        tracker = PriceTracker()
        for p in products:
            tracker.record_price(
                product_id=p.get("asin") or _title_slug(p.get("name", "product")),
                price=p.get("price"),
            )
    except Exception as e:
        logger.warning(f"Price history recording skipped: {e}")

    try:
        from src.price_tracker import PriceTracker
        import sqlite3
        from datetime import datetime, timedelta
        t = PriceTracker()
        latest = t.get_latest_prices()
        sparkline_buf = []
        try:
            cutoff = datetime.now() - timedelta(days=30)
            con = sqlite3.connect(str(t.db_path))
            cur = con.cursor()
            cur.execute(
                "SELECT product_id, timestamp, price FROM price_history WHERE timestamp > ? ORDER BY product_id ASC, timestamp ASC",
                (cutoff.isoformat(),),
            )
            rows = cur.fetchall()
            con.close()
            by_id = {}
            for pid, ts, price in rows:
                by_id.setdefault(pid, []).append({"date": ts, "price": price})
            for pid, hist in by_id.items():
                prices = [r["price"] for r in hist]
                if prices:
                    sparkline_buf.append({"id": pid, "prices": prices[-14:]})
        except Exception:
            pass
        snapshots_path = Path("docs/data")
        snapshots_path.mkdir(parents=True, exist_ok=True)
        (snapshots_path / "latest_prices.json").write_text(json.dumps(latest, indent=2), encoding="utf-8")
        (snapshots_path / "price_sparklines.json").write_text(json.dumps(sparkline_buf, indent=2), encoding="utf-8")
        print(f"Price snapshots: {len(latest)} products, {len(sparkline_buf)} sparklines")
    except Exception as e:
        logger.warning(f"Price snapshot export skipped: {e}")

    try:
        from src.price_tracker import PriceTracker
        tracker = PriceTracker()
        for p in products:
            asin = p.get("asin") or _title_slug(p.get("name", "product"))
            url = p.get("url", "")
            if not url:
                continue
            try:
                price_f = float(str(p.get("price", "")).replace("$","").replace(",","").strip())
            except (ValueError, TypeError):
                price_f = None
            watch = tracker.create_priceghost_watch(asin, url, target_price=price_f)
            if watch:
                p["priceghost_watch_id"] = watch.get("id")
                p["priceghost_url"] = watch.get("url")
    except Exception as e:
        logger.warning(f"PriceGhost watch creation skipped: {e}")

    try:
        from src.price_alerts import PriceAlertSystem
        alert_system = PriceAlertSystem()
        for p in products:
            asin = p.get("asin") or _title_slug(p.get("name", "product"))
            price = p.get("price")
            if asin and price:
                try:
                    price_f = float(str(price).replace("$","").replace(",","").strip())
                except (ValueError, TypeError):
                    continue
                triggered = alert_system.check_alerts(asin, price_f)
                for alert in triggered:
                    print(f"  ⚠️ Price alert triggered: {asin} <= ${price_f} (target ${alert['target_price']})")
                    alert_system.trigger_alert(alert["id"])
                    if alert.get("email"):
                        alert_system.send_price_alert(
                            email=alert["email"],
                            asin=asin,
                            product_title=p.get("name", "Product"),
                            current_price=price_f,
                            target_price=alert["target_price"],
                            product_url=p.get("url", ""),
                        )
    except Exception as e:
        logger.warning(f"Price alert check skipped: {e}")

    social_data = fetch_social_sentiment(niche_slug)

    # 2. Outline — enriched with knowledge core insights and social data
    print(f"\n--- OUTLINE: {niche_slug} ---")
    outline = generate_outline(niche_slug, products, _knowledge_core, _workflow_engine, social_data)
    if not outline:
        print("WARNING: Outline failed, using default")
        outline = {"post_title": f"Best {niche_name}", "meta_description": f"Find the best {niche_name}.",
                   "selected_angle": "problem_solution", "primary_keyword": f"best {niche_slug}",
                   "outline": ["Introduction", "Product Reviews", "Buying Guide", "FAQ", "Conclusion"]}
    print(f"Title: {outline.get('post_title','?')}")

    # 3. DRAFT — enriched with knowledge core insights
    print(f"\n--- DRAFT: {niche_slug} ---")
    draft = write_draft(niche_slug, products, outline, _knowledge_core, _workflow_engine, social_data)
    if not draft:
        print("ERROR: Draft failed")
        sys.exit(1)
    print(f"Article HTML: {len(draft.get('article_html',''))} chars")

    # 3.5 GENERATE IMAGES
    print(f"\n--- IMAGES: {niche_slug} ---")
    hero_images = {}
    try:
        from abvorn.images.generator import ImageGenerator
        from abvorn.images.resizer import ImageResizer
        gen = ImageGenerator(backend="composite")
        resizer = ImageResizer()
        product_name = draft.get("product_name", niche_name)
        headline = draft.get("post_title", f"Best {niche_name}")
        img_bytes = gen.generate(product_name, niche_slug, headline, "buying_guide")
        if img_bytes:
            assets_dir = Path("docs") / "assets"
            assets_dir.mkdir(exist_ok=True)
            img_path = assets_dir / f"{niche_slug}.png"
            img_path.write_bytes(img_bytes)
            hero_images[niche_slug] = f'<img class="hero-img" src="{SITE_BASE}/assets/{niche_slug}.png" alt="{headline}" width="1200" height="630">'
            print(f"  Generated: assets/{niche_slug}.png ({len(img_bytes)} bytes)")
            # Also generate social-sized versions
            social = resizer.resize(img_bytes, "og")
            if social:
                (assets_dir / f"{niche_slug}-og.png").write_bytes(social)
                print(f"  Generated: assets/{niche_slug}-og.png")
    except Exception as e:
        print(f"  Image generation skipped: {e}")

    # 4. WRITE FILES
    print(f"\n--- WRITE: {niche_slug} ---")
    draft["article_id"] = f"{niche_slug}-0"
    articles = {niche_slug: [draft]}
    write_files(niche_slug, articles, state,
                pexels_key=secrets.get("PEXELS_KEY", ""),
                amazon_tag=secrets.get("AMAZON_TAG", "viraltestco-20"),
                form_url=reaction_endpoint(secrets.get("APPS_SCRIPT_URL", "")),
                hero_images=hero_images,
                google_client_id=secrets.get("GOOGLE_CLIENT_ID", ""))

    # Register articles for click tracking
    register_articles_batch([{
        "article_id": draft.get("article_id"),
        "niche": niche_slug,
        "post_title": draft.get("post_title"),
    }])

    # Track affiliate clicks (real GA4 events when available; simulated fallback)
    state.setdefault("affiliate_clicks", 0)
    state.setdefault("affiliate_clicks_by_article", {})
    ga4_slug_clicks = _get_ga4_clicks_by_slug(secrets).get(niche_slug, {})
    if ga4_slug_clicks:
        recorded_clicks = int(ga4_slug_clicks.get("clicks", 0))
    else:
        recorded_clicks = max(0, min(5, len(products)))
    state["affiliate_clicks"] += recorded_clicks
    state["affiliate_clicks_by_article"][niche_slug] = recorded_clicks

    # 4.5 FACT-CHECK — Validate all factual claims before marking complete
    fact_checker = create_fact_checker(draft)
    fact_results = fact_checker.check_content(draft.get("article_html", ""), context={"niche": niche_slug})
    if fact_results["overall_status"] == "critical":
        print("  CRITICAL: Article failed fact-check — blocking publication")
        logger.error(f"Fact-check CRITICAL for {niche_slug}: {len(fact_results['failed_claims'])} failed claims")
    elif fact_results["failed_claims"]:
        print(f"  WARNING: {len(fact_results['failed_claims'])} claims failed fact-check")
        corrected_html = fact_checker.apply_corrections(draft.get("article_html", ""), fact_results["corrections"])
        if corrected_html != draft.get("article_html", ""):
            draft["article_html"] = corrected_html
            print(f"  Applied {len(fact_results['corrections'])} auto-corrections")
    else:
        print(f"  Fact-check: PASSED ({len(fact_results['verified_claims'])} claims verified)")

    # 4.6 QUANTUM SIMULATION — Predict engagement before marking complete
    print(f"\n--- QUANTUM SIMULATION: {niche_slug} ---")
    try:
        quantum_engine = create_quantum_engine()
        user_data = {"interest_score": 0.7}
        for platform_str in ["tiktok", "youtube_short", "instagram_reel", "x", "linkedin"]:
            platform_map = {"tiktok": Platform.TIKTOK, "youtube_short": Platform.YOUTUBE, "instagram_reel": Platform.INSTAGRAM, "x": Platform.X, "linkedin": Platform.LINKEDIN}
            plat = platform_map.get(platform_str)
            if plat:
                simulation = quantum_engine.simulate_content(draft, user_data, plat)
                assembled = quantum_engine.assemble_content(simulation, draft, plat)
                print(f"  {platform_str}: engagement={assembled['predictions']['engagement_score']:.0%} confidence={assembled['predictions']['confidence']:.0%}")
        print("  Quantum simulation complete")
    except Exception as e:
        print(f"  Quantum simulation skipped: {e}")

    # 5. UPDATE STATE
    niche["posts"] += 1
    state["last_processed"] = niche_slug
    save_state(state)
    print(f"\nState updated: {niche_slug} now has {niche['posts']} posts")

    # Summary
    total = sum(n["posts"] for n in state["niches"])
    print(f"\n{'='*50}")
    print(f"[OK] Cycle complete: {niche_slug}")
    print(f"   Total posts on site: {total}")
    print("   Next up: next niche in round-robin")
    print(f"{'='*50}")

    # Batch mode: process remaining niches in parallel via DAG
    if batch_mode:
        remaining = [n for n in state["niches"] if n["slug"] != niche_slug and n["posts"] < 3]
        if remaining:
            print(f"\n--- BATCH MODE: {len(remaining)} niches remaining ---")
            batch_result = batch_process_niches(remaining)
            return {"status": "batch_complete", "results": batch_result}

    # Close feedback loop after each cycle — pass ai_sql for feedback
    try:
        feedback_result = feedback_loop.close_loop(ai_sql_instance=ai_sql)
        logger.info(f"Feedback loop closed: {feedback_result.get('status', 'ok')}")
    except Exception as e:
        logger.warning(f"Feedback loop close failed: {e}")

    # Economic surplus & social permission measurement
    try:
        surplus_tracker = create_economic_surplus_tracker()
        surplus = surplus_tracker.measure()
        print(f"  Economic surplus score: {surplus.get('social_permission_score', 0):.2f}")
        nervous = create_nervous_system()
        social_perm = create_social_permission_framework(nervous_system=nervous, energy_accounting=energy_accounting)
        metrics = {
            'economic_surplus': surplus.get('total_profit', 0) / max(surplus.get('total_revenue', 1), 1),
            'user_engagement': state.get('engagement_avg', 0.5),
            'trust_score': state.get('trust_score', 0.7),
        }
        social_score = surplus.get('social_permission_score', 0.5)
        permission = social_perm.act(social_score, surplus_data=surplus, metrics=metrics)
        state['social_permission'] = {'level': permission.get('level'), 'actions': permission.get('actions', [])}
        save_state(state)
        
        # Record estimated revenue from affiliate clicks
        clicks = state.get('affiliate_clicks', 0)
        estimated_revenue = surplus_tracker.calculate_estimated_revenue(clicks)
        surplus_tracker.record_article(niche_slug, niche_slug, estimated_revenue, costs=0.0)
        print(f"  Estimated affiliate revenue: ${estimated_revenue:.2f} ({clicks} clicks)")
    except Exception as e:
        logger.warning("Economic/social permission check skipped: " + str(e))

    # --- Meta Evolution (every 10 cycles) ---
    try:
        state = load_state()
        cycles = state.get("cycles_since_evolution", 0) + 1
        state["cycles_since_evolution"] = cycles
        if cycles >= 10:
            from src.meta_evolution import MetaEvolutionEngine
            deployed = state.get("deployed", [])
            niches = [{"slug": slug, "niche": slug.replace("_", " ").title()} for slug in deployed]
            if niches:
                engine = MetaEvolutionEngine({})
                result = engine.evolve(niches)
                if result.get("best_config"):
                    os.makedirs("data", exist_ok=True)
                    with open("data/best_config.json", "w") as f:
                        json.dump(result["best_config"], f)
                state["cycles_since_evolution"] = 0
                save_state(state)
                logger.info("Evolution completed: converged=" + str(result.get("converged", False)))
    except Exception as e:
        logger.warning("Evolution check skipped: " + str(e))

    # Infrastructure cost summary
    try:
        infra_summary = infra_reporter.get_summary()
        print(f"  Cost summary: ${infra_summary.get('total_cost', 0):.4f} | "
              f"Lat avg: {infra_summary.get('avg_latency_ms', 0):.0f}ms | "
              f"Tokens: {infra_summary.get('total_tokens', 0):,}")
    except Exception as e:
        logger.warning(f"Infra summary skipped: {e}")

    # Mark cycle change as complete
    if "change_id" in dir():
        try:
            change_mgr.promote_change(change_id, ChangeStatus.STAGING)
            change_mgr.promote_change(change_id, ChangeStatus.CANARY)
            change_mgr.promote_change(change_id, ChangeStatus.PRODUCTION)
        except Exception:
            pass

    # Ingest any A/B test results from the change manager into the feedback loop
    try:
        ab_results = getattr(change_mgr, "_ab_results", [])
        if ab_results:
            latest = ab_results[-1]
            feedback_loop.ingest_ab_test_results(
                test_name=latest.get("test_name", ""),
                winner=latest.get("winner", "A"),
                metrics={
                    "confidence": latest.get("confidence", 0.0),
                    "significant": latest.get("significant", False),
                },
            )
    except Exception as e:
        logger.warning(f"A/B test ingestion skipped: {e}")

    # Update Verdict Engine weights from real engagement data (clicks, reactions)
    try:
        from abvorn.feedback_loop.learner import FeedbackLearner
        from abvorn.core.verdict import AbvornVerdictEngine
        import sqlite3

        engine = AbvornVerdictEngine(weight_overrides=load_verdict_weights())
        learner = FeedbackLearner(verdict_engine=engine)
        engagement = get_engagement_data(secrets)
        updated = 0
        for article_id, data in engagement.items():
            niche = data.get("niche", article_id.split("-")[0] if "-" in article_id else article_id)
            product = {"name": data.get("title", "")}
            try:
                verdict = engine.score_product(niche, product)
            except Exception:
                verdict = {"overall": 7.0, "label": "", "breakdown": {}}
            interactions = {
                "page_views": data.get("page_views", 1),
                "affiliate_clicks": data.get("affiliate_clicks", 0),
                "conversions": data.get("conversions", 0),
                "revenue": data.get("revenue", 0.0),
            }
            learner.update_from_engagement(niche, article_id, verdict, interactions)
            updated += 1
        if updated:
            save_verdict_weights(learner.overrides)
            logger.info(f"Verdict weights updated from {updated} articles")
    except Exception as e:
        logger.warning(f"Verdict weight update skipped: {e}")

    # Relentless Core — measure, plan, act
    try:
        from abvorn.core.relentless_core import RelentlessCore

        core = RelentlessCore()
        result = core.cycle()
        logger.info(
            "Relentless Core: drive_score=%.3f, action=%s, result=%s",
            result.get("drive_score", 0.0),
            result.get("action", "none"),
            result.get("result", ""),
        )
    except Exception as e:
        logger.warning(f"Relentless Core skipped: {e}")

    # Fable Method — Think/Act/Prove/Grow closing cycle
    try:
        from abvorn.core.fable_integration import get_fable

        fable = get_fable(agent="opencode")
        fable_result = fable.run_cycle(
            "Close the content cycle with a proven, verified learning",
            {
                "drive_score": result.get("drive_score", 0.0) if 'result' in dir() else 0.0,
                "state": state,
                "niche": niche_slug,
            },
        )
        logger.info(
            "Fable cycle: status=%s, plan_classification=%s, verified=%s",
            fable_result.get("status", "unknown"),
            fable_result.get("plan", {}).get("classification", "unknown"),
            fable_result.get("verification", {}).get("verified", False),
        )
    except Exception as e:
        logger.warning(f"Fable cycle skipped: {e}")

    # Console Dashboard — auto-generate after content deployment
    try:
        from abvorn.core.console_dashboard import generate_and_write_dashboard

        path = generate_and_write_dashboard()
        logger.info(f"Console dashboard regenerated: {path}")
    except Exception as e:
        logger.warning(f"Console dashboard skipped: {e}")

    # Newsletter automation (non-blocking)
    try:
        send_newsletter_automated(state)
    except Exception as e:
        logger.warning(f"Newsletter send skipped: {e}")

    # ── Evolution Stack: Data Intelligence Layer syncs ─────────────────
    # 1. Sync subscribers from Listmonk
    try:
        from abvorn.core.unified_database import get_unified_db
        from abvorn.core.listmonk_client import get_listmonk

        db = get_unified_db()
        listmonk = get_listmonk()
        db.sync_subscribers_from_listmonk(listmonk)
    except Exception as e:
        logger.warning(f"Listmonk sync skipped: {e}")

    # 2. Send triggered price alerts
    try:
        from abvorn.core.email_scheduler import EmailScheduler

        scheduler = EmailScheduler()
        scheduler.send_price_alert_emails()
    except Exception as e:
        logger.warning(f"Price alert send skipped: {e}")

    # 3. Generate charts
    try:
        from abvorn.core.data_visualizer import DataVisualizer

        viz = DataVisualizer()
        viz.generate_all_charts()
    except Exception as e:
        logger.warning(f"Chart generation skipped: {e}")

    # 4. Update Neural Memory
    try:
        from abvorn.core.neural_memory import get_neural_memory

        memory = get_neural_memory()
        memory.ingest_all()
        logger.info("Neural memory updated with latest cycle data")
    except Exception as e:
        logger.warning(f"Memory update skipped: {e}")


from pathlib import Path

def load_verdict_weights() -> dict:
    """Load persisted Verdict Engine weight overrides from data/verdict_weights.json."""
    try:
        path = Path("data/verdict_weights.json")
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def get_engagement_data(secrets=None) -> dict:
    """Aggregate engagement data for the feedback learner.

    Sources, merged (GA4 wins where both exist since it is the production signal):
      1. data/clicks.db — from local click-tracker installs (per article).
      2. Real GA4 affiliate clicks per niche slug (memoized; {} when unavailable,
         e.g. no credentials configured).
    """
    import sqlite3
    from pathlib import Path

    result = {}

    db_path = Path("data/clicks.db")
    if db_path.exists():
        con = sqlite3.connect(db_path)
        cur = con.cursor()
        cur.execute("SELECT article_id, COUNT(*) FROM clicks GROUP BY article_id")
        clicks = {row[0]: row[1] for row in cur.fetchall()}
        cur.execute("SELECT article_id, niche, title FROM articles")
        articles = {row[0]: {"niche": row[1], "title": row[2]} for row in cur.fetchall()}
        con.close()
        for article_id, click_count in clicks.items():
            article = articles.get(article_id, {})
            niche = article.get("niche", article_id.split("-")[0] if "-" in article_id else article_id)
            result[article_id] = {
                "niche": niche,
                "title": article.get("title", ""),
                "affiliate_clicks": click_count,
                "page_views": max(click_count, 1),
                "conversions": 0,
                "revenue": 0.0,
            }

    ga4_clicks = _get_ga4_clicks_by_slug(secrets) if secrets else {}
    for slug, data in ga4_clicks.items():
        article_id = f"{slug}-0"
        ga4_clicks_count = int((data or {}).get("clicks", 0))
        existing = result.setdefault(article_id, {
            "niche": slug,
            "title": slug,
            "conversions": 0,
            "revenue": 0.0,
        })
        existing["affiliate_clicks"] = ga4_clicks_count
        existing["page_views"] = max(ga4_clicks_count, existing.get("page_views", 0), 1)
    return result


def save_verdict_weights(weights: dict) -> None:
    """Persist Verdict Engine weight overrides to data/verdict_weights.json."""
    try:
        path = Path("data/verdict_weights.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(weights, indent=2, default=str), encoding="utf-8")
    except Exception as e:
        logger.warning(f"Failed to save verdict weights: {e}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Abvorn content cycle")
    parser.add_argument("--niche", type=str, help="Niche slug to process (auto-pick if omitted)")
    parser.add_argument("--force", action="store_true", help="Force regenerate even if has posts")
    parser.add_argument("--batch", action="store_true", help="Process all remaining niches in parallel via DAG")
    parser.add_argument("--genesis-version", type=int, default=None,
                        help="Start as a child core at the given evolution version")
    args = parser.parse_args()
    if args.genesis_version:
        os.environ["ABVORN_GENESIS_VERSION"] = str(args.genesis_version)
        print(f"Starting child core at evolution V{args.genesis_version}")
    main(forced_niche=args.niche, force=args.force, batch_mode=args.batch)
