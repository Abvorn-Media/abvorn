"""Behavioral tests for Apps Script handleReaction_ toggle semantics.

Runs the real .gs source under Node's vm with an in-memory fake spreadsheet so
we verify that active=true adds a vote and active=false removes that visitor's
vote, and that repeat votes from one visitor are idempotent.
"""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

ROOT = Path(__file__).resolve().parents[1]
GS_PATH = ROOT / "abvorn" / "reactions_merged_Code.gs"

# In-memory Google Sheets model with named tabs, 1-based getRange/deleteRow,
# per-tab operation counters, and lock/flush ordering instrumentation.
FAKE_SHEETS_JS = r"""
function makeModel(seedTabs) {
  const tabs = {};
  function freshTab(rows) {
    return { rows: rows || [], clearCount: 0, appendCount: 0, deleteCount: 0, readCount: 0, setValuesCount: 0 };
  }
  Object.keys(seedTabs || {}).forEach(function (name) {
    tabs[name] = freshTab(seedTabs[name].map(function (r) { return r.slice(); }));
  });

  const events = [];
  let lockDepth = 0;
  let lockLeak = false;
  let mutationsOutsideLock = 0;

  function noteMutation() {
    if (lockDepth <= 0) mutationsOutsideLock++;
  }

  function sheetApi(name) {
    return {
      getDataRange() {
        return {
          getValues() {
            tabs[name].readCount++;
            return tabs[name].rows.map(function (r) { return r.slice(); });
          }
        };
      },
      getLastRow() {
        return tabs[name].rows.length;
      },
      clearContents() {
        noteMutation();
        tabs[name].clearCount++;
        tabs[name].rows = [];
      },
      appendRow(row) {
        noteMutation();
        tabs[name].appendCount++;
        tabs[name].rows.push(row.slice());
      },
      deleteRow(rowIndex) {
        noteMutation();
        tabs[name].deleteCount++;
        tabs[name].rows.splice(rowIndex - 1, 1);
      },
      getRange(r, c, nr, nc) {
        nr = nr || 1;
        nc = nc || 1;
        return {
          setValues(vals) {
            noteMutation();
            tabs[name].setValuesCount++;
            for (let i = 0; i < nr; i++) {
              const rowIdx = r - 1 + i;
              while (tabs[name].rows.length <= rowIdx) tabs[name].rows.push([]);
              for (let j = 0; j < nc; j++) {
                tabs[name].rows[rowIdx][c - 1 + j] = vals[i][j];
              }
            }
          },
          setValue(v) {
            this.setValues([[v]]);
          },
          getValues() {
            const out = [];
            for (let i = 0; i < nr; i++) {
              const row = tabs[name].rows[r - 1 + i] || [];
              const slice = [];
              for (let j = 0; j < nc; j++) slice.push(row[c - 1 + j] === undefined ? '' : row[c - 1 + j]);
              out.push(slice);
            }
            return out;
          }
        };
      }
    };
  }

  const spreadsheet = {
    getSheetByName(name) {
      return Object.prototype.hasOwnProperty.call(tabs, name) ? sheetApi(name) : null;
    },
    insertSheet(name) {
      if (!Object.prototype.hasOwnProperty.call(tabs, name)) tabs[name] = freshTab([]);
      return sheetApi(name);
    }
  };

  const sandbox = {
    JSON, Object, Array, String, Number, Math, Date, parseInt, isNaN,
    LockService: {
      getScriptLock() {
        return {
          waitLock() { lockDepth++; events.push('lock'); },
          releaseLock() { lockDepth--; if (lockDepth < 0) lockLeak = true; events.push('unlock'); },
          hasLock() { return lockDepth > 0; }
        };
      }
    },
    SpreadsheetApp: {
      openById() { return spreadsheet; },
      flush() { events.push('flush'); }
    },
    ContentService: {
      MimeType: { JSON: 'application/json' },
      createTextOutput(text) {
        return { _text: text, setMimeType() { return this; }, getContent() { return this._text; } };
      }
    },
    MailApp: { sendEmail() {} },
    UrlFetchApp: { fetch() { return { getContentText() { return ''; }, getResponseCode() { return 200; } }; } }
  };
  return {
    sandbox, tabs, events,
    stats() { return { lockDepth, lockLeak, mutationsOutsideLock }; }
  };
}

function vote(sandbox, slug, type, visitor, active) {
  const body = { action: 'reaction', slug, type, visitor };
  if (active !== undefined) body.active = active;
  const res = sandbox.handleReaction_(body);
  const parsed = JSON.parse(res.getContent());
  if (!parsed.reactions) throw new Error('handleReaction_ failed: ' + res.getContent());
  return parsed.reactions[0];
}

function readSlugs(sandbox, slugs) {
  const res = sandbox.handleRead_({ action: 'reactions', slugs });
  return JSON.parse(res.getContent());
}
"""

HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
__FAKE_SHEETS__

const model = makeModel({ reactions: [['slug', 'type', 'visitor']] });
vm.createContext(model.sandbox);
const code = fs.readFileSync(__GS_PATH__, 'utf-8');
vm.runInContext(code, model.sandbox);
const s = model.sandbox;

const out = {};
out.first = vote(s, 'asin:B0TESTKEY1', 'like', 'v1', true);
out.repeatSameVisitor = vote(s, 'asin:B0TESTKEY1', 'like', 'v1', true);
out.secondVisitor = vote(s, 'asin:B0TESTKEY1', 'like', 'v2', true);
out.unlikeV2 = vote(s, 'asin:B0TESTKEY1', 'like', 'v2', false);
out.unlikeV1 = vote(s, 'asin:B0TESTKEY1', 'like', 'v1', false);
out.noActiveFieldLegacyClient = vote(s, 'asin:B0TESTKEY1', 'like', 'v3');
out.loveAndLikeIndependent = (function() {
  vote(s, 'asin:B0TESTKEY1', 'like', 'v3', false);
  vote(s, 'asin:B0TESTKEY1', 'love', 'v1', true);
  vote(s, 'asin:B0TESTKEY1', 'like', 'v1', false);
  return readSlugs(s, ['asin:B0TESTKEY1']).reactions[0];
})();

