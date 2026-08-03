#!/usr/bin/env python3
"""Haiku-backed content classification — verifies each source file is in the
correct access tier. Complements scripts/lint_placement.py (keyword/regex
lint) by catching semantic misplacement that substring matching cannot.

Scans canonical source files under shared/ and available teams/ dirs,
excluding generated output, config, scripts, and repo plumbing. For each file
it sends up to 4KB to the
lint-role model and compares the returned tier against the directory-derived
tier; disagreements are flagged.

Modes:
  (no flag)           — only files changed in last 24h (git log window)
  --full              — every source file
  --since "3 days ago" — custom git log window

Output:
  Appends a "## Content classification flags" section to
  wiki/placement-lint.md (creates or extends — never clobbers the sections
  emitted by lint_placement.py). Classification results are cached by full
  file hash + tier + model + prompt fingerprint in state/lint-classify-cache.json
  so unchanged files do not pay repeated model calls.

Graceful-fail: if no lint-role model is available, prints a warning and
exits 0 so cron doesn't choke on a key rotation or local dev box.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(KB_ROOT))
sys.path.insert(0, str(SCRIPT_DIR))

from lib import access
from lib import sources as source_space
import wiki_warnings

LINT_OUT = KB_ROOT / "wiki" / "placement-lint.md"
CACHE_PATH = KB_ROOT / "state" / "lint-classify-cache.json"
CACHE_VERSION = 1

MAX_CONTENT_BYTES = 4096

# Directories we never classify (generated output, infra, configs).
SKIP_PARTS = {
    ".git",
    "node_modules",
    "__pycache__",
    "wiki",            # generated
    "scripts",
    "lib",
    "cron",
    "logs",
    "skills",
    "config",
    "docs/inbox",      # raw pre-classified drops (ingest handles them)
}

# Filenames that are rule definitions or already-generated lint artifacts.
SKIP_FILENAMES = {
    "exclude.md",
    "exclusions.md",
    "placement-lint-ignore.md",
    "placement-lint.md",
    "information.md",  # descriptor, not content
    "CONTEXT.md",      # generated roll-up
    "README.md",
}

SKIP_GLOBS = [
    "*.yaml",
    "*.yml",
    "*.json",
    ".env*",
    "*.log",
]

TIER_CHOICES = set(t for t in access.access_levels(KB_ROOT) if t != "ai")

CLASSIFY_PROMPT = """You are a document classifier for a company knowledge base. Classify this document into the correct access tier.

Tiers:
- general: Products, partners, sales pipeline, marketing, competitive intel, public-safe company info, jurisdiction research, routine legal/regulatory analysis, compliance procedures, KYB/KYC/AML process docs, partner-safe due diligence
- finance: Internal organization label for private CFO material such as Etherfuse runway/cash/burn, treasury positions, private financial models, valuation/cap table/fundraising terms, Etherfuse fundraising/M&A legal strategy, personnel/HR counsel. Product/market legal opinions are general-tier, not finance.
- executive: User-facing private access tier and internal organization label for board materials, strategic/investor relations, personnel decisions, CEO-only context, Etherfuse M&A/acquisition/company-sale discussions, private executive conversations
- tech: Engineering architecture, infrastructure, code documentation
- marketing: Brand guidelines, content strategy, social campaigns, scout reports

The document is currently in: {current_tier} (directory: {rel_path})

Document content:
{content}

