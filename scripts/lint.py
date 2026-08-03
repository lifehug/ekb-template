#!/usr/bin/env python3
"""EKB Lint — unified lint orchestrator.

Runs placement lint (keyword/regex) and/or content classification (Haiku LLM).
Placement lint supports raw source files, wiki pages, or both. Classification
lint checks raw source-tier placement. Writes results to wiki/placement-lint.md
and synchronizes normalized warning records into state/wiki-warnings.json.
Markdown reports remain human-readable views; the state ledger is for healers
and automated loops. Optionally notifies via Telegram.

Usage:
    python3 scripts/lint.py                              # placement, raw sources, last 24h
    python3 scripts/lint.py --target wiki                # placement, wiki pages only
    python3 scripts/lint.py --target both                # placement, everything
    python3 scripts/lint.py --type classify              # classify only
    python3 scripts/lint.py --type both                  # placement + classify
    python3 scripts/lint.py --full                       # all files (not just 24h window)
    python3 scripts/lint.py --notify telegram            # send results to Telegram after

Flags:
    --target raw|wiki|both      What to lint (default: raw)
    --type   placement|classify|both  Which linter (default: placement)
    --full                      Scan all files, not just last 24h
    --notify telegram|summary   Deliver results after running (default: none)
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = KB_ROOT / "scripts"


def _run(cmd: list[str], graceful: bool = False) -> int:
    try:
        result = subprocess.run(cmd, cwd=str(KB_ROOT))
        return result.returncode
    except Exception as e:
        print(f"[lint] command failed: {e}", file=sys.stderr)
        if graceful:
            return 0
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=["raw", "wiki", "both"], default="raw",
                        help="What to lint: raw source files, wiki pages, or both (default: raw)")
    parser.add_argument("--type", dest="lint_type", choices=["placement", "classify", "both"],
                        default="placement",
                        help="Which linter to run (default: placement)")
    parser.add_argument("--full", action="store_true",
                        help="Scan all files instead of just the last 24h git window")
    parser.add_argument("--notify", choices=["telegram", "summary"], default=None,
                        help="Deliver results after running")
    args = parser.parse_args()

    run_placement = args.lint_type in ("placement", "both")
    run_classify = args.lint_type in ("classify", "both")

    # Build shared flags for the underlying scripts
    placement_flags: list[str] = []
    classify_flags: list[str] = []
    if args.full:
        placement_flags.append("--full")
        classify_flags.append("--full")

    # Placement lint owns target selection. Classification lint currently only
    # scans raw source directories because it checks source-tier placement.
    placement_flags += ["--target", args.target]

    rc = 0

    if run_placement:
        print(f"[lint] placement lint — target={args.target} full={args.full}")
        cmd = [sys.executable, str(SCRIPTS / "lint_placement.py")] + placement_flags
        rc |= _run(cmd)

    if run_classify:
        print(f"[lint] content classification — target={args.target} full={args.full}")
        cmd = [sys.executable, str(SCRIPTS / "lint_classify.py")] + classify_flags
        rc |= _run(cmd, graceful=True)  # LLM call — graceful fail

    # Research-engine contract sweep (advisory — appends a section to the
    # placement report; see config/research-contract.md)
    if run_placement and (KB_ROOT / "config" / "research-engines.yaml").exists():
        print("[lint] research engine contract sweep")
        _run([sys.executable, str(SCRIPTS / "research.py"), "--lint", "all",
              "--report"], graceful=True)

    # Citation lint — deterministic, zero LLM cost, always runs.
    print("[lint] citation lint")
    cite_flags = ["--report"]
    if args.notify:
        cite_flags += ["--notify", args.notify]
    _run([sys.executable, str(SCRIPTS / "lint_citations.py")] + cite_flags, graceful=True)

    # Trust lint — flag high-value pages reading low trust. Deterministic.
    print("[lint] trust lint")
    trust_flags = ["--report"]
    if args.notify:
        trust_flags += ["--notify", args.notify]
    _run([sys.executable, str(SCRIPTS / "lint_trust.py")] + trust_flags, graceful=True)

    if args.notify:
        print(f"[lint] notifying via {args.notify}...")
        notify_flag = f"--{args.notify}"
        _run([sys.executable, str(SCRIPTS / "lint_notify.py"), notify_flag], graceful=True)

    return rc


if __name__ == "__main__":
    sys.exit(main())
