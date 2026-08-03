"""Unified ingest orchestrator.

Reads sources.yaml, iterates enabled fetchers under lib.ingesters/, applies
redaction, and writes each artifact with routing frontmatter. Lint is a
separate advisory report step; this module is ingest-only.

Two entry points share this path:
  - cron/ingest.sh          → `python3 -m lib.ingest --cron`
  - /kb-ingest skill        → imports run_ingest() directly for per-artifact
                              classification + cross-domain splitting

In cron mode, artifacts are classified and written directly to the best
destination. The inbox is only a fallback when classification is disabled,
unavailable, or cannot produce a usable route. Low-confidence routes are still
written with `route_confidence: low` so lint can surface them later.

Usage:
    python3 -m lib.ingest --cron               # run all enabled sources from sources.yaml
    python3 -m lib.ingest --source fireflies   # just one source
    python3 -m lib.ingest --since 24h          # override lookback
    python3 -m lib.ingest --dry-run            # fetch + classify but don't write
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib
import json
import os
import re
import subprocess
import sys
import traceback
from dataclasses import asdict
from pathlib import Path

import yaml

from lib import access
from lib.ingesters import FETCHERS, FetchContext, Artifact
from lib import redact
from lib.classify import (
    ClassifierContext,
    ClassifierResult,
    Destination,
    build_context,
    classify,
)

KB_ROOT = Path(__file__).resolve().parent.parent
SOURCES_YAML = KB_ROOT / "sources.yaml"


def _load_env() -> None:
    """Load KB_ROOT/.env into os.environ if not already set. Skips comments/blanks."""
    env_path = KB_ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if k and k not in os.environ:
            os.environ[k] = v


def _parse_since(s: str | None, default: str = "7d") -> dt.datetime:
    """'7d' / '24h' / '2026-04-10' → aware UTC datetime."""
    s = (s or default).strip()
    now = dt.datetime.now(dt.timezone.utc)
    m = re.match(r"^(\d+)([dhm])$", s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {
            "d": dt.timedelta(days=n),
            "h": dt.timedelta(hours=n),
            "m": dt.timedelta(minutes=n),
        }[unit]
        return now - delta
    try:
        parsed = dt.datetime.fromisoformat(s)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except ValueError:
        return now - dt.timedelta(days=7)


def _slugify(text: str, maxlen: int = 80) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip()).strip("-").lower()
    return s[:maxlen] or "untitled"


def _yaml_quote(value: object) -> str:
    text = str(value).replace("\n", " ").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def _tier_for_team(team: str) -> str:
    """Directory-to-tier mapping. Matches ekb-explorer/server.js levelForPath()."""
    return access.tier_for_team(team)


def _inbox_path(artifact: Artifact, team: str) -> Path:
    """Fallback landing for unclassified artifacts — per-source inbox under the team."""
    date = artifact["source_date"].strftime("%Y-%m-%d")
    slug = _slugify(artifact.get("title") or artifact["source_ref"])
    return KB_ROOT / "teams" / team / "docs" / "inbox" / artifact["source"] / f"{date}-{slug}.md"


def _frontmatter(
    artifact: Artifact,
    dest: Destination,
    result: ClassifierResult | None,
    redactions: list[dict],
    related: list[str] | None,
) -> str:
    """Compose YAML frontmatter block for a written artifact."""
    lines = ["---"]
    lines.append(f"source: {artifact['source']}")
    lines.append(f"source_ref: {_yaml_quote(artifact['source_ref'])}")
    lines.append(f"source_date: {artifact['source_date'].date().isoformat()}")
    lines.append(f"level: {dest.tier}")
    lines.append(f"source_trust: {dest.source_trust}")
    if result is not None:
        lines.append(f"route_confidence: {result.confidence}")
        if result.reason:
            lines.append(f"route_reason: {_yaml_quote(result.reason)}")
        if result.error:
            lines.append(f"route_error: {_yaml_quote(result.error)}")
    elif dest.reason:
        lines.append(f"route_reason: {_yaml_quote(dest.reason)}")
    if title := artifact.get("title"):
        lines.append(f"title: {_yaml_quote(title)}")
    if related:
        lines.append("related:")
        for r in related:
            lines.append(f"  - {r}")
    if redactions:
        lines.append("redactions:")
        for r in redactions:
            lines.append(f"  - category: {r['category']}")
            lines.append(f"    count: {r['count']}")
    lines.append("---")
    return "\n".join(lines)


_STABLE_FM_FIELDS = ("source", "source_ref", "source_date", "level", "source_trust")

# Directories under shared/ and teams/ that hold raw artifacts we dedup. We skip
# compiled output (wiki/), engine code (skills/, lib/), and logs.
_INDEX_SKIP_PARTS = ("/wiki/", "/skills/", "/lib/", "/logs/", "/.git/")


def _fm_field(text: str, key: str) -> str | None:
    """Read a single top-level frontmatter scalar (e.g. source_ref) from a file head."""
    m = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not m:
        return None
    for line in m.group(1).splitlines():
        if line.startswith((" ", "-")) or ":" not in line:
            continue
        k, v = line.split(":", 1)
        if k.strip() == key:
            return v.strip().strip('"').strip()
    return None


def build_source_index(kb_root: Path) -> dict[tuple[str, str], list[str]]:
    """Map (source, source_ref) → list of repo-relative paths already on disk.

    Powers source_ref canonical dedup: a re-pulled artifact whose classifier slug
    drifted is redirected onto its existing file instead of spawning a duplicate.
    Only raw-artifact files (those carrying both `source` and `source_ref`
    frontmatter) under shared/ and teams/ are indexed; wiki/skills/logs excluded.
    """
    index: dict[tuple[str, str], list[str]] = {}
    for base in ("shared", "teams"):
        root = kb_root / base
        if not root.exists():
            continue
        for path in root.rglob("*.md"):
            rel = path.relative_to(kb_root).as_posix()
            if any(part in f"/{rel}" for part in _INDEX_SKIP_PARTS):
                continue
            try:
                head = path.read_text(encoding="utf-8")[:4000]
            except (OSError, UnicodeDecodeError):
                continue
            source = _fm_field(head, "source")
            source_ref = _fm_field(head, "source_ref")
            if not source or not source_ref:
                continue
            index.setdefault((source, source_ref), []).append(rel)
    return index


def _canonical_redirect(
    artifact: Artifact,
    rel_path: Path,
    tier: str,
    kb_root: Path,
    source_index: dict[tuple[str, str], list[str]],
    siblings: set[str],
) -> Path | None:
    """Return an existing canonical path to upsert into instead of `rel_path`,
    or None to keep `rel_path`.

    Redirects only when there is EXACTLY ONE existing file for this
    (source, source_ref) at the same access tier, and it isn't a sibling write
    from this same artifact. Ambiguous cases (0 or >1 matches) are left alone so
    a primary and a same-tier split are never collapsed; the backfill resolves
    pre-existing >1 duplicate groups so live dedup can engage cleanly afterward.
    """
    source = artifact.get("source")
    source_ref = str(artifact.get("source_ref") or "").strip()
    if not source or not source_ref:
        return None
    candidates = source_index.get((source, source_ref), [])
    same_tier = [
        p for p in candidates
        if p not in siblings
        and Path(p) != rel_path
        and access.tier_for_path(p, kb_root) == tier
    ]
    if len(same_tier) == 1:
        return Path(same_tier[0])
    return None


def _artifact_unchanged(existing: str, new_content: str) -> bool:
    """True when a re-pulled artifact is effectively identical to what's on
    disk: same body and same compile-relevant frontmatter fields. Ingest crons
    use overlapping lookback windows, so the same artifact is re-fetched night
    after night — but the classifier re-words volatile fields (route_reason,
    route_confidence) on every run. Rewriting in that case churns git and
    (downstream) wastes compile-delta work for zero new information."""
    fm_re = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)

    def _split(text: str) -> tuple[dict, str]:
        m = fm_re.match(text)
        if not m:
            return {}, text.strip()
        fields = {}
        for line in m.group(1).splitlines():
            if ":" in line and not line.startswith((" ", "-")):
                k, v = line.split(":", 1)
                fields[k.strip()] = v.strip()
        return fields, text[m.end():].strip()

    old_fm, old_body = _split(existing)
    new_fm, new_body = _split(new_content)
    if old_body != new_body:
        return False
    return all(old_fm.get(k) == new_fm.get(k) for k in _STABLE_FM_FIELDS)


def _write_destination(
    artifact: Artifact,
    dest: Destination,
    *,
    result: ClassifierResult | None = None,
    related: list[str] | None = None,
    dry_run: bool = False,
    source_index: dict[tuple[str, str], list[str]] | None = None,
    siblings: set[str] | None = None,
) -> Path | None:
    """Write one Destination (primary or split) for an artifact. Returns the written path.

    Idempotent on re-pulls: if the file already exists with the same body and
    stable frontmatter, it is left untouched.

    Canonical dedup: when `source_index` is supplied and this (source,
    source_ref) already has exactly one file on disk at the same tier, the write
    is redirected onto that existing file (upsert in place) instead of the
    classifier's freshly-chosen — and often slug/date-drifted — path. This is
    what stops re-pulled Linear issues and Gmail threads from accreting near-
    duplicate dated copies."""
    raw_body = dest.body_override if dest.body_override is not None else (artifact.get("body") or "")
    rules = redact.load_default_rules()
    redacted_body, redaction_log = redact.apply_exclusions(raw_body, rules)

    dest_path = Path(dest.path)
    if not dest_path.is_absolute():
        dest_path = KB_ROOT / dest_path
    try:
        rel_for_validation = dest_path.relative_to(KB_ROOT)
    except ValueError as e:
        raise access.AccessError(
            f"destination escapes KB root: {dest_path}"
        ) from e
    # Auto-correct tier to match directory (directory is ground truth for access).
    # Classifier normalization derives tier before it reaches here, but this
    # keeps legacy manifests and hand-edited decisions from drifting.
    path_tier = access.tier_for_path(rel_for_validation, KB_ROOT)
    # Canonical dedup: redirect onto an existing file for this (source,
    # source_ref) at the same tier, so a drifted slug doesn't spawn a duplicate.
    if source_index is not None:
        redirect = _canonical_redirect(
            artifact, rel_for_validation, path_tier, KB_ROOT, source_index, siblings or set()
        )
        if redirect is not None and redirect != rel_for_validation:
            print(
                f"  dedup: {artifact.get('source')}:{artifact.get('source_ref')} → "
                f"reuse {redirect.as_posix()} (classifier chose {rel_for_validation.as_posix()})",
                file=sys.stderr,
            )
            rel_for_validation = redirect
            dest_path = KB_ROOT / redirect
            path_tier = access.tier_for_path(rel_for_validation, KB_ROOT)
    # Register the final path so siblings / later artifacts in this run see it.
    if source_index is not None:
        _key = (artifact.get("source"), str(artifact.get("source_ref") or "").strip())
        if _key[1]:
            _lst = source_index.setdefault(_key, [])
            _relp = rel_for_validation.as_posix()
            if _relp not in _lst:
                _lst.append(_relp)
    if dest.tier and dest.tier.lower() != path_tier:
        print(
            f"  tier auto-corrected: {dest.tier} → {path_tier} "
            f"(directory ground truth for {rel_for_validation})",
            file=sys.stderr,
        )
        dest.tier = path_tier
    access.validate_destination(
        rel_for_validation,
        dest.tier,
        kb_root=KB_ROOT,
        require_local_write=not dry_run,
    )

    frontmatter = _frontmatter(artifact, dest, result, redaction_log, related)
    content = f"{frontmatter}\n\n{redacted_body.strip()}\n"

    if dry_run:
        return dest_path
    if dest_path.exists():
        try:
            if _artifact_unchanged(dest_path.read_text(), content):
                return dest_path
        except Exception:
            pass  # unreadable existing file — fall through and rewrite
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text(content)
    return dest_path


def _inbox_destination(artifact: Artifact, team: str) -> Destination:
    """Fallback destination when the classifier is disabled or errors out."""
    path = _inbox_path(artifact, team).relative_to(KB_ROOT)
    return Destination(
        path=str(path),
        tier=_tier_for_team(team),
        source_trust=artifact.get("source_trust", "reported"),
        reason="inbox fallback (no classifier)",
    )


def _related_for(primary_path: str, splits: list[Destination], index: int) -> list[str]:
    """For the file at `index` (0 = primary, 1+ = splits), list every other file's path."""
    all_paths = [primary_path] + [s.path for s in splits]
    return [p for i, p in enumerate(all_paths) if i != index]


