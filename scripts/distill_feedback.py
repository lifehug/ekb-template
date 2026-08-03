#!/usr/bin/env python3
"""distill_feedback.py — Distill compile/judge/heal cycle signals into persistent principles.

Reads 5 signal sources from the EKB state, abstracts generalizable principles via LLM,
and updates compile-memory.md, judge-rubric-additions.md, and proposed-citation-aliases.json.

Usage:
    python3 scripts/distill_feedback.py [options]

Options:
    --warnings PATH       wiki-warnings.json path (default: state/wiki-warnings.json)
    --memory PATH         compile-memory.md path (default: config/compile-memory.md)
    --judge-additions PATH  judge-rubric-additions.md path (default: config/judge-rubric-additions.md)
    --apply               actually write files (default: dry-run)
    --seed                bootstrap mode — process ALL historical warnings, not just recent cycle
    --dry-run             show what would change without writing (default)
    --json                output structured JSON summary
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
EKB_ROOT = SCRIPT_DIR.parent

sys.path.insert(0, str(SCRIPT_DIR))

# ---------------------------------------------------------------------------
# Imports (with graceful fallback if LLM layer unavailable)
# ---------------------------------------------------------------------------
try:
    import compile_llm
    _LLM_AVAILABLE = True
except ImportError:
    _LLM_AVAILABLE = False
    print("[distill] WARNING: compile_llm not available — skipping LLM abstraction step",
          file=sys.stderr)

try:
    from heal import LINT_CITATION_ALIASES
except Exception as e:
    LINT_CITATION_ALIASES = {}
    print(f"[distill] WARNING: could not import LINT_CITATION_ALIASES from heal: {e}",
          file=sys.stderr)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
ARCHIVE_AFTER_WEEKS = 8
BUDGET_USD = 0.25

# Compile-memory section headers (in order)
MEMORY_SECTIONS = [
    "Citation Anti-Patterns",
    "Path Migration Rules",
    "Merge Anti-Patterns",
    "Routing Patterns",
    "Walk Quality Patterns",
    "Heal Repair Patterns",
    "Known Contradictions",
    "Archive",
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def weeks_ago(date_str: str) -> float:
    """Return how many weeks ago a YYYY-MM-DD date was."""
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - d
        return delta.days / 7.0
    except Exception:
        return 0.0


def atomic_write(path: Path, content: str) -> None:
    """Write content atomically via temp file + os.rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    ) as fh:
        tmp_path = fh.name
        fh.write(content)
    os.rename(tmp_path, path)