Respond with ONLY the tier name (general/finance/executive/tech/marketing). If the current tier is correct, respond with that tier."""

CLASSIFY_SYSTEM_PROMPT = (
    "You classify documents for access-tier gating. "
    "You always respond with exactly one tier name, no prose."
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _classifier_fingerprint() -> str:
    payload = json.dumps({
        "cache_version": CACHE_VERSION,
        "max_content_bytes": MAX_CONTENT_BYTES,
        "prompt": CLASSIFY_PROMPT,
        "system": CLASSIFY_SYSTEM_PROMPT,
        "tiers": sorted(TIER_CHOICES),
    }, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _load_cache(path: Path = CACHE_PATH) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    except json.JSONDecodeError:
        backup = path.with_suffix(".corrupt.json")
        try:
            path.rename(backup)
        except OSError:
            pass
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    entries = raw.get("entries")
    if not isinstance(entries, dict):
        entries = {}
    return {
        "version": CACHE_VERSION,
        "updated_at": raw.get("updated_at"),
        "entries": entries,
    }


def _save_cache(cache: dict, path: Path = CACHE_PATH) -> None:
    cache["version"] = CACHE_VERSION
    cache["updated_at"] = _now_iso()
    cache.setdefault("entries", {})
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _file_digest_and_sample(path: Path) -> tuple[str, str]:
    digest = hashlib.sha256()
    sample = bytearray()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            if len(sample) < MAX_CONTENT_BYTES:
                sample.extend(chunk[:MAX_CONTENT_BYTES - len(sample)])
    return digest.hexdigest(), bytes(sample).decode("utf-8", errors="replace")


def _cached_recommendation(
    cache: dict,
    rel_path: str,
    *,
    file_sha256: str,
    current_tier: str,
    model: str,
    prompt_sha256: str,
) -> str | None:
    entry = (cache.get("entries") or {}).get(rel_path)
    if not isinstance(entry, dict):
        return None
    if entry.get("file_sha256") != file_sha256:
        return None
    if entry.get("current_tier") != current_tier:
        return None
    if entry.get("model") != model:
        return None
    if entry.get("prompt_sha256") != prompt_sha256:
        return None
    recommended = str(entry.get("recommended") or "").lower()
    return recommended if recommended in TIER_CHOICES else None


def _store_recommendation(
    cache: dict,
    rel_path: str,
    *,
    file_sha256: str,
    current_tier: str,
    model: str,
    prompt_sha256: str,
    recommended: str,
) -> None:
    cache.setdefault("entries", {})[rel_path] = {
        "file_sha256": file_sha256,
        "current_tier": current_tier,
        "model": model,
        "prompt_sha256": prompt_sha256,
        "recommended": recommended,
        "classified_at": _now_iso(),
    }


def _level_for_path(rel_path: str) -> str:
    return access.tier_for_path(rel_path, KB_ROOT)


def _is_skipped(rel_path: str, abs_path: Path) -> bool:
    parts = set(Path(rel_path).parts)
    if parts & SKIP_PARTS:
        return False  # SKIP_PARTS handled below more precisely
    # Skip if any path component matches a skip dir.
    for part in Path(rel_path).parts:
        if part in SKIP_PARTS:
            return True
    if abs_path.name in SKIP_FILENAMES:
        return True
    for pat in SKIP_GLOBS:
        if fnmatch.fnmatch(abs_path.name, pat):
            return True
    if "docs/inbox" in rel_path.replace("\\", "/"):
        return True
    try:
        if abs_path.stat().st_size < 100:
            return True
    except OSError:
        return True
    return False


def _git_changed_md(repo_dir: Path, since: str) -> list[str]:
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_dir),
             "log", f"--since={since}", "--name-only", "--pretty=format:",
             "--", "*.md"],
            capture_output=True, text=True, check=True,
        ).stdout
    except subprocess.CalledProcessError:
        return []
    seen = set()
    for line in out.splitlines():
        line = line.strip()
        if line and line.endswith(".md"):
            seen.add(line)
    return sorted(seen)


def _walk_all_sources() -> list[str]:
    return sorted(p.relative_to(KB_ROOT).as_posix()
                  for p in source_space.iter_source_files(KB_ROOT))


def collect_files(full_scan: bool, since: str) -> list[tuple[str, Path]]:
    if full_scan:
        rels = _walk_all_sources()
    else:
        rels = []
        for repo_dir, label in access.local_repo_paths(KB_ROOT):
            changed = _git_changed_md(repo_dir, since)
            if label == "main":
                rels.extend(changed)
            else:
                prefix = repo_dir.relative_to(KB_ROOT).as_posix()
                rels.extend(f"{prefix}/{r}" for r in changed)

    seen = set()
    out: list[tuple[str, Path]] = []
    for rel in rels:
        if rel in seen:
            continue
        seen.add(rel)
        if not source_space.is_source_path(rel, KB_ROOT):
            continue
        abs_path = KB_ROOT / rel
        if not abs_path.is_file():
            continue
        if _is_skipped(rel, abs_path):
            continue
        out.append((rel, abs_path))
    return out


def _classify_one(
    client, model, rel_path: str, current_tier: str, content: str
) -> str | None:
    """Return the lowercase tier reply, or None on failure."""
    from model_router import chat as router_chat  # type: ignore

    prompt = CLASSIFY_PROMPT.format(
        current_tier=current_tier, rel_path=rel_path, content=content
    )
    try:
        reply = router_chat(
            client, model,
            [
                {
                    "role": "system",
                    "content": CLASSIFY_SYSTEM_PROMPT,
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=16,
            temperature=0.0,
            cache_system=True,
        )
    except Exception as e:
        print(f"[lint_classify] model error on {rel_path}: {e}", file=sys.stderr)
        return None
    cleaned = re.sub(r"[^a-z]", "", (reply or "").strip().lower())
    if cleaned in TIER_CHOICES:
        return cleaned
    return None


# ---------------------------------------------------------------------------
# Report rendering — APPEND to wiki/placement-lint.md under a dedicated section
# ---------------------------------------------------------------------------
SECTION_HEADER = "## Content classification flags"


def _render_section(flags: list[dict], generated_iso: str, window: str) -> str:
    lines = [
        SECTION_HEADER,
        "",
        f"_Generated {generated_iso} · window: {window} · {len(flags)} flag(s)_",
        "",
    ]
    if not flags:
        lines.append("**Clean — classifier agreed with every directory tier.**")
        lines.append("")
        return "\n".join(lines)
    for f in flags:
        lines.append(f"### `{f['path']}`")
        lines.append(f"- Current tier (from directory): `{f['current']}`")
        lines.append(f"- Recommended tier (from classifier): `{f['recommended']}`")
        lines.append("- Action: move the file to the matching tier directory, or confirm the current placement and ack in `config/placement-lint-ignore.md`.")
        lines.append("")
    return "\n".join(lines)


def _splice_section(existing: str, section: str) -> str:
    """Replace or append the ## Content classification flags block."""
    if SECTION_HEADER not in existing:
        sep = "" if existing.endswith("\n") else "\n"
        return existing + sep + "\n" + section.rstrip() + "\n"
    # Strip prior occurrence (from header up to next top-level ## or EOF).
    pattern = re.compile(
        rf"{re.escape(SECTION_HEADER)}[\s\S]*?(?=\n## |\Z)",
        re.MULTILINE,
    )
    stripped = pattern.sub("", existing).rstrip() + "\n"
    return stripped + "\n" + section.rstrip() + "\n"


