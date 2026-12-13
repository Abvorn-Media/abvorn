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
from src.deployment import reaction_endpoint, write_checked

ASSIGNMENT_RE = re.compile(
    r"(?P<prefix>\bAPPS_SCRIPT_URL\s*=\s*)"
    r"(?P<quote>[\"'])(?P<value>[^\"']*)(?P=quote)"
)


def _replace(match):
    value = match.group("value").strip()
    endpoint = reaction_endpoint(value)
    if endpoint == value:
        return match.group(0)
    return f'{match.group("prefix")}{match.group("quote")}{endpoint}{match.group("quote")}'


def backfill_page(html):
    """Return the page with empty/retired Apps Script endpoints repointed."""
    return ASSIGNMENT_RE.sub(_replace, html)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write changes")
    parser.add_argument("--root", type=Path, default=Path("docs"))
    args = parser.parse_args(argv)

    changed = []
    for path in sorted(args.root.rglob("*.html")):
        original = path.read_text(encoding="utf-8")
        updated = backfill_page(original)
        if updated == original:
            continue
        changed.append(path)
        if args.apply:
            write_checked(path, updated, label=str(path))

    verb = "APPLIED" if args.apply else "DRY RUN"
    print(f"{verb}: {len(changed)} page(s)")
    for path in changed:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
