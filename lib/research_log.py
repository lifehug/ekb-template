"""Operational run logging for EKB research engines.

This is not a knowledge deposit. Deposits are still the only durable research
output. These logs are per-machine run telemetry: counts, status, paths, and
errors, never raw fetched content.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import socket
import sys
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
LOG_ROOT = KB_ROOT / "logs" / "research-engines"


def append_event(engine: str, event: str, fields: dict | None = None) -> Path:
    engine = (engine or "").strip()
    event = (event or "").strip()
    if not engine:
        raise ValueError("engine is required")
    if not event:
        raise ValueError("event is required")

    entry = {
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        "engine": engine,
        "event": event,
        "host": socket.gethostname(),
    }
    for key, value in (fields or {}).items():
        if key not in entry:
            entry[key] = value

    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    path = LOG_ROOT / f"{engine}.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="Append an EKB research engine run log event")
    parser.add_argument("--engine", required=True)
    parser.add_argument("--event", required=True)
    args = parser.parse_args()

    body = sys.stdin.read().strip()
    fields = {}
    if body:
        try:
            fields = json.loads(body)
        except json.JSONDecodeError as exc:
            print(f"invalid JSON fields: {exc}", file=sys.stderr)
            return 1
    path = append_event(args.engine, args.event, fields)
    print(path.relative_to(KB_ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
