#!/usr/bin/env python3
"""Run the full EKB heal loop in deterministic-to-model order.

This is the cron-friendly wrapper around the existing lint and heal tools. It
does not implement healing logic itself; it refreshes lint reports, runs the
supported heal phases in a safe order, repeats after successful changes, and
writes one audit report for the unattended run.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
REPORT_PATH = KB_ROOT / "wiki" / "heal-all.md"
STATE_PATH = KB_ROOT / "state" / "heal-all-last.json"

sys.path.insert(0, str(SCRIPT_DIR))

import wiki_warnings  # noqa: E402


@dataclass(frozen=True)
class PhaseSpec:
    name: str
    command: list[str]
    expects_json: bool = False


@dataclass
class PhaseResult:
    name: str
    round_number: int
    command: list[str]
    returncode: int
    duration_seconds: float
    stdout: str = ""
    stderr: str = ""
    summary: dict[str, Any] = field(default_factory=dict)
    error: str = ""


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _money(value: float) -> str:
    return f"{value:g}"


def build_lint_refresh_command(args: argparse.Namespace) -> list[str]:
    command = [
        sys.executable,
        str(SCRIPT_DIR / "lint.py"),
        "--target",
        args.lint_target,
        "--type",
        args.lint_type,
    ]
    if args.lint_full:
        command.append("--full")
    return command


def build_heal_command(
    args: argparse.Namespace,
    target: str,
    strategy: str,
) -> list[str]:
    command = [
        sys.executable,
        str(SCRIPT_DIR / "heal.py"),
        target,
        "--strategy",
        strategy,
        "--budget-usd",
        _money(args.phase_budget_usd),
        "--limit",
        str(args.limit),
        "--json",
        "--summary-only",
    ]
    if args.apply:
        command.append("--apply")
        if target == "escalation":
            command.append("--promote-accepted")
    if args.no_llm:
        command.append("--no-llm")
    if (
        args.restore_deleted_sources
        and target == "lint"
        and strategy in {"safe", "citations", "all"}
    ):
        command.append("--restore-deleted-sources")
    if args.allow_review_notes and target == "escalation" and strategy in {"preserve", "all"}:
        command.append("--allow-review-notes")
    if args.preserve_full_context and target == "escalation" and strategy in {"preserve", "all"}:
        command.append("--preserve-full-context")
    return command


def phase_specs(args: argparse.Namespace) -> list[PhaseSpec]:
    phases = [
        ("lint placement", "lint", "placement"),
        ("lint citations", "lint", "citations"),
        ("escalation frontmatter", "escalation", "frontmatter"),
        ("escalation citations", "escalation", "citations"),
        ("escalation truncation", "escalation", "truncation"),
        ("escalation preserve", "escalation", "preserve"),
        ("escalation missing", "escalation", "missing"),
        ("escalation all", "escalation", "all"),
    ]
    return [
        PhaseSpec(name=name, command=build_heal_command(args, target, strategy), expects_json=True)
        for name, target, strategy in phases
    ]


def _parse_json_object(text: str) -> dict[str, Any]:
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end < start:
            return {}
        try:
            data = json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            return {}
    return data if isinstance(data, dict) else {}


def summary_cost_usd(summary: dict[str, Any]) -> float:
    """Extract total USD cost from a phase summary dict."""
    cost = summary.get("cost") or summary.get("llm") or {}
    if isinstance(cost, dict):
        val = cost.get("total_usd") or cost.get("usd") or cost.get("cost_usd") or 0.0
        return float(val)
    if isinstance(cost, (int, float)):
        return float(cost)
    return 0.0


def summary_change_count(summary: dict[str, Any]) -> int:
    total = 0
    for key in ("applied", "promoted", "applied_moves", "applied_fixes"):
        value = summary.get(key, 0)
        if isinstance(value, (int, float)):
            total += int(value)
    if total:
        return total
    value = summary.get("changed", 0)
    if isinstance(value, (int, float)):
        return int(value)
    return 0


def _summary_errors(summary: dict[str, Any]) -> int:
    value = summary.get("error", 0)
    if isinstance(value, (int, float)):
        return int(value)
    return 0


def _run_phase(spec: PhaseSpec, round_number: int) -> PhaseResult:
    started = time.monotonic()
    proc = subprocess.run(
        spec.command,
        cwd=str(KB_ROOT),
        text=True,
        capture_output=True,
        check=False,
    )
    duration = time.monotonic() - started
    payload = _parse_json_object(proc.stdout) if spec.expects_json else {}
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    error = ""
    if proc.returncode != 0:
        error = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
    return PhaseResult(
        name=spec.name,
        round_number=round_number,
        command=spec.command,
        returncode=proc.returncode,
        duration_seconds=duration,
        stdout=proc.stdout,
        stderr=proc.stderr,
        summary=summary,
        error=error,
    )


def _warning_summary() -> dict[str, Any]:
    try:
        return wiki_warnings.summary()
    except Exception as exc:
        return {"open": None, "by_source": {}, "by_kind": {}, "error": str(exc)}


def _rel_command(command: list[str]) -> str:
    pieces: list[str] = []
    for item in command:
        try:
            path = Path(item)
            if path.is_absolute() and path.is_relative_to(KB_ROOT):
                item = str(path.relative_to(KB_ROOT))
        except (OSError, ValueError):
            pass
        if any(ch.isspace() for ch in item):
            item = json.dumps(item)
        pieces.append(item)
    return " ".join(pieces)


def _format_counts(counts: dict[str, Any]) -> str:
    if not counts:
        return "none"
    return ", ".join(f"{key}: {value}" for key, value in sorted(counts.items()))


def _phase_row(result: PhaseResult) -> str:
    summary = result.summary
    changed = summary_change_count(summary)
    applied = summary.get("applied", summary.get("applied_moves", 0))
    promoted = summary.get("promoted", 0)
    scanned = summary.get("scanned", summary.get("flags_analyzed", ""))
    errors = _summary_errors(summary)
    if result.returncode != 0 and not errors:
        errors = 1
    status = "ok" if result.returncode == 0 else "failed"
    return (
        f"| {result.round_number} | {result.name} | {status} | {scanned} | "
        f"{changed} | {applied} | {promoted} | {errors} | "
        f"{result.duration_seconds:.1f}s |"
    )


def _render_report(state: dict[str, Any]) -> str:
    lines = [
        "# Heal All",
        "",
        f"Generated: {state['generated_at']}",
        f"Mode: {'apply' if state['apply'] else 'dry-run'}",
        f"Status: {state['status']}",
        "",
        "## Warning Queue",
        "",
        f"- Before: {state['warnings_before'].get('open')} open",
        f"- After: {state['warnings_after'].get('open')} open",
        f"- After by source: {_format_counts(state['warnings_after'].get('by_source') or {})}",
        f"- After by kind: {_format_counts(state['warnings_after'].get('by_kind') or {})}",
        "",
        "## Phase Results",
        "",
        "| Round | Phase | Status | Scanned | Changed | Applied | Promoted | Errors | Time |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for result in state["phases"]:
        lines.append(_phase_row(result))

    failures = [result for result in state["phases"] if result.returncode != 0]
    if failures:
        lines += ["", "## Failures", ""]
        for result in failures:
            lines.append(f"- Round {result.round_number} {result.name}: {result.error[:500]}")

    lines += [
        "",
        "## Commands",
        "",
    ]
    for result in state["phases"]:
        lines.append(f"- Round {result.round_number} {result.name}: `{_rel_command(result.command)}`")

    lines.append("")
    return "\n".join(lines)


def _serialize_phase(result: PhaseResult) -> dict[str, Any]:
    return {
        "name": result.name,
        "round": result.round_number,
        "command": _rel_command(result.command),
        "returncode": result.returncode,
        "duration_seconds": round(result.duration_seconds, 3),
        "summary": result.summary,
        "error": result.error,
    }


def _write_outputs(state: dict[str, Any]) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(_render_report(state), encoding="utf-8")
    serializable = {
        **{key: value for key, value in state.items() if key != "phases"},
        "phases": [_serialize_phase(result) for result in state["phases"]],
    }
    STATE_PATH.write_text(json.dumps(serializable, indent=2, sort_keys=True), encoding="utf-8")


def _notify(args: argparse.Namespace, state: dict[str, Any]) -> None:
    if args.notify == "none":
        return
    changed = state["total_changes"]
    failures = state["failures"]
    before = state["warnings_before"].get("open")
    after = state["warnings_after"].get("open")
    text = (
        "Heal all complete\n"
        f"Mode: {'apply' if state['apply'] else 'dry-run'}\n"
        f"Status: {state['status']}\n"
        f"Changes applied/promoted: {changed}\n"
        f"Warnings: {before} -> {after}\n"
        f"Phase failures: {failures}\n"
        f"Report: {REPORT_PATH.relative_to(KB_ROOT)}"
    )
    if args.notify == "summary":
        print(text)
        return
    try:
        import lint_notify  # noqa: PLC0415

        token = lint_notify._get_bot_token()
        if token:
            lint_notify._send_telegram(token, text)
        else:
            print("[heal_all] no Telegram bot token; notification skipped", file=sys.stderr)
    except Exception as exc:
        print(f"[heal_all] notification skipped: {exc}", file=sys.stderr)


def _run_lint_refresh(args: argparse.Namespace, phases: list[PhaseResult], round_number: int) -> None:
    if args.skip_lint_refresh:
        return
    spec = PhaseSpec("lint refresh", build_lint_refresh_command(args), expects_json=False)
    phases.append(_run_phase(spec, round_number))


def run(args: argparse.Namespace) -> dict[str, Any]:
    phases: list[PhaseResult] = []
    warnings_before = _warning_summary()
    total_changes = 0
    status = "stable"

    _run_lint_refresh(args, phases, 0)

    total_budget_usd: float | None = getattr(args, "total_budget_usd", None) or None
    total_spent_usd: float = 0.0

    max_rounds = max(1, args.max_rounds)
    if not args.apply:
        max_rounds = 1

    for round_number in range(1, max_rounds + 1):
        if round_number > 1:
            _run_lint_refresh(args, phases, round_number)

        round_changes = 0
        budget_exceeded = False
        for spec in phase_specs(args):
            result = _run_phase(spec, round_number)
            phases.append(result)
            round_changes += summary_change_count(result.summary)
            total_spent_usd += summary_cost_usd(result.summary)
            if total_budget_usd is not None and total_spent_usd >= total_budget_usd:
                budget_exceeded = True
                break

        total_changes += round_changes
        if budget_exceeded:
            status = "budget-cap"
            break
        if round_changes == 0:
            status = "stable"
            break
        if round_number == max_rounds:
            status = "max-rounds"

    if args.apply and total_changes > 0:
        _run_lint_refresh(args, phases, max_rounds + 1)

    failures = sum(1 for result in phases if result.returncode != 0)
    if failures:
        status = "phase-errors" if args.strict else f"{status}-with-errors"

    state = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "apply": args.apply,
        "max_rounds": args.max_rounds,
        "status": status,
        "total_changes": total_changes,
        "failures": failures,
        "warnings_before": warnings_before,
        "warnings_after": _warning_summary(),
        "phases": phases,
    }
    _write_outputs(state)
    _notify(args, state)
    return state


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="apply supported repairs; dry-run by default")
    parser.add_argument("--max-rounds", type=int,
                        default=_env_int("EKB_HEAL_ALL_MAX_ROUNDS", 10),
                        help="maximum apply rounds (default: 10)")
    parser.add_argument("--total-budget-usd", type=float,
                        default=_env_float("EKB_HEAL_ALL_TOTAL_BUDGET_USD", 50.0),
                        help="stop when cumulative LLM spend exceeds this USD cap; implies unlimited rounds (default: $50)")
    parser.add_argument("--phase-budget-usd", type=float,
                        default=_env_float("EKB_HEAL_ALL_PHASE_BUDGET_USD", 2.0),
                        help="LLM budget cap passed to each heal phase (default: 2)")
    parser.add_argument("--limit", type=int,
                        default=_env_int("EKB_HEAL_ALL_LIMIT", 300),
                        help="max pages or flags per heal phase (default: 300)")
    parser.add_argument("--lint-target", choices=["raw", "wiki", "both"],
                        default=os.environ.get("EKB_HEAL_ALL_LINT_TARGET", "both"),
                        help="lint refresh target (default: both)")
    parser.add_argument("--lint-type", choices=["placement", "classify", "both"],
                        default=os.environ.get("EKB_HEAL_ALL_LINT_TYPE", "placement"),
                        help="lint refresh type (default: placement)")
    parser.add_argument("--lint-full", dest="lint_full", action="store_true",
                        default=_env_bool("EKB_HEAL_ALL_LINT_FULL", True),
                        help="run full lint refreshes (default)")
    parser.add_argument("--no-full-lint", dest="lint_full", action="store_false",
                        help="lint only the normal recent-change window")
    parser.add_argument("--skip-lint-refresh", action="store_true",
                        help="skip lint.py refresh phases and use existing reports")
    parser.add_argument("--notify", choices=["telegram", "summary", "none"],
                        default=os.environ.get("EKB_HEAL_ALL_NOTIFY", "telegram"),
                        help="send one final notification (default: telegram)")
    parser.add_argument("--no-llm", action="store_true",
                        default=_env_bool("EKB_HEAL_ALL_NO_LLM", False),
                        help="pass --no-llm to heal phases")
    parser.add_argument("--allow-review-notes", action="store_true",
                        default=_env_bool("EKB_HEAL_ALL_ALLOW_REVIEW_NOTES", False),
                        help="allow preserve/all promotions with review notes")
    parser.add_argument("--preserve-full-context", action="store_true",
                        default=_env_bool("EKB_HEAL_ALL_PRESERVE_FULL_CONTEXT", False),
                        help="send full old page context to preserve repairs")
    parser.add_argument("--restore-deleted-sources", action="store_true",
                        default=_env_bool("EKB_HEAL_ALL_RESTORE_DELETED_SOURCES", False),
                        help="allow citation heal to restore deleted source files from git")
    parser.add_argument("--strict", action="store_true",
                        default=_env_bool("EKB_HEAL_ALL_STRICT", False),
                        help="exit nonzero when any phase fails")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    state = run(args)
    return 1 if args.strict and state["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