def _run_fetcher(source: str, cfg: dict, ctx: FetchContext, since: dt.datetime) -> list[Artifact]:
    """Import + call one fetcher. Errors are logged, not raised — one broken source
    should not stop the whole run."""
    module_path = FETCHERS.get(source)
    if not module_path:
        print(f"  [{source}] unknown source — no fetcher registered, skipping", file=sys.stderr)
        return []
    try:
        mod = importlib.import_module(module_path)
    except Exception as e:
        print(f"  [{source}] import failed: {e}", file=sys.stderr)
        return []
    try:
        return list(mod.fetch(since=since, config=cfg, ctx=ctx))
    except Exception as e:
        print(f"  [{source}] fetch failed: {e}", file=sys.stderr)
        if ctx.interactive:
            traceback.print_exc()
        return []


def _route_artifact(
    artifact: Artifact,
    team: str,
    cls_ctx: ClassifierContext | None,
) -> ClassifierResult:
    """Classify an artifact, or return an inbox-fallback result if the classifier is off."""
    if cls_ctx is None:
        return ClassifierResult(
            primary=_inbox_destination(artifact, team),
            confidence="low",
            reason="classifier disabled",
        )
    return classify(artifact, cls_ctx, team=team)


def _emit_artifact(
    artifact: Artifact,
    result: ClassifierResult,
    *,
    dry_run: bool,
    source_index: dict[tuple[str, str], list[str]] | None = None,
) -> list[Path]:
    """Write primary + all splits for one classified artifact. Returns the paths written."""
    if result.skip:
        return []
    all_dests = [result.primary] + result.splits
    written: list[Path] = []
    # Sibling paths for this artifact — excluded from dedup so a primary and a
    # same-tier split are never redirected onto each other.
    siblings = {
        str((Path(d.path) if Path(d.path).is_absolute()
             else Path(d.path)).as_posix())
        for d in all_dests if d.path
    }
    restricted_splits = [
        s for s in result.splits
        if access.is_restricted_tier(s.tier) and s.tier != result.primary.tier
    ]
    for i, dest in enumerate(all_dests):
        if i == 0 and restricted_splits and dest.body_override is None:
            print(
                f"  write deferred for {dest.path}: mixed-tier route requires "
                "a sanitized primary body before writing to a broader tier",
                file=sys.stderr,
            )
            continue
        related = _related_for(result.primary.path, result.splits, i)
        try:
            path = _write_destination(
                artifact,
                dest,
                result=result,
                related=related or None,
                dry_run=dry_run,
                source_index=source_index,
                siblings=siblings,
            )
            if path:
                written.append(path)
        except Exception as e:
            print(f"  write failed for {dest.path}: {e}", file=sys.stderr)
    return written


