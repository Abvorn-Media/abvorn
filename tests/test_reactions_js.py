"""Behavioural tests for the shared like/love JavaScript."""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from bs4 import BeautifulSoup

import run_cycle
from src.deployment import ARTICLE_REACTIONS_JS, REACTIONS_JS, REACTIONS_JS_BODY


NODE_HARNESS = r"""
var APPS_SCRIPT_URL = 'https://example.invalid/apps-script';
var calls = [];
var store = {};

global.localStorage = {
  getItem: function (k) {
    return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null;
  },
  setItem: function (k, v) { store[k] = String(v); }
};

function CountNode(initial) { this._text = String(initial); }
Object.defineProperty(CountNode.prototype, 'textContent', {
  get: function () { return this._text; },
  set: function (value) { this._text = String(value); }
});

function ClassList() { this.items = []; }
ClassList.prototype.toggle = function (name, on) {
  var i = this.items.indexOf(name);
  if (on && i === -1) this.items.push(name);
  if (!on && i !== -1) this.items.splice(i, 1);
};
ClassList.prototype.contains = function (name) {
  return this.items.indexOf(name) !== -1;
};

function Button(type, count) {
  this.attrs = {'data-type': type};
  this.classList = new ClassList();
  this.disabled = false;
  this.handlers = [];
  this.count = new CountNode(count);
}
Button.prototype.getAttribute = function (name) {
  return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
};
Button.prototype.addEventListener = function (type, fn) {
  if (type === 'click') this.handlers.push(fn);
};
Button.prototype.click = function () {
  this.disabled = false;
  for (var i = 0; i < this.handlers.length; i++) this.handlers[i]();
};
Button.prototype.querySelector = function (sel) {
  return /\.reaction-count/.test(sel) ? this.count : null;
};
Button.prototype.setAttribute = function (name, value) {
  this.attrs[name] = String(value);
};

function Container(classes, attrs, counts) {
  this.classes = classes;
  this.attrs = attrs;
  this.classList = new ClassList();
  this.buttons = {
    like: new Button('like', counts.like),
    love: new Button('love', counts.love)
  };
}
Container.prototype.getAttribute = function (name) {
  return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
};
Container.prototype.matches = function (selector) {
  var self = this;
  return selector.split(',').map(function (s) { return s.trim(); }).some(function (part) {
    var classTokens = part.match(/\.[A-Za-z0-9_-]+/g) || [];
    var classOk = classTokens.some(function (token) {
      return self.classes.indexOf(token.slice(1)) !== -1;
    });
    var keyOk = part.indexOf('[data-reaction-key]') === -1 ||
      self.getAttribute('data-reaction-key') !== null;
    var reviewOk = part.indexOf('[data-review]') === -1 ||
      self.getAttribute('data-review') !== null;
    return classOk && keyOk && reviewOk;
  });
};
Container.prototype.querySelectorAll = function (selector) {
  return selector === '.reaction-btn'
    ? [this.buttons.like, this.buttons.love]
    : [];
};
Container.prototype.querySelector = function (selector) {
  var match = selector.match(/data-type="([^"]+)"\]\s+\.reaction-count/);
  if (!match) return null;
  var btn = this.buttons[match[1]];
  return btn ? btn.count : null;
};

var article = new Container(
  ['reactions-bar'],
  {'data-reaction-key': 'asin:B000000001'},
  {like: 0, love: 0}
);
var product = new Container(
  ['warm-product-card__reactions'],
  {'data-reaction-key': 'asin:B000000001'},
  {like: 0, love: 0}
);
var review = new Container(
  ['review-card__reactions'],
  {'data-review': 'review-slug', 'data-reaction-key': 'review-slug'},
  {like: 0, love: 0}
);
var legacyArticle = new Container(
  ['reactions-bar'],
  {'data-review': 'legacy-niche'},
  {like: 0, love: 0}
);
var containers = [article, product, review, legacyArticle];

global.document = {
  querySelectorAll: function (selector) {
    return containers.filter(function (c) { return c.matches(selector); });
  },
  querySelector: function (selector) {
    var found = containers.filter(function (c) { return c.matches(selector); });
    return found.length ? found[0] : null;
  }
};

global.fetch = function (url, options) {
  var body = JSON.parse(options.body);
  calls.push(body);
  return Promise.resolve({
    json: function () {
      return Promise.resolve({
        success: true,
        reactions: [
          {slug: 'asin:B000000001', like: 3, love: 2},
          {slug: 'review-slug', like: 7, love: 4},
          {slug: 'legacy-niche', like: 5, love: 1}
        ]
      });
    }
  });
};

__JS_BODY__

var CLICKS = __CLICKS__;
var targets = {article: article, product: product, review: review, legacy: legacyArticle};
CLICKS.forEach(function (step, i) {
  setTimeout(function () { targets[step[0]].buttons[step[1]].click(); }, 50 + i * 100);
});
setTimeout(function () {
  var initial = calls.filter(function (c) { return c.action === 'reactions'; })[0] || null;
  var votes = calls.filter(function (c) { return c.action === 'reaction'; });
  process.stdout.write(JSON.stringify({
    initial: initial,
    votes: votes,
    visitor: localStorage.getItem('abvorn_visitor_id'),
    stored: store,
    counts: {
      article: {like: article.buttons.like.count.textContent, love: article.buttons.love.count.textContent},
      product: {like: product.buttons.like.count.textContent, love: product.buttons.love.count.textContent},
      review: {like: review.buttons.like.count.textContent, love: review.buttons.love.count.textContent},
      legacy: {like: legacyArticle.buttons.like.count.textContent, love: legacyArticle.buttons.love.count.textContent}
    },
    active: {
      articleLike: article.buttons.like.classList.contains('active'),
      productLike: product.buttons.like.classList.contains('active'),
      reviewLove: review.buttons.love.classList.contains('loved'),
      legacyLike: legacyArticle.buttons.like.classList.contains('active')
    }
  }));
  process.exit(0);
}, 50 + CLICKS.length * 100 + 300);
"""


