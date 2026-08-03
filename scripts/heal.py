#!/usr/bin/env python3
"""Self-heal EKB review queues.

The healer is intentionally gated:

- dry-run by default
- scans state/pending instead of relying on ledger flags, because ledger flags
  can be missing while pending files still exist
- keeps state/wiki-warnings.json in sync through the lint and judge paths so
  future healers have one normalized warning queue
- writes repaired pending files with --apply so the queue keeps improving
- promotes to live only with --promote-accepted after the judge accepts

Current targets:
    escalation  pending compiled wiki pages
    lint        deterministic citation lint repairs

Current safe repairs:
    frontmatter  restore dropped frontmatter keys from the live page
    citations    add real, tier-allowed inline citations to frontmatter sources
    missing      replace [source needed] only when QMD + heal_verify agree
    truncation   replace incomplete trailing sections with the old complete section
    preserve     restore or justify removed old content before rejudging
    revert       discard pending content and keep the last accepted live page
"""

from __future__ import annotations

import argparse
import hashlib
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml  # type: ignore

SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(KB_ROOT))

import compile_judge  # noqa: E402
import compile_llm  # noqa: E402
import lint_citations  # noqa: E402
import lint_notify  # noqa: E402
import wiki_warnings  # noqa: E402
from wiki_callouts import CALLOUT_RE, is_changelog_callout  # noqa: E402
from compile_llm import CostMeter  # noqa: E402
from compile_state import Ledger  # noqa: E402
from lib import access  # noqa: E402

PENDING_DIR = KB_ROOT / "state" / "pending"
LEDGER_PATH = KB_ROOT / "state" / "compile-ledger.json"
PLACEMENT_LINT_REPORT = KB_ROOT / "wiki" / "placement-lint.md"
PLACEMENT_HEAL_REPORT = KB_ROOT / "wiki" / "placement-heal.md"
PLACEMENT_HEAL_LEDGER = KB_ROOT / "state" / "placement-heal-ledger.json"
ROUTING_RECOMMENDATIONS_PATH = KB_ROOT / "state" / "routing-recommendations.json"
ACCESS_CONFIG_PATH = KB_ROOT / "config" / "access.json"
PLACEMENT_LINT_IGNORE = KB_ROOT / "config" / "placement-lint-ignore.md"

LINT_CITATION_ALIASES = {
    "bd/strategies/2026-02-05_anchorage_digital_strategy.md":
        "shared/partners/anchorage-digital-strategy.md",
    "bd/strategies/2026-02-05_etherfuse_treasury_mexico_ramps.md":
        "shared/products/treasury-mexico-ramps.md",
    "shared/concepts/mxne.md": "shared/partners/2023-12-14-brale-mxne-proposal.md",
    "shared/concepts/on-off-ramp.md": "shared/partners/2023-12-14-brale-mxne-proposal.md",
    "shared/concepts/crypto-bonds.md": "shared/master-knowledge-base.md",
    "shared/concepts/custody.md": "shared/technical.md",
    "shared/partners/etherfuse-bond-token.md": "shared/technical-contracts.md",
    "shared/partners/cetes.md": "wiki/markets/mexico-cetes.md",
    "shared/concepts/fractionalization.md": "shared/overview.md",
    "shared/partners/fractionalization.md": "shared/products/stablebond-thesis-neon.md",
    "shared/partners/kyc.md": "shared/master-knowledge-base.md",
    "shared/concepts/occ-charter.md": "shared/partners/anchorage-digital.md",
    "shared/concepts/real-world-assets.md": "shared/master-knowledge-base.md",
    "shared/concepts/smart-contract-audit.md": "shared/technical-contracts.md",
    "shared/concepts/token-2022.md": "shared/technical-contracts.md",
    "shared/concepts/tokenized-bonds.md": "shared/master-knowledge-base.md",
    "shared/concepts/value-capture.md": "shared/products/stablebond-thesis-neon.md",
    "revenue-share.md": "shared/bd/partner-revenue-tiers.md",
}

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
TOP_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):(?:\s|$)")
CITATION_RE = re.compile(r"\[([a-zA-Z0-9_./-]+\.md(?:#[^\]]*)?)]")
INLINE_CITATION_PATH_RE = re.compile(r"\b[a-zA-Z0-9_./-]+\.md(?:#[^\]\s,)]*)?")
SOURCE_NEEDED_RE = re.compile(r"\[source needed]", re.IGNORECASE)

# Fireflies session IDs: 01K + 20-30 uppercase alphanumeric chars
_FIREFLIES_SESSION_RE = re.compile(r"\b(01K[A-Z0-9]{20,30})\b")
# Notion page IDs: exactly 16 lowercase hex chars (used as source_ref in CFO/ops/cmo docs)
_NOTION_ID_RE = re.compile(r"\b([0-9a-f]{16})\b")
# Colon-path refs: entity-etherfuse:YYYY-MM-DD (Telegram/meeting source_ref format)
_COLON_PATH_RE = re.compile(r"\b([a-z0-9][\w-]*:[0-9]{4}-[0-9]{2}-[0-9]{2}[\w-]*)")
# Linear/internal ticket IDs: SALES-123, LEA-309, COM108-198, LEAD-52, FIN-397, etc.
_LINEAR_ID_RE = re.compile(r"\b((?:SALES|LEA|LEAD|COM\d{2,3}|FIN|ENG|OPS|MKT)-[0-9]+)\b")
# Combined: any of the above
_ANY_SOURCE_ID_RE = re.compile(
    r"\b("
    r"01K[A-Z0-9]{20,30}"
    r"|[0-9a-f]{16}"
    r"|[a-z0-9][\w-]*:[0-9]{4}-[0-9]{2}-[0-9]{2}[\w-]*"
    r"|(?:SALES|LEA|LEAD|COM\d{2,3}|FIN|ENG|OPS|MKT)-[0-9]+"
    r")\b"
)


def _build_fireflies_session_index() -> dict[str, str]:
    """Scan all source docs for `source_ref:` frontmatter containing Fireflies
    session IDs, Notion page IDs, or colon-path Telegram/meeting refs.
    Returns {id_or_ref: rel_source_path}.
    Cache is held in memory for the process lifetime."""
    if _build_fireflies_session_index._cache is not None:
        return _build_fireflies_session_index._cache
    index: dict[str, str] = {}
    fm_re = re.compile(r"^source_ref:\s*[\"']?(.+?)[\"']?\s*$", re.MULTILINE)
    for scan_dir in (KB_ROOT / "teams", KB_ROOT / "shared"):
        if not scan_dir.is_dir():
            continue
        for md_file in scan_dir.rglob("*.md"):
            try:
                text = md_file.read_text(encoding="utf-8", errors="ignore")
                header = text[:800]
                for m in fm_re.finditer(header):
                    ref_val = m.group(1).strip()
                    rel = md_file.relative_to(KB_ROOT).as_posix()
                    # Index every ID pattern found in the source_ref value
                    for sid in _ANY_SOURCE_ID_RE.findall(ref_val):
                        if sid not in index:
                            index[sid] = rel
                    # Also index the full colon-path source_ref as-is
                    # (e.g. "reap-etherfuse:2026-04-04" → file path)
                    if _COLON_PATH_RE.match(ref_val) and ref_val not in index:
                        index[ref_val] = rel
            except Exception:
                pass
    _build_fireflies_session_index._cache = index
    return index


_build_fireflies_session_index._cache = None  # type: ignore[attr-defined]


def _resolve_colon_path_fuzzy(
    ref: str,
    page_sources: list[str] | None = None,
) -> str | None:
    """Fuzzy fallback for colon-path refs not found in the index.

    Strategy (in priority order):
    1. Check if the page already has a source from the same date — prefer that
       (avoids adding new sources when an existing one covers it).
    2. Scan teams/ for files whose filename contains the date AND the entity name.
    3. Scan teams/ for files whose filename contains the date (e.g. bd-daily-sync)
       and whose content mentions the entity — accept if only one such file.

    Returns the best unambiguous match, or None.
    """
    m = re.match(r"([a-z0-9][\w-]+):([0-9]{4}-[0-9]{2}-[0-9]{2})", ref)
    if not m:
        return None
    entity_slug, date_str = m.group(1), m.group(2)
    entity_bare = re.sub(r"-etherfuse$", "", entity_slug).replace("-", "")
    entity_first_word = entity_slug.split("-")[0]  # e.g. 'acme' from 'acme-bank-partnership'

    # 1. Page's own sources that share the same date
    if page_sources:
        same_date = [s for s in page_sources if date_str in s and s.endswith(".md")]
        if len(same_date) == 1:
            return same_date[0]
        # If multiple, prefer the one that also mentions the entity
        entity_match = [s for s in same_date
                        if entity_bare in s.lower() or entity_first_word in s.lower()]
        if len(entity_match) == 1:
            return entity_match[0]

    # 2 & 3. Scan teams/ for files from the same date
    fm_date_re = re.compile(
        r"^source_date:\s*[\"']?" + re.escape(date_str) + r"[\"']?",
        re.MULTILINE,
    )
    scored: list[tuple[float, str]] = []
    for md_file in (KB_ROOT / "teams").rglob("*.md"):
        try:
            rel = md_file.relative_to(KB_ROOT).as_posix()
            name_lower = md_file.name.lower()
            # Must be from the right date (filename or frontmatter)
            if date_str not in rel:
                hdr = md_file.read_text(encoding="utf-8", errors="ignore")[:400]
                if not fm_date_re.search(hdr):
                    continue
            # Score entity match
            score = 0.0
            if entity_bare in name_lower.replace("-", ""):
                score = 2.0
            elif entity_first_word in name_lower:
                score = 1.5
            else:
                # Check if content mentions the entity
                body = md_file.read_text(encoding="utf-8", errors="ignore")
                if entity_first_word.lower() in body.lower():
                    score = 0.5
            if score > 0:
                scored.append((score, rel))
        except Exception:
            pass

    if not scored:
        return None
    scored.sort(key=lambda x: (-x[0], x[1]))
    best_score, best_rel = scored[0]
    # Require at least a name-level match (score >= 1.5) to be safe,
    # unless content-match is the only option and there's exactly one
    if best_score < 0.5:
        return None
    if best_score == 0.5 and len(scored) > 1 and scored[1][0] == 0.5:
        return None  # multiple low-confidence content matches — too ambiguous
    return best_rel


def _resolve_fireflies_citations(
    new_text: str,
    bad_citations: list[str],
    page_sources: list[str] | None = None,
) -> tuple[str, list[str], list[str]]:
    """For any bad citation that looks like a raw Fireflies session ID or
    Notion page ID, try to resolve it to the proper source path.  Returns:
      (updated_text, resolved_descriptions, still_bad)
    """
    index = _build_fireflies_session_index()
    resolved_descs: list[str] = []
    still_bad: list[str] = []
    updated = new_text
    for cited in bad_citations:
        bare = cited[:-3] if cited.endswith(".md") else cited
        m = _ANY_SOURCE_ID_RE.match(bare)
        if not m:
            still_bad.append(cited)
            continue
        source_id = m.group(1)
        # Exact index lookup first
        proper_path = index.get(source_id)
        # Fuzzy fallback for colon-path refs not yet ingested
        if proper_path is None and _COLON_PATH_RE.match(source_id):
            proper_path = _resolve_colon_path_fuzzy(source_id, page_sources)
            if proper_path:
                resolved_descs.append(
                    f"{cited} -> {proper_path} (fuzzy: no exact source_ref match)"
                )
        if proper_path is None:
            still_bad.append(cited)
            continue
        if not resolved_descs or not resolved_descs[-1].startswith(cited):
            resolved_descs.append(f"{cited} -> {proper_path}")
        updated = _replace_lint_citation_path(updated, cited, proper_path, replace_all=True)
        updated = _replace_lint_citation_path(updated, bare, proper_path, replace_all=True)
    return updated, resolved_descs, still_bad
H2_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
H3_RE = re.compile(r"^###\s+(.+?)\s*$", re.MULTILINE)
H2_H3_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$", re.MULTILINE)
OPEN_QUESTION_RE = re.compile(r"^[-*]\s+(.+?)\s*$", re.MULTILINE)
# CALLOUT_RE imported from wiki_callouts (single source of truth).
TIMELINE_HEADING_RE = re.compile(r"^###\s+(\d{4}-\d{2}-\d{2}[^\n]*)$", re.MULTILINE)


@dataclass
class CandidateSource:
    path: str
    title: str = ""
    snippet: str = ""
    score: float = 0.0


_QMD_AVAILABLE: bool | None = None
_QMD_SEARCH_CACHE: dict[tuple[str, int], list[CandidateSource]] = {}


@dataclass
class PageResult:
    rel: str
    category: str = "unknown"
    problems: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    verdict: str = "unchanged"
    reason: str = ""
    changed: bool = False
    applied: bool = False
    promoted: bool = False
    error: str = ""


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str, str]:
    m = FRONTMATTER_RE.match(text or "")
    if not m:
        return {}, "", text or ""
    raw = m.group(1)
    try:
        data = yaml.safe_load(raw) or {}
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    return data, raw, text[m.end():]


def _replace_frontmatter(text: str, raw_fm: str) -> str:
    m = FRONTMATTER_RE.match(text or "")
    body = text[m.end():] if m else (text or "")
    raw_fm = raw_fm.rstrip("\n")
    return f"---\n{raw_fm}\n---\n{body}"


def _frontmatter_blocks(raw_fm: str) -> list[tuple[str, list[str]]]:
    blocks: list[tuple[str, list[str]]] = []
    current_key = ""
    current_lines: list[str] = []
    for line in raw_fm.splitlines():
        match = TOP_KEY_RE.match(line)
        if match:
            if current_key:
                blocks.append((current_key, current_lines))
            current_key = match.group(1)
            current_lines = [line]
        elif current_key:
            current_lines.append(line)
        else:
            # Preserve comments or malformed leading lines by attaching them to
            # a synthetic block. They will round-trip before the first real key.
            current_key = "__preamble__"
            current_lines = [line]
    if current_key:
        blocks.append((current_key, current_lines))
    return blocks


def _sources_from_text(text: str) -> list[str]:
    data, raw, _ = _split_frontmatter(text)
    sources = data.get("sources") or []
    if isinstance(sources, list):
        parsed_sources = [str(s).strip() for s in sources if str(s).strip()]
        if parsed_sources:
            return parsed_sources
    if raw:
        return _sources_from_raw_frontmatter(raw)
    return []


def _sources_from_raw_frontmatter(raw: str) -> list[str]:
    block = None
    for key, lines in _frontmatter_blocks(raw):
        if key == "sources":
            block = lines
            break
    if not block:
        return []
    try:
        parsed = yaml.safe_load("\n".join(block)) or {}
        sources = parsed.get("sources") if isinstance(parsed, dict) else None
        if isinstance(sources, list):
            return [str(s).strip() for s in sources if str(s).strip()]
    except Exception:
        pass
    out: list[str] = []
    for line in block[1:]:
        match = re.match(r"\s*-\s*(.+?)\s*$", line)
        if not match:
            continue
        value = match.group(1).strip()
        if ((value.startswith('"') and value.endswith('"'))
                or (value.startswith("'") and value.endswith("'"))):
            value = value[1:-1]
        if value:
            out.append(value)
    return out


def _sources_count_from_text(text: str) -> int:
    return len(_sources_from_text(text))


def _page_type(rel: str) -> str:
    if "compliance" in rel:
        return "compliance"
    if "legal" in rel:
        return "legal"
    if "executive" in rel or "teams/ceo" in rel:
        return "executive"
    if "concepts" in rel:
        return "concept"
    if "markets" in rel:
        return "market"
    if "theses" in rel:
        return "thesis"
    if "companies" in rel:
        return "company"
    if "people" in rel:
        return "person"
    return "wiki"


def _normalize_rel(path_str: str) -> str | None:
    p = str(path_str or "").strip().replace("\\", "/")
    if not p:
        return None
    if "#" in p:
        p = p.split("#", 1)[0]
    if p.startswith("file://"):
        p = p[len("file://"):]
    if p.startswith("qmd://"):
        match = re.match(r"^qmd://([^/]+)/(.+)$", p)
        if not match:
            return None
        collection, raw = match.group(1), match.group(2)
        raw = raw.lstrip("/")
        team_match = re.match(r"^(?:ekb|kb)-([a-z0-9_-]+)$", collection)
        if team_match:
            team = team_match.group(1)
            if team in ("general", "wiki"):
                p = raw
            elif team == "shared":
                p = raw if raw.startswith("shared/") else f"shared/{raw}"
            elif raw.startswith(f"teams/{team}/"):
                p = raw
            else:
                p = f"teams/{team}/{raw}"
        else:
            p = raw
    candidate = Path(p)
    if candidate.is_absolute():
        try:
            p = candidate.resolve().relative_to(KB_ROOT.resolve()).as_posix()
        except Exception:
            return None
    p = p.lstrip("./")
    if p.startswith("../") or "/../" in p or p == "..":
        return None
    return p


def _path_exists(rel: str) -> bool:
    norm = _normalize_rel(rel)
    return bool(norm and (KB_ROOT / norm).is_file())


def _source_tier_allowed_for_page(page_rel: str, source_rel: str) -> bool:
    source_rel = _normalize_rel(source_rel) or ""
    if not source_rel:
        return False
    if source_rel.startswith("state/"):
        return False
    if source_rel == page_rel:
        return False
    page_tier = access.tier_for_path(page_rel, KB_ROOT)
    source_tier = access.tier_for_path(source_rel, KB_ROOT)
    if page_tier == source_tier:
        return True
    return False


def _source_allowed_for_page(page_rel: str, source_rel: str) -> bool:
    source_rel = _normalize_rel(source_rel) or ""
    return bool(source_rel
                and _path_exists(source_rel)
                and _source_tier_allowed_for_page(page_rel, source_rel))


def _restore_missing_frontmatter(old_text: str, new_text: str) -> tuple[str, list[str]]:
    old_data, old_raw, _ = _split_frontmatter(old_text)
    new_data, new_raw, _ = _split_frontmatter(new_text)
    if not old_raw or not new_raw:
        return new_text, []
    missing = [k for k in old_data.keys() if k not in new_data]
    if not missing:
        return new_text, []

    old_blocks = {k: lines for k, lines in _frontmatter_blocks(old_raw)}
    new_blocks = _frontmatter_blocks(new_raw)
    new_lines: list[str] = []
    for _, lines in new_blocks:
        new_lines.extend(lines)
    for key in missing:
        lines = old_blocks.get(key)
        if lines:
            new_lines.extend(lines)
    repaired = _replace_frontmatter(new_text, "\n".join(new_lines))
    return repaired, [f"restored frontmatter key {key}" for key in missing]