def _serialize_artifact(artifact: Artifact) -> dict:
    out = dict(artifact)
    if isinstance(out.get("source_date"), dt.datetime):
        out["source_date"] = out["source_date"].isoformat()
    return out


# ---------------------------------------------------------------------------
# Evidence capsules — generated best-effort at ingest to pre-warm the compile
# cache (state/capsules/, keyed on the source hash). Compile regenerates lazily
# on any miss, so a failure here is harmless: "if ingest messes it up, compile
# redoes it." Disable with EKB_CAPSULE_AT_INGEST=0; cap spend with
# EKB_CAPSULE_BUDGET_USD (default $5/run).
# ---------------------------------------------------------------------------
def _capsule_runtime():
    """Return (capsule_module, meter) or (None, None) when disabled/unavailable."""
    if os.environ.get("EKB_CAPSULE_AT_INGEST", "1").lower() in ("0", "false", "no"):
        return None, None
    try:
        scripts_dir = str((KB_ROOT / "scripts").resolve())
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import capsule as _capsule
        import compile_llm
    except Exception as e:
        print(f"  [capsule] disabled — import failed: {e}", file=sys.stderr)
        return None, None
    try:
        budget = float(os.environ.get("EKB_CAPSULE_BUDGET_USD", "5") or 5)
    except ValueError:
        budget = 5.0
    return _capsule, compile_llm.CostMeter(budget_usd=budget, label="ingest-capsules")


