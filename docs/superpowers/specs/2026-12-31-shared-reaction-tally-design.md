# Shared Like/Love Tally Design

**Goal:** `abvorn.com` like and love buttons tally **1 like and 1 love per person** (browser `visitor` ID) into shared public totals that every visitor sees, and keep working reliably across concurrent visitors and open tabs.

## Decisions (confirmed by user)

- Like and love are **independent** counters. Clicking an inactive button activates that person's vote (`active:true`); clicking an active button deactivates it (`active:false`). Clicking again never stacks extra votes from the same visitor.
- Matching buttons on the same page that share `data-reaction-key` (article bar + product card with `asin:<ASIN>`) share **one** tally.
- Keep the existing live Apps Script `/exec` URL (`AKfycbz5ig...`) and keep every non-reaction feature in `reactions_merged_Code.gs` (email leads in `Sheet1`, PDF guide email, welcome/broadcast/unsubscribe) unchanged.

## Root causes found on live `/exec` (2026-12-31)

1. Live `/exec` still runs **old `handleReaction_` code that ignores `active:false`**: an `active:false` POST from a brand-new never-voted visitor incremented `love` from 1 to 2. The toggle fix was committed on `main` but never deployed as a **New version** to the existing deployment.
2. Every vote write called `writeReactions_()` which ran `sh.clearContents()` on the whole `reactions` tab and re-appended **every vote row one `appendRow` at a time** (~8s observed). Reads hitting mid-rewrite or stale sheet state observed `0` right after a write returned `1`, and concurrent writers could lose votes.
3. `handleRead_` read the entire `reactions` ledger (`getDataRange().getValues()`) on every poll — linear in total votes (~2.5s).
4. Page JS fetched totals once (`setTimeout(refresh, 300)`), so open tabs never saw new votes from other people until reload; background refreshes and POST responses could overwrite each other's paint; only the single clicked button was disabled while matching buttons in other boxes stayed live.

## Backend design (`abvorn/reactions_merged_Code.gs`)

Two tabs in spreadsheet `1lw7u8rX9eVbXTF8Dyw1gzwZxWKjLrTgUAxM-lroI024` (`Sheet1` untouched):

- `reactions` (existing vote ledger): `slug | type | visitor`, one row per `(slug, type, visitor)` vote. Remains the audit/source-of-truth ledger so manual row cleanup stays meaningful.
- `reaction_counts` (summary cache, auto-created): `slug | like | love`, one row per slug with integer totals. Enables O(1) fast reads of compact counts.

All reaction writes and reads hold `LockService.getScriptLock()` (`waitLock` inside `try`, `releaseLock` in `finally` via a `locked` flag, `SpreadsheetApp.flush()` before returning/releasing):

- `applyLedgerVote_`:
  - Add (`active !== false`): if `(slug, type, visitor)` already in `reactions`, do nothing and return delta `0`; else `appendRow([slug, type, visitor])` **only that one row** (never `clearContents()` on `reactions`) and return delta `+1`.
  - Unlike (`active === false`): find matching ledger rows; if none, do nothing and return delta `0` (a never-voter unlike can never create a vote); else `deleteRow` matches bottom-up and return delta `-1`.
- Summary maintenance:
  - `loadSummary_` reads `reaction_counts` and marks it initialized only when it has data rows.
  - If not initialized (first request after deploy, or summary tab/rows manually cleared), rebuild `reaction_counts` once from `reactions` using one bulk `setValues` (deduped per visitor), **after** applying the current ledger vote.
  - If initialized, apply the returned delta (`+1` / `-1` / `0`, clamped at 0) to the slug's summary row via a single `getRange(row, 2, 1, 2).setValues([[like, love]])` (or `appendRow` if the slug has no summary row yet).
- `handleReaction_` returns `{success:true, reactions:[{slug, like, love}]}` for that slug from the updated summary.
- `handleRead_` acquires the lock and reads counts from `reaction_counts` only (auto-building it on first call if uninitialized), returning `{success:true, reactions:[...]}` in requested slug order.

## Client JS design (`REACTIONS_JS_BODY` in `src/deployment.py`)

Keep endpoint normalization (`LIVE_URL` fallback for empty/retired/placeholder `APPS_SCRIPT_URL`), `asin:` shared keys, optimistic count + active paint across all boxes sharing the key, and `text/plain;charset=utf-8` JSON POSTs.

- **Live updates:** `setTimeout(refresh, 300)` on load, plus `setInterval` every 30s and `visibilitychange` (when visible) / `focus` (throttled to >=10s since last successful refresh) listeners — all guarded (`typeof document.addEventListener === 'function'`, `typeof window !== 'undefined'`) so Node test harnesses without DOM events still work. Skip interval refresh when `document.hidden` is true.
- **Race safety:**
  - `refreshInFlight` prevents overlapping read refreshes.
  - `changeSeq` increments on each local click and `lastKeySeq[key]` records the last local click sequence for that key. A background `refresh()` captures `startSeq = changeSeq` at start and skips painting any row with `keyPending[row.slug] > 0` or `lastKeySeq[row.slug] > startSeq` — so a slow pre-click refresh can never overwrite a newer click result.
  - `pending[key + '\n' + type]` prevents a second concurrent POST for the same `(key, type)`. While in flight, every matching button of that `type` in all boxes sharing `key` gets `disabled = true` (the other `type` stays enabled). Handler checks `btn.disabled || pending[...]` before acting.
- **Error handling:** on network error or `success:false`, revert `localStorage` + `paintVotes()` to pre-click state and run `refresh()` to restore true server counts; always clear pending state and re-enable matching buttons in both success and error callbacks.

## Publishing & cleanup

1. Backfill published `docs/**/*.html` via existing `scripts/backfill_apps_script_endpoint.py::backfill_page` so all live pages serve the new JS immediately (not only newly rebuilt pages). Push `main` via GitHub Trees API over proxy `127.0.0.1:3213`.
2. Browser (owner's signed-in Google profile):
   - Clean our 6 probe rows on `asin:B0H69PVMKC` from `reactions` tab **before** deploying new code (while `reaction_counts` does not exist yet), so first summary build starts from clean ledger.
   - Paste new `reactions_merged_Code.gs` into the Apps Script project backing `/exec`, then **Deploy → Manage deployments → Edit → Version: New version → Deploy** (confirm `/exec` URL unchanged, access "Anyone").
3. Verify live end-to-end via proxy probes on a synthetic non-product key and on `asin:B0H69PVMKC`: multi-visitor add, idempotent repeat add, `active:false` decrement persisted across fresh reads, never-voter unlike stays 0, real slugs (`laptops`, `wireless-earbuds`, etc.) unchanged from pre-migration snapshot. Then remove test votes from both `reactions` and `reaction_counts` (or clear `reaction_counts` rows after deleting probe ledger rows so it rebuilds cleanly) and confirm `asin:B0H69PVMKC` is `0/0`.