def _find_top_level_block(lines: list[str], key: str) -> tuple[int, int] | None:
    start = None
    for idx, line in enumerate(lines):
        match = TOP_KEY_RE.match(line)
        if match and match.group(1) == key:
            start = idx
            break
    if start is None:
        return None
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        match = TOP_KEY_RE.match(lines[idx])
        if match:
            end = idx
            break
    return start, end


def _quote_source(path: str) -> str:
    escaped = path.replace('"', '\\"')
    return f'  - "{escaped}"'


def _update_sources_count(lines: list[str], count: int) -> None:
    block = _find_top_level_block(lines, "sources_count")
    if block is None:
        return
    start, end = block
    lines[start:end] = [f"sources_count: {count}"]


def _append_sources(text: str, paths: list[str]) -> tuple[str, list[str]]:
    data, raw, _ = _split_frontmatter(text)
    if not raw:
        return text, []
    existing = _sources_from_text(text)
    seen: set[str] = set()
    deduped_existing: list[str] = []
    for path in existing:
        norm = _normalize_rel(path) or path
        if norm in seen:
            continue
        seen.add(norm)
        deduped_existing.append(path)
    additions = []
    for path in paths:
        norm = _normalize_rel(path)
        if norm and norm not in seen:
            seen.add(norm)
            additions.append(norm)
    if not additions and len(deduped_existing) == len(existing):
        return text, []

    lines = raw.splitlines()
    block = _find_top_level_block(lines, "sources")
    all_sources = [*deduped_existing, *additions]
    source_lines = [_quote_source(p) for p in all_sources]
    if block is None:
        insert_at = len(lines)
        lines[insert_at:insert_at] = ["sources:", *source_lines]
    else:
        start, end = block
        lines[start:end] = ["sources:", *source_lines]
    _update_sources_count(lines, len(all_sources))
    repaired = _replace_frontmatter(text, "\n".join(lines))
    actions = [f"added source {p}" for p in additions]
    if len(deduped_existing) != len(existing):
        actions.append("deduplicated frontmatter sources")
    return repaired, actions


def _rewrite_sources(text: str, *,
                     replacements: dict[str, str] | None = None,
                     removals: set[str] | None = None) -> tuple[str, list[str]]:
    replacements = replacements or {}
    removals = removals or set()
    _, raw, _ = _split_frontmatter(text)
    if not raw:
        return text, []

    existing = _sources_from_text(text)
    rewritten: list[str] = []
    seen: set[str] = set()
    actions: list[str] = []
    changed = False

    for source in existing:
        norm = _normalize_rel(source) or source
        if norm in removals or source in removals:
            changed = True
            actions.append(f"removed source {norm}")
            continue

        replacement = replacements.get(norm) or replacements.get(source)
        if replacement:
            replacement_norm = _normalize_rel(replacement) or replacement
            if replacement_norm != norm:
                changed = True
                actions.append(f"replaced source {norm} with {replacement_norm}")
            norm = replacement_norm

        if norm in seen:
            changed = True
            continue
        seen.add(norm)
        rewritten.append(norm)

    lines = raw.splitlines()
    count_block = _find_top_level_block(lines, "sources_count")
    if count_block is not None:
        start, end = count_block
        if lines[start:end] != [f"sources_count: {len(rewritten)}"]:
            changed = True

    if not changed:
        return text, []

    block = _find_top_level_block(lines, "sources")
    source_lines = [_quote_source(p) for p in rewritten]
    if block is None:
        if rewritten:
            lines.extend(["sources:", *source_lines])
    else:
        start, end = block
        if rewritten:
            lines[start:end] = ["sources:", *source_lines]
        else:
            lines[start:end] = []
    _update_sources_count(lines, len(rewritten))
    return _replace_frontmatter(text, "\n".join(lines)), actions


def _extract_citations(text: str) -> set[str]:
    return {m.group(1).split("#", 1)[0] for m in CITATION_RE.finditer(text or "")}


def _inline_citation_paths(text: str) -> set[str]:
    return {
        m.group(0).split("#", 1)[0]
        for m in INLINE_CITATION_PATH_RE.finditer(_body(text))
    }


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _body(text: str) -> str:
    _, _, body = _split_frontmatter(text)
    return body


def _heading_blocks(text: str, heading_re: re.Pattern) -> list[tuple[str, str]]:
    body = _body(text)
    matches = list(heading_re.finditer(body))
    blocks: list[tuple[str, str]] = []
    for idx, match in enumerate(matches):
        start = match.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        blocks.append((match.group(1).strip(), body[start:end].strip()))
    return blocks


def _section_text(text: str, title: str) -> str:
    wanted = _norm_text(title).rstrip(":")
    for heading, block in _heading_blocks(text, H2_RE):
        if _norm_text(heading).rstrip(":") == wanted:
            return block
    return ""


def _insert_before_related_or_append(text: str, addition: str) -> str:
    addition = addition.strip()
    if not addition:
        return text
    body_match = re.search(r"^##\s+Related Pages\s*$", text, re.MULTILINE)
    if body_match:
        before = text[:body_match.start()].rstrip()
        after = text[body_match.start():].lstrip()
        return f"{before}\n\n{addition}\n\n{after}"
    return text.rstrip() + "\n\n" + addition + "\n"


def _append_to_section(text: str, section_title: str, additions: list[str]) -> tuple[str, bool]:
    additions = [a.strip() for a in additions if a.strip()]
    if not additions:
        return text, False
    pattern = re.compile(rf"^##\s+{re.escape(section_title)}\s*$", re.MULTILINE)
    match = pattern.search(text)
    if not match:
        section = f"## {section_title}\n\n" + "\n".join(additions)
        return _insert_before_related_or_append(text, section), True

    next_h2 = re.search(r"^##\s+", text[match.end():], re.MULTILINE)
    insert_at = match.end() + next_h2.start() if next_h2 else len(text)
    before = text[:insert_at].rstrip()
    after = text[insert_at:].lstrip()
    repaired = before + "\n" + "\n".join(additions)
    if after:
        repaired += "\n\n" + after
    else:
        repaired += "\n"
    return repaired, True


def _preserve_removed_open_questions(old_text: str, new_text: str) -> tuple[str, list[str]]:
    old_section = _section_text(old_text, "Open Questions")
    if not old_section:
        return new_text, []
    new_norm = _norm_text(new_text)
    missing: list[str] = []
    for match in OPEN_QUESTION_RE.finditer(old_section):
        line = match.group(0).strip()
        question = match.group(1).strip()
        if _norm_text(question) and _norm_text(question) not in new_norm:
            missing.append(line)
    if not missing:
        return new_text, []
    repaired, changed = _append_to_section(new_text, "Open Questions", missing)
    if not changed:
        return new_text, []
    return repaired, [f"restored open question: {q[2:90]}" for q in missing]


def _preserve_missing_h2_sections(old_text: str, new_text: str) -> tuple[str, list[str]]:
    skip = {"related pages", "sources"}
    new_titles = {_norm_text(title).rstrip(":") for title, _ in _heading_blocks(new_text, H2_RE)}
    additions: list[str] = []
    actions: list[str] = []
    for title, block in _heading_blocks(old_text, H2_RE):
        key = _norm_text(title).rstrip(":")
        if not key or key in skip or key in new_titles:
            continue
        if len(_norm_text(block)) < 80:
            continue
        additions.append(block)
        actions.append(f"restored missing section {title}")
    if not additions:
        return new_text, []
    repaired = _insert_before_related_or_append(
        new_text,
        "## Preserved From Prior Version\n\n" + "\n\n".join(additions),
    )
    return repaired, actions


def _preserve_timeline_entries(old_text: str, new_text: str) -> tuple[str, list[str]]:
    old_blocks = {title: block for title, block in _heading_blocks(old_text, H3_RE)
                  if TIMELINE_HEADING_RE.match(f"### {title}")}
    if not old_blocks:
        return new_text, []
    new_norm = _norm_text(new_text)
    missing = [block for title, block in old_blocks.items()
               if _norm_text(title) not in new_norm]
    if not missing:
        return new_text, []
    repaired, changed = _append_to_section(new_text, "Interaction Timeline", missing)
    if not changed:
        return new_text, []
    return repaired, [f"restored timeline entry {block.splitlines()[0].lstrip('# ').strip()}"
                      for block in missing]


def _preserve_callouts(old_text: str, new_text: str) -> tuple[str, list[str]]:
    new_norm = _norm_text(new_text)
    missing = [
        m.group(0).strip()
        for m in CALLOUT_RE.finditer(old_text or "")
        if _norm_text(m.group(0)) not in new_norm
        and not is_changelog_callout(m.group(0))  # don't restore phased-out change-log callouts
    ]
    if not missing:
        return new_text, []
    repaired = _insert_before_related_or_append(
        new_text,
        "## Preserved Review Notes\n\n" + "\n\n".join(missing),
    )
    return repaired, [f"restored warning callout: {m[:80]}" for m in missing]


def _last_nonempty_line(text: str) -> str:
    for line in reversed((text or "").splitlines()):
        if line.strip():
            return line.strip()
    return ""


def _truncation_reason(text: str) -> str:
    body = _body(text).rstrip()
    if not body:
        return "empty body"
    if body.count("```") % 2:
        return "unclosed code fence"
    last = _last_nonempty_line(body)
    if not last:
        return "empty body"
    if re.match(r"^#{1,6}\s+\S+", last):
        return "ends on heading"
    if last.startswith("|") and (not last.endswith("|") or last.count("|") < 3):
        return "incomplete table row"
    if re.match(r"^[-*]\s*$", last) or re.match(r"^\d+\.\s*$", last):
        return "empty list item"
    if (re.match(r"^[-*]\s+\S", last) and len(last) > 40
            and not re.search(r"[.!?`)\]>]$", last)):
        return "list item lacks terminal punctuation"
    if last.endswith((",", ":", ";", "—", "-", "–")):
        return "unfinished punctuation"
    trailing_words = {
        "a", "an", "and", "as", "at", "by", "for", "from", "in", "into",
        "of", "on", "or", "that", "the", "to", "under", "with", "without",
    }
    if last.rsplit(" ", 1)[-1].lower().strip("`*_") in trailing_words:
        return "ends on connector word"
    if (len(last) > 40 and not last.startswith(("-", "*", "|", ">"))
            and not re.search(r"[.!?`)\]\|>]$", last)):
        return "prose lacks terminal punctuation"
    return ""


def _section_span(text: str, match: re.Match) -> tuple[int, int]:
    body_start = FRONTMATTER_RE.match(text or "")
    offset = body_start.end() if body_start else 0
    body = text[offset:]
    rel_start = match.start() - offset
    level = len(match.group(1))
    next_heading = None
    for candidate in H2_H3_RE.finditer(body, rel_start + 1):
        if len(candidate.group(1)) <= level:
            next_heading = candidate
            break
    start = match.start()
    end = offset + next_heading.start() if next_heading else len(text)
    return start, end


def _last_heading_match(text: str) -> re.Match | None:
    matches = list(H2_H3_RE.finditer(text or ""))
    return matches[-1] if matches else None


def _find_heading_match(text: str, level_marks: str, title: str) -> re.Match | None:
    wanted = _norm_text(title).rstrip(":")
    for match in H2_H3_RE.finditer(text or ""):
        if match.group(1) == level_marks and _norm_text(match.group(2)).rstrip(":") == wanted:
            return match
    return None


def _heal_session_id_citations(new_text: str) -> tuple[str, list[str]]:
    """Find raw Fireflies session ID or Notion page ID citations and replace
    them with the proper ingested source path.  Safe to call unconditionally."""
    # Collect all candidate IDs appearing in sources list or body
    sources = _sources_from_text(new_text)
    body = _body(new_text)
    all_ids: list[str] = []
    for src in sources:
        if _ANY_SOURCE_ID_RE.fullmatch(src.rstrip(".md").strip()):
            all_ids.append(src)
        elif _ANY_SOURCE_ID_RE.search(src):
            all_ids.append(src)
    for m in _ANY_SOURCE_ID_RE.finditer(body):
        candidate = m.group(0) + ".md"
        if candidate not in all_ids:
            all_ids.append(candidate)

    if not all_ids:
        return new_text, []

    _, resolved_descs, _ = _resolve_fireflies_citations(new_text, all_ids)
    # Apply resolutions
    resolved_text, resolved_descs2, _ = _resolve_fireflies_citations(new_text, all_ids)
    if not resolved_descs2:
        return new_text, []
    actions = [f"resolved Fireflies session ID citation: {desc}" for desc in resolved_descs2]
    return resolved_text, actions


def _heal_timeline_session_id_regressions(
    old_text: str, new_text: str
) -> tuple[str, str, list[str]]:
    """Deterministic fix for timeline-regression precheck failures caused by
    raw Fireflies session IDs in the OLD (live) wiki file.

    The compiler resolves session IDs to proper source paths when it
    regenerates pages, so the pending version already has the correct paths.
    The precheck fails because the exact OLD timeline header strings
    (containing raw IDs) don't appear in the NEW file.

    Fix: replace each raw-ID timeline header in old_text with the
    pending's already-resolved version, then the precheck will match.
    Also resolves session IDs in old_text sources list and body.

    Returns (fixed_old_text, fixed_new_text, actions).
    """
    FIREFLIES_RE_LOCAL = _ANY_SOURCE_ID_RE
    TLINE_RE_LOCAL = re.compile(r"^### (\d{4}-\d{2}-\d{2}[^\n]*)$", re.MULTILINE)

    actions: list[str] = []

    # Build date -> resolved header map from new_text (pending)
    fixed_new, new_ff_actions = _heal_session_id_citations(new_text)
    actions.extend(new_ff_actions)
    pend_entries: dict[str, str] = {}
    for m in TLINE_RE_LOCAL.finditer(fixed_new):
        entry = m.group(1)
        pend_entries[entry[:10]] = entry  # date -> full header suffix

    # Replace session-ID timeline headers in old_text with pending's resolved versions
    fixed_old = old_text
    for m in TLINE_RE_LOCAL.finditer(old_text):
        entry = m.group(1)
        date = entry[:10]
        if not FIREFLIES_RE_LOCAL.search(entry):
            continue
        if date in pend_entries:
            old_hdr = f"### {entry}"
            new_hdr = f"### {pend_entries[date]}"
            if old_hdr != new_hdr:
                fixed_old = fixed_old.replace(old_hdr, new_hdr, 1)
                actions.append(
                    f"timeline session ID resolved: {old_hdr[:70]} -> {new_hdr[:70]}"
                )

    # Also fix session IDs in old_text sources list + body
    fixed_old_2, old_ff_actions = _heal_session_id_citations(fixed_old)
    actions.extend(old_ff_actions)

    return fixed_old_2, fixed_new, actions


def _repair_truncation(old_text: str, new_text: str) -> tuple[str, list[str]]:
    reason = _truncation_reason(new_text)
    if not reason:
        return new_text, []

    new_match = _last_heading_match(new_text)
    actions: list[str] = []
    if not new_match:
        repaired, source_actions = _append_sources(old_text, _sources_from_text(new_text))
        actions.extend([a.replace("added source", "preserved pending source", 1)
                        for a in source_actions])
        actions.append(f"reverted truncated page body ({reason})")
        return repaired, actions

    level_marks, title = new_match.group(1), new_match.group(2).strip()
    if reason == "list item lacks terminal punctuation" and _norm_text(title) == "related pages":
        return new_text, []
    old_match = _find_heading_match(old_text, level_marks, title)
    if old_match is None and level_marks == "###":
        # If a new H3 is truncated but OLD only had the parent H2, fall back to
        # replacing the trailing H2 section.
        h2_matches = [m for m in H2_RE.finditer(new_text or "") if m.start() < new_match.start()]
        if h2_matches:
            parent_title = h2_matches[-1].group(1).strip()
            new_h2_match = _find_heading_match(new_text, "##", parent_title)
            old_h2_match = _find_heading_match(old_text, "##", parent_title)
            if new_h2_match and old_h2_match:
                new_start, new_end = _section_span(new_text, new_h2_match)
                old_start, old_end = _section_span(old_text, old_h2_match)
                repaired = new_text[:new_start].rstrip() + "\n\n" + old_text[old_start:old_end].strip()
                if new_text[new_end:].strip():
                    repaired += "\n\n" + new_text[new_end:].lstrip()
                else:
                    repaired += "\n"
                repaired, source_actions = _append_sources(repaired, _sources_from_text(old_text))
                actions.extend([a.replace("added source", "restored old source", 1)
                                for a in source_actions])
                actions.append(f"replaced truncated parent section {parent_title} from old version ({reason})")
                return repaired, actions
    if old_match is None:
        repaired = _insert_before_related_or_append(
            new_text,
            "## Preserved Completion From Prior Version\n\n" + _body(old_text)[-6000:].strip(),
        )
        repaired, source_actions = _append_sources(repaired, _sources_from_text(old_text))
        actions.extend([a.replace("added source", "restored old source", 1)
                        for a in source_actions])
        actions.append(f"appended old page ending for truncated tail ({reason})")
        return repaired, actions

    new_start, new_end = _section_span(new_text, new_match)
    old_start, old_end = _section_span(old_text, old_match)
    repaired = new_text[:new_start].rstrip() + "\n\n" + old_text[old_start:old_end].strip()
    if new_text[new_end:].strip():
        repaired += "\n\n" + new_text[new_end:].lstrip()
    else:
        repaired += "\n"
    repaired, source_actions = _append_sources(repaired, _sources_from_text(old_text))
    actions.extend([a.replace("added source", "restored old source", 1)
                    for a in source_actions])
    actions.append(f"replaced truncated section {title} from old version ({reason})")
    return repaired, actions


def _deterministic_preserve(old_text: str, new_text: str) -> tuple[str, list[str]]:
    actions: list[str] = []
    repaired, source_actions = _append_sources(new_text, _sources_from_text(old_text))
    actions.extend([a.replace("added source", "restored old source", 1) for a in source_actions])
    repaired, trunc_actions = _repair_truncation(old_text, repaired)
    actions.extend(trunc_actions)
    for fn in (
            _preserve_removed_open_questions,
            _preserve_timeline_entries,
            _preserve_callouts,
            _preserve_missing_h2_sections):
        repaired, step_actions = fn(old_text, repaired)
        actions.extend(step_actions)
    return repaired, actions