def _warm_capsules(written, capsule_mod, meter, state) -> None:
    """Generate + cache a capsule for each freshly written compile-input file.
    Best-effort — never raises into ingest. ``state['stopped']`` latches once the
    budget is hit so the rest of the run skips straight to compile-time warming."""
    if not capsule_mod or state.get("stopped"):
        return
    from compile_llm import BudgetExceeded
    for p in written:
        try:
            rel = str(Path(p).relative_to(KB_ROOT))
            entry = capsule_mod.source_entry(rel, Path(p).read_text(encoding="utf-8", errors="replace"))
            if entry.get("source_trust") == "opinion":
                continue  # compile skips opinion sources — no capsule needed
            capsule_mod.capsule(entry, meter)
        except BudgetExceeded:
            print("  [capsule] ingest budget reached — compile will warm the rest",
                  file=sys.stderr)
            state["stopped"] = True
            return
        except Exception as e:
            print(f"  [capsule] skipped {p}: {e}", file=sys.stderr)


def _deserialize_artifact(d: dict) -> Artifact:
    out = dict(d)
    if isinstance(out.get("source_date"), str):
        parsed = dt.datetime.fromisoformat(out["source_date"])
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        out["source_date"] = parsed
    return out


def _result_from_dict(d: dict) -> ClassifierResult:
    def _dest(dd: dict) -> Destination:
        path = dd["path"]
        tier = access.tier_for_path(path, KB_ROOT) if path else dd.get("tier", "general")
        return Destination(
            path=path,
            tier=tier,
            source_trust=dd["source_trust"],
            body_override=dd.get("body_override"),
            reason=dd.get("reason", ""),
        )
    return ClassifierResult(
        primary=_dest(d["primary"]),
        splits=[_dest(s) for s in d.get("splits", [])],
        skip=d.get("skip"),
        confidence=d.get("confidence", "high"),
        reason=d.get("reason", ""),
        error=d.get("error"),
    )


