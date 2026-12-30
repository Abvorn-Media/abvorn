"""Behavioral tests for Apps Script handleReaction_ toggle semantics.

Runs the real .gs source under Node's vm with an in-memory fake spreadsheet so
we verify that active=true adds a vote and active=false removes that visitor's
vote, and that repeat votes from one visitor are idempotent.
"""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
GS_PATH = ROOT / "abvorn" / "reactions_merged_Code.gs"

HARNESS = r"""
const fs = require('fs');
const vm = require('vm');

let sheetRows = [['slug', 'type', 'visitor']];
const sheet = {
  getDataRange() {
    return { getValues() { return sheetRows.map(r => r.slice()); } };
  },
  clearContents() { sheetRows = []; },
  appendRow(row) { sheetRows.push(row.slice()); },
  getLastRow() { return sheetRows.length; },
};

const sandbox = {
  JSON,
  Object,
  Array,
  String,
  Number,
  Math,
  Date,
  LockService: {
    getScriptLock() {
      return { waitLock() {}, releaseLock() {}, hasLock() { return true; } };
    }
  },
  ContentService: {
    MimeType: { JSON: 'application/json' },
    createTextOutput(text) {
      return { _text: text, setMimeType() { return this; }, getContent() { return this._text; } };
    }
  },
  SpreadsheetApp: {
    openById() {
      return {
        getSheetByName() { return sheet; },
        insertSheet() { return sheet; }
      };
    }
  },
  MailApp: { sendEmail() {} },
  UrlFetchApp: { fetch() { return { getContentText() { return ''; }, getResponseCode() { return 200; } }; } }
};
sandbox.REACTIONS_SHEET_NAME_REF = 'reactions';
vm.createContext(sandbox);
const code = fs.readFileSync(__GS_PATH__, 'utf-8');
vm.runInContext(code, sandbox);

function vote(type, visitor, active) {
  const body = { action: 'reaction', slug: 'asin:B0TESTKEY1', type: type, visitor: visitor };
  if (active !== undefined) body.active = active;
  const res = sandbox.handleReaction_(body);
  const parsed = JSON.parse(res.getContent());
  if (!parsed.reactions) throw new Error('handleReaction_ failed: ' + res.getContent());
  return parsed.reactions[0];
}

const out = {};
out.first = vote('like', 'v1', true);
out.repeatSameVisitor = vote('like', 'v1', true);
out.secondVisitor = vote('like', 'v2', true);
out.unlikeV2 = vote('like', 'v2', false);
out.unlikeV1 = vote('like', 'v1', false);
out.noActiveFieldLegacyClient = vote('like', 'v3');
out.loveAndLikeIndependent = (function() {
  vote('like', 'v3', false);
  vote('love', 'v1', true);
  vote('like', 'v1', false);
  return JSON.parse(sandbox.handleRead_({ slugs: ['asin:B0TESTKEY1'] }).getContent()).reactions[0];
})();

process.stdout.write(JSON.stringify(out));
"""


def test_apps_script_like_unlike_toggle():
    script = HARNESS.replace("__GS_PATH__", json.dumps(str(GS_PATH)))
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "probe_gs.js"
        path.write_text(script, encoding="utf-8")
        proc = subprocess.run(
            ["node", str(path)], capture_output=True, text=True, timeout=30, check=False
        )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])

    assert out["first"]["like"] == 1
    assert out["repeatSameVisitor"]["like"] == 1
    assert out["secondVisitor"]["like"] == 2
    assert out["unlikeV2"]["like"] == 1
    assert out["unlikeV1"]["like"] == 0
    assert out["noActiveFieldLegacyClient"]["like"] == 1
    assert out["loveAndLikeIndependent"]["like"] == 0
    assert out["loveAndLikeIndependent"]["love"] == 1