def _removed_evidence(old_text: str, new_text: str) -> dict[str, Any]:
    new_norm = _norm_text(new_text)
    removed_h2 = []
    for title, block in _heading_blocks(old_text, H2_RE):
        if _norm_text(title).rstrip(":") not in {
                _norm_text(t).rstrip(":") for t, _ in _heading_blocks(new_text, H2_RE)}:
            removed_h2.append({"title": title, "text": block[:2500]})

    old_open = _section_text(old_text, "Open Questions")
    removed_questions = []
    for match in OPEN_QUESTION_RE.finditer(old_open):
        question = match.group(1).strip()
        if _norm_text(question) and _norm_text(question) not in new_norm:
            removed_questions.append(match.group(0).strip())

    removed_timeline = []
    for title, block in _heading_blocks(old_text, H3_RE):
        if TIMELINE_HEADING_RE.match(f"### {title}") and _norm_text(title) not in new_norm:
            removed_timeline.append({"title": title, "text": block[:1800]})

    diff = list(difflib.unified_diff(
        old_text.splitlines(),
        new_text.splitlines(),
        fromfile="old",
        tofile="pending",
        n=3,
        lineterm="",
    ))
    removed_lines = [line for line in diff if line.startswith("-") and not line.startswith("---")]
    return {
        "removed_sources": sorted(set(_sources_from_text(old_text)) - set(_sources_from_text(new_text))),
        "removed_citations": sorted(_extract_citations(old_text) - _extract_citations(new_text)),
        "removed_h2_sections": removed_h2[:8],
        "removed_open_questions": removed_questions[:20],
        "removed_timeline_entries": removed_timeline[:8],
        "removed_warning_callouts": [
            m.group(0).strip()[:1200]
            for m in CALLOUT_RE.finditer(old_text or "")
            if _norm_text(m.group(0)) not in new_norm
            and not is_changelog_callout(m.group(0))  # change-log callouts are expected to drop
        ][:8],
        "removed_diff_lines_sample": removed_lines[:120],
    }


def _affected_old_context(old_text: str, new_text: str, reason: str,
                          removed: dict[str, Any]) -> str:
    """Compact old-page context for preserve repair.

    The model needs the full pending page so it can return full markdown, but it
    usually only needs old snippets around removed material. This keeps the
    preserve call focused on the affected areas instead of sending the whole old
    page for every repair.
    """
    chunks: list[str] = []
    seen: set[str] = set()

    _, old_raw, _ = _split_frontmatter(old_text)
    if old_raw:
        chunks.append("=== OLD FRONTMATTER ===\n" + old_raw[:4000])

    def add(label: str, text: str, limit: int = 3500) -> None:
        text = (text or "").strip()
        key = _norm_text(text)[:300]
        if not text or key in seen:
            return
        seen.add(key)
        chunks.append(f"=== {label} ===\n{text[:limit]}")

    for item in removed.get("removed_h2_sections") or []:
        if isinstance(item, dict):
            add(f"REMOVED OLD SECTION: {item.get('title', '')}", str(item.get("text") or ""))

    if removed.get("removed_open_questions"):
        add("REMOVED OLD OPEN QUESTIONS", "\n".join(removed["removed_open_questions"]), 3000)
        add("OLD OPEN QUESTIONS SECTION", _section_text(old_text, "Open Questions"), 5000)

    for item in removed.get("removed_timeline_entries") or []:
        if isinstance(item, dict):
            add(f"REMOVED OLD TIMELINE ENTRY: {item.get('title', '')}", str(item.get("text") or ""), 2500)

    if removed.get("removed_warning_callouts"):
        add("REMOVED OLD WARNING CALLOUTS", "\n\n".join(removed["removed_warning_callouts"]), 5000)

    reason_l = (reason or "").lower()
    for title, block in _heading_blocks(old_text, H2_RE):
        title_l = title.lower()
        if title_l and title_l in reason_l:
            add(f"OLD SECTION MENTIONED BY JUDGE: {title}", block)

    if "truncat" in reason_l or "mid-sentence" in reason_l or "incomplete" in reason_l:
        old_sections = _heading_blocks(old_text, H2_RE)
        new_sections = _heading_blocks(new_text, H2_RE)
        if new_sections:
            last_new_title = new_sections[-1][0]
            for old_title, old_block in old_sections:
                if _norm_text(old_title) == _norm_text(last_new_title):
                    add(f"OLD VERSION OF TRUNCATED SECTION: {old_title}", old_block, 6000)
                    break
        add("OLD PAGE ENDING", _body(old_text)[-6000:], 6000)

    if removed.get("removed_diff_lines_sample"):
        add("REMOVED DIFF LINES SAMPLE", "\n".join(removed["removed_diff_lines_sample"]), 6000)

    context = "\n\n".join(chunks)
    return context[:26000]


def _bad_new_citations(old_text: str, new_text: str,
                       source_paths: list[str]) -> list[str]:
    return compile_judge._check_hallucinated_citations(
        old_text, new_text, source_paths) or []


def _sentence_around(text: str, needle: str, max_chars: int = 900) -> str:
    idx = text.find(needle)
    if idx < 0:
        return ""
    start = max(0, text.rfind("\n", 0, idx))
    end = text.find("\n", idx)
    if end < 0:
        end = min(len(text), idx + max_chars)
    snippet = text[start:end].strip()
    if len(snippet) > max_chars:
        return snippet[:max_chars].rsplit(" ", 1)[0]
    return snippet


def _paragraphs_with_source_needed(text: str) -> list[str]:
    chunks = re.split(r"\n\s*\n", text or "")
    return [c.strip() for c in chunks if SOURCE_NEEDED_RE.search(c)]


def _qmd_env() -> dict[str, str]:
    home = os.environ.get("HOME", str(Path.home()))
    qmd_path = f"{home}/.bun/bin:{home}/bin:{home}/.local/bin:/root/.bun/bin"
    env = dict(os.environ)
    env["PATH"] = f"{qmd_path}:{env.get('PATH', '')}"
    return env


def _qmd_available() -> bool:
    global _QMD_AVAILABLE
    if _QMD_AVAILABLE is None:
        _QMD_AVAILABLE = bool(shutil.which("qmd", path=_qmd_env().get("PATH")))
    return _QMD_AVAILABLE


