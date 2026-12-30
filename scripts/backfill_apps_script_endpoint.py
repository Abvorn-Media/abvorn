"""Repoint published pages at the live Apps Script deployment.

The site carried a retired deployment URL (HTTP 404, no CORS), so reaction
buttons rendered but every POST failed. This script rewrites only the embedded
endpoint assignment; it does not regenerate content. Dry-run is the default.
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.deployment import REACTIONS_JS, REACTIONS_JS_BODY, reaction_endpoint, write_checked

ASSIGNMENT_RE = re.compile(
    r"(?P<prefix>\bAPPS_SCRIPT_URL\s*=\s*)"
    r"(?P<quote>[\"'])(?P<value>[^\"']*)(?P=quote)"
)
STANDALONE_REACTION_SCRIPT_RE = re.compile(
    r"<script>\s*\(function\(\)\{\s*//\s*Shared interactive like/love counters.*?</script>",
    re.S,
)
REACTION_IIFE_RE = re.compile(
    r"\(function\(\)\{\s*//\s*Shared interactive like/love counters.*?\}\)\(\);",
    re.S,
)


def _replace(match):
    value = match.group("value").strip()
    endpoint = reaction_endpoint(value)
    if endpoint == value:
        return match.group(0)
    return f'{match.group("prefix")}{match.group("quote")}{endpoint}{match.group("quote")}'


def backfill_page(html):
    """Return the page with its Apps Script endpoint and reaction JS refreshed.

    Only touches the ``APPS_SCRIPT_URL = ...`` assignment(s) and the shared
    reaction IIFE (standalone ``<script>`` or appended to a hub ``<script>``).
    """
    page = STANDALONE_REACTION_SCRIPT_RE.sub(lambda _m: REACTIONS_JS, html)
    page = REACTION_IIFE_RE.sub(lambda _m: REACTIONS_JS_BODY, page)
    return ASSIGNMENT_RE.sub(_replace, page)


def run(docs_root: Path, apply: bool = False) -> list:
    """Backfill all HTML pages under ``docs_root``; return changed paths.

    Refuses ``apply=True`` while the human content review gate is enabled:
    write_checked() would divert pages into data/review_queue/ instead of
    updating docs/, silently leaving the published tree on retired endpoints.
    """
    docs_root = Path(docs_root)
    if apply:
        from abvorn.core.review_gate import is_content_review_enabled
        if is_content_review_enabled():
            raise RuntimeError(
                "content review gate is ON; refusing endpoint backfill because "
                "write_checked would stage pages outside docs/"
            )

    changed = []
    for path in sorted(docs_root.rglob("*.html")):
        original = path.read_text(encoding="utf-8")
        updated = backfill_page(original)
        if updated == original:
            continue
        changed.append(path)
        if apply:
            write_checked(path, updated, label=str(path))
    return changed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write changes")
    parser.add_argument("--root", type=Path, default=Path("docs"))
    args = parser.parse_args(argv)

    changed = run(args.root, apply=args.apply)

    verb = "APPLIED" if args.apply else "DRY RUN"
    print(f"{verb}: {len(changed)} page(s)")
    for path in changed:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