def append_jsonl(path: Path, record: dict) -> None:
    """Append one JSON line to a JSONL file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Signal 1: wiki-warnings.json
# ---------------------------------------------------------------------------

def load_warnings(warnings_path: Path, seed: bool = False) -> dict:
    """Load and parse wiki-warnings.json. Returns dict of id → warning."""
    if not warnings_path.exists():
        return {}
    with open(warnings_path, encoding="utf-8") as fh:
        data = json.load(fh)
    warnings = data.get("warnings", {})
    if isinstance(warnings, list):
        # Older format: list of dicts with 'id' key
        warnings = {w["id"]: w for w in warnings if "id" in w}
    return warnings


def extract_escalation_patterns(warnings: dict, seed: bool = False) -> list[dict]:
    """Group closed judge_escalated warnings by kind+reason patterns.
    Patterns seen ≥2 times become anti-pattern rules."""
    escalations = [
        w for w in warnings.values()
        if w.get("kind") == "judge_escalated"
        and (seed or w.get("status") == "closed")
    ]

    # Group by message similarity (first 80 chars as key proxy)
    # More nuanced: bucket by common phrases
    pattern_buckets: dict[str, list[dict]] = defaultdict(list)

    # Keywords to bucket on
    PHRASE_PATTERNS = [
        ("trust_upgrade_no_evidence", [
            "trust level upgraded", "trust level upgrade", "without corresponding evidence",
            "trust.*upgraded.*without", "upgraded.*trust.*without"
        ]),
        ("hallucinated_citation", [
            "hallucinated citation", "fabricated citation", "citation not found",
            "citation.*does not exist", "invented.*citation"
        ]),
        ("uncited_claim", [
            "uncited claim", "unsupported claim", "claim without citation",
            "no citation", "lacks citation", "missing citation", "without citation"
        ]),
        ("scope_change", [
            "scope change", "scope expansion", "scope.*expanded", "added content.*not",
            "new content", "content added", "expanded.*scope"
        ]),
        ("temporal_claim_removed", [
            "temporal claim", "date.*removed", "removed.*date", "as of.*removed",
            "temporal.*deleted", "deleted.*temporal"
        ]),
        ("frontmatter_regression", [
            "frontmatter regression", "frontmatter.*changed", "trust_level.*changed",
            "metadata.*regressed", "frontmatter.*downgrade"
        ]),
        ("content_deletion", [
            "content deletion", "content.*deleted", "deleted.*content",
            "truncat", "removed.*section", "section.*removed"
        ]),
        ("timeline_regression", [
            "timeline regression", "timeline.*regressed", "date.*regressed",
            "chronological.*inconsistency", "date.*inconsistent"
        ]),
    ]

    for w in escalations:
        msg = (w.get("message") or "").lower()
        matched = False
        for bucket_key, phrases in PHRASE_PATTERNS:
            for phrase in phrases:
                if re.search(phrase, msg, re.IGNORECASE):
                    pattern_buckets[bucket_key].append(w)
                    matched = True
                    break
            if matched:
                break
        if not matched:
            pattern_buckets["other"].append(w)

    # Build anti-patterns for buckets with ≥2 occurrences
    results = []
    for bucket_key, items in pattern_buckets.items():
        if len(items) >= 2:
            # Find most recent seen date
            dates = [w.get("last_seen", w.get("closed_at", "")) for w in items]
            dates = [d[:10] for d in dates if d]
            last_seen = max(dates) if dates else today_str()
            # Sample message for evidence
            sample = items[0].get("message", "")[:120]
            results.append({
                "pattern_key": bucket_key,
                "count": len(items),
                "last_seen": last_seen,
                "sample_message": sample,
                "paths": list({w.get("path", "") for w in items})[:5],
            })

    results.sort(key=lambda x: x["count"], reverse=True)
    return results


def extract_broken_citation_patterns(warnings: dict, seed: bool = False) -> list[dict]:
    """Group broken citations by path prefix. When ≥3 share a common old prefix,
    generate a path migration rule."""
    broken = [
        w for w in warnings.values()
        if w.get("kind") == "broken_citation"
        and (seed or w.get("status") in ("closed", "open"))
    ]

    # Group by cited path prefix (first 2 path components)
    prefix_groups: dict[str, list[dict]] = defaultdict(list)
    for w in broken:
        cited = w.get("data", {}).get("cited") or w.get("anchor") or ""
        parts = cited.split("/")
        if len(parts) >= 2:
            prefix = "/".join(parts[:2])
        elif parts:
            prefix = parts[0]
        else:
            prefix = "unknown"
        prefix_groups[prefix].append(w)

    results = []
    for prefix, items in prefix_groups.items():
        if len(items) >= 3:
            dates = [w.get("last_seen", w.get("closed_at", "")) for w in items]
            dates = [d[:10] for d in dates if d]
            last_seen = max(dates) if dates else today_str()

            # Gather suggested replacements from warning data
            suggestions = []
            for w in items:
                sug = w.get("data", {}).get("suggestions") or []
                if isinstance(sug, list):
                    suggestions.extend(sug)

            results.append({
                "old_prefix": prefix,
                "count": len(items),
                "last_seen": last_seen,
                "example_cited": items[0].get("data", {}).get("cited") or items[0].get("anchor", ""),
                "suggestions": list(set(suggestions))[:3],
                "paths": list({w.get("path", "") for w in items})[:5],
            })

    results.sort(key=lambda x: x["count"], reverse=True)
    return results


def extract_self_citations(warnings: dict) -> list[dict]:
    """Extract self-citation warnings."""
    self_cites = [
        w for w in warnings.values()
        if w.get("kind") == "self_citation"
    ]
    dates = [w.get("last_seen", w.get("closed_at", "")) for w in self_cites]
    dates = [d[:10] for d in dates if d]
    last_seen = max(dates) if dates else today_str()
    return [{
        "count": len(self_cites),
        "last_seen": last_seen,
        "paths": list({w.get("path", "") for w in self_cites})[:5],
    }] if self_cites else []


def extract_trust_underweight(warnings: dict) -> list[dict]:
    """Track pages consistently trust-underweight."""
    tu = [
        w for w in warnings.values()
        if w.get("kind") == "trust_underweight"
    ]
    results = []
    for w in tu:
        results.append({
            "path": w.get("path", ""),
            "occurrences": w.get("occurrences", 1),
            "reason": w.get("data", {}).get("reason", ""),
            "status": w.get("status", "open"),
            "last_seen": (w.get("last_seen") or "")[:10],
        })
    results.sort(key=lambda x: x["occurrences"], reverse=True)
    return results


# ---------------------------------------------------------------------------
# Signal 2: heal-all-last.json
# ---------------------------------------------------------------------------

def extract_heal_frequencies(heal_path: Path) -> dict[str, int]:
    """Read heal-all-last.json escalation phase categories and tally repair types."""
    if not heal_path.exists():
        return {}

    with open(heal_path, encoding="utf-8") as fh:
        data = json.load(fh)

    totals: Counter = Counter()
    phases = data.get("phases", [])
    for phase in phases:
        if isinstance(phase, dict):
            summary = phase.get("summary", {})
            if isinstance(summary, dict):
                cats = summary.get("categories", {})
                if isinstance(cats, dict):
                    for cat, count in cats.items():
                        if isinstance(count, int):
                            totals[cat] += count

    return dict(totals.most_common())


# ---------------------------------------------------------------------------
# Signal 3: wiki/log.md contradictions
# ---------------------------------------------------------------------------

def extract_log_contradictions(log_path: Path) -> list[dict]:
    """Parse the most recent compile log entry for 'Contradictions flagged' sections."""
    if not log_path.exists():
        return []

    text = log_path.read_text(encoding="utf-8")

    # Find all entries (## [YYYY-MM-DD] headers)
    # Split on ## [...] Nightly wiki compile
    entry_pattern = re.compile(
        r"^## \[(\d{4}-\d{2}-\d{2})\] Nightly wiki compile",
        re.MULTILINE
    )
    matches = list(entry_pattern.finditer(text))
    if not matches:
        return []

    # Get the most recent entry (last match)
    last_match = matches[-1]
    entry_date = last_match.group(1)
    entry_text = text[last_match.start():]
    # Trim to just this entry (stop at next ## [...] header)
    next_header = re.search(r"^## \[", entry_text[5:], re.MULTILINE)
    if next_header:
        entry_text = entry_text[:next_header.start() + 5]

    # Parse contradictions
    # Pattern: "- Contradictions flagged (N):\n    - item\n    - item"
    contra_section = re.search(
        r"- Contradictions flagged \((\d+)\):\n((?:    - .+\n?)+)",
        entry_text
    )
    if not contra_section:
        return []

    count = int(contra_section.group(1))
    items_text = contra_section.group(2)
    items = re.findall(r"    - (.+)", items_text)

    results = []
    for item in items:
        # Extract topic (before colon) and description
        colon_idx = item.find(":")
        if colon_idx > 0:
            topic = item[:colon_idx].strip()
            desc = item[colon_idx + 1:].strip()
        else:
            topic = item[:50].strip()
            desc = item.strip()
        results.append({
            "topic": topic,
            "description": desc,
            "date": entry_date,
        })

    return results


# ---------------------------------------------------------------------------
# Signal 4: LINT_CITATION_ALIASES (already imported)
# ---------------------------------------------------------------------------

def get_citation_aliases() -> dict[str, str]:
    """Return the LINT_CITATION_ALIASES dict from heal.py."""
    return dict(LINT_CITATION_ALIASES)


# ---------------------------------------------------------------------------
# Compile-memory.md management
# ---------------------------------------------------------------------------

EMPTY_COMPILE_MEMORY = """# Compile Memory