def _warnings_from_flags(flags: list[dict]) -> list[dict]:
    warnings: list[dict] = []
    for flag in flags:
        current = str(flag.get("current") or "")
        recommended = str(flag.get("recommended") or "")
        path = str(flag.get("path") or "")
        warnings.append(wiki_warnings.make_warning(
            path=path,
            kind="classification_mismatch",
            source="lint_classify",
            anchor=f"{current}->{recommended}",
            message=(
                f"Classifier recommends `{recommended}` for `{path}`, "
                f"but the directory tier is `{current}`"
            ),
            heal_strategy="placement",
            data={
                "current": current,
                "recommended": recommended,
            },
        ))
    return warnings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true",
                        help="Scan all source files (not just the git window).")
    parser.add_argument("--since", default="24 hours ago",
                        help='Git log --since value (default: "24 hours ago").')
    parser.add_argument("--no-cache", action="store_true",
                        help="Ignore and do not update the classification result cache.")
    args = parser.parse_args()

    try:
        from model_router import get_client_and_model_safe  # type: ignore
    except ImportError as e:
        print(f"[lint_classify] model_router unavailable: {e}", file=sys.stderr)
        return 0

    client, model = get_client_and_model_safe("lint")
    if client is None:
        print("[lint_classify] no lint-role model available — skipping (exit 0)",
              file=sys.stderr)
        return 0

    files = collect_files(full_scan=args.full, since=args.since)
    cache = None if args.no_cache else _load_cache()
    prompt_sha256 = _classifier_fingerprint()
    if not files:
        print("[lint_classify] nothing to scan — writing clean section")
        flags: list[dict] = []
        scanned_paths: set[str] = set()
    else:
        flags = []
        scanned = 0
        cache_hits = 0
        model_calls = 0
        cache_updated = False
        scanned_paths = set()
        for rel, abs_path in files:
            try:
                file_sha256, content = _file_digest_and_sample(abs_path)
            except Exception:
                continue
            if len(content.strip()) < 40:
                continue
            current = _level_for_path(rel)
            scanned += 1
            scanned_paths.add(rel)
            recommended = None
            if cache is not None:
                recommended = _cached_recommendation(
                    cache,
                    rel,
                    file_sha256=file_sha256,
                    current_tier=current,
                    model=model,
                    prompt_sha256=prompt_sha256,
                )
                if recommended:
                    cache_hits += 1
            if recommended is None:
                model_calls += 1
                recommended = _classify_one(client, model, rel, current, content)
                if recommended is not None and cache is not None:
                    _store_recommendation(
                        cache,
                        rel,
                        file_sha256=file_sha256,
                        current_tier=current,
                        model=model,
                        prompt_sha256=prompt_sha256,
                        recommended=recommended,
                    )
                    cache_updated = True
            if recommended is None:
                continue
            if recommended != current:
                flags.append({
                    "path": rel,
                    "current": current,
                    "recommended": recommended,
                })
        if args.full and cache is not None:
            entries = cache.setdefault("entries", {})
            stale = sorted(set(entries) - scanned_paths)
            for rel in stale:
                entries.pop(rel, None)
            if stale:
                cache_updated = True
        if cache is not None and cache_updated:
            _save_cache(cache)
        print(f"[lint_classify] Scanned {scanned} files, {len(flags)} flags",
              file=sys.stderr)
        if not args.no_cache:
            print(
                f"[lint_classify] Cache hits={cache_hits}, model calls={model_calls}",
                file=sys.stderr,
            )

    generated_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    window = "full scan" if args.full else args.since
    section = _render_section(flags, generated_iso, window)

    LINT_OUT.parent.mkdir(parents=True, exist_ok=True)
    if LINT_OUT.exists():
        existing = LINT_OUT.read_text(encoding="utf-8")
    else:
        existing = (
            "---\n"
            f"generated: {generated_iso}\n"
            "window: classification-only\n"
            "---\n\n# Placement Lint Report\n\n"
        )
    LINT_OUT.write_text(_splice_section(existing, section), encoding="utf-8")
    wiki_warnings.replace_source_warnings(
        "lint_classify",
        _warnings_from_flags(flags),
        scope_paths=scanned_paths,
    )
    print(f"[lint_classify] wrote section to {LINT_OUT.relative_to(KB_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