def _save_manifest(path: str, artifact: Artifact, result: ClassifierResult) -> None:
    line = json.dumps({"artifact": _serialize_artifact(artifact), "result": asdict(result)})
    with open(path, "a") as fh:
        fh.write(line + "\n")


def _load_manifest(path: str) -> list[tuple[Artifact, ClassifierResult]]:
    decisions = []
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            artifact = _deserialize_artifact(d["artifact"])
            result = _result_from_dict(d["result"])
            decisions.append((artifact, result))
    return decisions


def run_ingest(
    *,
    sources_filter: list[str] | None = None,
    since_override: str | None = None,
    dry_run: bool = False,
    interactive: bool = False,
    classify_enabled: bool = True,
    model: str | None = None,
    save_manifest: str | None = None,
    from_manifest: str | None = None,
) -> dict:
    """Main entry point. Returns a summary dict for logging/reporting."""
    _load_env()

    # Built once per run: lets writes redirect re-pulled artifacts onto their
    # existing canonical file instead of spawning slug/date-drifted duplicates.
    source_index = build_source_index(KB_ROOT)

    # --from-manifest: skip fetching + classifying; replay saved decisions
    if from_manifest:
        cfg = yaml.safe_load(SOURCES_YAML.read_text()) if SOURCES_YAML.exists() else {}
        person_id = cfg.get("person_id") or os.environ.get("PERSON_ID", "unknown")
        team = cfg.get("team") or os.environ.get("KB_TEAM", "sales")
        decisions = _load_manifest(from_manifest)
        print(
            f"=== Ingest (from manifest) — person={person_id} team={team} "
            f"decisions={len(decisions)} dry_run={dry_run} ==="
        )
        n_written = n_skipped = n_errors = n_splits = 0
        for art, result in decisions:
            if result.error:
                n_errors += 1
                print(f"  [warn] {art.get('source_ref')} classifier error: {result.error}")
            if result.skip:
                n_skipped += 1
                print(f"  [skip] {art.get('source_ref')}: {result.skip}")
                continue
            written = _emit_artifact(art, result, dry_run=dry_run, source_index=source_index)
            if written:
                n_written += 1
                n_splits += max(0, len(written) - 1)
            if interactive or dry_run:
                print(
                    f"  {art.get('source_ref')} → {result.primary.path} "
                    f"(tier={result.primary.tier} trust={result.primary.source_trust} "
                    f"conf={result.confidence})"
                )
                for s in result.splits:
                    print(f"    split → {s.path} (tier={s.tier})")
        summary = {
            "person_id": person_id, "team": team,
            "sources": {"manifest": {
                "fetched": len(decisions), "written": n_written,
                "splits": n_splits, "skipped": n_skipped, "errors": n_errors,
            }},
            "total_artifacts": len(decisions), "total_written": n_written,
            "total_skipped": n_skipped, "total_errors": n_errors,
        }
        _append_log(team, summary)
        print(
            f"\n=== Ingest complete — {n_written}/{len(decisions)} written, "
            f"{n_skipped} skipped, {n_errors} errors ==="
        )
        return summary

    if not SOURCES_YAML.exists():
        raise SystemExit(
            f"No sources.yaml found at {SOURCES_YAML}. Run `./kb onboard` or copy "
            f"sources.yaml.example → sources.yaml and edit."
        )
    cfg = yaml.safe_load(SOURCES_YAML.read_text()) or {}
    person_id = cfg.get("person_id") or os.environ.get("PERSON_ID", "unknown")
    team = cfg.get("team") or os.environ.get("KB_TEAM", "sales")
    ctx = FetchContext(person_id=person_id, team=team, kb_root=KB_ROOT, interactive=interactive)

    enabled = [
        (name, sub) for name, sub in (cfg.get("sources") or {}).items()
        if sub.get("enabled") and (not sources_filter or name in sources_filter)
    ]
    if not enabled:
        print(f"No sources enabled in {SOURCES_YAML} (filter={sources_filter}).")
        return {"sources": 0, "artifacts": 0, "written": 0}

    cls_ctx: ClassifierContext | None = None
    if classify_enabled:
        cls_ctx = build_context(KB_ROOT, model=model)
        print(
            f"=== Ingest starting — person={person_id} team={team} sources={len(enabled)} "
            f"classifier={cls_ctx.model} ==="
        )
    else:
        print(
            f"=== Ingest starting — person={person_id} team={team} sources={len(enabled)} "
            f"classifier=DISABLED (inbox-only) ==="
        )

    if save_manifest:
        # Truncate/create the manifest file at the start of the run
        open(save_manifest, "w").close()

    summary = {
        "person_id": person_id, "team": team, "sources": {},
        "total_artifacts": 0, "total_written": 0, "total_skipped": 0, "total_errors": 0,
    }

    # Pre-warm the compile capsule cache as we write (best-effort; compile
    # self-heals any miss). Off in dry-run.
    cap_mod, cap_meter = (None, None) if dry_run else _capsule_runtime()
    cap_state: dict = {}

    for source, source_cfg in enabled:
        since_str = since_override or source_cfg.get("since") or "7d"
        since = _parse_since(since_str)
        print(f"\n[{source}] since {since.date().isoformat()} ...")
        artifacts = _run_fetcher(source, source_cfg, ctx, since)
        n_written = 0
        n_skipped = 0
        n_errors = 0
        n_splits = 0
        for art in artifacts:
            result = _route_artifact(art, team, cls_ctx)
            if save_manifest:
                _save_manifest(save_manifest, art, result)
            if result.error:
                n_errors += 1
                print(f"  [warn] {art.get('source_ref')} classifier error: {result.error}")
            if result.skip:
                n_skipped += 1
                print(f"  [skip] {art.get('source_ref')}: {result.skip}")
                continue
            written = _emit_artifact(art, result, dry_run=dry_run, source_index=source_index)
            if written:
                n_written += 1
                n_splits += max(0, len(written) - 1)
                if not dry_run:
                    _warm_capsules(written, cap_mod, cap_meter, cap_state)
            if interactive or dry_run:
                print(
                    f"  {art.get('source_ref')} → {result.primary.path} "
                    f"(tier={result.primary.tier} trust={result.primary.source_trust} "
                    f"conf={result.confidence})"
                )
                for s in result.splits:
                    print(f"    split → {s.path} (tier={s.tier})")
        print(
            f"[{source}] fetched={len(artifacts)} written={n_written} "
            f"splits={n_splits} skipped={n_skipped} errors={n_errors}"
        )
        summary["sources"][source] = {
            "since": since_str,
            "fetched": len(artifacts),
            "written": n_written,
            "splits": n_splits,
            "skipped": n_skipped,
            "errors": n_errors,
        }
        summary["total_artifacts"] += len(artifacts)
        summary["total_written"] += n_written
        summary["total_skipped"] += n_skipped
        summary["total_errors"] += n_errors

    _append_log(team, summary)
    print(
        f"\n=== Ingest complete — {summary['total_written']}/{summary['total_artifacts']} written, "
        f"{summary['total_skipped']} skipped, {summary['total_errors']} classifier errors ==="
    )
    return summary


