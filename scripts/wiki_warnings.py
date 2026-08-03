#!/usr/bin/env python3
"""Unified warning ledger for EKB wiki/source health checks.

Human-facing reports such as ``wiki/placement-lint.md`` and
``wiki/citation-lint.md`` are intentionally readable and ephemeral. This module
owns the machine-readable contract healers can consume across warning sources.
"""

from __future__ import annotations

import hashlib
import json
import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LEDGER_VERSION = 1
SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
DEFAULT_LEDGER_PATH = KB_ROOT / "state" / "wiki-warnings.json"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def warning_id(source: str, kind: str, path: str, anchor: str = "") -> str:
    payload = "|".join([
        (source or "").strip(),
        (kind or "").strip(),
        (path or "").strip(),
        (anchor or "").strip(),
    ])
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def make_warning(
    *,
    path: str,
    kind: str,
    source: str,
    message: str,
    severity: str = "warning",
    anchor: str = "",
    heal_strategy: str | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a normalized warning record.

    ``path`` is the affected repo-relative markdown path. For generated wiki
    pages this is usually under ``wiki/`` or ``teams/*/wiki/``; placement lint
    can also point at raw source files.
    """
    wid = warning_id(source, kind, path, anchor)
    return {
        "id": wid,
        "path": path,
        "kind": kind,
        "severity": severity,
        "source": source,
        "anchor": anchor,
        "message": message,
        "status": "open",
        "heal_strategy": heal_strategy,
        "data": data or {},
    }


def load(path: Path | None = None) -> dict[str, Any]:
    ledger_path = path or DEFAULT_LEDGER_PATH
    try:
        raw = json.loads(ledger_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    except json.JSONDecodeError:
        backup = ledger_path.with_suffix(".corrupt.json")
        try:
            ledger_path.rename(backup)
        except OSError:
            pass
        raw = {}

    if not isinstance(raw, dict):
        raw = {}
    warnings = raw.get("warnings")
    if isinstance(warnings, list):
        warnings = {
            str(item.get("id")): item
            for item in warnings
            if isinstance(item, dict) and item.get("id")
        }
    if not isinstance(warnings, dict):
        warnings = {}

    return {
        "version": int(raw.get("version") or LEDGER_VERSION),
        "updated_at": raw.get("updated_at"),
        "warnings": warnings,
    }


def save(ledger: dict[str, Any], path: Path | None = None) -> None:
    ledger_path = path or DEFAULT_LEDGER_PATH
    ledger["version"] = LEDGER_VERSION
    ledger["updated_at"] = _now()
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = ledger_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(ledger_path)


def upsert(ledger: dict[str, Any], warning: dict[str, Any], *, now: str | None = None) -> dict[str, Any]:
    ts = now or _now()
    warnings = ledger.setdefault("warnings", {})
    wid = warning.get("id") or warning_id(
        str(warning.get("source") or ""),
        str(warning.get("kind") or ""),
        str(warning.get("path") or ""),
        str(warning.get("anchor") or ""),
    )
    warning["id"] = wid
    existing = warnings.get(wid)
    if isinstance(existing, dict):
        first_seen = existing.get("first_seen") or ts
        occurrences = int(existing.get("occurrences") or 1) + 1
        attempts = int(existing.get("attempts") or 0)
        last_heal_result = existing.get("last_heal_result")
        merged = {**existing, **warning}
        merged.update({
            "status": "open",
            "first_seen": first_seen,
            "last_seen": ts,
            "occurrences": occurrences,
            "attempts": attempts,
            "last_heal_result": last_heal_result,
        })
        if existing.get("status") == "closed":
            merged["reopened_at"] = ts
        warnings[wid] = merged
    else:
        warning.setdefault("status", "open")
        warning.setdefault("first_seen", ts)
        warning.setdefault("last_seen", ts)
        warning.setdefault("occurrences", 1)
        warning.setdefault("attempts", 0)
        warning.setdefault("last_heal_result", None)
        warnings[wid] = warning
    return warnings[wid]


def close_warning(
    ledger: dict[str, Any],
    warning: dict[str, Any],
    *,
    resolution: str,
    now: str | None = None,
) -> None:
    ts = now or _now()
    warning["status"] = "closed"
    warning["closed_at"] = ts
    warning["resolution"] = resolution


def replace_source_warnings(
    source: str,
    warnings: list[dict[str, Any]],
    *,
    scope_paths: set[str] | None = None,
    path: Path | None = None,
    close_missing: bool = True,
) -> dict[str, int]:
    """Replace warnings from one producer within its scanned scope.

    ``scope_paths`` prevents a 24h or team-scoped lint run from closing open
    warnings for files it did not inspect.
    """
    ledger = load(path)
    ts = _now()
    current_ids: set[str] = set()
    for warning in warnings:
        warning.setdefault("source", source)
        current = upsert(ledger, warning, now=ts)
        current_ids.add(str(current["id"]))

    closed = 0
    if close_missing:
        for record in ledger.get("warnings", {}).values():
            if not isinstance(record, dict):
                continue
            if record.get("source") != source or record.get("status") != "open":
                continue
            if str(record.get("id")) in current_ids:
                continue
            if scope_paths is not None and str(record.get("path") or "") not in scope_paths:
                continue
            close_warning(ledger, record, resolution="not seen in latest scan", now=ts)
            closed += 1

    save(ledger, path)
    open_count = sum(
        1 for item in ledger.get("warnings", {}).values()
        if isinstance(item, dict) and item.get("status") == "open"
    )
    return {"open": open_count, "upserted": len(current_ids), "closed": closed}


def resolve_matching(
    *,
    source: str,
    path_name: str,
    kind_prefix: str | None = None,
    resolution: str,
    ledger_path: Path | None = None,
) -> int:
    ledger = load(ledger_path)
    ts = _now()
    closed = 0
    for record in ledger.get("warnings", {}).values():
        if not isinstance(record, dict):
            continue
        if record.get("source") != source or record.get("status") != "open":
            continue
        if record.get("path") != path_name:
            continue
        if kind_prefix and not str(record.get("kind") or "").startswith(kind_prefix):
            continue
        close_warning(ledger, record, resolution=resolution, now=ts)
        closed += 1
    if closed:
        save(ledger, ledger_path)
    return closed


def record_judge_escalation(reason: str, page_path: str, *, kb_root: Path | None = None) -> None:
    root = kb_root or KB_ROOT
    replace_source_warnings(
        "wiki_compile",
        [
            make_warning(
                path=page_path,
                kind="judge_escalated",
                source="wiki_compile",
                severity="warning",
                anchor="judge",
                message=reason,
                heal_strategy="escalation",
                data={"pending_path": f"state/pending/{page_path}"},
            )
        ],
        scope_paths={page_path},
        path=root / "state" / "wiki-warnings.json",
        close_missing=False,
    )


def resolve_judge_escalation(
    page_path: str,
    *,
    resolution: str,
    kb_root: Path | None = None,
) -> int:
    root = kb_root or KB_ROOT
    return resolve_matching(
        source="wiki_compile",
        path_name=page_path,
        kind_prefix="judge_",
        resolution=resolution,
        ledger_path=root / "state" / "wiki-warnings.json",
    )


def summary(path: Path | None = None) -> dict[str, Any]:
    ledger = load(path)
    by_source: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    open_count = 0
    for record in ledger.get("warnings", {}).values():
        if not isinstance(record, dict) or record.get("status") != "open":
            continue
        open_count += 1
        source = str(record.get("source") or "unknown")
        kind = str(record.get("kind") or "unknown")
        by_source[source] = by_source.get(source, 0) + 1
        by_kind[kind] = by_kind.get(kind, 0) + 1
    return {"open": open_count, "by_source": by_source, "by_kind": by_kind}


def open_warnings(path: Path | None = None) -> list[dict[str, Any]]:
    ledger = load(path)
    return sorted(
        [
            record for record in ledger.get("warnings", {}).values()
            if isinstance(record, dict) and record.get("status") == "open"
        ],
        key=lambda item: (
            str(item.get("source") or ""),
            str(item.get("kind") or ""),
            str(item.get("path") or ""),
        ),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true",
                        help="print open warnings as JSON")
    parser.add_argument("--summary", action="store_true",
                        help="print only open warning counts")
    parser.add_argument("--limit", type=int, default=50,
                        help="maximum open warnings to print in text mode")
    args = parser.parse_args()

    if args.json:
        print(json.dumps({
            "summary": summary(),
            "warnings": open_warnings(),
        }, indent=2, sort_keys=True))
        return 0

    counts = summary()
    print(f"open warnings: {counts['open']}")
    print(f"by source: {counts['by_source']}")
    print(f"by kind: {counts['by_kind']}")
    if args.summary:
        return 0

    rows = open_warnings()[:args.limit]
    if rows:
        print()
    for record in rows:
        print(
            f"- {record.get('source')}:{record.get('kind')} "
            f"{record.get('path')} — {record.get('message')}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
