# Shared Reaction Tally Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `abvorn.com` like/love tally 1 per person into reliable shared totals, deploy to existing `/exec`, and remove probe votes.

**Architecture:** Ledger (`reactions`) + auto-built summary (`reaction_counts`) in Apps Script under `LockService` with incremental single-row writes and `SpreadsheetApp.flush()`. Browser JS gets serialized per-`(key,type)` voting, stale-refresh protection, rollback on failure, and periodic/visibility/focus refresh.

**Tech Stack:** Google Apps Script (V8), vanilla ES5 browser JS, Python 3 (`src/deployment.py`), Node `vm` behavioral tests via `pytest`.

**Spec:** `docs/superpowers/specs/2026-12-31-shared-reaction-tally-design.md`

## Global Constraints

- Keep `/exec` deployment ID `AKfycbz5ig_KUJojrqoVK6M6vqx8IQHr6VnlOWf_FozrwkhB_5I9UVbCrvX3Wkrj7gUki4BB_g`.
- Never reference retired deployment `AKfycbxtu2kQ_OeFLE9Kz6cFUBsuqbLQEy_WiYBQaWALSNqsTtRqOM8s_7lL1pGYBK-LA2wL` on pages except inside `RETIRED_IDS` guard logic (existing behavior).
- Never touch `Sheet1` or non-reaction handlers in `reactions_merged_Code.gs`.
- All network calls from Python use explicit proxy `http://127.0.0.1:3213`.

## Review Focus

- Never-voter sends `active:false` -> must remain 0, never become 1 (`test_apps_script_unlike_by_never_voter_does_not_add_vote`).
- Repeat `active:true` from same visitor -> must stay +1 total, write no duplicate ledger row (`test_apps_script_idempotent_add_does_not_append_ledger_rows`).
- Concurrent/pre-click slow read resolving after a click -> must not overwrite newer count (`test_js_stale_refresh_does_not_overwrite_newer_click`).
- Double click while POST pending -> exactly one POST sent (`test_js_double_click_while_pending_sends_one_vote`).
- Existing ledger votes before deploy -> preserved via one-time summary migration (`test_apps_script_migrates_ledger_once_and_reads_summary_without_ledger_scans`).

---

### Task 1: Apps Script ledger + summary tally backend

**Files:**
- Modify: `abvorn/reactions_merged_Code.gs` (lines 14-17 var block, lines 81-154 reaction functions only)
- Test: `tests/test_reactions_apps_script.py`

**Interfaces:**
- Produces: `handleReaction_(body)` and `handleRead_(body)` JSON responses `{success:true, reactions:[{slug, like, love}]}`; summary tab `reaction_counts` (`slug`, `like`, `love`); helpers `loadSummary_`, `rebuildSummaryFromLedger_`, `applyLedgerVote_`.

- [ ] **Step 1: Write failing Node `vm` tests** with a named multi-sheet in-memory fake (`getSheetByName(name)` returns `null` for missing tabs, `insertSheet(name)` creates a new tab, `getRange(r,c,nr,nc).setValues/setValue`, `deleteRow(r)` 1-based, `clearContents`, `appendRow`, `getLastRow`, `getDataRange().getValues`) and event log for `lock`/`flush`/`unlock` and per-tab op counters.
- [ ] **Step 2: Run `pytest tests/test_reactions_apps_script.py -q` -> confirm new tests FAIL** (never-voter unlike increments or summary tab never created / ledger cleared).
- [ ] **Step 3: Implement ledger + summary backend** in `abvorn/reactions_merged_Code.gs` replacing only lines 81-154 and adding `var REACTIONS_SUMMARY_SHEET_NAME = 'reaction_counts';`.
- [ ] **Step 4: Run `pytest tests/test_reactions_apps_script.py -q` -> all PASS** (including original toggle test with updated multi-sheet fake).

### Task 2: Shared reaction browser JS live sync + race safety

**Files:**
- Modify: `src/deployment.py` (`REACTIONS_JS_BODY` only, lines 3075-3177)
- Test: `tests/test_reactions_js.py`

**Interfaces:**
- Consumes: `POST {action:'reactions', slugs}` and `POST {action:'reaction', slug, type, visitor, active}` returning `{success:true, reactions:[{slug, like, love}]}`.
- Produces: `REACTIONS_JS_BODY` IIFE string unchanged export names (`REACTIONS_JS`, `ARTICLE_REACTIONS_JS`).

- [ ] **Step 1: Write failing JS behavioral tests** for live refresh via interval/visibility events, stale refresh not overwriting a newer click, double click while pending sending one vote (and disabling matching buttons across boxes, not the other reaction type), and failure rollback.
- [ ] **Step 2: Run `pytest tests/test_reactions_js.py -q` -> confirm new tests FAIL**.
- [ ] **Step 3: Implement `REACTIONS_JS_BODY`** per spec (ES5 `var`, guarded DOM listeners, `then(ok, err)` without `finally`).
- [ ] **Step 4: Run reaction test suite -> all PASS**: `test_reactions_apps_script.py`, `test_reactions_js.py`, `test_apps_script_endpoint.py`, `test_backfill_apps_script_endpoint.py`, `test_review_card_reactions.py`, `test_backfill_product_reactions.py`, `test_published_apps_script_endpoint.py`.

### Task 3: Backfill published pages, push `main`, deploy Apps Script in browser, verify live and clean probes

**Files:**
- Published `docs/**/*.html` on `main` (only pages whose embedded reaction JS differs; rewritten via `backfill_page`).

- [ ] **Step 1: Fetch `docs/**/*.html` blobs from latest `main` via REST (proxy `127.0.0.1:3213`), apply `backfill_page`, run in-memory guard (`LIVE_APPS_SCRIPT_URL`, new `REACTIONS_JS_BODY` present wherever reaction markup exists, no mojibake via `check_encoding`), commit via Trees API to `main`.**
- [ ] **Step 2: Load `browser` skill. In user's browser: clean `asin:B0H69PVMKC` probe rows in `reactions` tab; paste new `Code.gs` and deploy New version on existing `/exec` deployment.**
- [ ] **Step 3: Run live proxy probes** (multi-visitor like+love, idempotency, unlike persistence, never-voter unlike, real control slugs unchanged vs `live_before_snapshot.json`), then clean remaining test votes from `reactions` and `reaction_counts` (clear `reaction_counts` after probe ledger rows removed so next read rebuilds clean) and verify `asin:B0H69PVMKC` is `0/0`.