process.stdout.write(JSON.stringify(out));
"""


STORE_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
__FAKE_SHEETS__

const code = fs.readFileSync(__GS_PATH__, 'utf-8');
function boot(seed) {
  const model = makeModel(seed);
  vm.createContext(model.sandbox);
  vm.runInContext(code, model.sandbox);
  return model;
}
function ledgerRowsFor(tabs, slug) {
  const t = tabs.reactions;
  if (!t) return [];
  return t.rows.filter(function (r, idx) {
    if (idx === 0 && r[1] === 'type') return false;
    return String(r[0] || '') === slug;
  });
}

const out = {};

// 1. Never-voter active:false must never create a vote.
{
  const m = boot({ reactions: [['slug', 'type', 'visitor']] });
  const writeRes = vote(m.sandbox, 'asin:NEVER1', 'love', 'newbie', false);
  const readRes = readSlugs(m.sandbox, ['asin:NEVER1']);
  out.neverVoter = {
    writeRes,
    readRes: readRes.reactions[0],
    ledgerRows: ledgerRowsFor(m.tabs, 'asin:NEVER1').length,
    success: readRes.success
  };
}

// 2. Incremental writes: no clearContents on ledger, flush before unlock,
//    other slugs preserved, all mutations under lock, counters balanced.
{
  const seedRows = [['slug', 'type', 'visitor']];
  for (let i = 0; i < 25; i++) seedRows.push(['asin:OTHER', 'like', 'u' + i]);
  seedRows.push(['asin:KEEP', 'love', 'k1']);
  const m = boot({ reactions: seedRows });
  // Warm summary with a read first so summary is initialized from existing ledger.
  const warm = readSlugs(m.sandbox, ['asin:OTHER', 'asin:KEEP']).reactions;
  const clearBefore = m.tabs.reactions.clearCount;
  const appendBefore = m.tabs.reactions.appendCount;
  const deleteBefore = m.tabs.reactions.deleteCount;
  const evStart = m.events.length;

  vote(m.sandbox, 'asin:OTHER', 'like', 'uNew', true);
  vote(m.sandbox, 'asin:OTHER', 'like', 'uNew', true); // idempotent repeat
  vote(m.sandbox, 'asin:OTHER', 'like', 'u0', false);

  const evSlice = m.events.slice(evStart);
  out.incremental = {
    warm,
    clearDelta: m.tabs.reactions.clearCount - clearBefore,
    appendDelta: m.tabs.reactions.appendCount - appendBefore,
    deleteDelta: m.tabs.reactions.deleteCount - deleteBefore,
    otherRows: ledgerRowsFor(m.tabs, 'asin:OTHER').length,
    keepRows: ledgerRowsFor(m.tabs, 'asin:KEEP').length,
    events: evSlice,
    stats: m.stats(),
    finalRead: readSlugs(m.sandbox, ['asin:OTHER']).reactions[0]
  };
}

// 3. One-time migration from ledger -> summary, dedupe, summary-only reads,
//    and self-heal rebuild if summary rows are cleared.
{
  const m = boot({
    reactions: [
      ['slug', 'type', 'visitor'],
      ['asin:MIG1', 'like', 'v1'],
      ['asin:MIG1', 'like', 'v2'],
      ['asin:MIG1', 'like', 'v1'], // duplicate legacy row for same person
      ['asin:MIG1', 'love', 'v1'],
      ['asin:MIG2', 'love', 'v9']
    ]
  });
  const firstRead = readSlugs(m.sandbox, ['asin:MIG1', 'asin:MIG2', 'asin:MISSING', 'asin:MIG1']).reactions;
  const summaryTab = m.tabs.reaction_counts;
  const summaryExists = !!summaryTab;
  const summaryHeader = summaryTab ? summaryTab.rows[0] : null;
  const foundSummaryRow = summaryTab
    ? summaryTab.rows.filter(function (r, idx) { return idx > 0 && r[0] === 'asin:MIG1'; })[0]
    : null;
  const summaryRowMig1 = foundSummaryRow ? foundSummaryRow.slice() : null;

  const ledgerReadsBefore = m.tabs.reactions.readCount;
  const secondRead = readSlugs(m.sandbox, 'asin:MIG1,asin:MIG2').reactions;
  const ledgerReadsForPureReads = m.tabs.reactions.readCount - ledgerReadsBefore;

  // Removing a vote after migration updates both summary and ledger.
  const afterUnlike = vote(m.sandbox, 'asin:MIG1', 'like', 'v2', false);
  const ledgerRowsMig1Like = ledgerRowsFor(m.tabs, 'asin:MIG1').filter(function (r) { return r[1] === 'like'; });
  // Unlike by v1 must remove ALL of that person's rows (including legacy duplicates)
  // and decrement the person's count by at most 1.
  const afterV1Unlike = vote(m.sandbox, 'asin:MIG1', 'like', 'v1', false);
  const likeRowsAfterV1Unlike = ledgerRowsFor(m.tabs, 'asin:MIG1').filter(function (r) { return r[1] === 'like'; });

  // Clearing summary forces clean rebuild from ledger.
  if (summaryTab) {
    m.tabs.reaction_counts.rows = [];
  }
  const rebuiltRead = readSlugs(m.sandbox, ['asin:MIG1', 'asin:MIG2']).reactions;

  out.migration = {
    firstRead, summaryExists, summaryHeader, summaryRowMig1,
    secondRead, ledgerReadsForPureReads, afterUnlike,
    ledgerRowsMig1Like, afterV1Unlike, likeRowsAfterV1Unlike, rebuiltRead
  };
}

// 4. Like and love fully independent across multiple visitors, comma slugs,
//    missing active flag defaults to add, unlikes persist on fresh reads.
{
  const m = boot({ reactions: [['slug', 'type', 'visitor']] });
  vote(m.sandbox, 'slugA', 'like', 'alice', true);
  vote(m.sandbox, 'slugA', 'love', 'alice', true);
  vote(m.sandbox, 'slugA', 'like', 'bob'); // legacy client without active field
  vote(m.sandbox, 'slugA', 'like', 'carol', true);
  const beforeUnlike = readSlugs(m.sandbox, ['slugA']).reactions[0];
  const afterBobUnlike = vote(m.sandbox, 'slugA', 'like', 'bob', false);
  const afterBobUnlikeAgain = vote(m.sandbox, 'slugA', 'like', 'bob', false);
  const freshRead = readSlugs(m.sandbox, 'slugA,slugB').reactions;
  out.multiPerson = { beforeUnlike, afterBobUnlike, afterBobUnlikeAgain, freshRead };
}

// 5. Non-reaction handlers stay intact in the script context.
out.sourceGuards = (function () {
  const m = boot({});
  return {
    missingFns: ['handleLeadForm_', 'sendWelcomeEmail', 'handlePdfGuide_',
      'handleUnsubscribe_', 'unsubscribePage_', 'runSetup_', 'parseBody_', 'json_']
      .filter(function (name) { return typeof m.sandbox[name] !== 'function'; })
  };
})();

process.stdout.write(JSON.stringify(out));
"""


