"""Behavioural tests for the shared like/love JavaScript."""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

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
  {'data-review': 'review-slug'},
  {like: 0, love: 0}
);
var containers = [article, product, review];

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
          {slug: 'review-slug', like: 7, love: 4}
        ]
      });
    }
  });
};

__JS_BODY__

setTimeout(function () { product.buttons.like.click(); }, 50);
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
      review: {like: review.buttons.like.count.textContent, love: review.buttons.love.count.textContent}
    },
    productLikeActive: product.buttons.like.classList.contains('active')
  }));
}, 800);
"""


def _run_js(js_body):
    script = NODE_HARNESS.replace("__JS_BODY__", js_body)
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "reactions.js"
        path.write_text(script, encoding="utf-8")
        proc = subprocess.run(
            ["node", str(path)],
            capture_output=True,
            text=True,
            timeout=10,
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
        "price": "$19.99",
        "description": "Sharp 1080p video.",
    }]
    html = run_cycle.build_article_page(
        "webcams", "Webcams", "Test", "<p>Body</p>", "Intro", "Test", "Meta",
        [], products=products,
    )
    bar = BeautifulSoup(html, "html.parser").select_one(".reactions-bar")
    assert bar is not None
    assert bar.get("data-reaction-key") == "asin:B000000001"


def test_shared_js_tallies_article_and_product_with_one_vote():
    result = _run_js(REACTIONS_JS_BODY)

    assert result["initial"] == {
        "action": "reactions",
        "slugs": ["asin:B000000001", "review-slug"],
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
    assert result["productLikeActive"] is True
    assert json.loads(result["stored"]["abvorn_reactions_asin:B000000001"]) == {
        "like": True
    }