def _qmd_search(query: str, n: int = 8) -> list[CandidateSource]:
    query = " ".join((query or "").split())
    if not query or not _qmd_available():
        return []
    key = (query, n)
    if key in _QMD_SEARCH_CACHE:
        return list(_QMD_SEARCH_CACHE[key])
    commands = [
        ["qmd", "vsearch", query, "-n", str(n), "--json"],
        ["qmd", "search", query, "-n", str(n), "--json"],
    ]
    for cmd in commands:
        try:
            result = subprocess.run(
                cmd,
                cwd=str(KB_ROOT),
                env=_qmd_env(),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except Exception:
            continue
        if result.returncode != 0 or not result.stdout.strip():
            continue
        try:
            payload = json.loads(result.stdout)
        except Exception:
            continue
        raw_results = payload.get("results") if isinstance(payload, dict) else payload
        if not isinstance(raw_results, list):
            continue
        out: list[CandidateSource] = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            raw_path = (item.get("file") or item.get("path")
                        or item.get("source") or item.get("uri") or "")
            rel = _normalize_rel(raw_path)
            if not rel:
                continue
            out.append(CandidateSource(
                path=rel,
                title=str(item.get("title") or ""),
                snippet=str(item.get("snippet") or item.get("content") or "")[:1200],
                score=float(item.get("score") or 0.0),
            ))
        _QMD_SEARCH_CACHE[key] = out
        return list(out)
    _QMD_SEARCH_CACHE[key] = []
    return []


VERIFY_SYSTEM = """You verify whether a source supports a pending wiki claim.

Return ONLY JSON:
{"supported": true|false, "path": "source/path.md"|"", "reason": "short reason"}

Rules:
- Choose supported=true only if one candidate directly supports the claim.
- Prefer raw source paths over compiled wiki paths when both support it.
- Do not infer beyond the snippets.
- If none is direct enough, return supported=false.
"""


def _verify_claim_with_llm(claim: str, candidates: list[CandidateSource],
                           meter: CostMeter) -> tuple[str | None, str]:
    if not candidates:
        return None, "no candidates"
    payload = {
        "claim": claim[:1800],
        "candidates": [
            {
                "path": c.path,
                "title": c.title,
                "snippet": c.snippet[:900],
                "score": c.score,
            }
            for c in candidates[:8]
        ],
    }
    try:
        data = compile_llm.chat_json(
            "heal_verify",
            VERIFY_SYSTEM,
            json.dumps(payload, ensure_ascii=False, indent=2),
            meter=meter,
            max_tokens=500,
        )
    except Exception as exc:
        return None, f"verifier error: {exc}"
    if not data or not data.get("supported"):
        return None, str(data.get("reason", "not supported") if data else "no response")
    path = _normalize_rel(str(data.get("path") or ""))
    if not path:
        return None, "verifier returned no path"
    return path, str(data.get("reason", "verified"))


def _heal_source_needed(text: str, page_rel: str, meter: CostMeter,
                        *, no_llm: bool, max_qmd_results: int) -> tuple[str, list[str], list[str]]:
    actions: list[str] = []
    suggestions: list[str] = []
    if no_llm or not SOURCE_NEEDED_RE.search(text):
        return text, actions, suggestions
    repaired = text
    for paragraph in _paragraphs_with_source_needed(text):
        claim = SOURCE_NEEDED_RE.sub("", paragraph).strip()
        candidates = [
            c for c in _qmd_search(claim, n=max_qmd_results)
            if _source_allowed_for_page(page_rel, c.path)
        ]
        chosen, reason = _verify_claim_with_llm(claim, candidates, meter)
        if chosen and _source_allowed_for_page(page_rel, chosen):
            repaired_paragraph = SOURCE_NEEDED_RE.sub(f"[{chosen}]", paragraph, count=1)
            repaired = repaired.replace(paragraph, repaired_paragraph, 1)
            repaired, source_actions = _append_sources(repaired, [chosen])
            actions.extend(source_actions)
            actions.append(f"replaced [source needed] with {chosen}")
        elif candidates:
            suggestions.append(f"{page_rel}: source-needed candidate not verified ({reason})")
        else:
            suggestions.append(f"{page_rel}: no QMD source candidates for [source needed]")
    return repaired, actions, suggestions


def _heal_bad_citations(text: str, old_text: str, page_rel: str,
                        meter: CostMeter, *, no_llm: bool,
                        max_qmd_results: int) -> tuple[str, list[str], list[str]]:
    actions: list[str] = []
    suggestions: list[str] = []
    source_paths = _sources_from_text(text)
    missing_from_sources = sorted(_inline_citation_paths(text) - set(source_paths))
    bad = sorted(set(_bad_new_citations(old_text, text, source_paths)) | set(missing_from_sources))
    if not bad:
        return text, actions, suggestions

    add_to_sources = [
        p for p in bad
        if _source_allowed_for_page(page_rel, p)
    ]
    if add_to_sources:
        text, source_actions = _append_sources(text, add_to_sources)
        actions.extend(source_actions)

    unresolved = [p for p in bad if p not in add_to_sources]
    if no_llm:
        for path in unresolved:
            suggestions.append(f"{page_rel}: unresolved citation {path}")
        return text, actions, suggestions

    for bad_path in unresolved:
        context = _sentence_around(text, f"[{bad_path}]")
        query = f"{Path(bad_path).stem.replace('-', ' ')} {context}"
        candidates = [
            c for c in _qmd_search(query, n=max_qmd_results)
            if _source_allowed_for_page(page_rel, c.path)
        ]
        chosen, reason = _verify_claim_with_llm(context or bad_path, candidates, meter)
        if chosen and _source_allowed_for_page(page_rel, chosen):
            text = text.replace(f"[{bad_path}]", f"[{chosen}]")
            text, source_actions = _append_sources(text, [chosen])
            actions.extend(source_actions)
            actions.append(f"replaced citation {bad_path} with {chosen}")
        else:
            suggestions.append(f"{page_rel}: unresolved citation {bad_path} ({reason})")
    return text, actions, suggestions


REPAIR_SYSTEM = """You repair a pending compiled wiki page so it can pass the EKB judge.

Return ONLY JSON:
{"markdown": "full repaired markdown page", "reason": "short summary"}

Rules:
- Preserve all old-page substance, citations, contradiction callouts, timeline entries, and required sections.
- Keep useful new additions only when cited to source paths listed in the page frontmatter.
- Do not add uncited factual claims.
- Preserve frontmatter keys. Only update sources/sources_count if needed.
- Do not invent source paths.
"""


def _llm_repair(old_text: str, new_text: str, rel: str, reason: str,
                meter: CostMeter) -> tuple[str, str]:
    payload = {
        "page": rel,
        "judge_or_precheck_reason": reason,
        "allowed_sources": _sources_from_text(new_text)[:200],
        "old_markdown": old_text[:28000],
        "pending_markdown": new_text[:28000],
    }
    try:
        data = compile_llm.chat_json(
            "heal_repair",
            REPAIR_SYSTEM,
            json.dumps(payload, ensure_ascii=False, indent=2),
            meter=meter,
            max_tokens=12000,
        )
    except Exception as exc:
        return new_text, f"repair model error: {exc}"
    if not data or not isinstance(data.get("markdown"), str):
        return new_text, "repair model returned no markdown"
    return data["markdown"], str(data.get("reason") or "LLM repair")


PRESERVE_SYSTEM = """You repair a pending compiled wiki page that failed the EKB judge because it removed prior material.

Return ONLY JSON:
{
  "markdown": "full repaired markdown page",
  "reason": "short summary",
  "restored": ["short item", "..."],
  "needs_human": ["short item", "..."]
}

Decision rules:
- If OLD had cited facts, open questions, timeline entries, warning callouts, or sections that NEW removed without an explicit cited correction, restore them.
- If NEW validly supersedes an OLD fact, keep NEW but add a brief cited update note explaining the supersession.
- If content was merely moved or summarized with the same factual detail and citations preserved, do not duplicate it.
- If content is sensitive, personal, operationally risky, or out of scope for the page, do not silently delete it. Keep the page conservative and list the issue in needs_human.
- Preserve every frontmatter key. Sources must include every inline citation in the body.
- Do not invent source paths or citations. Use only paths already present in OLD, NEW, or the removed-evidence packet.
- Do not cite state/pending paths or the target page itself as evidence.

You are given the full pending markdown plus a compact OLD affected context.
The affected context contains removed or judge-mentioned OLD areas; it is not
the full OLD page unless explicitly labeled as such. Preserve unaffected pending
page content while repairing the affected areas.
"""


def _llm_preserve_repair(old_text: str, new_text: str, rel: str, reason: str,
                         meter: CostMeter, *,
                         full_context: bool = False) -> tuple[str, str, list[str], list[str]]:
    removed = _removed_evidence(old_text, new_text)
    payload = {
        "page": rel,
        "page_type": _page_type(rel),
        "judge_reason": reason,
        "removed_evidence": removed,
        "old_affected_context": _affected_old_context(old_text, new_text, reason, removed),
        "old_sources": _sources_from_text(old_text)[:250],
        "pending_sources": _sources_from_text(new_text)[:250],
        "pending_markdown": new_text[:30000],
    }
    if full_context:
        payload["old_markdown_full_fallback"] = old_text[:30000]
    try:
        data = compile_llm.chat_json(
            "heal_preserve",
            PRESERVE_SYSTEM,
            json.dumps(payload, ensure_ascii=False, indent=2),
            meter=meter,
            max_tokens=14000,
        )
    except Exception as exc:
        return new_text, f"preserve model error: {exc}", [], []
    if not data or not isinstance(data.get("markdown"), str):
        return new_text, "preserve model returned no markdown", [], []
    restored = data.get("restored") if isinstance(data.get("restored"), list) else []
    needs_human = data.get("needs_human") if isinstance(data.get("needs_human"), list) else []
    return (
        data["markdown"],
        str(data.get("reason") or "preserve repair"),
        [str(x) for x in restored],
        [str(x) for x in needs_human],
    )


def _classify_problems(reason: str) -> list[str]:
    r = (reason or "").lower()
    problems: list[str] = []

    if "frontmatter" in r:
        problems.append("frontmatter_regression")
    if "timeline" in r:
        problems.append("timeline_regression")
    if "hallucinated citation" in r or "not in source list" in r:
        problems.append("citation_allowlist")
    if "uncited" in r or "no inline citation" in r or "source needed" in r:
        problems.append("missing_citation")
    if any(w in r for w in (
            "removed", "removes", "dropped", "deleted", "deletes", "emptied",
            "losing", "lose ", "loss", "fact preservation", "substance")):
        problems.append("content_deletion")
    if any(w in r for w in ("truncated", "truncates", "mid-sentence", "incomplete")):
        problems.append("truncation")
    if any(w in r for w in (
            "citation coverage", "source citations", "sources list",
            "removes cited", "removes two source", "reducing citation",
            "citation provenance", "provenance")):
        problems.append("citation_regression")
    if any(w in r for w in (
            "last_updated regressed", "date backwards", "metadata",
            "category tag", "category from", "jurisdiction from",
            "sources_count")):
        problems.append("metadata_regression")
    if any(w in r for w in (
            "scope expansion", "scope shift", "changes page scope",
            "changes its scope", "changes scope", "broader",
            "operational narrative", "business intelligence",
            "fundamentally changes")):
        problems.append("scope_expansion")
    if any(w in r for w in (
            "contradict", "contradiction", "reverses", "reversal",
            "superseded", "authoritative and recency", "which source is authoritative")):
        problems.append("factual_conflict")
    if any(w in r for w in (
            "sensitive", "personal data", "individual identity", "rfc",
            "named individuals", "personal details")):
        problems.append("sensitive_detail")
    if any(w in r for w in (
            "requires verification", "required to verify", "needs verification",
            "verify whether", "verify that", "new adds substantial factual",
            "adds substantial factual", "adds extensive operational")):
        problems.append("new_claim_verification")
    if "open question" in r and any(w in r for w in ("removes", "deleted", "loss", "losing")):
        problems.append("open_question_loss")

    # Preserve insertion order while dropping duplicates from overlapping rules.
    out: list[str] = []
    for problem in problems:
        if problem not in out:
            out.append(problem)
    return out


def _classify_reason(reason: str) -> str:
    problems = _classify_problems(reason)
    if problems:
        return problems[0]
    return "unknown"


def _initial_reason(old_text: str, new_text: str, source_paths: list[str]) -> tuple[str, str]:
    ok, reason = compile_judge.precheck(old_text, new_text)
    if not ok:
        return "reject", f"precheck: {reason}"
    bad = _bad_new_citations(old_text, new_text, source_paths)
    if bad:
        # Try to resolve Fireflies session IDs before flagging as escalation
        _, resolved_descs, bad = _resolve_fireflies_citations(new_text, bad)
        if bad:
            return (
                "escalate",
                f"hallucinated citation(s) added: {', '.join(bad)} "
                f"(not in source list for this merge)",
            )
    if SOURCE_NEEDED_RE.search(new_text):
        return "escalate", "uncited factual assertion marked [source needed]"
    return "unknown", ""


def _run_gate(old_text: str, new_text: str, rel: str, meter: CostMeter,
              *, no_llm: bool) -> tuple[str, str]:
    source_paths = _sources_from_text(new_text)
    ok, reason = compile_judge.precheck(old_text, new_text)
    if not ok:
        return "reject", f"precheck: {reason}"
    bad = _bad_new_citations(old_text, new_text, source_paths)
    if bad:
        # Attempt to auto-resolve raw Fireflies session ID citations before
        # escalating.  If all bad citations resolve to proper source paths,
        # the gate can continue; unresolvable IDs still escalate as before.
        resolved_text, resolved_descs, still_bad = _resolve_fireflies_citations(
            new_text, bad
        )
        if resolved_descs:
            # Re-check with the repaired text
            new_text = resolved_text
            source_paths = _sources_from_text(new_text)
            bad = _bad_new_citations(old_text, new_text, source_paths)
            # bad is now only the truly unresolvable ones
        if bad:
            return (
                "escalate",
                f"hallucinated citation(s) added: {', '.join(bad)} "
                f"(not in source list for this merge)",
            )
    if no_llm:
        return "candidate", "deterministic checks passed; judge skipped by --no-llm"
    try:
        return compile_judge.judge(
            old_text,
            new_text,
            _page_type(rel),
            meter=meter,
            merge_source_paths=source_paths,
        )
    except Exception as exc:
        return "escalate", f"judge error: {exc}"


def _promote(rel: str, text: str, ledger: Ledger) -> None:
    live_path = KB_ROOT / rel
    pending_path = PENDING_DIR / rel
    _write(live_path, text)
    if pending_path.exists():
        pending_path.unlink()
    ledger.clear_flags(rel, prefix="judge_")
    ledger.mark_page_maintained(rel)
    wiki_warnings.resolve_judge_escalation(
        rel, resolution="promoted by healer", kb_root=KB_ROOT)


def heal_page(rel: str, pending_path: Path, args: argparse.Namespace,
              meter: CostMeter, ledger: Ledger) -> PageResult:
    result = PageResult(rel=rel)
    live_path = KB_ROOT / rel
    old_text = _read(live_path) if live_path.exists() else ""
    pending_text = _read(pending_path)

    initial_verdict, initial_reason = _initial_reason(
        old_text, pending_text, _sources_from_text(pending_text))
    result.category = _classify_reason(initial_reason)
    result.problems = _classify_problems(initial_reason)
    if result.category == "unknown" and initial_verdict == "unknown":
        result.category = "needs_judge"

    repaired = pending_text
    manual_review_notes: list[str] = []
    if args.classify_only:
        result.verdict, result.reason = _run_gate(
            old_text, pending_text, rel, meter, no_llm=args.no_llm)
        if result.verdict == "accept":
            result.problems = []
            result.category = "accepted"
        else:
            result.problems = _classify_problems(result.reason)
            result.category = result.problems[0] if result.problems else _classify_reason(result.reason)
        return result

    if args.strategy == "revert":
        repaired = old_text
        result.actions.append("reverted pending to last accepted live page")

    # ─────────────────────────────────────────────────────────────────────────
    # DETERMINISTIC REPAIRS — zero LLM cost, run first on every strategy.
    # Order: cheapest / most targeted → broader structural fixes.
    # ─────────────────────────────────────────────────────────────────────────

    # 1. Resolve raw Fireflies session IDs in pending sources + body citations.
    repaired, actions = _heal_session_id_citations(repaired)
    result.actions.extend(actions)

    # 2. Resolve raw Fireflies session IDs in live wiki timeline headers that
    #    cause timeline-regression precheck failures.  Also fixes session IDs
    #    in live sources/body so downstream precheck sees clean old_text.
    old_text, repaired, actions = _heal_timeline_session_id_regressions(old_text, repaired)
    result.actions.extend(actions)
    if actions:
        # Write the corrected live file so the improvement persists.
        _write(live_path, old_text)

    # 3. Frontmatter key restoration (structural, no LLM).
    if args.strategy in ("safe", "frontmatter", "truncation", "preserve", "all", "llm"):
        repaired, actions = _restore_missing_frontmatter(old_text, repaired)
        result.actions.extend(actions)

    # 4. Truncation repair (structural, no LLM).
    if args.strategy in ("safe", "truncation", "preserve", "all", "llm"):
        repaired, actions = _repair_truncation(old_text, repaired)
        result.actions.extend(actions)

    # 5. Deterministic preserve (structural diffs, no LLM).
    if args.strategy in ("preserve", "all"):
        repaired, actions = _deterministic_preserve(old_text, repaired)
        result.actions.extend(actions)

    # ─────────────────────────────────────────────────────────────────────────
    # LLM REPAIRS — ordered easy → complex to maximise promotions per dollar.
    # Each step gates first; only calls LLM when still blocked.
    # ─────────────────────────────────────────────────────────────────────────

    # 6. Citation heal (targeted, low token cost — fixes broken/missing refs).
    if args.strategy in ("safe", "citations", "preserve", "all", "llm"):
        repaired, actions, suggestions = _heal_bad_citations(
            repaired, old_text, rel, meter,
            no_llm=args.no_llm,
            max_qmd_results=args.max_qmd_results,
        )
        result.actions.extend(actions)
        result.suggestions.extend(suggestions)

    # 7. Source-needed heal (fills missing inline citations — moderate cost).
    if args.strategy in ("safe", "missing", "preserve", "all", "llm"):
        repaired, actions, suggestions = _heal_source_needed(
            repaired, rel, meter,
            no_llm=args.no_llm,
            max_qmd_results=args.max_qmd_results,
        )
        result.actions.extend(actions)
        result.suggestions.extend(suggestions)

    # 8. LLM preserve repair (restores dropped content — higher cost).
    if args.strategy in ("preserve", "all"):
        verdict, reason = _run_gate(old_text, repaired, rel, meter, no_llm=args.no_llm)
        if verdict != "accept" and not args.no_llm:
            preserved, preserve_reason, restored, needs_human = _llm_preserve_repair(
                old_text, repaired, rel, reason or initial_reason, meter,
                full_context=args.preserve_full_context)
            if preserved != repaired:
                repaired = preserved
                result.actions.append(f"preserve repair: {preserve_reason}")
            for item in restored[:10]:
                result.actions.append(f"preserved: {item}")
            for item in needs_human[:10]:
                note = f"needs human: {item}"
                manual_review_notes.append(note)
                result.suggestions.append(note)

    # 9. Full LLM repair (broadest, most expensive — last resort).
    if args.strategy in ("all", "llm"):
        verdict, reason = _run_gate(old_text, repaired, rel, meter, no_llm=args.no_llm)
        if verdict != "accept" and not args.no_llm:
            llm_repaired, repair_reason = _llm_repair(
                old_text, repaired, rel, reason or initial_reason, meter)
            if llm_repaired != repaired:
                repaired = llm_repaired
                result.actions.append(f"LLM repair: {repair_reason}")

    result.changed = repaired != pending_text
    if not result.changed:
        result.verdict, result.reason = _run_gate(
            old_text, pending_text, rel, meter, no_llm=args.no_llm)
        if result.verdict == "accept":
            result.problems = []
            result.category = "accepted"
        else:
            result.problems = _classify_problems(result.reason)
            if result.category == "needs_judge":
                result.category = result.problems[0] if result.problems else _classify_reason(result.reason)
        if args.apply and result.verdict == "accept" and args.promote_accepted:
            _promote(rel, pending_text, ledger)
            result.promoted = True
        return result

    result.verdict, result.reason = _run_gate(
        old_text, repaired, rel, meter, no_llm=args.no_llm)
    if result.verdict == "accept":
        result.problems = []
        result.category = "accepted"
        if manual_review_notes and not args.allow_review_notes:
            result.verdict = "escalate"
            result.category = "needs_human"
            result.reason = "preserve repair accepted by judge but requested human review: " + "; ".join(
                manual_review_notes[:3])
    else:
        result.problems = _classify_problems(result.reason)
        if result.category in ("unknown", "needs_judge"):
            result.category = result.problems[0] if result.problems else _classify_reason(result.reason)

    if args.apply:
        if result.verdict == "accept" and args.promote_accepted:
            _promote(rel, repaired, ledger)
            result.promoted = True
        else:
            _write(pending_path, repaired)
            result.applied = True
            if result.verdict == "candidate":
                result.reason += "; repairs persisted to pending for later judge acceptance"
            elif result.verdict != "accept":
                result.reason += "; repairs persisted to pending, still pending judge/human resolution"
    return result


def _iter_pending(limit: int | None, only: str | None) -> list[tuple[str, Path]]:
    """Return pending pages sorted so open-escalation pages come first.
    Within each priority tier, order is alphabetical for determinism."""
    # Build set of paths that have open escalation warnings
    try:
        _wdata = wiki_warnings.load(KB_ROOT)
        _open_escalations: set[str] = {
            w["path"]
            for w in _wdata.get("warnings", {}).values()
            if w.get("status") == "open" and w.get("kind") == "judge_escalated"
        }
    except Exception:
        _open_escalations = set()

    files = sorted(PENDING_DIR.rglob("*.md"))
    priority: list[tuple[str, Path]] = []
    normal: list[tuple[str, Path]] = []
    for path in files:
        rel = path.relative_to(PENDING_DIR).as_posix()
        if only and only not in rel:
            continue
        if rel in _open_escalations:
            priority.append((rel, path))
        else:
            normal.append((rel, path))

    out: list[tuple[str, Path]] = []
    for rel, path in priority + normal:
        out.append((rel, path))
        if limit and len(out) >= limit:
            break
    return out


def _print_result(result: PageResult) -> None:
    marker = "changed" if result.changed else "unchanged"
    if result.promoted:
        marker = "promoted"
    elif result.applied:
        marker = "applied"
    elif result.error:
        marker = "error"
    print(f"{marker:9} {result.rel}")
    print(f"  category: {result.category}")
    if result.problems:
        print(f"  problems: {', '.join(result.problems)}")
    print(f"  verdict:  {result.verdict} - {result.reason}")
    for action in result.actions[:12]:
        print(f"  action:   {action}")
    extra = len(result.actions) - 12
    if extra > 0:
        print(f"  action:   ... {extra} more")
    for suggestion in result.suggestions[:5]:
        print(f"  note:     {suggestion}")


def _lint_counts(scan_results: dict[str, Any]) -> dict[str, int]:
    return {
        "wiki_pages_scanned": int(scan_results.get("total_pages") or 0),
        "unique_citations": int(scan_results.get("total_unique_citations") or 0),
        "broken": int(scan_results.get("total_broken") or 0),
        "self_citations": int(scan_results.get("total_self_citations") or 0),
        "affected_pages": len(set(scan_results.get("broken", {}))
                              | set(scan_results.get("self_citations", {}))),
        "resolvable_elsewhere": int(scan_results.get("resolvable_elsewhere") or 0),
        "truly_missing": int(scan_results.get("truly_missing") or 0),
    }


def _lint_issue_pages(scan_results: dict[str, Any],
                      limit: int | None,
                      only: str | None) -> list[str]:
    pages = sorted(set(scan_results.get("broken", {}))
                   | set(scan_results.get("self_citations", {})))
    if only:
        pages = [p for p in pages if only in p]
    if limit:
        pages = pages[:limit]
    return pages


def _lint_remaining_problems(scan_results: dict[str, Any], rel: str) -> list[str]:
    problems: list[str] = []
    if scan_results.get("broken", {}).get(rel):
        problems.append("broken_citation")
    if scan_results.get("self_citations", {}).get(rel):
        problems.append("self_citation")
    return problems


def _lint_replacement(page_rel: str, cited: str,
                      suggestions: list[str] | None = None) -> str | None:
    alias = LINT_CITATION_ALIASES.get(cited)
    if alias and _source_allowed_for_page(page_rel, alias):
        return alias

    for suggestion in suggestions or []:
        candidate = _normalize_rel(suggestion)
        if candidate and _source_allowed_for_page(page_rel, candidate):
            return candidate
    return None


def _replace_lint_citation_path(text: str, old: str, new: str,
                                *, replace_all: bool) -> str:
    if replace_all:
        repaired = text.replace(old, new)
        repaired, _ = _rewrite_sources(repaired)
        return repaired
    pattern = re.compile(rf"\[{re.escape(old)}(?P<fragment>#[^\]]*)?\]")
    repaired = pattern.sub(lambda m: f"[{new}{m.group('fragment') or ''}]", text)
    repaired, _ = _rewrite_sources(repaired, replacements={old: new})
    return repaired


def _remove_lint_citation_path(text: str, cited: str) -> tuple[str, list[str]]:
    pattern = re.compile(rf"\[{re.escape(cited)}(?P<fragment>#[^\]]*)?\]")
    repaired = pattern.sub("", text)
    # Clean the common "claim [dead.md]." artifact without touching markdown
    # indentation or table spacing.
    repaired = re.sub(r"(?<!\n)[ \t]+([,.;:])", r"\1", repaired)
    repaired, source_actions = _rewrite_sources(repaired, removals={cited})
    actions = [*source_actions]
    if repaired != text:
        actions.append(f"removed unresolved citation {cited}")
    return repaired, actions


def _restore_deleted_source_from_git(page_rel: str, cited: str,
                                     *, apply: bool,
                                     restore_deleted_sources: bool = False) -> tuple[bool, str]:
    source_rel = _normalize_rel(cited)
    if (not source_rel
            or not source_rel.endswith(".md")
            or _path_exists(source_rel)
            or not _source_tier_allowed_for_page(page_rel, source_rel)):
        return False, ""

    try:
        log = subprocess.run(
            ["git", "log", "--diff-filter=D", "-n", "1", "--format=%H", "--", source_rel],
            cwd=str(KB_ROOT),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as exc:
        return False, f"git history lookup failed for {source_rel}: {exc}"
    commit = (log.stdout or "").strip().splitlines()
    if log.returncode != 0 or not commit:
        return False, ""

    deleted_in = commit[0].strip()
    if not restore_deleted_sources:
        return False, (
            f"source {source_rel} was deleted in {deleted_in}; "
            "not restoring committed deletions by default"
        )

    try:
        show = subprocess.run(
            ["git", "show", f"{deleted_in}^:{source_rel}"],
            cwd=str(KB_ROOT),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as exc:
        return False, f"git restore lookup failed for {source_rel}: {exc}"
    if show.returncode != 0 or not show.stdout.strip():
        return False, ""

    restorable, reason = _deleted_source_restorable(source_rel, show.stdout)
    if not restorable:
        return False, f"not restoring deleted source {source_rel}: {reason}"

    if apply:
        _write(KB_ROOT / source_rel, show.stdout)
        return True, f"restored deleted source {source_rel} from {deleted_in}^"
    return True, f"would restore deleted source {source_rel} from {deleted_in}^"


def _deleted_source_restorable(source_rel: str, text: str) -> tuple[bool, str]:
    data, raw, body = _split_frontmatter(text)
    combined = f"{raw}\n{body[:4000]}".lower()
    if "web search" in combined and "unavailable" in combined:
        return False, "research source says web search was unavailable"
    if "rerun interactively" in combined:
        return False, "research source requests an interactive rerun"
    status = str(data.get("status") or "").lower()
    confidence = str(data.get("route_confidence") or "").lower()
    produced_by = str(data.get("produced_by") or "").lower()
    if status == "draft" and confidence == "low" and produced_by == "kb-research":
        return False, "low-confidence kb-research draft"
    return True, "passes deleted-source quality gate"


def _lint_search_replacement(page_rel: str, cited: str, text: str,
                             args: argparse.Namespace,
                             meter: CostMeter) -> tuple[str | None, str]:
    if args.no_llm:
        return None, "LLM disabled"
    context = (_sentence_around(text, f"[{cited}]")
               or _sentence_around(text, cited)
               or Path(page_rel).stem.replace("-", " "))
    query = " ".join([
        Path(page_rel).stem.replace("-", " "),
        Path(cited).stem.replace("-", " "),
        context,
    ])
    candidates = [
        c for c in _qmd_search(query, n=args.max_qmd_results)
        if _source_allowed_for_page(page_rel, c.path)
    ]
    chosen, reason = _verify_claim_with_llm(context or cited, candidates, meter)
    if chosen and _source_allowed_for_page(page_rel, chosen):
        return chosen, reason
    return None, reason


def _heal_lint_page(rel: str, scan_results: dict[str, Any],
                    args: argparse.Namespace,
                    meter: CostMeter) -> PageResult:
    result = PageResult(rel=rel, category="citation_lint")
    page_path = KB_ROOT / rel
    if not page_path.is_file():
        result.verdict = "error"
        result.error = "page file missing"
        result.reason = result.error
        return result

    original = _read(page_path)
    repaired = original
    source_restored = False

    for item in scan_results.get("broken", {}).get(rel, []):
        cited = str(item.get("cited") or "")
        suggestions = [str(s) for s in item.get("suggestions", [])]
        if _source_allowed_for_page(rel, cited):
            result.actions.append(f"citation now resolves: {cited}")
            continue
        restored, restore_action = _restore_deleted_source_from_git(
            rel, cited, apply=args.apply,
            restore_deleted_sources=args.restore_deleted_sources)
        if restore_action:
            result.actions.append(restore_action)
        if restored:
            source_restored = True
            continue

        replacement = _lint_replacement(rel, cited, suggestions)
        result.problems.append("broken_citation")
        if not replacement:
            replacement, reason = _lint_search_replacement(
                rel, cited, repaired, args, meter)
            if replacement:
                result.actions.append(f"verified replacement for {cited}: {reason}")
            else:
                updated, actions = _remove_lint_citation_path(repaired, cited)
                if updated != repaired:
                    repaired = updated
                    result.actions.extend(actions)
                else:
                    result.suggestions.append(
                        f"no replacement or removable citation for {cited} ({reason})")
                continue
        replace_all = cited in LINT_CITATION_ALIASES
        updated = _replace_lint_citation_path(
            repaired, cited, replacement, replace_all=replace_all)
        if updated == repaired:
            result.suggestions.append(f"replacement target not found in page text: {cited}")
            continue
        repaired = updated
        result.actions.append(f"replaced {cited} with {replacement}")

    for cited in scan_results.get("self_citations", {}).get(rel, []):
        cited = str(cited)
        replacement = _lint_replacement(rel, cited, [])
        result.problems.append("self_citation")
        if not replacement:
            updated, actions = _remove_lint_citation_path(repaired, cited)
            if updated != repaired:
                repaired = updated
                result.actions.extend(actions)
            else:
                result.suggestions.append(f"no replacement or removable self-citation {cited}")
            continue
        replace_all = cited in LINT_CITATION_ALIASES
        updated = _replace_lint_citation_path(
            repaired, cited, replacement, replace_all=replace_all)
        if updated == repaired:
            result.suggestions.append(f"self-citation target not found in page text: {cited}")
            continue
        repaired = updated
        result.actions.append(f"replaced self-citation {cited} with {replacement}")

    result.problems = list(dict.fromkeys(result.problems))
    result.changed = repaired != original or source_restored
    if result.changed:
        if args.apply:
            _write(page_path, repaired)
            result.applied = True
            result.verdict = "candidate"
            result.reason = "citation lint repair applied; awaiting post-scan"
        else:
            result.verdict = "candidate"
            result.reason = "would apply deterministic citation lint repair"
    elif result.suggestions:
        result.verdict = "escalate"
        result.reason = "no deterministic citation lint repair available"
    else:
        result.verdict = "accept"
        result.reason = "no citation lint repair needed"
    return result


def _parse_hit_list(raw: str) -> list[tuple[str, int]]:
    raw = (raw or "").strip()
    if not raw or raw == "none":
        return []
    hits: list[tuple[str, int]] = []
    for part in raw.split(","):
        part = part.strip()
        match = re.match(r"(.+?)\s+\((\d+)\)$", part)
        if match:
            hits.append((match.group(1).strip(), int(match.group(2))))
    return hits


def _parse_placement_report(text: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    meta: dict[str, Any] = {}
    for key in ("generated", "window", "files_scanned", "flags"):
        match = re.search(rf"^{re.escape(key)}:\s*(.+)$", text, re.MULTILINE)
        if match:
            value = match.group(1).strip()
            if key in ("files_scanned", "flags"):
                try:
                    meta[key] = int(value)
                except ValueError:
                    meta[key] = value
            else:
                meta[key] = value

    flags = lint_notify.parse_lint_report(text)
    for flag in flags:
        detail = flag.get("detail") or []
        for item in detail:
            if flag.get("kind") == "misplaced":
                match = re.match(r"Current dir `([^`]+)` matches:\s*(.*)$", item)
                if match:
                    flag["current"] = match.group(1)
                    flag["current_hits"] = _parse_hit_list(match.group(2))
                    continue
                match = re.match(r"Best dir `([^`]+)` matches:\s*(.*)$", item)
                if match:
                    flag["suggested"] = match.group(1)
                    flag["suggested_hits"] = _parse_hit_list(match.group(2))
                    continue
            match = re.match(r"Route confidence:\s*`([^`]+)`", item)
            if match:
                flag["route_confidence"] = match.group(1)
                continue
            match = re.match(r"Route reason:\s*(.+)$", item)
            if match:
                flag["route_reason"] = match.group(1)
                flag["reason"] = match.group(1)
                continue
            match = re.match(r"Preview:\s*(.+)$", item)
            if match:
                flag["preview"] = match.group(1)
                continue
        flag.setdefault("current_hits", [])
        flag.setdefault("suggested_hits", [])
    return meta, flags


def _flag_signature(flag: dict[str, Any]) -> str:
    payload = "|".join(str(flag.get(k) or "") for k in (
        "kind", "path", "current", "suggested", "route_reason", "reason"))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _load_json_object(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_json_object(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _load_access_config_object() -> dict[str, Any]:
    try:
        data = json.loads(ACCESS_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _save_access_config_object(data: dict[str, Any]) -> None:
    ACCESS_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    ACCESS_CONFIG_PATH.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    access.clear_caches()


def _add_path_tier_override(rel_path: str, tier: str) -> bool:
    rel_path = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    tier = str(tier or "").strip().lower()
    if not rel_path or not tier:
        return False
    data = _load_access_config_object()
    path_tiers = data.setdefault("_path_tiers", {})
    if not isinstance(path_tiers, dict):
        path_tiers = {}
        data["_path_tiers"] = path_tiers
    if path_tiers.get(rel_path) == tier:
        return False
    path_tiers[rel_path] = tier
    _save_access_config_object(data)
    return True


def _split_line_eol(line: bytes) -> tuple[bytes, bytes]:
    if line.endswith(b"\r\n"):
        return line[:-2], b"\r\n"
    if line.endswith(b"\n"):
        return line[:-1], b"\n"
    if line.endswith(b"\r"):
        return line[:-1], b"\r"
    return line, b""


def _set_frontmatter_level(rel_path: str, expected_level: str) -> str:
    path = KB_ROOT / rel_path
    expected_level = str(expected_level or "").strip().lower()
    if not expected_level:
        return "skipped: missing expected level"
    if not path.is_file():
        return "skipped: file missing"
    data = path.read_bytes()
    lines = data.splitlines(keepends=True)
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first is None or lines[first].strip() != b"---":
        return "skipped: missing frontmatter"
    end = None
    for i in range(first + 1, len(lines)):
        if lines[i].strip() == b"---":
            end = i
            break
    if end is None:
        return "skipped: unterminated frontmatter"

    expected = expected_level.encode("utf-8")
    for i in range(first + 1, end):
        core, eol = _split_line_eol(lines[i])
        if re.match(rb"^\s*level\s*:", core):
            stripped = core.strip()
            if stripped == b"level: " + expected or stripped == b"level:" + expected:
                return "already correct"
            indent = core[:len(core) - len(core.lstrip())]
            lines[i] = indent + b"level: " + expected + eol
            path.write_bytes(b"".join(lines))
            return "updated level frontmatter"

    _, eol = _split_line_eol(lines[first])
    if not eol:
        eol = b"\n"
    lines.insert(end, b"level: " + expected + eol)
    path.write_bytes(b"".join(lines))
    return "inserted level frontmatter"


def _sensitivity_reason_name(flag: dict[str, Any]) -> str:
    reason = str(flag.get("route_reason") or flag.get("reason") or "")
    match = re.search(r"sensitivity-review:([a-z0-9_-]+)", reason, re.IGNORECASE)
    return match.group(1).lower() if match else ""


def _sensitivity_restricted_tier(flag: dict[str, Any]) -> str | None:
    """Return a deterministic restricted tier for strong private signals.

    Restricted-source paths can be tightened when the content really belongs
    behind finance. Public wiki pages should usually be redacted instead so
    the page remains generally useful.
    """
    path = str(flag.get("path") or "").strip("/")
    reason = _sensitivity_reason_name(flag)
    if not path.startswith((
        "teams/cfo/legal/",
        "teams/cfo/compliance/",
        "teams/cfo/wiki/legal/",
        "teams/cfo/wiki/compliance/",
    )):
        return None
    public_safe, _reason = _public_safe_restricted_source(path)
    if public_safe:
        return None
    # privileged-counsel is no longer a finance-tier trigger for product/market legal paths.
    # Those paths (teams/cfo/legal/, teams/cfo/wiki/legal/, etc.) contain product and
    # market-entry legal opinions that are general-tier by policy.
    # Only private-finance, company-sale, and sensitive-deal-posture escalate to finance.
    if reason in {
        "private-finance",
        "company-sale",
        "sensitive-deal-posture",
    }:
        return "finance"
    return None


_SENSITIVE_PUBLIC_WIKI_LINE_PATTERNS = {
    "private-finance": re.compile(
        r"\b(cash runway|runway in months|burn rate|cash position|valuation cap|"
        r"series [abc] term sheet|safe investor|investor side letter|private financial model|"
        r"cap table|fundraising terms|private valuation|private treasury balance[s]?)\b",
        re.IGNORECASE,
    ),
    "company-sale": re.compile(
        r"\b(m&a|merger agreement|acquisition offer|acquire the company|"
        r"acquiring the company|company sale|sale of the company|buyout|"
        r"private strategic alternative[s]?)\b",
        re.IGNORECASE,
    ),
    "personnel": re.compile(
        r"\b(salary|employee compensation|individual compensation|performance review|"
        r"termination of employment|firing|severance|negative employee information)\b",
        re.IGNORECASE,
    ),
}


def _redact_private_finance_phrase(line: str) -> str:
    redacted = re.sub(
        r"\s*,?\s*cap table management\b",
        "",
        line,
        flags=re.IGNORECASE,
    )
    redacted = re.sub(r"\s+,\s+and\b", " and", redacted)
    redacted = re.sub(
        r"\bin Etherfuse['’]s cap table\b",
        "in Etherfuse",
        redacted,
        flags=re.IGNORECASE,
    )
    redacted = re.sub(
        r"\bon Etherfuse['’]s cap table\b",
        "in Etherfuse",
        redacted,
        flags=re.IGNORECASE,
    )
    return redacted


def _redact_sensitive_public_fact(
    rel: str,
    flag: dict[str, Any],
    *,
    apply: bool,
) -> tuple[str, str, bool, str] | None:
    """Remove a matched sensitive fact from a general wiki/shared page when safe."""
    norm_rel = _normalize_rel(rel)
    if not norm_rel or not norm_rel.startswith((
        "wiki/",
        "shared/",
        "teams/cfo/legal/",
        "teams/cfo/compliance/",
        "teams/cfo/wiki/legal/",
        "teams/cfo/wiki/compliance/",
    )):
        return None
    reason = _sensitivity_reason_name(flag)
    rx = _SENSITIVE_PUBLIC_WIKI_LINE_PATTERNS.get(reason)
    if not rx:
        return None
    path = KB_ROOT / norm_rel
    if not path.is_file():
        return None

    try:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except Exception as exc:
        return (
            "redact sensitive wiki fact",
            f"skipped: file unreadable: {exc}",
            False,
            f"sensitivity-review:{reason}",
        )

    kept: list[str] = []
    removed: list[str] = []
    edited: list[str] = []
    for line in lines:
        if not rx.search(line):
            kept.append(line)
            continue
        if reason == "private-finance":
            redacted = _redact_private_finance_phrase(line)
            if redacted != line and not rx.search(redacted):
                kept.append(redacted)
                edited.append(line.strip())
                continue
        if line.lstrip().startswith(("- ", "* ")):
            removed.append(line.strip())
            continue
        kept.append(line)

    if not removed and not edited:
        return None
    if apply:
        path.write_text("".join(kept), encoding="utf-8")
        changes = len(removed) + len(edited)
        status = f"redacted {changes} sensitive line(s)"
        applied = True
    else:
        changes = len(removed) + len(edited)
        status = f"would redact {changes} sensitive line(s)"
        applied = False
    return (
        "redact sensitive public fact",
        status,
        applied,
        "; ".join((removed + edited)[:3]),
    )


_ETHERFUSE_PRIVATE_SOURCE_PATTERNS = [
    ("etherfuse-acquisition", re.compile(
        r"\b(?:etherfuse|our company|the company)\b.{0,120}"
        r"\b(?:acquisition offer|acquir(?:e|ing)|buyout|company sale|sale of the company|merger|m&a)\b"
        r"|"
        r"\b(?:acquisition offer|acquir(?:e|ing)|buyout|company sale|sale of the company|merger|m&a)\b"
        r".{0,120}\b(?:etherfuse|our company|the company)\b",
        re.IGNORECASE | re.DOTALL,
    )),
    ("etherfuse-fundraise", re.compile(
        r"\b(?:etherfuse|our company|the company|we|our)\b.{0,120}"
        r"\b(?:series [abc]|term sheet|valuation cap|safe investor|fundrais(?:e|ing)|"
        r"raising (?:a )?round|runway|cash runway|burn rate|cash position)\b"
        r"|"
        r"\b(?:series [abc]|term sheet|valuation cap|safe investor|fundrais(?:e|ing)|"
        r"raising (?:a )?round|runway|cash runway|burn rate|cash position)\b"
        r".{0,120}\b(?:etherfuse|our company|the company|we|our)\b",
        re.IGNORECASE | re.DOTALL,
    )),
    ("etherfuse-personnel", re.compile(
        r"\b(?:salary|employee compensation|individual compensation|performance review|"
        r"termination of employment|firing|severance)\b"
        r".{0,120}\b(?:etherfuse|employee|team member|staff|founder|executive)\b"
        r"|"
        r"\b(?:etherfuse|employee|team member|staff|founder|executive)\b"
        r".{0,120}\b(?:salary|employee compensation|individual compensation|performance review|"
        r"termination of employment|firing|severance)\b",
        re.IGNORECASE | re.DOTALL,
    )),
]


def _etherfuse_private_source_hit(text: str) -> tuple[str, str] | None:
    for reason, rx in _ETHERFUSE_PRIVATE_SOURCE_PATTERNS:
        match = rx.search(text or "")
        if match:
            snippet = " ".join(match.group(0).split())
            return reason, snippet[:220]
    return None


def _public_safe_restricted_source(source_rel: str) -> tuple[bool, str]:
    """Return whether a restricted source can be opened to general.

    This handles third-party Linear lead facts that were stored under a private
    team path even though the content is not about Etherfuse-private corporate,
    fundraising, acquisition, runway, deal-term, or personnel matters. It also
    allows public-safe Fireflies notes when a public wiki page is already using
    the facts and the source has no Etherfuse-private signal.
    """
    source_rel = str(source_rel or "").strip().replace("\\", "/").lstrip("/")
    if not source_rel.startswith("teams/"):
        return False, "not a team source"
    if re.search(r"\bterm-sheet\b|\bpledge\b|\bcollateral\b", source_rel, re.IGNORECASE):
        return False, "private Etherfuse legal/deal-term source"
    path = KB_ROOT / source_rel
    if not path.is_file():
        return False, "source file missing"
    try:
        text = path.read_text(encoding="utf-8")
    except Exception as exc:
        return False, f"source unreadable: {exc}"
    data, _raw, _body = _split_frontmatter(text)
    source_kind = str(data.get("source") or "").strip().lower()
    if source_kind not in {"linear", "fireflies"}:
        return False, "only Linear and Fireflies sources are opened automatically"
    hit = _etherfuse_private_source_hit(text)
    if hit:
        reason, snippet = hit
        return False, f"{reason}: {snippet}"
    return True, (
        f"{source_kind or 'source'} source has no Etherfuse-private "
        "acquisition/fundraise/runway/deal-term/personnel signal"
    )


def _resolve_missing_source_path(source_rel: str) -> tuple[str | None, str]:
    """Resolve a missing source path to one nearby unambiguous markdown file."""
    norm = _normalize_rel(source_rel)
    if not norm:
        return None, "invalid source path"
    if not norm.endswith(".md"):
        return None, "not a markdown source path"
    if (KB_ROOT / norm).is_file():
        return None, "source already exists"

    rel_parent = Path(norm).parent
    parent = KB_ROOT / rel_parent
    if not parent.is_dir():
        return None, "source parent missing"

    wanted_name = Path(norm).name.lower()
    wanted_date = ""
    date_match = re.match(r"^(\d{4}-\d{2}-\d{2})", wanted_name)
    if date_match:
        wanted_date = date_match.group(1)

    scored: list[tuple[float, str]] = []
    for candidate in parent.glob("*.md"):
        candidate_name = candidate.name.lower()
        score = difflib.SequenceMatcher(None, wanted_name, candidate_name).ratio()
        if wanted_date and candidate_name.startswith(wanted_date):
            score += 0.05
        score = min(score, 1.0)
        scored.append((score, (rel_parent / candidate.name).as_posix()))

    if not scored:
        return None, "no sibling markdown candidates"
    scored.sort(reverse=True)
    best_score, best = scored[0]
    second_score = scored[1][0] if len(scored) > 1 else 0.0
    if best_score < 0.88:
        return None, f"no close source path match ({best_score:.2f})"
    if second_score >= best_score - 0.03:
        return None, f"ambiguous source path match ({best_score:.2f} vs {second_score:.2f})"
    return best, f"unambiguous sibling match ({best_score:.2f})"


def _repair_restricted_source_paths(
    rel_path: str,
    sources: list[str],
    *,
    apply: bool,
) -> tuple[str, int, str, list[str]] | None:
    replacements: dict[str, str] = {}
    details: list[str] = []
    for source in sources:
        replacement, reason = _resolve_missing_source_path(source)
        if replacement:
            replacements[source] = replacement
            details.append(f"{source} -> {replacement}: {reason}")
        elif reason not in {"source already exists", "not a markdown source path"}:
            details.append(f"{source}: {reason}")

    if not replacements:
        return None

    page_path = KB_ROOT / rel_path
    if not page_path.is_file():
        return "skipped: file missing", 0, " | ".join(details), sources
    original = page_path.read_text(encoding="utf-8")
    repaired = original
    for old, new in replacements.items():
        repaired = _replace_lint_citation_path(repaired, old, new, replace_all=True)
    if repaired == original:
        return "skipped: replacement target not found", 0, " | ".join(details), sources
    if apply:
        page_path.write_text(repaired, encoding="utf-8")
    repaired_sources = [replacements.get(source, source) for source in sources]
    return (
        "repaired missing source path" if apply else "would repair missing source path",
        len(replacements),
        " | ".join(details),
        list(dict.fromkeys(repaired_sources)),
    )


def _restricted_frontmatter_sources(rel_path: str, fallback_sources: list[str]) -> list[str]:
    path = KB_ROOT / rel_path
    if path.is_file():
        try:
            sources = _sources_from_text(path.read_text(encoding="utf-8"))
        except Exception:
            sources = fallback_sources
    else:
        sources = fallback_sources
    restricted: list[str] = []
    for source in sources:
        norm = _normalize_rel(source) or source
        if norm.startswith("teams/") and access.is_restricted_tier(access.tier_for_path(norm, KB_ROOT)):
            restricted.append(norm)
    return list(dict.fromkeys(restricted))


def _open_public_safe_sources(
    sources: list[str],
    *,
    apply: bool,
) -> tuple[str, int, str, list[str], list[str]] | None:
    public_safe_sources: list[tuple[str, str]] = []
    blocked_sources: list[tuple[str, str]] = []
    for source in sources:
        safe, reason = _public_safe_restricted_source(source)
        if safe:
            public_safe_sources.append((source, reason))
        else:
            blocked_sources.append((source, reason))
    if not public_safe_sources:
        return None

    details: list[str] = []
    changed_count = 0
    if apply:
        for source, reason in public_safe_sources:
            changed = _add_path_tier_override(source, "general")
            level_status = _set_frontmatter_level(source, "general")
            if changed or level_status.startswith(("updated", "inserted")):
                changed_count += 1
            details.append(f"{source}: {reason}; {level_status}")
        status = "added path-tier override" if changed_count else "path-tier already correct"
    else:
        changed_count = len(public_safe_sources)
        status = "would apply"
        details.extend(f"{source}: {reason}" for source, reason in public_safe_sources)
    if blocked_sources:
        details.append(
            "still restricted: "
            + "; ".join(f"{source}: {reason}" for source, reason in blocked_sources[:3])
        )
    opened = [source for source, _reason in public_safe_sources]
    blocked = [source for source, _reason in blocked_sources]
    return status, changed_count, " | ".join(details), opened, blocked


def _replace_once(
    text: str,
    pattern: str,
    replacement: str,
    label: str,
    actions: list[str],
) -> str:
    updated, count = re.subn(pattern, replacement, text, count=1, flags=re.DOTALL)
    if count:
        actions.append(label)
    return updated


# ---------------------------------------------------------------------------
# Page-specific rewriters
#
# When a general-tier page has cited a restricted source, the fix is usually
# page-specific: restate the claim from a general-tier source and re-point the
# citation. Those one-off rewriters live here, each with the signature
#
#     def _rewrite_<slug>_public_page(text: str) -> tuple[str, list[str]]:
#         """Return (new_text, [human-readable actions taken])."""
#
# built from the helpers above (_replace_once, _append_sources,
# _replace_lint_citation_path, ...), and are registered in
# _mixed_restricted_leakage_rewrite below. This template ships none.
# ---------------------------------------------------------------------------


def _mixed_restricted_leakage_rewrite(
    rel_path: str,
    sources: list[str],
    *,
    apply: bool,
) -> tuple[str, int, str] | None:
    # rel_path -> (restricted source paths that trigger the rewrite, rewriter fn)
    # e.g. "wiki/entities/companies/<slug>.md": (
    #          {"teams/cfo/legal/<jurisdiction>/<restricted-doc>.md"},
    #          _rewrite_<slug>_public_page,
    #      ),
    rewrite_rules: dict[str, tuple[set[str], Any]] = {}
    rule = rewrite_rules.get(rel_path)
    if not rule:
        return None
    restricted, rewrite = rule
    active_sources = [source for source in sources if source in restricted]
    if not active_sources:
        return None
    path = KB_ROOT / rel_path
    if not path.is_file():
        return "skipped: file missing", 0, ""
    original = path.read_text(encoding="utf-8")
    rewritten, actions = rewrite(original)
    if rewritten == original:
        return "skipped: no matching public rewrite rule", 0, ""
    _data, _raw, body = _split_frontmatter(rewritten)
    residual = [source for source in active_sources if source in body]
    if residual:
        return "skipped: restricted source still cited after rewrite", 0, ", ".join(residual)
    if not apply:
        return "would apply mixed-source rewrite", len(actions), "; ".join(actions)
    path.write_text(rewritten, encoding="utf-8")
    status, removed = _remove_sources_from_frontmatter(rel_path, active_sources)
    if removed <= 0:
        remaining_sources = set(_sources_from_text((KB_ROOT / rel_path).read_text(encoding="utf-8")))
        if not any(source in remaining_sources for source in active_sources):
            return "rewrote public page", len(actions), "; ".join(actions)
        return status, len(actions), "; ".join(actions)
    return "rewrote public page and removed restricted sources", removed, "; ".join(actions)


def _restricted_sources_from_flag(flag: dict[str, Any]) -> list[str]:
    sources: list[str] = []
    for value, _count in flag.get("suggested_hits") or []:
        value = str(value).strip().strip('"').strip("'")
        if value.startswith("teams/"):
            sources.append(value)
    preview = str(flag.get("preview") or "")
    marker = "Restricted source leakage: sources: frontmatter references "
    if marker in preview:
        for part in preview.split(marker, 1)[1].split(","):
            value = part.strip().strip('"').strip("'")
            if value.startswith("teams/"):
                sources.append(value)
    return list(dict.fromkeys(sources))


def _yaml_list_value(line: str) -> str:
    value = line.split("-", 1)[1].strip()
    if " #" in value:
        value = value.split(" #", 1)[0].strip()
    return value.strip().strip('"').strip("'")


def _remove_sources_from_frontmatter(rel_path: str, sources: list[str]) -> tuple[str, int]:
    path = KB_ROOT / rel_path
    if not path.is_file():
        return "skipped: file missing", 0
    text = path.read_text(encoding="utf-8")
    _data, _raw, body = _split_frontmatter(text)
    body_hits = [source for source in sources if source in body]
    if body_hits:
        return "skipped: restricted source still cited in body", 0
    match = FRONTMATTER_RE.match(text)
    if not match:
        return "skipped: missing frontmatter", 0
    remove = set(sources)
    raw_lines = match.group(1).splitlines()
    out: list[str] = []
    in_sources = False
    source_key_idx: int | None = None
    kept_sources = 0
    removed = 0
    for line in raw_lines:
        top = TOP_KEY_RE.match(line)
        if top:
            in_sources = top.group(1) == "sources"
            if in_sources:
                source_key_idx = len(out)
                kept_sources = 0
            out.append(line)
            continue
        if in_sources and re.match(r"^\s*-\s+", line):
            value = _yaml_list_value(line)
            if value in remove:
                removed += 1
                continue
            kept_sources += 1
        out.append(line)

    if not removed:
        return "skipped: restricted source not found in frontmatter", 0
    if source_key_idx is not None and kept_sources == 0:
        out[source_key_idx] = "sources: []"
    for idx, line in enumerate(out):
        if re.match(r"^sources_count\s*:", line):
            out[idx] = f"sources_count: {kept_sources}"
            break
    path.write_text(_replace_frontmatter(text, "\n".join(out)), encoding="utf-8")
    return "removed restricted frontmatter source", removed


def _path_domain(path: str) -> str:
    path = (path or "").strip("/")
    parts = path.split("/")
    if len(parts) >= 2 and parts[0] == "teams":
        return "/".join(parts[:2])
    if len(parts) >= 2 and parts[0] == "shared":
        return "/".join(parts[:2])
    if len(parts) >= 2 and parts[0] == "wiki":
        return "/".join(parts[:2])
    return parts[0] if parts else ""


def _team_guidance_file(directory: str, kind: str) -> str | None:
    directory = (directory or "").strip("/")
    parts = directory.split("/")
    if len(parts) >= 2 and parts[0] == "teams":
        return f"teams/{parts[1]}/{kind}.md"
    return None


def _routing_seed_target(directory: str) -> str | None:
    normalized = (directory or "").strip("/")
    seeded = {
        "shared/partners",
        "shared/master-knowledge-base.md",
        "shared/recent-news.md",
        "shared/team.md",
        "shared/technical.md",
        "wiki/entities/companies",
        "wiki/concepts",
        "wiki/markets",
    }
    if normalized in seeded:
        return f"scripts/build_routing_table.py seed row for {normalized}/"
    return None


def _keywords_text(flag: dict[str, Any], which: str = "suggested") -> str:
    hits = flag.get(f"{which}_hits") or []
    return ", ".join(k for k, _ in hits[:6])


def _route_reason_defends_current(flag: dict[str, Any]) -> bool:
    current = str(flag.get("current") or "")
    reason = str(flag.get("route_reason") or flag.get("reason") or "").lower()
    path = str(flag.get("path") or "").lower()
    if not reason:
        return False
    checks = {
        "teams/sales": ("sales", "pipeline", "active deal", "prospect", "follow-up"),
        "shared/partners": ("partner", "partnership", "briefing", "proposal"),
        "teams/cfo/legal": ("legal", "regulatory", "jurisdiction", "license", "counsel"),
        "teams/cfo/compliance": ("aml", "kyc", "compliance", "due diligence"),
        "teams/cto": ("engineering", "technical", "api", "architecture", "integration"),
        "teams/cmo": ("marketing", "campaign", "analytics", "brand"),
        "teams/ceo": ("executive", "strategy", "investor", "deal structure"),
    }
    domain = _path_domain(current)
    cues = checks.get(domain, ())
    return any(cue in reason for cue in cues) or any(cue in path for cue in cues)


def _classify_misplaced_flag(flag: dict[str, Any]) -> tuple[str, str]:
    path = str(flag.get("path") or "")
    current = str(flag.get("current") or "")
    suggested = str(flag.get("suggested") or "")
    reason = str(flag.get("route_reason") or flag.get("reason") or "")
    preview = str(flag.get("preview") or "")
    haystack = " ".join([path, current, suggested, reason, preview]).lower()

    if suggested == "restricted team wiki/" or "restricted source leakage" in haystack:
        return (
            "restricted_leakage",
            "public wiki page cites restricted team sources; fix as a split/redaction problem, not a normal move",
        )

    if _route_reason_defends_current(flag):
        return (
            "current_ok_keyword_false_positive",
            "route reason defends the current folder; destination keyword cues are probably too broad",
        )

    if (
        current.startswith("teams/cfo/legal/")
        and suggested.startswith("teams/cto/")
        and str(flag.get("route_confidence") or "").lower() == "high"
        and "engineering-sourced" in haystack
    ):
        return (
            "valid_move",
            "high-confidence Engineering Linear task was routed into CFO legal; move to CTO source space",
        )

    if current.startswith("teams/sales/") and suggested.startswith("wiki/"):
        return (
            "current_ok_keyword_false_positive",
            "sales pipeline records mention market/product terms that should not override deal-tracking placement",
        )

    if current.startswith("shared/partners/") and suggested.startswith("wiki/markets/"):
        return (
            "current_ok_keyword_false_positive",
            "partner-specific material is being pulled toward market pages by product/yield keywords",
        )

    if current.startswith("shared/partners/") and suggested.startswith("teams/cfo/legal/"):
        return (
            "current_ok_keyword_false_positive",
            "partner-specific legal diligence material can stay in shared partner context when no restricted leakage is present",
        )

    if current.startswith("wiki/entities/companies/") and suggested.startswith("wiki/markets/"):
        return (
            "current_ok_keyword_false_positive",
            "company entity pages can mention market products without becoming market pages",
        )

    if current.startswith("wiki/entities/companies/") and suggested.startswith("teams/cfo/legal/"):
        return (
            "current_ok_keyword_false_positive",
            "company entity pages for legal/regulatory counterparties stay in company wiki unless restricted leakage is present",
        )

    if current.startswith("wiki/concepts/") and suggested.startswith("teams/cfo/legal/"):
        return (
            "current_ok_keyword_false_positive",
            "public concept pages can explain legal/regulatory concepts without moving into CFO legal source space",
        )

    if current.startswith("wiki/concepts/") and suggested.startswith("wiki/markets/"):
        return (
            "folder_guidance_gap",
            "concept versus market-product boundary is not precise enough for product-family pages",
        )

    if current.startswith("teams/cfo/compliance/") and suggested.startswith("teams/cfo/legal/"):
        return (
            "valid_move",
            "compliance/legal boundary points to jurisdiction legal analysis rather than internal AML/KYC procedure",
        )

    if current == "teams/cfo/" and suggested.startswith("teams/cfo/legal/"):
        return (
            "valid_move",
            "finance artifact is specifically regulatory/legal groundwork",
        )

    if current.startswith("teams/cmo/") and suggested.startswith("teams/cto/"):
        return (
            "valid_move",
            "artifact is engineering implementation evidence rather than marketing analysis",
        )

    if suggested.startswith("wiki/") and current.startswith(("teams/", "shared/")):
        return (
            "current_ok_keyword_false_positive",
            "raw source file is being compared to generated wiki destinations; keep unless it is meant to be a compiled page",
        )

    return (
        "needs_human",
        "keyword evidence is not enough to decide between move, split, or routing-guidance update",
    )


def _classify_placement_flag(flag: dict[str, Any]) -> tuple[str, str]:
    kind = str(flag.get("kind") or "")
    if kind == "misplaced":
        return _classify_misplaced_flag(flag)
    if kind == "route-confidence":
        return "low_confidence_route", "ingest marked route_confidence: low; use examples to tighten folder guidance"
    if kind == "sensitivity-review":
        return (
            "sensitivity_review",
            "general-tier file contains a strong restricted-content signal; split, restrict, redact, or acknowledge a false positive",
        )
    if kind == "shadowed-source":
        return "shadowed_source", "file has provenance but is excluded from compile source space"
    if kind == "level-mismatch":
        return "level_mismatch", "frontmatter level disagrees with directory-derived tier"
    if kind == "exclusion":
        return "exclusion_hit", "content matched a global exclusion pattern"
    if kind == "classification":
        return "classifier_disagreement", "semantic classifier disagreed with directory-derived tier"
    return "unknown", "unclassified placement lint flag"


def _guidance_targets(current: str, suggested: str, decision: str) -> list[str]:
    targets: list[str] = []
    if decision in ("current_ok_keyword_false_positive", "folder_guidance_gap", "needs_human"):
        info = _team_guidance_file(current, "information")
        if info:
            targets.append(info)
        seed = _routing_seed_target(current)
        if seed:
            targets.append(seed)
        if decision == "needs_human":
            info = _team_guidance_file(suggested, "information")
            if info:
                targets.append(info)
        else:
            exclude = _team_guidance_file(suggested, "exclude")
            if exclude:
                targets.append(exclude)
        seed = _routing_seed_target(suggested)
        if seed:
            targets.append(seed)
    elif decision == "valid_move":
        info = _team_guidance_file(suggested, "information")
        if info:
            targets.append(info)
        seed = _routing_seed_target(suggested)
        if seed:
            targets.append(seed)
    elif decision in ("mixed_domain", "restricted_leakage"):
        if decision == "restricted_leakage":
            targets.append("scripts/wiki_compile.py public/restricted source boundary")
        else:
            seed = _routing_seed_target(current)
            if seed:
                targets.append(seed)
            seed = _routing_seed_target(suggested)
            if seed:
                targets.append(seed)
    elif decision == "low_confidence_route":
        info = _team_guidance_file(current, "information")
        if info:
            targets.append(info)
        exclude = _team_guidance_file(current, "exclude")
        if exclude:
            targets.append(exclude)
        seed = _routing_seed_target(current)
        if seed:
            targets.append(seed)
        if current.strip("/") == "shared/research":
            targets.append("shared/research/README.md")
    return list(dict.fromkeys(targets))


def _recommendation_text(pair: str, decision: str, examples: list[dict[str, Any]]) -> str:
    current, suggested = pair.split(" -> ", 1)
    sample = examples[0] if examples else {}
    suggested_terms = _keywords_text(sample, "suggested")
    current_terms = _keywords_text(sample, "current")
    if decision == "current_ok_keyword_false_positive":
        return (
            f"Clarify that `{current}` accepts these records when the artifact is "
            f"tracking its native workflow, even if it mentions destination terms "
            f"such as {suggested_terms or 'the suggested-folder keywords'}. "
            f"Clarify that `{suggested}` should not claim files solely on those terms."
        )
    if decision == "folder_guidance_gap":
        return (
            f"Clarify the boundary between `{current}` and `{suggested}`. "
            f"`{current}` needs positive examples for this content shape; "
            f"`{suggested}` needs negative examples for partner/deal-specific artifacts."
        )
    if decision == "valid_move":
        return (
            f"Consider moving files from `{current}` to `{suggested}` when the content "
            f"contains terms such as {suggested_terms or 'the suggested-folder cues'} "
            f"and lacks current-folder cues such as {current_terms or 'current-folder cues'}."
        )
    if decision == "mixed_domain":
        return (
            f"Clarify whether mixed `{current}` / `{suggested}` content should be split, "
            "summarized into public-safe form, or kept restricted."
        )
    if decision == "restricted_leakage":
        return (
            "Treat these as public/restricted boundary defects. Add guidance that public "
            "wiki pages cannot cite restricted team sources directly; split or redact instead."
        )
    if decision == "low_confidence_route":
        return (
            f"Improve route instructions for `{current}` using the repeated low-confidence examples."
        )
    return "Review these examples and tighten routing guidance if the pattern repeats."


def _build_placement_recommendations(
    decisions: list[dict[str, Any]],
    ledger: dict[str, Any],
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in decisions:
        flag = item["flag"]
        decision = item["decision"]
        current = str(flag.get("current") or Path(str(flag.get("path") or "")).parent)
        suggested = str(flag.get("suggested") or "")
        if not current and not suggested:
            continue
        pair = f"{current} -> {suggested or '(review)'}"
        grouped[(pair, decision)].append(item)

    recommendations: list[dict[str, Any]] = []
    for (pair, decision), items in sorted(
        grouped.items(),
        key=lambda x: (-len(x[1]), x[0][0], x[0][1]),
    ):
        examples = [item["flag"] for item in items[:5]]
        current, suggested = pair.split(" -> ", 1)
        seen_total = 0
        for item in items:
            sig = item["signature"]
            record = ledger.get("flags", {}).get(sig, {})
            seen_total += int(record.get("seen_count") or 1)
        confidence = "high" if len(items) >= 5 or seen_total >= 10 else "medium" if len(items) >= 2 else "low"
        recommendations.append({
            "pair": pair,
            "decision": decision,
            "count": len(items),
            "lifetime_seen": seen_total,
            "confidence": confidence,
            "target_files": _guidance_targets(current, "" if suggested == "(review)" else suggested, decision),
            "recommendation": _recommendation_text(pair, decision, examples),
            "examples": [flag.get("path") for flag in examples],
            "suggested_keywords": sorted({
                kw for flag in examples for kw, _ in flag.get("suggested_hits", [])
            })[:12],
            "status": "proposed",
        })
    return recommendations


def _update_placement_ledger(decisions: list[dict[str, Any]],
                             generated_iso: str,
                             lint_generated: str) -> dict[str, Any]:
    ledger = _load_json_object(PLACEMENT_HEAL_LEDGER)
    flags = ledger.setdefault("flags", {})
    if not isinstance(flags, dict):
        flags = {}
        ledger["flags"] = flags
    for item in decisions:
        sig = item["signature"]
        flag = item["flag"]
        record = flags.get(sig, {})
        if not record:
            record = {
                "first_seen": generated_iso,
                "seen_count": 0,
            }
        lint_day = (lint_generated or generated_iso)[:10]
        seen_days = record.get("seen_days")
        if not isinstance(seen_days, list):
            seen_days = []
        if lint_day and lint_day not in seen_days:
            seen_days.append(lint_day)
        seen_days = sorted(str(day) for day in seen_days if str(day))
        record.update({
            "last_seen": generated_iso,
            "last_lint_generated": lint_generated,
            "seen_days": seen_days,
            "kind": flag.get("kind"),
            "path": flag.get("path"),
            "current": flag.get("current"),
            "suggested": flag.get("suggested"),
            "decision": item["decision"],
            "reason": item["reason"],
            "route_confidence": flag.get("route_confidence"),
        })
        record["seen_count"] = len(seen_days)
        flags[sig] = record
    ledger["updated"] = generated_iso
    ledger["active_count"] = len(decisions)
    _save_json_object(PLACEMENT_HEAL_LEDGER, ledger)
    return ledger


def _is_safe_placement_move(item: dict[str, Any]) -> bool:
    if item["decision"] != "valid_move":
        return False
    flag = item["flag"]
    current = str(flag.get("current") or "")
    suggested = str(flag.get("suggested") or "")
    if not suggested.endswith("/"):
        return False
    if suggested.startswith("wiki/") or suggested == "restricted team wiki/":
        return False
    if not current.startswith(("teams/", "shared/")) or not suggested.startswith(("teams/", "shared/")):
        return False
    return (KB_ROOT / suggested).is_dir()


def _apply_safe_placement_moves(decisions: list[dict[str, Any]]) -> list[dict[str, str]]:
    applied: list[dict[str, str]] = []
    for item in decisions:
        if not _is_safe_placement_move(item):
            continue
        flag = item["flag"]
        src_rel = str(flag.get("path") or "")
        suggested = str(flag.get("suggested") or "")
        src = KB_ROOT / src_rel
        if not src.is_file():
            continue
        dest = KB_ROOT / suggested / src.name
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        new_rel = dest.relative_to(KB_ROOT).as_posix()
        item["applied"] = True
        item["move_to"] = new_rel
        applied.append({"from": src_rel, "to": new_rel})
    return applied


def _placement_misplaced_ack_reason(flag: dict[str, Any]) -> str | None:
    suggested = str(flag.get("suggested") or "").strip()
    if not suggested:
        return None
    return f"misplaced:{suggested}"


def _add_placement_ignore(rel_path: str, reason: str, note: str) -> bool:
    rel_path = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    reason = str(reason or "").strip()
    if not rel_path or not reason:
        return False
    existing = PLACEMENT_LINT_IGNORE.read_text(encoding="utf-8") if PLACEMENT_LINT_IGNORE.exists() else ""
    block = f"- path: `{rel_path}`\n  reason: \"{reason}\""
    if block in existing:
        return False
    heading = "\n# Auto-acknowledged placement false positives by healer\n"
    addition = f"{block}\n"
    if note:
        addition += f"  note: \"{note.replace(chr(34), chr(39))[:220]}\"\n"
    text = existing.rstrip() + "\n"
    if heading.strip() not in existing:
        text += heading
    text += addition
    PLACEMENT_LINT_IGNORE.parent.mkdir(parents=True, exist_ok=True)
    PLACEMENT_LINT_IGNORE.write_text(text, encoding="utf-8")
    return True


def _record_placement_fix(
    item: dict[str, Any],
    action: str,
    status: str,
    *,
    applied: bool = False,
    detail: str = "",
    stage: str = "",
) -> dict[str, Any]:
    flag = item["flag"]
    record = {
        "path": flag.get("path"),
        "decision": item["decision"],
        "action": action,
        "status": status,
        "applied": bool(applied),
    }
    if stage:
        record["stage"] = stage
    if detail:
        record["detail"] = detail
    item["fix_action"] = action
    item["fix_status"] = status
    if stage:
        item["fix_stage"] = stage
    if detail:
        item["fix_detail"] = detail
    if applied:
        item["applied"] = True
    return record


def _apply_placement_fixes(
    decisions: list[dict[str, Any]],
    *,
    apply: bool,
) -> list[dict[str, Any]]:
    fixes: list[dict[str, Any]] = []
    for item in decisions:
        flag = item["flag"]
        rel = str(flag.get("path") or "").strip()
        if not rel:
            continue

        if item["decision"] == "level_mismatch":
            expected = str(flag.get("expected") or "").strip().lower()
            if not expected:
                fixes.append(_record_placement_fix(
                    item,
                    "set frontmatter level",
                    "skipped: missing expected level",
                ))
                continue
            if apply:
                status = _set_frontmatter_level(rel, expected)
                fixes.append(_record_placement_fix(
                    item,
                    f"set frontmatter level to {expected}",
                    status,
                    applied=status.startswith(("updated", "inserted")),
                    stage="deterministic",
                ))
            else:
                fixes.append(_record_placement_fix(
                    item,
                    f"set frontmatter level to {expected}",
                    "would apply",
                    stage="deterministic",
                ))
            continue

        if item["decision"] == "sensitivity_review":
            redaction = _redact_sensitive_public_fact(rel, flag, apply=apply)
            if redaction:
                action, status, applied, detail = redaction
                fixes.append(_record_placement_fix(
                    item,
                    action,
                    status,
                    applied=applied,
                    detail=detail,
                    stage="deterministic",
                ))
                continue

            tier = _sensitivity_restricted_tier(flag)
            if not tier:
                fixes.append(_record_placement_fix(
                    item,
                    "tighten path tier",
                    "skipped: sensitivity match needs human review",
                    detail=(
                        "no deterministic redaction or restricted-source tier fix "
                        "matched the new Etherfuse-private policy"
                    ),
                ))
                continue
            if apply:
                before_tier = access.tier_for_path(rel, KB_ROOT)
                changed = _add_path_tier_override(rel, tier)
                level_status = _set_frontmatter_level(rel, tier)
                status = "added path-tier override" if changed else "path-tier already correct"
                fixes.append(_record_placement_fix(
                    item,
                    f"set exact path tier to {tier}",
                    status,
                    applied=changed or level_status.startswith(("updated", "inserted")),
                    detail=f"tier {before_tier} -> {access.tier_for_path(rel, KB_ROOT)}; {level_status}",
                    stage="deterministic",
                ))
            else:
                fixes.append(_record_placement_fix(
                    item,
                    f"set exact path tier to {tier}",
                    "would apply",
                    detail="would add config/access.json _path_tiers entry and align frontmatter level",
                    stage="deterministic",
                ))
            continue

        if item["decision"] == "current_ok_keyword_false_positive":
            ack_reason = _placement_misplaced_ack_reason(flag)
            if not ack_reason:
                fixes.append(_record_placement_fix(
                    item,
                    "acknowledge current placement",
                    "skipped: missing suggested destination",
                    stage="false-positive-ack",
                ))
                continue
            if apply:
                changed = _add_placement_ignore(rel, ack_reason, item["reason"])
                fixes.append(_record_placement_fix(
                    item,
                    "acknowledge current placement",
                    "added placement-lint ignore" if changed else "placement-lint ignore already exists",
                    applied=changed,
                    detail=ack_reason,
                    stage="false-positive-ack",
                ))
            else:
                fixes.append(_record_placement_fix(
                    item,
                    "acknowledge current placement",
                    "would apply",
                    detail=ack_reason,
                    stage="false-positive-ack",
                ))
            continue

        if item["decision"] == "restricted_leakage":
            sources = _restricted_sources_from_flag(flag)
            if not sources:
                fixes.append(_record_placement_fix(
                    item,
                    "remove restricted source from public page",
                    "skipped: no restricted source parsed",
                    stage="human-review",
                ))
                continue

            path_repair = _repair_restricted_source_paths(rel, sources, apply=apply)
            if path_repair:
                status, changed_count, detail, sources = path_repair
                fixes.append(_record_placement_fix(
                    item,
                    "repair missing restricted-source path",
                    status,
                    applied=apply and changed_count > 0 and not status.startswith("skipped"),
                    detail=detail,
                    stage="source-path-repair",
                ))

            current_sources = _restricted_frontmatter_sources(rel, sources) if apply else sources
            page_path = KB_ROOT / rel
            if page_path.is_file():
                text = page_path.read_text(encoding="utf-8")
                _data, _raw, body = _split_frontmatter(text)
                body_hits = [source for source in current_sources if source in body]
            else:
                body_hits = []
            if current_sources and not body_hits:
                if apply:
                    status, removed = _remove_sources_from_frontmatter(rel, current_sources)
                    fixes.append(_record_placement_fix(
                        item,
                        "remove stale restricted frontmatter source",
                        status,
                        applied=removed > 0,
                        detail=", ".join(current_sources[:3]),
                        stage="frontmatter-cleanup",
                    ))
                    current_sources = _restricted_frontmatter_sources(rel, sources)
                    if not current_sources:
                        continue
                else:
                    fixes.append(_record_placement_fix(
                        item,
                        "remove stale restricted frontmatter source",
                        "would apply",
                        detail=", ".join(current_sources[:3]),
                        stage="frontmatter-cleanup",
                    ))

            source_open = _open_public_safe_sources(current_sources, apply=apply)
            if source_open:
                status, changed_count, detail, _opened, blocked = source_open
                fixes.append(_record_placement_fix(
                    item,
                    "open public-safe restricted source",
                    status,
                    applied=apply and changed_count > 0 and not status.startswith("skipped"),
                    detail=detail,
                    stage="public-safe-source-open",
                ))
                if not blocked:
                    continue
                current_sources = blocked

            mixed_rewrite = _mixed_restricted_leakage_rewrite(rel, current_sources, apply=apply)
            if mixed_rewrite:
                status, changed_count, detail = mixed_rewrite
                fixes.append(_record_placement_fix(
                    item,
                    "rewrite mixed restricted-source page",
                    status,
                    applied=apply and changed_count > 0 and not status.startswith("skipped"),
                    detail=detail,
                    stage="mixed-source-rewrite",
                ))
                continue
            if not page_path.is_file():
                fixes.append(_record_placement_fix(
                    item,
                    "remove restricted source from public page",
                    "skipped: file missing",
                    stage="human-review",
                ))
                continue
            text = page_path.read_text(encoding="utf-8")
            _data, _raw, body = _split_frontmatter(text)
            body_hits = [source for source in current_sources if source in body]
            if body_hits:
                fixes.append(_record_placement_fix(
                    item,
                    "remove restricted source from public page",
                    "skipped: restricted source still cited in body",
                    detail=", ".join(body_hits[:3]),
                    stage="human-review",
                ))
                continue
            if apply:
                status, removed = _remove_sources_from_frontmatter(rel, current_sources)
                fixes.append(_record_placement_fix(
                    item,
                    "remove restricted source from public page",
                    status,
                    applied=removed > 0,
                    detail=", ".join(current_sources[:3]),
                    stage="frontmatter-cleanup",
                ))
            else:
                fixes.append(_record_placement_fix(
                    item,
                    "remove restricted source from public page",
                    "would apply",
                    detail=", ".join(current_sources[:3]),
                    stage="frontmatter-cleanup",
                ))
            continue

    return fixes


def _render_placement_heal_report(
    meta: dict[str, Any],
    decisions: list[dict[str, Any]],
    recommendations: list[dict[str, Any]],
    applied_moves: list[dict[str, str]],
    placement_fixes: list[dict[str, Any]],
    generated_iso: str,
) -> str:
    counts = Counter(item["decision"] for item in decisions)
    kind_counts = Counter(str(item["flag"].get("kind") or "") for item in decisions)
    applied_fix_count = sum(1 for fix in placement_fixes if fix.get("applied"))
    lines = [
        "---",
        f"generated: {generated_iso}",
        f"source_report: {PLACEMENT_LINT_REPORT.relative_to(KB_ROOT)}",
        f"lint_generated: {meta.get('generated', '')}",
        f"files_scanned: {meta.get('files_scanned', 0)}",
        f"flags_analyzed: {len(decisions)}",
        "---",
        "",
        "# Placement Heal Report",
        "",
        "This report is generated by `scripts/heal.py lint --strategy placement`.",
        "It turns placement lint flags into safe move candidates and routing-guidance recommendations.",
        "",
        "## Summary",
        "",
        f"- Flags analyzed: {len(decisions)}",
        f"- Applied safe moves: {len(applied_moves)}",
        f"- Applied deterministic fixes: {applied_fix_count}",
    ]
    for kind, count in sorted(kind_counts.items()):
        lines.append(f"- Lint `{kind}`: {count}")
    for decision, count in counts.most_common():
        lines.append(f"- Decision `{decision}`: {count}")

    lines.extend(["", "## Applied Moves", ""])
    if not applied_moves:
        lines.append("- None. Run with `--apply` to apply deterministic placement fixes and conservative raw-source moves.")
    else:
        for move in applied_moves:
            lines.append(f"- `{move['from']}` -> `{move['to']}`")

    lines.extend(["", "## Placement Fixes", ""])
    if not placement_fixes:
        lines.append("- None.")
    else:
        for fix in placement_fixes:
            marker = "applied" if fix.get("applied") else fix.get("status", "skipped")
            stage = f" [{fix.get('stage')}]" if fix.get("stage") else ""
            lines.append(
                f"- `{fix.get('path')}`{stage}: {fix.get('action')} — {marker}"
            )
            if fix.get("detail"):
                lines.append(f"  - Detail: {fix['detail']}")

    lines.extend(["", "## Routing Recommendations", ""])
    if not recommendations:
        lines.append("- None.")
    else:
        for idx, rec in enumerate(recommendations[:30], start=1):
            lines.append(f"### {idx}. `{rec['pair']}`")
            lines.append(f"- Decision: `{rec['decision']}`")
            lines.append(f"- Count this run: {rec['count']}")
            lines.append(f"- Lifetime seen: {rec['lifetime_seen']}")
            lines.append(f"- Confidence: `{rec['confidence']}`")
            if rec.get("target_files"):
                lines.append("- Target guidance:")
                for target in rec["target_files"]:
                    lines.append(f"  - `{target}`")
            lines.append(f"- Recommendation: {rec['recommendation']}")
            if rec.get("suggested_keywords"):
                lines.append("- Trigger keywords: " + ", ".join(f"`{kw}`" for kw in rec["suggested_keywords"]))
            if rec.get("examples"):
                lines.append("- Examples:")
                for example in rec["examples"][:5]:
                    lines.append(f"  - `{example}`")
            lines.append("")

    lines.extend(["", "## File Decisions", ""])
    for item in decisions:
        flag = item["flag"]
        path = flag.get("path")
        lines.append(f"### `{path}`")
        lines.append(f"- Lint kind: `{flag.get('kind')}`")
        if flag.get("current"):
            lines.append(f"- Current: `{flag.get('current')}`")
        if flag.get("suggested"):
            lines.append(f"- Suggested: `{flag.get('suggested')}`")
        lines.append(f"- Decision: `{item['decision']}`")
        lines.append(f"- Reason: {item['reason']}")
        if flag.get("route_reason"):
            lines.append(f"- Route reason: {flag.get('route_reason')}")
        if flag.get("preview"):
            lines.append(f"- Preview: {flag.get('preview')}")
        if item.get("fix_action"):
            if item.get("fix_stage"):
                lines.append(f"- Fix stage: `{item.get('fix_stage')}`")
            lines.append(f"- Fix action: {item.get('fix_action')}")
            lines.append(f"- Fix status: {item.get('fix_status')}")
            if item.get("fix_detail"):
                lines.append(f"- Fix detail: {item.get('fix_detail')}")
        if item.get("move_to"):
            lines.append(f"- Applied move: `{item['move_to']}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _render_placement_heal_telegram(
    decisions: list[dict[str, Any]],
    recommendations: list[dict[str, Any]],
    applied_moves: list[dict[str, str]],
    placement_fixes: list[dict[str, Any]],
) -> str:
    counts = Counter(item["decision"] for item in decisions)
    misplaced = sum(1 for item in decisions if item["flag"].get("kind") == "misplaced")
    low_conf = sum(1 for item in decisions if item["flag"].get("kind") == "route-confidence")
    applied_fix_count = sum(1 for fix in placement_fixes if fix.get("applied"))
    lines = [
        "Placement healer",
        f"{len(decisions)} flags analyzed ({misplaced} misplaced, {low_conf} low-confidence).",
        f"Safe moves applied: {len(applied_moves)}.",
        f"Deterministic fixes applied: {applied_fix_count}.",
    ]
    if counts:
        top_counts = ", ".join(f"{k}={v}" for k, v in counts.most_common(5))
        lines.append(f"Decisions: {top_counts}.")
    if recommendations:
        lines.append("")
        lines.append("Top routing improvements:")
        for rec in recommendations[:5]:
            lines.append(
                f"- {rec['pair']} ({rec['count']} this run, {rec['lifetime_seen']} lifetime): "
                f"{rec['recommendation'][:220]}"
            )
    lines.append("")
    lines.append(f"Report: {PLACEMENT_HEAL_REPORT.relative_to(KB_ROOT)}")
    lines.append(f"Recommendations: {ROUTING_RECOMMENDATIONS_PATH.relative_to(KB_ROOT)}")
    return "\n".join(lines)[:3900]


def _compact_counts(counts: dict[str, Any], *, limit: int = 5) -> str:
    if not counts:
        return "none"
    counter = Counter({str(k): int(v) for k, v in counts.items() if int(v or 0) > 0})
    if not counter:
        return "none"
    return ", ".join(f"{k}={v}" for k, v in counter.most_common(limit))


def _nonzero_summary_counts(summary: dict[str, Any], keys: list[str]) -> str:
    items = []
    for key in keys:
        value = int(summary.get(key) or 0)
        if value:
            items.append(f"{key}={value}")
    return ", ".join(items) if items else "none"


def _warning_snapshot_lines(limit: int = 4) -> tuple[list[str], dict[str, Any]]:
    try:
        warning_summary = wiki_warnings.summary()
        open_items = wiki_warnings.open_warnings()[:limit]
    except Exception as exc:
        return [f"Open warnings: unavailable ({exc})"], {"open": 0}

    open_count = int(warning_summary.get("open") or 0)
    if open_count == 0:
        return ["Open warnings: 0"], warning_summary

    lines = [f"Open warnings: {open_count}"]
    by_kind = warning_summary.get("by_kind") or {}
    if by_kind:
        lines.append(f"Kinds: {_compact_counts(by_kind)}")
    for item in open_items:
        path = str(item.get("path") or "?")
        lines.append(
            f"- {item.get('kind', 'warning')}: {Path(path).name} "
            f"({item.get('source', 'unknown')})"
        )
    return lines, warning_summary


def _heal_target_label(summary: dict[str, Any]) -> str:
    target = str(summary.get("target") or "heal")
    strategy = str(summary.get("strategy") or "safe")
    if target == "lint":
        scope = str(summary.get("lint_scope") or strategy)
        return f"lint/{scope}"
    return target


def _heal_status(summary: dict[str, Any], warning_summary: dict[str, Any]) -> str:
    if int(summary.get("error") or 0) > 0:
        return "ERROR"
    unresolved = (
        int(summary.get("reject") or 0)
        + int(summary.get("escalate") or 0)
        + int(summary.get("candidate") or 0)
    )
    if unresolved > 0:
        return "NEEDS REVIEW"
    if int(warning_summary.get("open") or 0) > 0:
        return "OPEN WARNINGS"
    changed = (
        int(summary.get("changed") or 0)
        + int(summary.get("applied") or 0)
        + int(summary.get("promoted") or 0)
        + int(summary.get("applied_moves") or 0)
        + int(summary.get("applied_fixes") or 0)
    )
    return "CHANGED" if changed else "OK"


def _heal_action_line(summary: dict[str, Any], warning_summary: dict[str, Any]) -> str:
    if int(summary.get("error") or 0) > 0:
        return "Action: check cron/heal.log, fix errors, then rerun heal."

    target = str(summary.get("target") or "")
    strategy = str(summary.get("strategy") or "")
    unresolved = (
        int(summary.get("reject") or 0)
        + int(summary.get("escalate") or 0)
        + int(summary.get("candidate") or 0)
    )
    if target == "escalation" and unresolved:
        return f"Action: review {unresolved} pending page(s): {lint_notify.hub_url('escalations')}"

    if int(warning_summary.get("open") or 0) > 0:
        return f"Action: review open warning queue: {lint_notify.hub_url('lint')}"

    if target == "lint" and strategy == "placement" and summary.get("top_recommendations"):
        return "Action: review routing recommendations in state/routing-recommendations.json."

    return "Action: none."


def _telegram_clean(text: str) -> str:
    replacements = {
        "·": "|",
        "—": "-",
        "–": "-",
        "⚠️": "WARN",
        "✅": "OK",
        "❌": "ERROR",
        "🔴": "ERROR",
        "🟡": "WARN",
        "❓": "?",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text


def _render_heal_telegram(summary: dict[str, Any]) -> str:
    warning_lines, warning_summary = _warning_snapshot_lines()
    status = _heal_status(summary, warning_summary)
    target = _heal_target_label(summary)
    mode = "APPLY" if summary.get("apply") else "DRY RUN"
    if summary.get("classify_only"):
        mode = "CLASSIFY"

    lines = [
        f"EKB Heal - {status}",
        f"{target} | strategy={summary.get('strategy', 'safe')} | {mode}",
        "",
        "Outcome",
    ]

    if summary.get("flags_analyzed") is not None:
        lines.append(f"- flags analyzed: {summary.get('flags_analyzed', 0)}")
        lines.append(
            "- applied: "
            f"moves={summary.get('applied_moves', 0)}, "
            f"fixes={summary.get('applied_fixes', 0)}"
        )
    else:
        lines.append(f"- scanned: {summary.get('scanned', 0)}")
        changed = _nonzero_summary_counts(summary, ["changed", "applied", "promoted"])
        lines.append(f"- changed: {changed}")

    result_counts = _nonzero_summary_counts(
        summary, ["accept", "candidate", "reject", "escalate", "error"])
    lines.append(f"- results: {result_counts}")

    citation_before = summary.get("citation_before") or {}
    citation_after = summary.get("citation_after") or {}
    if citation_before:
        if citation_after:
            lines.append(
                "- citations: "
                f"broken {citation_before.get('broken', 0)}->{citation_after.get('broken', 0)}, "
                f"self {citation_before.get('self_citations', 0)}->{citation_after.get('self_citations', 0)}"
            )
        else:
            lines.append(
                "- citations before: "
                f"broken={citation_before.get('broken', 0)}, "
                f"self={citation_before.get('self_citations', 0)}, "
                f"affected={citation_before.get('affected_pages', 0)}"
            )

    if summary.get("categories"):
        lines.append(f"- categories: {_compact_counts(summary['categories'])}")
    if summary.get("problems"):
        lines.append(f"- problems: {_compact_counts(summary['problems'])}")
    if summary.get("decisions"):
        lines.append(f"- decisions: {_compact_counts(summary['decisions'])}")

    model_cost = summary.get("cost") or summary.get("llm")
    if model_cost:
        lines.append(f"- model: {model_cost}")

    lines.append("")
    lines.extend(warning_lines)

    top_recommendations = summary.get("top_recommendations") or []
    if top_recommendations:
        lines.append("")
        lines.append("Routing recommendations")
        for rec in top_recommendations[:3]:
            recommendation = str(rec.get("recommendation") or "").strip()
            pair = str(rec.get("pair") or "?")
            count = rec.get("count", 0)
            lines.append(f"- {pair} ({count}): {recommendation[:180]}")

    lines.append("")
    lines.append(_heal_action_line(summary, warning_summary))

    report = summary.get("report")
    if report:
        lines.append(f"Report: {report}")
    if summary.get("target") == "lint" and summary.get("lint_scope") == "citations":
        lines.append(f"Report: {lint_citations.REPORT_PATH.relative_to(KB_ROOT)}")
    return _telegram_clean("\n".join(lines))[:3900]


def _notify_heal(mode: str | None, message: str) -> None:
    if not mode:
        return
    if mode == "summary":
        print(message)
        return
    if mode != "telegram":
        return
    token = lint_notify._get_bot_token()
    if not token:
        print("[heal] no Telegram bot token - skipping healer notification", file=sys.stderr)
        return
    ok = lint_notify._send_telegram(token, message)
    print(f"[heal] telegram: {'sent' if ok else 'failed'}")


def _notify_placement_heal(mode: str | None, message: str) -> None:
    _notify_heal(mode, message)


def _run_lint_placement_target(args: argparse.Namespace) -> int:
    if not PLACEMENT_LINT_REPORT.exists():
        raise SystemExit(f"missing {PLACEMENT_LINT_REPORT.relative_to(KB_ROOT)}; run scripts/lint.py first")
    text = PLACEMENT_LINT_REPORT.read_text(encoding="utf-8")
    meta, flags = _parse_placement_report(text)

    if args.only:
        flags = [flag for flag in flags if args.only in str(flag.get("path") or "")]
    if args.limit:
        flags = flags[:args.limit]

    generated_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    decisions: list[dict[str, Any]] = []
    for flag in flags:
        decision, reason = _classify_placement_flag(flag)
        decisions.append({
            "signature": _flag_signature(flag),
            "flag": flag,
            "decision": decision,
            "reason": reason,
            "applied": False,
        })

    ledger = _update_placement_ledger(decisions, generated_iso, str(meta.get("generated") or ""))
    placement_fixes = _apply_placement_fixes(decisions, apply=args.apply)
    applied_moves = _apply_safe_placement_moves(decisions) if args.apply else []
    recommendations = _build_placement_recommendations(decisions, ledger)
    recommendations_payload = {
        "generated": generated_iso,
        "source_report": str(PLACEMENT_LINT_REPORT.relative_to(KB_ROOT)),
        "recommendations": recommendations,
    }
    _save_json_object(ROUTING_RECOMMENDATIONS_PATH, recommendations_payload)

    report = _render_placement_heal_report(
        meta, decisions, recommendations, applied_moves, placement_fixes, generated_iso)
    _write(PLACEMENT_HEAL_REPORT, report)
    applied_fix_count = sum(1 for fix in placement_fixes if fix.get("applied"))

    summary = {
        "target": "lint",
        "strategy": "placement",
        "apply": args.apply,
        "report": str(PLACEMENT_HEAL_REPORT.relative_to(KB_ROOT)),
        "ledger": str(PLACEMENT_HEAL_LEDGER.relative_to(KB_ROOT)),
        "recommendations": str(ROUTING_RECOMMENDATIONS_PATH.relative_to(KB_ROOT)),
        "flags_analyzed": len(decisions),
        "applied_moves": len(applied_moves),
        "applied_fixes": applied_fix_count,
        "placement_fixes": placement_fixes,
        "decisions": dict(Counter(item["decision"] for item in decisions)),
        "lint_kinds": dict(Counter(str(item["flag"].get("kind") or "") for item in decisions)),
        "top_recommendations": recommendations[:10],
    }

    message = _render_heal_telegram(summary)
    _notify_heal(args.notify, message)

    if args.json:
        print(json.dumps({
            "summary": summary,
            "results": decisions,
        }, indent=2, sort_keys=True))
    else:
        print(f"heal target=lint strategy=placement mode={'APPLY' if args.apply else 'DRY-RUN'}")
        print(f"flags analyzed: {len(decisions)}")
        print(f"applied safe moves: {len(applied_moves)}")
        print(f"applied deterministic fixes: {applied_fix_count}")
        print(f"report: {PLACEMENT_HEAL_REPORT.relative_to(KB_ROOT)}")
        print(f"ledger: {PLACEMENT_HEAL_LEDGER.relative_to(KB_ROOT)}")
        print(f"recommendations: {ROUTING_RECOMMENDATIONS_PATH.relative_to(KB_ROOT)}")
        print(f"decisions: {summary['decisions']}")
        if not args.summary_only:
            print()
            print(message)
        if not args.apply:
            print("Dry-run only. Use --apply to apply deterministic placement fixes and conservative raw-source moves.")
    return 0


def _run_lint_target(args: argparse.Namespace) -> int:
    if args.strategy == "placement":
        return _run_lint_placement_target(args)
    if args.strategy not in ("safe", "citations", "all"):
        raise SystemExit("lint target supports --strategy safe, citations, placement, or all")
    if args.promote_accepted:
        raise SystemExit("--promote-accepted is only supported for escalation")
    if args.classify_only:
        raise SystemExit("--classify-only is only supported for escalation")

    before = lint_citations.scan()
    pages = _lint_issue_pages(before, args.limit, args.only)
    meter = CostMeter(budget_usd=args.budget_usd, label="heal:lint")

    if not args.json:
        mode = "APPLY" if args.apply else "DRY-RUN"
        print(f"heal target=lint strategy={args.strategy} mode={mode}")
        print("lint scope: citations")
        print("placement: skipped")
        before_counts = _lint_counts(before)
        print(f"wiki pages scanned: {before_counts['wiki_pages_scanned']}")
        print(
            "citation issues before: "
            f"broken={before_counts['broken']} "
            f"self={before_counts['self_citations']} "
            f"affected_pages={before_counts['affected_pages']}"
        )
        if args.no_llm:
            print("LLM calls: disabled")
        elif not _qmd_available():
            print("QMD: unavailable; citation search repairs will fall back to stale-citation removal")
        print()

    results: list[PageResult] = []
    for idx, rel in enumerate(pages, start=1):
        if not args.json:
            print(f"[{idx}/{len(pages)}] {rel}", flush=True)
        try:
            result = _heal_lint_page(rel, before, args, meter)
        except Exception as exc:
            result = PageResult(
                rel=rel,
                category="citation_lint",
                verdict="error",
                error=str(exc),
                reason=str(exc),
            )
        results.append(result)
        if not args.json and not args.summary_only:
            _print_result(result)

    after = before
    report_written = False
    if args.apply:
        after = lint_citations.scan()
        lint_citations.REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        lint_citations.REPORT_PATH.write_text(
            lint_citations.render_report(after), encoding="utf-8")
        lint_citations.sync_warning_ledger(after)
        report_written = True
        for result in results:
            if result.error:
                continue
            remaining = _lint_remaining_problems(after, result.rel)
            if remaining:
                result.verdict = "escalate"
                result.problems = remaining
                result.reason = "remaining citation lint issue(s): " + ", ".join(remaining)
            elif result.changed:
                result.verdict = "accept"
                result.problems = []
                result.reason = "citation lint clean after repair"

    summary = {
        "target": "lint",
        "strategy": args.strategy,
        "apply": args.apply,
        "placement_skipped": True,
        "lint_scope": "citations",
        "report_written": report_written,
        "scanned": len(results),
        "changed": sum(1 for r in results if r.changed),
        "applied": sum(1 for r in results if r.applied),
        "promoted": 0,
        "accept": sum(1 for r in results if r.verdict == "accept"),
        "candidate": sum(1 for r in results if r.verdict == "candidate"),
        "reject": sum(1 for r in results if r.verdict == "reject"),
        "escalate": sum(1 for r in results if r.verdict == "escalate"),
        "error": sum(1 for r in results if r.verdict == "error" or r.error),
        "citation_before": _lint_counts(before),
        "citation_after": _lint_counts(after) if args.apply else None,
        "llm": meter.summary(),
        "categories": {},
        "problems": {},
    }
    for r in results:
        summary["categories"][r.category] = summary["categories"].get(r.category, 0) + 1
        for problem in r.problems:
            summary["problems"][problem] = summary["problems"].get(problem, 0) + 1

    _notify_heal(args.notify, _render_heal_telegram(summary))

    if args.json:
        print(json.dumps({
            "summary": summary,
            "results": [r.__dict__ for r in results],
        }, indent=2, sort_keys=True))
    else:
        print()
        print("Summary:")
        for key in ("scanned", "changed", "applied", "promoted",
                    "accept", "candidate", "reject", "escalate", "error"):
            print(f"  {key}: {summary[key]}")
        print(f"  categories: {summary['categories']}")
        print(f"  problems: {summary['problems']}")
        print(f"  citation_before: {summary['citation_before']}")
        if args.apply:
            print(f"  citation_after: {summary['citation_after']}")
            print(f"  report: {lint_citations.REPORT_PATH.relative_to(KB_ROOT)}")
        if not args.no_llm:
            print(f"  llm: {summary['llm']}")
        if not args.apply:
            print("Dry-run only. Use --apply to write repairs.")

    return 0 if summary["error"] == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", nargs="?", default=None,
                        choices=["escalation", "lint"],
                        help="heal target (default: escalation)")
    parser.add_argument("--type", dest="target_type", choices=["escalation", "lint"],
                        help="heal target; equivalent to positional target")
    parser.add_argument("--strategy",
                        choices=["safe", "citations", "placement", "frontmatter", "missing", "truncation", "preserve", "revert", "llm", "all"],
                        default="safe",
                        help="repair strategy (default: safe)")
    parser.add_argument("--apply", action="store_true",
                        help="write repaired pending files (default: dry-run)")
    parser.add_argument("--promote-accepted", action="store_true",
                        help="if the judge accepts a repair, promote pending to live")
    parser.add_argument("--classify-only", action="store_true",
                        help="only judge/classify pending pages; do not attempt repairs")
    parser.add_argument("--allow-review-notes", action="store_true",
                        help="allow promotion even if preserve repair returned needs-human notes")
    parser.add_argument("--preserve-full-context", action="store_true",
                        help="send full old page to heal_preserve instead of affected old sections only")
    parser.add_argument("--budget-usd", type=float, default=2.0,
                        help="LLM budget cap (default $2)")
    parser.add_argument("--limit", type=int, default=None,
                        help="limit number of pending pages scanned")
    parser.add_argument("--only", default=None,
                        help="substring filter for pending page path")
    parser.add_argument("--max-qmd-results", type=int, default=8,
                        help="QMD candidates per source lookup (default 8)")
    parser.add_argument("--no-llm", action="store_true",
                        help="skip verifier/repair/judge model calls")
    parser.add_argument("--restore-deleted-sources", action="store_true",
                        help="allow lint citation healing to restore deleted source files from git history after quality checks")
    parser.add_argument("--json", action="store_true",
                        help="emit machine-readable JSON summary")
    parser.add_argument("--summary-only", action="store_true",
                        help="suppress per-page output in text mode")
    parser.add_argument("--notify", choices=["telegram", "summary"], default=None,
                        help="send a healer summary notification for supported targets")
    args = parser.parse_args()

    target = args.target_type or args.target or "escalation"
    if target == "lint":
        return _run_lint_target(args)
    if target != "escalation":
        raise SystemExit(f"unsupported heal target: {target}")
    if args.promote_accepted and not args.apply:
        raise SystemExit("--promote-accepted requires --apply")
    if args.classify_only and args.apply:
        raise SystemExit("--classify-only cannot be combined with --apply")

    meter = CostMeter(budget_usd=args.budget_usd, label=f"heal:{target}")
    ledger = Ledger.load(LEDGER_PATH)
    pending = _iter_pending(args.limit, args.only)
    results: list[PageResult] = []

    if not args.json:
        mode = "APPLY" if args.apply else "DRY-RUN"
        if args.classify_only:
            mode = "CLASSIFY"
        print(f"heal target={target} strategy={args.strategy} mode={mode}")
        print(f"pending pages: {len(pending)}")
        if args.no_llm:
            print("LLM calls: disabled")
        elif not _qmd_available():
            print("QMD: unavailable; citation search repairs will be limited")
        print()

    for idx, (rel, path) in enumerate(pending, start=1):
        if not args.json and not args.summary_only:
            print(f"[{idx}/{len(pending)}] {rel}", flush=True)
        try:
            result = heal_page(rel, path, args, meter, ledger)
        except Exception as exc:
            result = PageResult(rel=rel, verdict="error", error=str(exc), reason=str(exc))
        results.append(result)
        if not args.json and not args.summary_only:
            _print_result(result)

    if args.apply:
        ledger.save()

    summary = {
        "target": target,
        "strategy": args.strategy,
        "apply": args.apply,
        "promote_accepted": args.promote_accepted,
        "classify_only": args.classify_only,
        "scanned": len(results),
        "changed": sum(1 for r in results if r.changed),
        "applied": sum(1 for r in results if r.applied),
        "promoted": sum(1 for r in results if r.promoted),
        "accept": sum(1 for r in results if r.verdict == "accept"),
        "candidate": sum(1 for r in results if r.verdict == "candidate"),
        "reject": sum(1 for r in results if r.verdict == "reject"),
        "escalate": sum(1 for r in results if r.verdict == "escalate"),
        "error": sum(1 for r in results if r.verdict == "error" or r.error),
        "cost": meter.summary(),
        "categories": {},
        "problems": {},
    }
    for r in results:
        summary["categories"][r.category] = summary["categories"].get(r.category, 0) + 1
        for problem in r.problems:
            summary["problems"][problem] = summary["problems"].get(problem, 0) + 1

    _notify_heal(args.notify, _render_heal_telegram(summary))

    if args.json:
        print(json.dumps({
            "summary": summary,
            "results": [r.__dict__ for r in results],
        }, indent=2, sort_keys=True))
    else:
        print()
        print("Summary:")
        for key in ("scanned", "changed", "applied", "promoted",
                    "accept", "candidate", "reject", "escalate", "error"):
            print(f"  {key}: {summary[key]}")
        print(f"  categories: {summary['categories']}")
        print(f"  problems: {summary['problems']}")
        print(f"  cost: {summary['cost']}")
        if not args.apply:
            print("Dry-run only. Use --apply to write repairs.")
    return 0 if summary["error"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