def _run_node(script: str) -> dict:
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "probe_gs.js"
        path.write_text(script, encoding="utf-8")
        proc = subprocess.run(
            ["node", str(path)], capture_output=True, text=True, timeout=30, check=False
        )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _script(harness: str) -> str:
    return (
        harness.replace("__FAKE_SHEETS__", FAKE_SHEETS_JS)
        .replace("__GS_PATH__", json.dumps(str(GS_PATH)))
    )


def test_apps_script_like_unlike_toggle():
    out = _run_node(_script(HARNESS))

    assert out["first"]["like"] == 1
    assert out["repeatSameVisitor"]["like"] == 1
    assert out["secondVisitor"]["like"] == 2
    assert out["unlikeV2"]["like"] == 1
    assert out["unlikeV1"]["like"] == 0
    assert out["noActiveFieldLegacyClient"]["like"] == 1
    assert out["loveAndLikeIndependent"]["like"] == 0
    assert out["loveAndLikeIndependent"]["love"] == 1


@pytest.fixture(scope="module")
def store_out():
    return _run_node(_script(STORE_HARNESS))


def test_apps_script_unlike_by_never_voter_does_not_add_vote(store_out):
    nv = store_out["neverVoter"]
    assert nv["success"] is True
    assert nv["writeRes"]["love"] == 0
    assert nv["writeRes"]["like"] == 0
    assert nv["readRes"]["love"] == 0
    assert nv["readRes"]["like"] == 0
    assert nv["ledgerRows"] == 0