Distilled principles from EKB compile/judge/heal cycles.
Each principle includes evidence count and last-seen date.
Principles not seen in 8+ weeks are moved to the Archive section.

---

## Citation Anti-Patterns

<!-- No patterns recorded yet -->

## Path Migration Rules

<!-- No rules recorded yet -->

## Merge Anti-Patterns

<!-- No patterns recorded yet -->

## Routing Patterns

<!-- No patterns recorded yet -->

## Walk Quality Patterns

<!-- No patterns recorded yet -->

## Heal Repair Patterns

<!-- No patterns recorded yet -->

## Known Contradictions

<!-- No contradictions recorded yet -->

## Archive

<!-- Pruned principles (not seen in 8+ weeks) -->
"""

EMPTY_JUDGE_RUBRIC = """# Judge Rubric Additions

Citation-specific rules discovered by distill_feedback.py.
Applied in addition to the base judge rubric.

---

<!-- No additions yet -->
"""


def parse_compile_memory(memory_path: Path) -> dict[str, list[str]]:
    """Parse compile-memory.md into sections. Returns dict of section_name → lines."""
    if not memory_path.exists():
        # Return empty structure
        return {s: [] for s in MEMORY_SECTIONS}

    text = memory_path.read_text(encoding="utf-8")
    sections: dict[str, list[str]] = {s: [] for s in MEMORY_SECTIONS}
    current_section = None
    header_seen = False

    for line in text.splitlines():
        # Detect ## Section headers
        h2 = re.match(r"^##\s+(.+?)\s*$", line)
        if h2:
            title = h2.group(1)
            if title in sections:
                current_section = title
                header_seen = True
                continue
            else:
                current_section = None
        elif current_section is not None:
            sections[current_section].append(line)

    return sections


def render_compile_memory(preamble: str, sections: dict[str, list[str]]) -> str:
    """Render compile-memory.md from sections dict."""
    lines = [preamble.rstrip()]
    lines.append("")
    lines.append("---")
    lines.append("")
    for section_name in MEMORY_SECTIONS:
        lines.append(f"## {section_name}")
        lines.append("")
        content = sections.get(section_name, [])
        # Strip leading/trailing blank lines from section content
        while content and not content[0].strip():
            content = content[1:]
        while content and not content[-1].strip():
            content = content[:-1]
        if content:
            lines.extend(content)
        else:
            lines.append(f"<!-- No {section_name.lower()} recorded yet -->")
        lines.append("")
    return "\n".join(lines) + "\n"


def get_compile_memory_preamble(memory_path: Path) -> str:
    """Extract the preamble (everything before the first ## section)."""
    if not memory_path.exists():
        return "# Compile Memory\n\nDistilled principles from EKB compile/judge/heal cycles.\n"
    text = memory_path.read_text(encoding="utf-8")
    h2_match = re.search(r"^## ", text, re.MULTILINE)
    if h2_match:
        return text[:h2_match.start()].rstrip()
    return text.rstrip()


def prune_old_principles(sections: dict[str, list[str]]) -> dict[str, list[str]]:
    """Move principles older than ARCHIVE_AFTER_WEEKS to Archive section."""
    # Date pattern in principle lines: [N instances, last seen: YYYY-MM-DD]
    DATE_RE = re.compile(r"last seen:\s*(\d{4}-\d{2}-\d{2})", re.IGNORECASE)
    PRINCIPLE_RE = re.compile(r"^[-*]\s+.+")

    pruned = {k: list(v) for k, v in sections.items()}
    to_archive = []

    for section_name in MEMORY_SECTIONS:
        if section_name == "Archive":
            continue
        lines = pruned[section_name]
        kept = []
        i = 0
        while i < len(lines):
            line = lines[i]
            if PRINCIPLE_RE.match(line):
                date_match = DATE_RE.search(line)
                if date_match:
                    age_weeks = weeks_ago(date_match.group(1))
                    if age_weeks >= ARCHIVE_AFTER_WEEKS:
                        to_archive.append(f"<!-- archived from: {section_name} -->")
                        to_archive.append(line)
                        i += 1
                        continue
            kept.append(line)
            i += 1
        pruned[section_name] = kept

    if to_archive:
        existing_archive = pruned.get("Archive", [])
        pruned["Archive"] = existing_archive + [""] + to_archive if existing_archive else to_archive

    return pruned


# ---------------------------------------------------------------------------
# Deterministic principle generation (no LLM)
# ---------------------------------------------------------------------------

def build_deterministic_principles(
    escalation_patterns: list[dict],
    broken_citation_patterns: list[dict],
    self_citations: list[dict],
    trust_underweight: list[dict],
    heal_frequencies: dict[str, int],
    contradictions: list[dict],
    citation_aliases: dict[str, str],
) -> dict[str, list[str]]:
    """Build principle lines deterministically without LLM."""
    today = today_str()
    sections: dict[str, list[str]] = {s: [] for s in MEMORY_SECTIONS}

    # --- Citation Anti-Patterns ---
    citation_principles = []

    if self_citations:
        sc = self_citations[0]
        citation_principles.append(
            f"- Never cite a page's own filename as a source: "
            f"a page must not reference itself in its sources list. "
            f"[{sc['count']} instances, last seen: {sc['last_seen']}]"
        )

    for ep in escalation_patterns:
        if ep["pattern_key"] == "trust_upgrade_no_evidence":
            citation_principles.append(
                f"- Do not upgrade trust_level without adding new high-trust sources: "
                f"trust level changes require corresponding evidence in the sources list. "
                f"[{ep['count']} instances, last seen: {ep['last_seen']}]"
            )
        elif ep["pattern_key"] == "hallucinated_citation":
            citation_principles.append(
                f"- Never fabricate citation paths: all cited .md files must exist in the wiki. "
                f"[{ep['count']} instances, last seen: {ep['last_seen']}]"
            )
        elif ep["pattern_key"] == "uncited_claim":
            citation_principles.append(
                f"- Every factual claim requires a citation: add [source needed] tags or "
                f"find supporting sources rather than leaving claims uncited. "
                f"[{ep['count']} instances, last seen: {ep['last_seen']}]"
            )

    if citation_aliases:
        citation_principles.append(
            f"- Use canonical citation aliases: {len(citation_aliases)} known path "
            f"redirects are defined in LINT_CITATION_ALIASES — always cite the canonical "
            f"target, never the deprecated source path. "
            f"[{len(citation_aliases)} aliases, last seen: {today}]"
        )

    if citation_principles:
        sections["Citation Anti-Patterns"] = citation_principles

    # --- Path Migration Rules ---
    migration_principles = []
    for bcp in broken_citation_patterns[:5]:  # Top 5 prefix groups
        prefix = bcp["old_prefix"]
        count = bcp["count"]
        last_seen = bcp["last_seen"]
        if bcp["suggestions"]:
            hint = f"; suggested replacements: {', '.join(bcp['suggestions'][:2])}"
        else:
            hint = ""
        migration_principles.append(
            f"- Citations under `{prefix}/*` are broken ({count} instances): "
            f"check for moved or renamed files{hint}. "
            f"[{count} instances, last seen: {last_seen}]"
        )

    # Add known aliases as explicit migration rules
    for old_path, new_path in citation_aliases.items():
        migration_principles.append(
            f"- `{old_path}` has moved to `{new_path}`: update all references. "
            f"[alias defined, last seen: {today}]"
        )

    if migration_principles:
        sections["Path Migration Rules"] = migration_principles

    # --- Merge Anti-Patterns ---
    merge_principles = []
    for ep in escalation_patterns:
        if ep["pattern_key"] == "scope_change":
            merge_principles.append(
                f"- Do not expand page scope during merge: only update existing claims "
                f"with new evidence, do not add substantially new topics. "
                f"[{ep['count']} instances, last seen: {ep['last_seen']}]"
            )
        elif ep["pattern_key"] == "content_deletion":
            merge_principles.append(
                f"- Do not delete established content without explicit justification: "
                f"content deletion triggers escalation; use [outdated] tags instead. "
                f"[{ep['count']} instances, last seen: {ep['last_seen']}]"
            )
        elif ep["pattern_key"] == "temporal_claim_removed":
            merge_principles.append(
                f"- Do not silently remove temporal claims (as of DATE): "
                f"date references must be updated or explicitly deprecated, not deleted. "
                f"[{ep['count']} instances, last seen: {ep['last_seen']}]"
            )
        elif ep["pattern_key"] == "frontmatter_regression":
            merge_principles.append(
                f"- Do not regress frontmatter fields during merge: "
                f"trust_level, sources, and metadata should only be upgraded, not downgraded. "
                f"[{ep['count']} instances, last seen: {ep['last_seen']}]"
            )

    if merge_principles:
        sections["Merge Anti-Patterns"] = merge_principles

    # --- Heal Repair Patterns ---
    heal_principles = []
    if heal_frequencies:
        top_repairs = sorted(heal_frequencies.items(), key=lambda x: x[1], reverse=True)[:5]
        for repair_type, count in top_repairs:
            if repair_type == "missing_citation":
                heal_principles.append(
                    f"- missing_citation is the most-repaired issue: "
                    f"ensure all claims have citations before merging. "
                    f"[{count} repairs, last seen: {today}]"
                )
            elif repair_type == "timeline_regression":
                heal_principles.append(
                    f"- timeline_regression repairs are frequent: "
                    f"preserve all date/timeline entries; do not reorder or drop timeline items. "
                    f"[{count} repairs, last seen: {today}]"
                )
            elif repair_type == "content_deletion":
                heal_principles.append(
                    f"- content_deletion repairs are frequent: "
                    f"the healer regularly restores deleted content — avoid deletion during merge. "
                    f"[{count} repairs, last seen: {today}]"
                )
            elif repair_type == "frontmatter_regression":
                heal_principles.append(
                    f"- frontmatter_regression is a common repair target: "
                    f"always preserve existing frontmatter values when merging. "
                    f"[{count} repairs, last seen: {today}]"
                )
            elif repair_type in ("citation_lint", "citation_allowlist"):
                heal_principles.append(
                    f"- {repair_type} repairs are frequent: "
                    f"run citation lint checks before finalizing merged output. "
                    f"[{count} repairs, last seen: {today}]"
                )

    if heal_principles:
        sections["Heal Repair Patterns"] = heal_principles

    # --- Known Contradictions ---
    contra_principles = []
    for c in contradictions[:8]:  # Cap at 8 contradictions
        topic = c["topic"]
        desc = c["description"][:200]
        date = c["date"]
        contra_principles.append(
            f"- {topic}: {desc} "
            f"[1 instance, last seen: {date}]"
        )

    if contra_principles:
        sections["Known Contradictions"] = contra_principles

    return sections


# ---------------------------------------------------------------------------
# LLM abstraction
# ---------------------------------------------------------------------------

def build_llm_system_prompt() -> str:
    return """You are an EKB (Etherfuse Knowledge Base) distillation specialist.
Your job is to analyze patterns from compile/judge/heal cycles and produce
concise, actionable principles that prevent recurring issues.

Output must be valid JSON matching this schema:
{
  "sections": {
    "Citation Anti-Patterns": ["- principle sentence [N instances, last seen: YYYY-MM-DD]", ...],
    "Path Migration Rules": [...],
    "Merge Anti-Patterns": [...],
    "Routing Patterns": [...],
    "Walk Quality Patterns": [...],
    "Heal Repair Patterns": [...],
    "Known Contradictions": [...]
  },
  "judge_rubric_additions": ["- rule line", ...],
  "proposed_citation_aliases": {"old_path.md": "new_path.md", ...},
  "summary": "one sentence describing the key changes"
}

Rules:
1. Each principle is ONE sentence with evidence: [N instances, last seen: YYYY-MM-DD]
2. Be specific and actionable, not vague
3. Prefer updating existing principles (increment count) over creating duplicates
4. Only include sections with actual content
5. judge_rubric_additions should be citation-specific rules
6. proposed_citation_aliases should only include paths where a canonical target is clearly known
7. Resolve conflicts between principles — the more recent evidence wins
8. Principles not seen in 8+ weeks should be omitted (they'll be archived)
"""


def build_llm_user_prompt(
    escalation_patterns: list[dict],
    broken_citation_patterns: list[dict],
    self_citations: list[dict],
    trust_underweight: list[dict],
    heal_frequencies: dict[str, int],
    contradictions: list[dict],
    citation_aliases: dict[str, str],
    current_memory: str,
) -> str:
    parts = []
    today = today_str()

    parts.append(f"## Current Date: {today}\n")

    parts.append("## Current compile-memory.md content:\n```\n" + current_memory + "\n```\n")

    if escalation_patterns:
        parts.append("## Escalation Patterns (from judge_escalated warnings):")
        for ep in escalation_patterns:
            parts.append(f"- Pattern: {ep['pattern_key']}, count={ep['count']}, "
                        f"last_seen={ep['last_seen']}")
            parts.append(f"  Sample: {ep['sample_message']}")
        parts.append("")

    if broken_citation_patterns:
        parts.append("## Broken Citation Prefix Groups (≥3 citations sharing a prefix):")
        for bcp in broken_citation_patterns:
            parts.append(f"- Prefix: {bcp['old_prefix']}, count={bcp['count']}, "
                        f"last_seen={bcp['last_seen']}")
            if bcp["suggestions"]:
                parts.append(f"  Suggested replacements: {bcp['suggestions']}")
        parts.append("")

    if self_citations:
        sc = self_citations[0]
        parts.append(f"## Self-Citations: {sc['count']} pages cite themselves "
                    f"(last seen: {sc['last_seen']})")
        parts.append("")

    if trust_underweight:
        parts.append("## Trust-Underweight Pages:")
        for tu in trust_underweight[:5]:
            parts.append(f"- {tu['path']} (occurrences={tu['occurrences']}, "
                        f"reason={tu['reason']}, status={tu['status']})")
        parts.append("")

    if heal_frequencies:
        parts.append("## Heal Repair Frequencies (from heal-all-last.json):")
        for repair_type, count in sorted(heal_frequencies.items(),
                                         key=lambda x: x[1], reverse=True)[:10]:
            parts.append(f"- {repair_type}: {count}")
        parts.append("")

    if contradictions:
        parts.append("## Contradictions from latest wiki compile log:")
        for c in contradictions:
            parts.append(f"- [{c['date']}] {c['topic']}: {c['description'][:300]}")
        parts.append("")

    if citation_aliases:
        parts.append(f"## Known Citation Aliases (LINT_CITATION_ALIASES in heal.py): "
                    f"{len(citation_aliases)} entries")
        for old, new in list(citation_aliases.items())[:10]:
            parts.append(f"- {old} → {new}")
        if len(citation_aliases) > 10:
            parts.append(f"  ... and {len(citation_aliases) - 10} more")
        parts.append("")

    parts.append("""## Task:
1. Review the current compile-memory.md and the new signal data above.
2. Abstract generalizable principles for each section.
3. Update existing principles (increment counts, refresh dates).
4. Add new principles for patterns seen ≥2 times.
5. Identify any citation-specific rules for judge_rubric_additions.
6. Propose citation aliases where broken citations have clear canonical targets.
7. Return the full structured JSON response.

For the 'Known Contradictions' section: summarize recurring contradictions as principles
(e.g., 'CETES yield figures vary by source and date — always cite measurement date and tenor').
Do not list every individual contradiction; identify the recurring patterns.""")

    return "\n".join(parts)


def merge_llm_into_sections(
    existing_sections: dict[str, list[str]],
    llm_sections: dict[str, list[str]],
) -> dict[str, list[str]]:
    """Merge LLM-generated sections with existing sections.
    LLM output takes precedence for content; Archive section is preserved."""
    merged = {k: list(v) for k, v in existing_sections.items()}

    for section_name, new_lines in llm_sections.items():
        if section_name == "Archive":
            continue  # Never overwrite archive
        if section_name in merged:
            merged[section_name] = new_lines

    return merged


# ---------------------------------------------------------------------------
# Judge rubric additions
# ---------------------------------------------------------------------------

def update_judge_rubric(
    rubric_path: Path,
    new_rules: list[str],
    citation_aliases: dict[str, str],
    broken_citation_patterns: list[dict],
    dry_run: bool = True,
) -> str:
    """Build updated judge-rubric-additions.md content."""
    today = today_str()
    lines = [
        "# Judge Rubric Additions",
        "",
        "Citation-specific rules discovered by distill_feedback.py.",
        "Applied in addition to the base judge rubric.",
        f"Last updated: {today}",
        "",
        "---",
        "",
    ]

    if new_rules:
        lines.append("## LLM-Distilled Citation Rules")
        lines.append("")
        lines.extend(new_rules)
        lines.append("")

    if citation_aliases:
        lines.append("## Known Citation Redirects")
        lines.append("")
        lines.append("These paths are known to be moved — never cite the old path:")
        lines.append("")
        for old, new in citation_aliases.items():
            lines.append(f"- `{old}` → `{new}`")
        lines.append("")

    if broken_citation_patterns:
        lines.append("## Broken Citation Prefixes")
        lines.append("")
        lines.append("These path prefixes have multiple broken citations — check before citing:")
        lines.append("")
        for bcp in broken_citation_patterns[:5]:
            prefix = bcp["old_prefix"]
            count = bcp["count"]
            lines.append(f"- `{bcp['example_cited']}` (prefix: `{prefix}`, "
                        f"{count} broken instances)")
        lines.append("")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Append to wiki/log.md
# ---------------------------------------------------------------------------

def log_distill_run(
    log_path: Path,
    summary: dict,
    dry_run: bool,
    apply: bool,
) -> None:
    """Append a brief distill log entry to wiki/log.md."""
    today = today_str()
    mode = "dry-run" if dry_run else "applied"
    lines = [
        f"\n## [{today}] distill_feedback ({mode})",
        "",
    ]

    n_principles = summary.get("total_principles_written", 0)
    n_aliases = summary.get("citation_aliases_proposed", 0)
    n_archived = summary.get("principles_archived", 0)
    cost = summary.get("llm_cost_usd", 0.0)
    used_llm = summary.get("used_llm", False)

    lines.append(f"- Principles written: {n_principles}")
    if n_aliases:
        lines.append(f"- Citation aliases proposed: {n_aliases}")
    if n_archived:
        lines.append(f"- Principles archived (≥8 weeks old): {n_archived}")
    if used_llm:
        lines.append(f"- LLM cost: ${cost:.4f}")
    else:
        lines.append("- LLM: not used (deterministic mode)")

    entry = "\n".join(lines) + "\n"

    if not dry_run and apply:
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(entry)


# ---------------------------------------------------------------------------
# Main distillation pipeline
# ---------------------------------------------------------------------------

def run_distill(args: argparse.Namespace) -> dict:
    """Main distillation logic. Returns summary dict."""
    warnings_path = Path(args.warnings)
    memory_path = Path(args.memory)
    rubric_path = Path(args.judge_additions)
    heal_path = EKB_ROOT / "state" / "heal-all-last.json"
    log_path = EKB_ROOT / "wiki" / "log.md"
    aliases_out_path = EKB_ROOT / "state" / "proposed-citation-aliases.json"
    history_path = EKB_ROOT / "state" / "distill-history.json"

    dry_run = not args.apply
    seed = args.seed

    print(f"[distill] mode={'seed' if seed else 'recent'}, "
          f"{'DRY RUN' if dry_run else 'APPLY'}")

    # ---------------------------------------------------------------------------
    # Step 1: Load all signals
    # ---------------------------------------------------------------------------
    print("[distill] Loading warnings...")
    warnings = load_warnings(warnings_path, seed=seed)
    print(f"[distill]   {len(warnings)} warnings loaded")

    print("[distill] Extracting escalation patterns...")
    escalation_patterns = extract_escalation_patterns(warnings, seed=seed)
    print(f"[distill]   {len(escalation_patterns)} escalation pattern buckets")

    print("[distill] Extracting broken citation patterns...")
    broken_citation_patterns = extract_broken_citation_patterns(warnings, seed=seed)
    print(f"[distill]   {len(broken_citation_patterns)} broken citation prefix groups")

    self_citations = extract_self_citations(warnings)
    trust_underweight = extract_trust_underweight(warnings)
    print(f"[distill]   {self_citations[0]['count'] if self_citations else 0} self-citations, "
          f"{len(trust_underweight)} trust-underweight pages")

    print("[distill] Loading heal frequencies...")
    heal_frequencies = extract_heal_frequencies(heal_path)
    print(f"[distill]   {sum(heal_frequencies.values())} total repairs across "
          f"{len(heal_frequencies)} categories")

    print("[distill] Parsing log contradictions...")
    contradictions = extract_log_contradictions(log_path)
    print(f"[distill]   {len(contradictions)} contradictions in latest compile")

    citation_aliases = get_citation_aliases()
    print(f"[distill]   {len(citation_aliases)} citation aliases from heal.py")

    # ---------------------------------------------------------------------------
    # Step 2: Load current compile-memory.md
    # ---------------------------------------------------------------------------
    current_memory_text = (
        memory_path.read_text(encoding="utf-8")
        if memory_path.exists()
        else EMPTY_COMPILE_MEMORY
    )
    memory_preamble = get_compile_memory_preamble(memory_path)
    existing_sections = parse_compile_memory(memory_path)

    # ---------------------------------------------------------------------------
    # Step 3: Generate principles (LLM or deterministic)
    # ---------------------------------------------------------------------------
    llm_cost = 0.0
    used_llm = False
    judge_rubric_additions = []
    proposed_aliases: dict[str, str] = {}
    llm_summary = ""

    if _LLM_AVAILABLE:
        print("[distill] Attempting LLM distillation...")
        try:
            meter = compile_llm.CostMeter(budget_usd=BUDGET_USD, label="distill")
            system_prompt = build_llm_system_prompt()
            user_prompt = build_llm_user_prompt(
                escalation_patterns=escalation_patterns,
                broken_citation_patterns=broken_citation_patterns,
                self_citations=self_citations,
                trust_underweight=trust_underweight,
                heal_frequencies=heal_frequencies,
                contradictions=contradictions,
                citation_aliases=citation_aliases,
                current_memory=current_memory_text,
            )
            result = compile_llm.chat_json(
                "judge",
                system_prompt,
                user_prompt,
                meter=meter,
                max_tokens=6000,
            )
            if result and isinstance(result, dict):
                used_llm = True
                llm_cost = meter.usd
                llm_sections = result.get("sections", {})
                judge_rubric_additions = result.get("judge_rubric_additions", [])
                proposed_aliases = result.get("proposed_citation_aliases", {})
                llm_summary = result.get("summary", "")

                # Merge LLM sections into existing
                new_sections = merge_llm_into_sections(existing_sections, llm_sections)
                print(f"[distill] LLM distillation succeeded (${llm_cost:.4f})")
                if llm_summary:
                    print(f"[distill] Summary: {llm_summary}")
            else:
                print("[distill] LLM returned no result — falling back to deterministic",
                      file=sys.stderr)
                new_sections = build_deterministic_principles(
                    escalation_patterns, broken_citation_patterns, self_citations,
                    trust_underweight, heal_frequencies, contradictions, citation_aliases,
                )
                new_sections = merge_llm_into_sections(existing_sections, new_sections)
        except Exception as e:
            print(f"[distill] LLM error: {e} — falling back to deterministic", file=sys.stderr)
            new_sections = build_deterministic_principles(
                escalation_patterns, broken_citation_patterns, self_citations,
                trust_underweight, heal_frequencies, contradictions, citation_aliases,
            )
            new_sections = merge_llm_into_sections(existing_sections, new_sections)
    else:
        print("[distill] LLM not available — using deterministic principles")
        new_sections = build_deterministic_principles(
            escalation_patterns, broken_citation_patterns, self_citations,
            trust_underweight, heal_frequencies, contradictions, citation_aliases,
        )
        new_sections = merge_llm_into_sections(existing_sections, new_sections)

    # Add known aliases to proposed_aliases
    if not proposed_aliases:
        # Use heal.py aliases as proposed aliases (they're already known-good)
        proposed_aliases = {k: v for k, v in citation_aliases.items()}

    # Also add any suggestions from broken citation patterns
    for bcp in broken_citation_patterns:
        if bcp["suggestions"]:
            proposed_aliases[bcp["example_cited"]] = bcp["suggestions"][0]

    # ---------------------------------------------------------------------------
    # Step 4: Prune old principles
    # ---------------------------------------------------------------------------
    pre_prune_count = sum(
        sum(1 for ln in lines if ln.strip().startswith("-"))
        for sec, lines in new_sections.items()
        if sec != "Archive"
    )
    pruned_sections = prune_old_principles(new_sections)
    post_prune_count = sum(
        sum(1 for ln in lines if ln.strip().startswith("-"))
        for sec, lines in pruned_sections.items()
        if sec != "Archive"
    )
    archived_count = pre_prune_count - post_prune_count

    # ---------------------------------------------------------------------------
    # Step 5: Render outputs
    # ---------------------------------------------------------------------------
    new_memory_text = render_compile_memory(memory_preamble, pruned_sections)

    new_rubric_text = update_judge_rubric(
        rubric_path,
        judge_rubric_additions,
        citation_aliases,
        broken_citation_patterns,
        dry_run=dry_run,
    )

    # ---------------------------------------------------------------------------
    # Step 6: Compute summary metrics
    # ---------------------------------------------------------------------------
    total_principles = sum(
        sum(1 for ln in lines if ln.strip().startswith("-"))
        for sec, lines in pruned_sections.items()
    )

    summary = {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "seed": seed,
        "used_llm": used_llm,
        "llm_cost_usd": round(llm_cost, 6),
        "llm_summary": llm_summary,
        "escalation_pattern_buckets": len(escalation_patterns),
        "broken_citation_prefix_groups": len(broken_citation_patterns),
        "self_citation_count": self_citations[0]["count"] if self_citations else 0,
        "trust_underweight_count": len(trust_underweight),
        "heal_repair_categories": len(heal_frequencies),
        "contradictions_parsed": len(contradictions),
        "citation_aliases_in_heal": len(citation_aliases),
        "citation_aliases_proposed": len(proposed_aliases),
        "total_principles_written": total_principles,
        "principles_archived": archived_count,
    }

    # ---------------------------------------------------------------------------
    # Step 7: Show diff / apply
    # ---------------------------------------------------------------------------
    if dry_run:
        print("\n[distill] DRY RUN — no files written")
        print(f"\n--- compile-memory.md (would write {len(new_memory_text)} chars) ---")
        # Show just the sections
        for section_name in MEMORY_SECTIONS:
            lines = pruned_sections.get(section_name, [])
            principle_lines = [l for l in lines if l.strip().startswith("-")]
            if principle_lines:
                print(f"\n## {section_name} ({len(principle_lines)} principles)")
                for pl in principle_lines[:3]:
                    print(f"  {pl[:100]}")
                if len(principle_lines) > 3:
                    print(f"  ... ({len(principle_lines) - 3} more)")

        print(f"\n--- judge-rubric-additions.md (would write {len(new_rubric_text)} chars) ---")
        if judge_rubric_additions:
            for rule in judge_rubric_additions[:3]:
                print(f"  {rule[:100]}")

        print(f"\n--- proposed-citation-aliases.json ({len(proposed_aliases)} aliases) ---")
        for old, new in list(proposed_aliases.items())[:5]:
            print(f"  {old} → {new}")

    else:
        print("[distill] Writing files...")

        # Write compile-memory.md
        atomic_write(memory_path, new_memory_text)
        print(f"[distill]   Wrote {memory_path} ({len(new_memory_text)} chars)")

        # Write judge-rubric-additions.md
        atomic_write(rubric_path, new_rubric_text)
        print(f"[distill]   Wrote {rubric_path} ({len(new_rubric_text)} chars)")

        # Write proposed-citation-aliases.json
        atomic_write(aliases_out_path, json.dumps(proposed_aliases, indent=2, ensure_ascii=False))
        print(f"[distill]   Wrote {aliases_out_path} ({len(proposed_aliases)} aliases)")

        # Append to distill-history.json
        append_jsonl(history_path, summary)
        print(f"[distill]   Appended to {history_path}")

        # Log to wiki/log.md
        log_distill_run(log_path, summary, dry_run=False, apply=True)
        print(f"[distill]   Logged to {log_path}")

    return summary


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Distill EKB compile/judge/heal cycle feedback into persistent principles."
    )
    parser.add_argument(
        "--warnings",
        default=str(EKB_ROOT / "state" / "wiki-warnings.json"),
        help="wiki-warnings.json path (default: state/wiki-warnings.json)",
    )
    parser.add_argument(
        "--memory",
        default=str(EKB_ROOT / "config" / "compile-memory.md"),
        help="compile-memory.md path (default: config/compile-memory.md)",
    )
    parser.add_argument(
        "--judge-additions",
        default=str(EKB_ROOT / "config" / "judge-rubric-additions.md"),
        help="judge-rubric-additions.md path (default: config/judge-rubric-additions.md)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        default=False,
        help="Actually write files (default: dry-run)",
    )
    parser.add_argument(
        "--seed",
        action="store_true",
        default=False,
        help="Bootstrap mode — process ALL historical warnings, not just recent cycle",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Show what would change without writing (default)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output structured JSON summary",
    )

    args = parser.parse_args()

    # Resolve: --apply takes precedence over --dry-run; default is dry-run
    if args.dry_run:
        args.apply = False

    summary = run_distill(args)

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(f"\n[distill] Done. {summary['total_principles_written']} principles, "
              f"{summary['citation_aliases_proposed']} aliases proposed, "
              f"${summary['llm_cost_usd']:.4f} LLM cost.")


if __name__ == "__main__":
    main()
