#!/usr/bin/env python3
"""CLI for reviewing judge escalations.

Usage:
    python3 scripts/review.py list
    python3 scripts/review.py accept <slug-or-path>
    python3 scripts/review.py reject <slug-or-path>

<slug-or-path> can be:
  - Full repo-relative path:  teams/cfo/wiki/compliance/client-risk-classification-methodology.md
  - Filename slug:            client-risk-classification-methodology
  - Partial match:            client-risk   (matched if unambiguous)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KB_ROOT))

from scripts.compile_state import pending_accept, pending_reject, list_pending  # noqa: E402
from scripts.judge_notify import load_escalations                                # noqa: E402
from scripts import wiki_warnings                                                # noqa: E402
from lib.notify_links import page_id as _page_id                                 # noqa: E402


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

def resolve_page(query: str, escalations: list[dict]) -> str | None:
    """Resolve a slug/path/partial to a full repo-relative page path."""
    query = query.strip().rstrip("/")

    # 1. Exact path match
    for e in escalations:
        if e["page"] == query:
            return e["page"]

    # 2. Exact slug match (basename without .md)
    for e in escalations:
        if _page_id(e["page"]) == query:
            return e["page"]

    # 3. Partial slug match (unambiguous)
    matches = [e["page"] for e in escalations if query in _page_id(e["page"])]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        print(f"Ambiguous: '{query}' matches {len(matches)} pages:")
        for m in matches:
            print(f"  {m}")
        return None

    print(f"No open escalation matching '{query}'")
    return None


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------

def _git_push_team(page_rel: str) -> bool:
    """Commit + push in the sub-repo that owns this page."""
    path = KB_ROOT / page_rel
    # Walk up to find the nearest .git
    candidate = path.parent
    repo_root = None
    while candidate != KB_ROOT.parent:
        if (candidate / ".git").exists():
            repo_root = candidate
            break
        candidate = candidate.parent

    if not repo_root:
        print(f"  [review] could not find git repo for {page_rel}", file=sys.stderr)
        return False

    slug = _page_id(page_rel)
    msg = f"KB update — review: {slug}"
    result = subprocess.run(
        ["git", "-C", str(repo_root), "add", "-A"],
        capture_output=True,
    )
    if result.returncode != 0:
        print(f"  [review] git add failed: {result.stderr.decode()}", file=sys.stderr)
        return False

    result = subprocess.run(
        ["git", "-C", str(repo_root), "commit", "-m", msg],
        capture_output=True,
    )
    if result.returncode != 0 and b"nothing to commit" not in result.stdout:
        print(f"  [review] git commit failed: {result.stderr.decode()}", file=sys.stderr)
        return False

    result = subprocess.run(
        ["git", "-C", str(repo_root), "push"],
        capture_output=True,
    )
    if result.returncode != 0:
        print(f"  [review] git push failed: {result.stderr.decode()}", file=sys.stderr)
        return False

    return True


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_list(escalations: list[dict]) -> None:
    if not escalations:
        print("No open escalations.")
        return
    print(f"{len(escalations)} open escalation(s):\n")
    for i, e in enumerate(escalations, 1):
        slug = _page_id(e["page"])
        print(f"  {i:2}. {slug}")
        print(f"      {e['page']}")
        print(f"      Reason: {e['reason'][:120]}{'...' if len(e['reason']) > 120 else ''}")
        print()


def cmd_accept(query: str, escalations: list[dict]) -> int:
    page = resolve_page(query, escalations)
    if not page:
        return 1
    ok = pending_accept(page, KB_ROOT)
    if not ok:
        print(f"No pending version found for: {page}")
        print("(The judge may have escalated without a pending file — flag cleared only)")
        # Still clear the flag
        from scripts.compile_state import Ledger
        ledger = Ledger.load(KB_ROOT / "state" / "compile-ledger.json")
        ledger.clear_flags(page, prefix="judge_escalated")
        ledger.save()
        wiki_warnings.resolve_judge_escalation(
            page, resolution="accepted by review without pending file", kb_root=KB_ROOT)
    slug = _page_id(page)
    print(f"✅ Accepted: {slug}")
    if _git_push_team(page):
        print(f"   Pushed to repo.")
    return 0


def cmd_reject(query: str, escalations: list[dict]) -> int:
    page = resolve_page(query, escalations)
    if not page:
        return 1
    pending_reject(page, KB_ROOT)
    slug = _page_id(page)
    print(f"❌ Rejected: {slug}")
    print(f"   Pending version deleted, flag cleared.")
    return 0


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0

    command = args[0].lower()
    escalations = load_escalations(since_hours=0)

    if command == "list":
        cmd_list(escalations)
        return 0

    if command in ("accept", "reject"):
        if len(args) < 2:
            print(f"Usage: review.py {command} <slug-or-path>")
            return 1
        query = args[1]
        if command == "accept":
            return cmd_accept(query, escalations)
        return cmd_reject(query, escalations)

    print(f"Unknown command: {command}")
    print("Commands: list, accept <slug>, reject <slug>")
    return 1


if __name__ == "__main__":
    sys.exit(main())