def test_apps_script_incremental_writes_no_ledger_wipe_and_flush_under_lock(store_out):
    inc = store_out["incremental"]
    assert inc["warm"] == [
        {"slug": "asin:OTHER", "like": 25, "love": 0},
        {"slug": "asin:KEEP", "like": 0, "love": 1},
    ]
    # Ledger must never be wiped/rebuilt on individual votes.
    assert inc["clearDelta"] == 0
    # Two adds from uNew where one is a repeat -> exactly ONE ledger row appended.
    assert inc["appendDelta"] == 1
    # One unlike of an existing voter u0 -> one row deleted.
    assert inc["deleteDelta"] == 1
    assert inc["otherRows"] == 25  # 25 original - 1 removed + 1 new
    assert inc["keepRows"] == 1
    assert inc["finalRead"] == {"slug": "asin:OTHER", "like": 25, "love": 0}

    ev = inc["events"]
    # Three handleReaction_ calls -> three lock/unlock pairs, each flushed before unlock.
    assert ev.count("lock") == 3
    assert ev.count("unlock") == 3
    assert ev.count("flush") == 3
    depth = 0
    for i, e in enumerate(ev):
        if e == "lock":
            depth += 1
        elif e == "unlock":
            assert depth == 1, f"unlock without matching lock at {i}: {ev}"
            # Most recent flush must come after the matching lock and before unlock.
            last_lock = len(ev[:i]) - 1 - ev[:i][::-1].index("lock")
            last_flush = ev[:i].index("flush", last_lock) if "flush" in ev[last_lock:i] else -1
            assert last_flush != -1, f"no flush before unlock in block: {ev[last_lock:i + 1]}"
            depth -= 1
    assert depth == 0
    assert inc["stats"]["lockLeak"] is False
    assert inc["stats"]["lockDepth"] == 0
    assert inc["stats"]["mutationsOutsideLock"] == 0


def test_apps_script_migrates_ledger_once_and_reads_summary_without_ledger_scans(store_out):
    mig = store_out["migration"]
    # Duplicate v1 row deduped -> 2 people liked, 1 loved; missing slug returns zeros; order preserved.
    assert mig["firstRead"] == [
        {"slug": "asin:MIG1", "like": 2, "love": 1},
        {"slug": "asin:MIG2", "like": 0, "love": 1},
        {"slug": "asin:MISSING", "like": 0, "love": 0},
        {"slug": "asin:MIG1", "like": 2, "love": 1},
    ]
    assert mig["summaryExists"] is True
    assert mig["summaryHeader"] == ["slug", "like", "love"]
    assert mig["summaryRowMig1"][:3] == ["asin:MIG1", 2, 1]
    assert mig["secondRead"] == [
        {"slug": "asin:MIG1", "like": 2, "love": 1},
        {"slug": "asin:MIG2", "like": 0, "love": 1},
    ]
    # Pure handleRead_ calls after initial migration must not rescan the ledger tab.
    assert mig["ledgerReadsForPureReads"] == 0
    assert mig["afterUnlike"] == {"slug": "asin:MIG1", "like": 1, "love": 1}
    assert len(mig["ledgerRowsMig1Like"]) == 2
    assert all(r[2] == "v1" for r in mig["ledgerRowsMig1Like"])
    assert mig["afterV1Unlike"] == {"slug": "asin:MIG1", "like": 0, "love": 1}
    assert mig["likeRowsAfterV1Unlike"] == []
    assert mig["rebuiltRead"] == [
        {"slug": "asin:MIG1", "like": 0, "love": 1},
        {"slug": "asin:MIG2", "like": 0, "love": 1},
    ]


def test_apps_script_like_love_independent_and_unlike_persists(store_out):
    mp = store_out["multiPerson"]
    assert mp["beforeUnlike"] == {"slug": "slugA", "like": 3, "love": 1}
    assert mp["afterBobUnlike"] == {"slug": "slugA", "like": 2, "love": 1}
    assert mp["afterBobUnlikeAgain"] == {"slug": "slugA", "like": 2, "love": 1}
    assert mp["freshRead"] == [
        {"slug": "slugA", "like": 2, "love": 1},
        {"slug": "slugB", "like": 0, "love": 0},
    ]


def test_apps_script_keeps_non_reaction_handlers(store_out):
    assert store_out["sourceGuards"]["missingFns"] == []


def test_apps_script_ledger_writer_never_clears_whole_sheet():
    src = GS_PATH.read_text(encoding="utf-8")
    assert "function writeReactions_(" not in src
    start = src.index("function applyLedgerVote_(")
    end = src.index("function loadSummary_(")
    apply_section = src[start:end]
    assert "clearContents" not in apply_section, (
        "per-vote ledger updates must not clear the ledger sheet"
    )