def _run_js(js_body, clicks=None):
    script = NODE_HARNESS.replace("__JS_BODY__", js_body).replace(
        "__CLICKS__", json.dumps(clicks or [["product", "like"]])
    )
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "reactions.js"
        path.write_text(script, encoding="utf-8")
        proc = subprocess.run(
            ["node", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_article_reactions_js_reuses_shared_reactions_js():
    assert ARTICLE_REACTIONS_JS == REACTIONS_JS


def test_article_reaction_bar_uses_first_product_key():
    products = [{
        "name": "Test Webcam",
        "url": "https://www.amazon.com/dp/B000000001",
        "image": "https://m.media-amazon.com/images/I/71TESTCAM._AC_SL1500_.jpg",
        "price": "$19.99",
        "description": "Sharp 1080p video.",
    }]
    html = run_cycle.build_article_page(
        "webcams", "Webcams", "Test", "<p>Body</p>", "Intro", "Test", "Meta",
        [], products=products,
    )
    soup = BeautifulSoup(html, "html.parser")
    bar = soup.select_one(".reactions-bar")
    assert bar is not None
    assert bar.get("data-reaction-key") == "asin:B000000001"
    card_reactions = soup.select_one(".warm-product-card__reactions")
    assert card_reactions is not None, "first renderable product card must be present"
    assert card_reactions.get("data-reaction-key") == bar.get("data-reaction-key")


def test_article_reaction_bar_falls_back_to_review_key_when_no_product_card():
    html = run_cycle.build_article_page(
        "webcams", "Webcams", "Test", "<p>Body</p>", "Intro", "Test", "Meta",
        [], products=[{
            "name": "Imageless Webcam",
            "url": "https://www.amazon.com/dp/B000000001",
            "price": "$19.99",
            "description": "Sharp 1080p video.",
        }],
    )
    soup = BeautifulSoup(html, "html.parser")
    bar = soup.select_one(".reactions-bar")
    assert bar is not None
    assert soup.select_one(".warm-product-card__reactions") is None
    assert bar.get("data-reaction-key") is None
    assert bar.get("data-review") == "webcams"


def test_shared_js_tallies_article_and_product_with_one_vote():
    result = _run_js(REACTIONS_JS_BODY)

    assert result["initial"] == {
        "action": "reactions",
        "slugs": ["asin:B000000001", "review-slug", "legacy-niche"],
    }
    votes = result["votes"]
    assert len(votes) == 1
    assert votes[0]["action"] == "reaction"
    assert votes[0]["slug"] == "asin:B000000001"
    assert votes[0]["type"] == "like"
    assert votes[0]["visitor"] == result["visitor"]

    assert result["counts"]["article"] == {"like": "3", "love": "2"}
    assert result["counts"]["product"] == {"like": "3", "love": "2"}
    assert result["counts"]["review"] == {"like": "7", "love": "4"}
    assert result["active"]["productLike"] is True
    assert json.loads(result["stored"]["abvorn_reactions_asin:B000000001"]) == {
        "like": True
    }


def test_shared_js_toggles_across_containers_and_isolates_hub_votes():
    result = _run_js(REACTIONS_JS_BODY, clicks=[
        ["article", "like"],
        ["product", "like"],
        ["review", "love"],
        ["legacy", "like"],
    ])

    votes = result["votes"]
    assert [(v["slug"], v["type"]) for v in votes] == [
        ("asin:B000000001", "like"),
        ("asin:B000000001", "like"),
        ("review-slug", "love"),
        ("legacy-niche", "like"),
    ]
    assert all(v["visitor"] == result["visitor"] for v in votes)

    # One shared product key: article tap and second tap paint the same pair.
    assert result["counts"]["article"] == {"like": "3", "love": "2"}
    assert result["counts"]["product"] == {"like": "3", "love": "2"}
    # Hub and legacy article keys never enter the product tally.
    assert result["counts"]["review"] == {"like": "7", "love": "4"}
    assert result["counts"]["legacy"] == {"like": "5", "love": "1"}
    assert result["active"]["articleLike"] is False
    assert result["active"]["productLike"] is False
    assert result["active"]["reviewLove"] is True
    assert result["active"]["legacyLike"] is True
    assert json.loads(result["stored"]["abvorn_reactions_asin:B000000001"]) == {
        "like": False
    }
    assert json.loads(result["stored"]["abvorn_reactions_review-slug"]) == {
        "love": True
    }


CUSTOM_HARNESS = r"""
var APPS_SCRIPT_URL = __APPS_URL__;
var calls = [];
var store = {};
__STORE_SEED__

global.localStorage = {
  getItem: function (k) {
    return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null;
  },
  setItem: function (k, v) { store[k] = String(v); }
};

function CountNode(initial) { this._text = String(initial); }
Object.defineProperty(CountNode.prototype, 'textContent', {
  get: function () { return this._text; },
  set: function (value) { this._text = String(value); }
});

function ClassList() { this.items = []; }
ClassList.prototype.toggle = function (name, on) {
  var i = this.items.indexOf(name);
  if (on && i === -1) this.items.push(name);
  if (!on && i !== -1) this.items.splice(i, 1);
};
ClassList.prototype.contains = function (name) {
  return this.items.indexOf(name) !== -1;
};

function Button(type, count) {
  this.attrs = {'data-type': type};
  this.classList = new ClassList();
  this.disabled = false;
  this.handlers = [];
  this.count = new CountNode(count);
}
Button.prototype.getAttribute = function (name) {
  return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
};
Button.prototype.addEventListener = function (type, fn) {
  if (type === 'click') this.handlers.push(fn);
};
Button.prototype.click = function () {
  for (var i = 0; i < this.handlers.length; i++) this.handlers[i]();
};
Button.prototype.querySelector = function (sel) {
  return /\.reaction-count/.test(sel) ? this.count : null;
};
Button.prototype.setAttribute = function (name, value) {
  this.attrs[name] = String(value);
};

function Container(classes, attrs, counts) {
  this.classes = classes;
  this.attrs = attrs;
  this.classList = new ClassList();
  this.buttons = {
    like: new Button('like', counts.like),
    love: new Button('love', counts.love)
  };
}
Container.prototype.getAttribute = function (name) {
  return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
};
Container.prototype.matches = function (selector) {
  var self = this;
  return selector.split(',').map(function (s) { return s.trim(); }).some(function (part) {
    var classTokens = part.match(/\.[A-Za-z0-9_-]+/g) || [];
    var classOk = classTokens.some(function (token) {
      return self.classes.indexOf(token.slice(1)) !== -1;
    });
    var keyOk = part.indexOf('[data-reaction-key]') === -1 ||
      self.getAttribute('data-reaction-key') !== null;
    var reviewOk = part.indexOf('[data-review]') === -1 ||
      self.getAttribute('data-review') !== null;
    return classOk && keyOk && reviewOk;
  });
};
Container.prototype.querySelectorAll = function (selector) {
  return selector === '.reaction-btn' ? [this.buttons.like, this.buttons.love] : [];
};
Container.prototype.querySelector = function (selector) {
  var match = selector.match(/data-type="([^"]+)"\]\s+\.reaction-count/);
  if (!match) return null;
  var btn = this.buttons[match[1]];
  return btn ? btn.count : null;
};

var article = new Container(['reactions-bar'], {'data-reaction-key': 'asin:B000000001'}, __INIT_COUNTS__);
var product = new Container(['warm-product-card__reactions'], {'data-reaction-key': 'asin:B000000001'}, __INIT_COUNTS__);
var containers = [article, product];

global.document = {
  querySelectorAll: function (selector) {
    return containers.filter(function (c) { return c.matches(selector); });
  },
  querySelector: function (selector) {
    var found = containers.filter(function (c) { return c.matches(selector); });
    return found.length ? found[0] : null;
  }
};

var MODE = __MODE__;
global.fetch = function (url, options) {
  var body = JSON.parse(options.body);
  calls.push({url: String(url), body: body});
  if (MODE === 'never_resolve') {
    return new Promise(function () {});
  }
  if (MODE === 'post_only' && body.action !== 'reaction') {
    return new Promise(function () {});
  }
  return Promise.resolve({
    json: function () {
      return Promise.resolve(MODE === 'post_only'
        ? {success: true, reactions: [{slug: body.slug, like: 42, love: 9}]}
        : {success: true, reactions: [
            {slug: 'asin:B000000001', like: 6, love: 2},
            {slug: 'review-slug', like: 4, love: 1}
          ]});
    }
  });
};

__JS_BODY__

var targets = {article: article, product: product};
__STEPS__.forEach(function (step) {
  setTimeout(function () { targets[step[1]].buttons[step[2]].click(); }, step[0]);
});
setTimeout(function () {
  process.stdout.write(JSON.stringify({
    calls: calls.map(function (c) {
      return {url: c.url, action: c.body.action, slug: c.body.slug, type: c.body.type, active: c.body.active};
    }),
    counts: {
      articleLike: article.buttons.like.count.textContent,
      productLike: product.buttons.like.count.textContent,
      productLove: product.buttons.love.count.textContent
    },
    productLikeActive: product.buttons.like.classList.contains('active'),
    productLoveActive: product.buttons.love.classList.contains('loved'),
    ariaPressed: product.buttons.like.attrs['aria-pressed']
  }));
  process.exit(0);
}, __READ_AT__);
"""


def _run_custom_js(
    js_body,
    *,
    apps_script_url="https://example.invalid/apps-script",
    mode="never_resolve",
    steps=None,
    init_counts=None,
    store_seed="",
    read_at=120,
):
    import json as _json

    script = (
        CUSTOM_HARNESS.replace("__APPS_URL__", _json.dumps(apps_script_url))
        .replace("__STORE_SEED__", store_seed)
        .replace("__INIT_COUNTS__", _json.dumps(init_counts or {"like": 10, "love": 4}))
        .replace("__MODE__", _json.dumps(mode))
        .replace("__JS_BODY__", js_body)
        .replace("__STEPS__", _json.dumps(steps or [[20, "product", "like"]]))
        .replace("__READ_AT__", str(read_at))
    )
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "reactions_custom.js"
        path.write_text(script, encoding="utf-8")
        proc = subprocess.run(
            ["node", str(path)], capture_output=True, text=True, timeout=30, check=False
        )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_click_optimistically_increments_like_and_paints_shared_boxes():
    out = _run_custom_js(REACTIONS_JS_BODY, mode="never_resolve")
    assert out["counts"]["productLike"] == "11"
    assert out["counts"]["articleLike"] == "11"
    assert out["productLikeActive"] is True
    assert out["ariaPressed"] == "true"


def test_click_optimistically_decrements_unlike_when_already_liked():
    seed = "store['abvorn_reactions_asin:B000000001'] = JSON.stringify({like: true});"
    out = _run_custom_js(
        REACTIONS_JS_BODY,
        mode="never_resolve",
        store_seed=seed,
        init_counts={"like": 11, "love": 4},
    )
    assert out["counts"]["productLike"] == "10"
    assert out["counts"]["articleLike"] == "10"
    assert out["productLikeActive"] is False
    assert out["ariaPressed"] == "false"


def test_click_paints_counts_from_reaction_post_response_without_refresh():
    out = _run_custom_js(
        REACTIONS_JS_BODY,
        mode="post_only",
        init_counts={"like": 0, "love": 0},
        steps=[[50, "product", "like"]],
        read_at=200,
    )
    assert out["counts"]["productLike"] == "42"
    assert out["counts"]["articleLike"] == "42"


def test_js_falls_back_to_live_endpoint_when_page_endpoint_unusable():
    from src.deployment import LIVE_APPS_SCRIPT_URL, RETIRED_APPS_SCRIPT_URLS

    retired = next(iter(RETIRED_APPS_SCRIPT_URLS))
    for bad_url in ("", retired, "__APPS_SCRIPT_URL__"):
        out = _run_custom_js(
            REACTIONS_JS_BODY,
            apps_script_url=bad_url,
            mode="immediate",
            steps=[[30, "product", "like"]],
            read_at=500,
            init_counts={"like": 0, "love": 0},
        )
        assert out["calls"], f"expected fetch calls for APPS_SCRIPT_URL={bad_url!r}"
        assert all(c["url"] == LIVE_APPS_SCRIPT_URL for c in out["calls"]), (
            f"fetch went to wrong URL for APPS_SCRIPT_URL={bad_url!r}: {out['calls'][:2]}"
        )
        assert out["counts"]["productLike"] == "6"
        assert out["counts"]["productLove"] == "2"


SYNC_HARNESS = r"""
var APPS_SCRIPT_URL = 'https://example.invalid/apps-script';
var MODE = __MODE__;
var store = {};
var calls = [];
var voteBodies = [];
var pendingReads = [];
var intervals = [];
var docListeners = {};
var winListeners = {};

global.localStorage = {
  getItem: function (k) {
    return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null;
  },
  setItem: function (k, v) { store[k] = String(v); }
};

function CountNode(initial) { this._text = String(initial); }
Object.defineProperty(CountNode.prototype, 'textContent', {
  get: function () { return this._text; },
  set: function (value) { this._text = String(value); }
});

function ClassList() { this.items = []; }
ClassList.prototype.toggle = function (name, on) {
  var i = this.items.indexOf(name);
  if (on && i === -1) this.items.push(name);
  if (!on && i !== -1) this.items.splice(i, 1);
};
ClassList.prototype.contains = function (name) {
  return this.items.indexOf(name) !== -1;
};

function Button(type, count) {
  this.attrs = {'data-type': type, 'aria-pressed': 'false'};
  this.classList = new ClassList();
  this.disabled = false;
  this.handlers = [];
  this.count = new CountNode(count);
}
Button.prototype.getAttribute = function (name) {
  return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
};
Button.prototype.addEventListener = function (type, fn) {
  if (type === 'click') this.handlers.push(fn);
};
Button.prototype.click = function () {
  for (var i = 0; i < this.handlers.length; i++) this.handlers[i]();
};
Button.prototype.setAttribute = function (name, value) {
  this.attrs[name] = String(value);
};

function Container(classes, attrs, counts) {
  this.classes = classes;
  this.attrs = attrs;
  this.classList = new ClassList();
  this.buttons = {
    like: new Button('like', counts.like),
    love: new Button('love', counts.love)
  };
}
Container.prototype.getAttribute = function (name) {
  return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
};
Container.prototype.matches = function (selector) {
  var self = this;
  return selector.split(',').map(function (s) { return s.trim(); }).some(function (part) {
    var classTokens = part.match(/\.[A-Za-z0-9_-]+/g) || [];
    var classOk = classTokens.some(function (token) {
      return self.classes.indexOf(token.slice(1)) !== -1;
    });
    var keyOk = part.indexOf('[data-reaction-key]') === -1 ||
      self.getAttribute('data-reaction-key') !== null;
    var reviewOk = part.indexOf('[data-review]') === -1 ||
      self.getAttribute('data-review') !== null;
    return classOk && keyOk && reviewOk;
  });
};
Container.prototype.querySelectorAll = function (selector) {
  return selector === '.reaction-btn'
    ? [this.buttons.like, this.buttons.love]
    : [];
};
Container.prototype.querySelector = function (selector) {
  var match = selector.match(/data-type="([^"]+)"\]\s+\.reaction-count/);
  if (!match) return null;
  var btn = this.buttons[match[1]];
  return btn ? btn.count : null;
};

var INIT = __INIT_COUNTS__;
var article = new Container(['reactions-bar'], {'data-reaction-key': 'asin:B000000001'}, INIT);
var product = new Container(['warm-product-card__reactions'], {'data-reaction-key': 'asin:B000000001'}, INIT);
var containers = [article, product];

global.document = {
  hidden: false,
  querySelectorAll: function (selector) {
    return containers.filter(function (c) { return c.matches(selector); });
  },
  querySelector: function (selector) {
    var found = containers.filter(function (c) { return c.matches(selector); });
    return found.length ? found[0] : null;
  },
  addEventListener: function (type, fn) { docListeners[type] = fn; }
};

global.window = {
  addEventListener: function (type, fn) { winListeners[type] = fn; }
};

global.setInterval = function (fn, ms) {
  intervals.push({fn: fn, ms: ms});
  return intervals.length;
};

function jsonResponse(payload) {
  return Promise.resolve({
    json: function () { return Promise.resolve(payload); }
  });
}

var serverCounts = {like: INIT.like, love: INIT.love};

global.fetch = function (url, options) {
  var body = JSON.parse(options.body);
  calls.push(body);
  if (body.action === 'reaction') {
    voteBodies.push(body);
    if (MODE === 'double_click') {
      return new Promise(function () {});
    }
    if (MODE === 'http_fail') {
      return jsonResponse({success: false, message: 'server error: quota'});
    }
    if (MODE === 'network_fail') {
      return Promise.reject(new Error('network down'));
    }
    if (MODE === 'stale_refresh') {
      return jsonResponse({success: true, reactions: [{slug: body.slug, like: 15, love: 4}]});
    }
    return jsonResponse({success: true, reactions: [
      {slug: body.slug, like: serverCounts.like, love: serverCounts.love}
    ]});
  }
  if (MODE === 'stale_refresh') {
    return new Promise(function (resolve) {
      pendingReads.push(function (rows) {
        resolve({json: function () {
          return Promise.resolve({success: true, reactions: rows});
        }});
      });
    });
  }
  return jsonResponse({
    success: true,
    reactions: [{slug: 'asin:B000000001', like: serverCounts.like, love: serverCounts.love}]
  });
};

__JS_BODY__

var out = {};
function snap() {
  return {
    articleLike: article.buttons.like.count.textContent,
    productLike: product.buttons.like.count.textContent,
    productLove: product.buttons.love.count.textContent
  };
}

if (MODE === 'background_refresh') {
  setTimeout(function () {
    out.beforeOtherVote = snap();
    serverCounts.like = 6; // another visitor voted elsewhere
  }, 400);
  setTimeout(function () {
    if (docListeners['visibilitychange']) docListeners['visibilitychange']();
  }, 420);
  setTimeout(function () {
    out.afterVisibility = snap();
    out.visibilityReadCount = calls.filter(function (c) { return c.action === 'reactions'; }).length;
  }, 470);
  setTimeout(function () {
    serverCounts.like = 7;
    if (intervals.length) intervals[0].fn();
  }, 500);
  setTimeout(function () {
    out.afterInterval = snap();
    out.intervalMs = intervals.length ? intervals[0].ms : 0;
    document.hidden = true;
    serverCounts.like = 99;
  }, 550);
  var readsBeforeHiddenInterval = 0;
  setTimeout(function () {
    readsBeforeHiddenInterval = calls.filter(function (c) { return c.action === 'reactions'; }).length;
    if (intervals.length) intervals[0].fn();
  }, 560);
  setTimeout(function () {
    out.whileHidden = snap();
    out.readsDuringHiddenInterval =
      calls.filter(function (c) { return c.action === 'reactions'; }).length - readsBeforeHiddenInterval;
    process.stdout.write(JSON.stringify(out));
    process.exit(0);
  }, 620);
} else if (MODE === 'stale_refresh') {
  setTimeout(function () {
    out.pendingReadsAt300 = pendingReads.length;
    product.buttons.like.click();
  }, 350);
  setTimeout(function () {
    out.afterClickPost = snap();
    // Stale read that started at t=300 (before the t=350 click) finally returns.
    if (pendingReads[0]) {
      pendingReads[0]([{slug: 'asin:B000000001', like: 10, love: 4}]);
    }
  }, 400);
  setTimeout(function () {
    out.final = snap();
    out.productLikeActive = product.buttons.like.classList.contains('active');
    process.stdout.write(JSON.stringify(out));
    process.exit(0);
  }, 460);
} else if (MODE === 'double_click') {
  setTimeout(function () { product.buttons.like.click(); }, 20);
  setTimeout(function () { product.buttons.like.click(); }, 40);
  setTimeout(function () { article.buttons.like.click(); }, 60);
  setTimeout(function () {
    out.loveDisabledWhileLikePending = product.buttons.love.disabled;
    out.articleLikeDisabledWhilePending = article.buttons.like.disabled;
    out.productLikeDisabledWhilePending = product.buttons.like.disabled;
    out.countsAt80 = snap();
  }, 80);
  setTimeout(function () { product.buttons.love.click(); }, 100);
  setTimeout(function () {
    out.voteBodies = voteBodies;
    out.final = snap();
    process.stdout.write(JSON.stringify(out));
    process.exit(0);
  }, 180);
} else if (MODE === 'http_fail' || MODE === 'network_fail') {
  setTimeout(function () { product.buttons.like.click(); }, 20);
  setTimeout(function () {
    out.at80 = {
      counts: snap(),
      active: product.buttons.like.classList.contains('active'),
      aria: product.buttons.like.attrs['aria-pressed'],
      disabled: product.buttons.like.disabled,
      stored: JSON.parse(localStorage.getItem('abvorn_reactions_asin:B000000001') || '{}')
    };
  }, 80);
  setTimeout(function () {
    out.final = {
      counts: snap(),
      active: product.buttons.like.classList.contains('active'),
      aria: product.buttons.like.attrs['aria-pressed'],
      disabled: product.buttons.like.disabled,
      stored: JSON.parse(localStorage.getItem('abvorn_reactions_asin:B000000001') || '{}')
    };
    process.stdout.write(JSON.stringify(out));
    process.exit(0);
  }, 220);
}
"""


def _run_sync_js(mode, init_counts=None):
    script = (
        SYNC_HARNESS.replace("__MODE__", json.dumps(mode))
        .replace("__INIT_COUNTS__", json.dumps(init_counts or {"like": 5, "love": 1}))
        .replace("__JS_BODY__", REACTIONS_JS_BODY)
    )
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "reactions_sync.js"
        path.write_text(script, encoding="utf-8")
        proc = subprocess.run(
            ["node", str(path)], capture_output=True, text=True, timeout=15, check=False
        )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_js_shows_other_visitors_votes_without_reload():
    out = _run_sync_js("background_refresh")
    assert out["beforeOtherVote"]["productLike"] == "5"
    assert out["afterVisibility"]["productLike"] == "6"
    assert out["afterVisibility"]["articleLike"] == "6"
    assert out["afterInterval"]["productLike"] == "7"
    assert 5000 <= out["intervalMs"] <= 120000
    assert out["whileHidden"]["productLike"] == "7"
    assert out["readsDuringHiddenInterval"] == 0


def test_js_stale_refresh_does_not_overwrite_newer_click():
    out = _run_sync_js("stale_refresh", init_counts={"like": 10, "love": 4})
    assert out["pendingReadsAt300"] == 1
    assert out["afterClickPost"]["productLike"] == "15"
    assert out["final"]["productLike"] == "15"
    assert out["final"]["articleLike"] == "15"
    assert out["productLikeActive"] is True


def test_js_double_click_while_pending_sends_one_vote_and_disables_shared_buttons():
    out = _run_sync_js("double_click", init_counts={"like": 10, "love": 4})
    like_votes = [v for v in out["voteBodies"] if v["type"] == "like"]
    love_votes = [v for v in out["voteBodies"] if v["type"] == "love"]
    assert len(like_votes) == 1
    assert like_votes[0]["active"] is True
    assert len(love_votes) == 1
    assert love_votes[0]["active"] is True
    assert out["countsAt80"]["productLike"] == "11"
    assert out["countsAt80"]["articleLike"] == "11"
    assert out["articleLikeDisabledWhilePending"] is True
    assert out["productLikeDisabledWhilePending"] is True
    assert out["loveDisabledWhileLikePending"] is False
    assert out["final"]["productLove"] == "5"


@pytest.mark.parametrize("mode", ["http_fail", "network_fail"])
def test_js_failed_vote_rolls_back_optimistic_paint_and_reenables(mode):
    out = _run_sync_js(mode, init_counts={"like": 10, "love": 4})
    final = out["final"]
    assert final["counts"]["productLike"] == "10"
    assert final["counts"]["articleLike"] == "10"
    assert final["active"] is False
    assert final["aria"] == "false"
    assert final["disabled"] is False
    assert not final["stored"].get("like")