def _append_log(team: str, summary: dict) -> None:
    log_dir = KB_ROOT / "teams" / team / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "ingest.log"
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    for src, info in summary["sources"].items():
        line = f"{ts}  {src}  fetched={info['fetched']}  written={info['written']}  since={info.get('since', 'manifest')}\n"
        with log_file.open("a") as f:
            f.write(line)


def _parse_args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cron", action="store_true", help="Cron mode — terse output, no per-artifact prints")
    ap.add_argument("--source", action="append", default=None, help="Limit to this source (repeatable)")
    ap.add_argument("--since", default=None, help="Override lookback for all sources (e.g. 24h, 7d, 2026-04-10)")
    ap.add_argument("--dry-run", action="store_true", help="Fetch + classify but don't write files")
    ap.add_argument("--no-classify", action="store_true", help="Skip the classifier; use the team inbox fallback for every artifact")
    ap.add_argument("--model", default=None, help="Override classifier model (default: EKB_CLASSIFIER_MODEL or claude-haiku-4-5)")
    ap.add_argument("--save-manifest", default=None, metavar="PATH", help="Save classifier decisions to a JSONL file (use with --dry-run)")
    ap.add_argument("--from-manifest", default=None, metavar="PATH", help="Replay decisions from a saved manifest; skip fetching and classifying")
    ap.add_argument("--add", nargs="+", default=None, metavar="PATH",
                    help="Add in-hand document(s) (md/txt; '-' for stdin) through "
                         "the standard classify→redact→write path. The code path "
                         "behind /kb-add.")
    ap.add_argument("--add-source", default="authored",
                    choices=["authored", "pdf-extract", "external-research"],
                    help="Provenance for --add docs (default: authored)")
    ap.add_argument("--add-title", default=None, help="Title override for --add docs")
    ap.add_argument("--add-trust", default=None,
                    choices=["authoritative", "corroborated", "reported", "opinion"],
                    help="source_trust hint for --add docs (default by source)")
    return ap.parse_args()


# ---------------------------------------------------------------------------
# --add: in-hand documents (partner PDFs converted to md/txt, pasted notes,
# authored docs). Same machinery as fetched sources — classifier routing,
# redaction, provenance frontmatter, idempotent writes — instead of an agent
# following a checklist by hand. This is the code path behind /kb-add.
# ---------------------------------------------------------------------------
def add_documents(
    paths: list[str],
    *,
    source: str = "authored",
    title: str | None = None,
    trust: str | None = None,
    dry_run: bool = False,
    classify_enabled: bool = True,
    model: str | None = None,
) -> dict:
    _load_env()
    cfg = yaml.safe_load(SOURCES_YAML.read_text()) if SOURCES_YAML.exists() else {}
    cfg = cfg or {}
    team = cfg.get("team") or os.environ.get("KB_TEAM", "sales")

    default_trust = {"authored": "authoritative", "external-research": "authoritative",
                     "pdf-extract": "reported"}.get(source, "reported")

    artifacts: list[Artifact] = []
    for p in paths:
        if p == "-":
            body = sys.stdin.read()
            name = title or "stdin-note"
        else:
            fp = Path(p)
            if not fp.exists():
                print(f"  [add] {p}: not found — skipping", file=sys.stderr)
                continue
            body = fp.read_text(encoding="utf-8", errors="replace")
            name = title or fp.stem.replace("_", " ").replace("-", " ")
        if not body.strip():
            print(f"  [add] {p}: empty — skipping", file=sys.stderr)
            continue
        artifacts.append({
            "source": source,
            "source_ref": p if p != "-" else (title or "pasted content"),
            "source_date": dt.datetime.now(dt.timezone.utc),
            "title": name,
            "body": body,
            "source_trust": trust or default_trust,
            "metadata": {},
        })

    if not artifacts:
        print("Nothing to add.")
        return {"total_artifacts": 0, "total_written": 0}

    cls_ctx: ClassifierContext | None = None
    if classify_enabled:
        cls_ctx = build_context(KB_ROOT, model=model)
    print(f"=== Add — team={team} docs={len(artifacts)} "
          f"classifier={cls_ctx.model if cls_ctx else 'DISABLED (inbox)'} "
          f"dry_run={dry_run} ===")

    source_index = build_source_index(KB_ROOT)
    n_written = n_skipped = 0
    for art in artifacts:
        result = _route_artifact(art, team, cls_ctx)
        if result.skip:
            n_skipped += 1
            print(f"  [skip] {art['source_ref']}: {result.skip}")
            continue
        written = _emit_artifact(art, result, dry_run=dry_run, source_index=source_index)
        if written:
            n_written += 1
        print(f"  {art['source_ref']} → {result.primary.path} "
              f"(tier={result.primary.tier} trust={result.primary.source_trust} "
              f"conf={result.confidence})")
        for s in result.splits:
            print(f"    split → {s.path} (tier={s.tier})")

    print(f"=== Add complete — {n_written} written, {n_skipped} skipped ===")
    return {"total_artifacts": len(artifacts), "total_written": n_written,
            "total_skipped": n_skipped}


def main():
    args = _parse_args()
    if args.add:
        add_documents(
            args.add,
            source=args.add_source,
            title=args.add_title,
            trust=args.add_trust,
            dry_run=args.dry_run,
            classify_enabled=not args.no_classify,
            model=args.model,
        )
        return
    run_ingest(
        sources_filter=args.source,
        since_override=args.since,
        dry_run=args.dry_run,
        interactive=not args.cron,
        classify_enabled=not args.no_classify,
        model=args.model,
        save_manifest=args.save_manifest,
        from_manifest=args.from_manifest,
    )


if __name__ == "__main__":
    main()
