#!/usr/bin/env python3
"""Flag files that look placed in the wrong directory + files containing
globally-excluded patterns. Warn-only — never modifies files, never aborts
the cron.

Inputs:
  - config/routing.md (produced by scripts/build_routing_table.py)
  - config/exclusions.md (global exclusion rules)
  - config/placement-lint-ignore.md (acknowledgments from `./kb lint-review`)
  - Last 24h of changed .md files in both main and the private CFO repo

Output:
  - wiki/placement-lint.md (overwritten each run)
  - Appends one summary line to wiki/log.md

Run with --full to scan every .md file instead of just the 24h window.
Use --target raw|wiki|both to choose source files, compiled wiki pages, or both.
"""
from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
CFO_DIR = KB_ROOT / "teams" / "cfo"
ROUTING_FILE = KB_ROOT / "config" / "routing.md"
EXCLUSIONS_FILE = KB_ROOT / "config" / "exclusions.md"
IGNORE_FILE = KB_ROOT / "config" / "placement-lint-ignore.md"
LINT_OUT = KB_ROOT / "wiki" / "placement-lint.md"
WIKI_DIR = KB_ROOT / "wiki"
WIKI_LOG = KB_ROOT / "wiki" / "log.md"

MAX_CONTENT_BYTES = 4096  # per file — plenty for keyword scoring

# Flagging thresholds (tuned to avoid false positives on wiki pages that
# legitimately reference multiple domains):
#   - The suggested destination must match at least MIN_DISTINCT_KEYWORDS
#     different keywords (not just repeated hits on one keyword). A wiki
#     concept page saying "bankruptcy remoteness" four times matches ONE
#     distinct keyword, not four.
#   - It must beat the current destination by MIN_KEYWORD_DELTA distinct
#     keywords, AND its raw hit count must be at least SCORE_RATIO× the
#     current dir's hit count.
MIN_DISTINCT_KEYWORDS = 3
MIN_KEYWORD_DELTA = 2
SCORE_RATIO = 2.0


# ---------------------------------------------------------------------------
# Routing table parsing
# ---------------------------------------------------------------------------
def parse_routing_table(text: str) -> list[dict]:
    """Pull rows out of the markdown table in config/routing.md.

    Expected columns: | Directory | Access | What belongs | What doesn't | Keywords |
    Returns a list of {directory, access, keywords: [str, ...]} dicts, in the
    order they appear (first match wins for longest-prefix lookups).
    """
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        # Skip header row and the |---|---| separator.
        if "Directory" in line and "Access" in line:
            continue
        if set(line.replace("|", "").strip()) <= set("- :"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 5:
            continue
        directory = cells[0].strip("` ")
        access = cells[1].strip().lower()
        keywords_raw = cells[4]
        keywords = [k.strip().lower() for k in keywords_raw.split(",") if k.strip()]
        if not directory or not keywords:
            continue
        rows.append({"directory": directory, "access": access, "keywords": keywords})
    return rows


# ---------------------------------------------------------------------------
# Global exclusions — parsed via lib.redact (single source of truth)
# ---------------------------------------------------------------------------
_LIB_DIR = KB_ROOT / "lib"
if str(_LIB_DIR.parent) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR.parent))
from lib import redact as _redact  # noqa: E402
from lib import sources as _sources  # noqa: E402
from lib import access as _access  # noqa: E402
import wiki_warnings  # noqa: E402


def parse_exclusions(text: str) -> list[dict]:
    """Parse `| category | regex | scope | reason |` rows.

    Delegates to lib.redact.parse_exclusions_md so lint and ingest use the
    same parser. Each rule has: category, regex (compiled), scope, reason.
    """
    return _redact.parse_exclusions_md(text)


# ---------------------------------------------------------------------------
# Ignore list parsing — simple YAML-ish bullets, hand-editable
# ---------------------------------------------------------------------------
def parse_ignore_list(text: str) -> dict:
    """Parse config/placement-lint-ignore.md into {file_acks, pattern_acks}.

    Each entry is a markdown bullet block like:
      - path: `teams/sales/approved/foo.md`
        reason: "wire instructions"
      - glob: `shared/partners/*-proposal.md`
        reason_pattern: "wire instructions"
    """
    file_acks = []
    pattern_acks = []
    entries = re.findall(
        r"-\s+(?:path|glob)\s*:\s*`([^`]+)`[\s\S]*?(?=(?:\n-\s)|\Z)",
        text,
    )
    # We need more than just the path — re-scan with a block parser.
    blocks = re.split(r"\n(?=-\s)", text)
    for block in blocks:
        m_path = re.search(r"^-\s+path\s*:\s*`([^`]+)`", block, re.MULTILINE)
        m_glob = re.search(r"^-\s+glob\s*:\s*`([^`]+)`", block, re.MULTILINE)
        m_reason = re.search(r"reason\s*:\s*\"([^\"]+)\"", block)
        m_rpat = re.search(r"reason_pattern\s*:\s*\"([^\"]+)\"", block)
        if m_path and (m_reason or m_rpat):
            file_acks.append({
                "path": m_path.group(1).strip(),
                "reason": (m_reason or m_rpat).group(1).strip().lower(),
            })
        elif m_glob and (m_rpat or m_reason):
            pattern_acks.append({
                "glob": m_glob.group(1).strip(),
                "reason_pattern": (m_rpat or m_reason).group(1).strip().lower(),
            })
    return {"file_acks": file_acks, "pattern_acks": pattern_acks}


def is_acked(ignore: dict, rel_path: str, reason: str) -> bool:
    reason_low = reason.lower()
    for ack in ignore.get("file_acks", []):
        if ack["path"] == rel_path and ack["reason"] in reason_low:
            return True
    for ack in ignore.get("pattern_acks", []):
        if fnmatch.fnmatch(rel_path, ack["glob"]) and ack["reason_pattern"] in reason_low:
            return True
    return False


# ---------------------------------------------------------------------------
# Collect files to scan
# ---------------------------------------------------------------------------
def _git_recent_md(repo_dir: Path, since: str = "24 hours ago") -> list[str]:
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


def _walk_all_md(root: Path) -> list[str]:
    out = []
    for p in root.rglob("*.md"):
        parts = set(p.parts)
        # Skip vendored / generated files
        if ".git" in parts or "node_modules" in parts:
            continue
        out.append(str(p.relative_to(KB_ROOT)))
    return sorted(set(out))


# Directories that are generated output — lint skips these, scans everything else including raw source dirs
_GENERATED_PREFIXES = ("wiki/",)
_GENERATED_PARTS = {"wiki"}  # catches teams/*/wiki/ — does NOT exclude docs/ or research/ (those are raw sources)


def _is_generated(rel_path: str) -> bool:
    """Return True if rel_path is generated output (wiki pages), not a source file."""
    if rel_path.startswith(_GENERATED_PREFIXES):
        return True
    parts = rel_path.split("/")
    # teams/cfo/wiki/..., teams/ceo/wiki/..., etc.
    if len(parts) >= 3 and parts[2] in _GENERATED_PARTS:
        return True
    return False


def _is_intentional_compile_excluded_output(rel_path: str, frontmatter: dict[str, str]) -> bool:
    """True for generated/research outputs that are valid in-place but not compile inputs."""
    parts = rel_path.split("/")
    if len(parts) >= 4 and parts[:3] == ["teams", "ai", "synthesis"]:
        return (
            frontmatter.get("type", "").lower() == "synthesis"
            or frontmatter.get("source", "").lower() == "synthesis"
        )
    return False


def collect_files(full_scan: bool, target: str = "raw", since: str = "24 hours ago") -> list[tuple[str, Path]]:
    """Return [(rel_path_in_kb_root, abs_path), ...] for the requested target."""
    rels: list[str] = []
    if full_scan:
        if target in ("raw", "both"):
            rels.extend(_walk_all_md(KB_ROOT / "shared"))
            rels.extend(_walk_all_md(KB_ROOT / "teams"))
        if target in ("wiki", "both"):
            rels.extend(_walk_all_md(WIKI_DIR))
    else:
        rels.extend(_git_recent_md(KB_ROOT, since=since))
        if target in ("raw", "both") and (CFO_DIR / ".git").exists():
            # In the CFO nested repo the paths are relative to teams/cfo/.
            cfo_rels = _git_recent_md(CFO_DIR, since=since)
            rels.extend(f"teams/cfo/{r}" for r in cfo_rels)

    # Dedupe + materialize to abs paths; drop files that no longer exist.
    # Skip config/rules files, generated reports, and logs.
    seen = set()
    out = []
    for r in rels:
        if r in seen:
            continue
        seen.add(r)
        if not _included_by_target(r, target):
            continue
        abs_path = KB_ROOT / r
        if not abs_path.is_file():
            continue
        if abs_path.name.lower() in _skip_names_for(r):
            continue
        parts = abs_path.relative_to(KB_ROOT).parts
        if not _is_root_wiki(r) and any(d in _INFRA_SKIP_DIRS for d in parts):
            continue
        out.append((r, abs_path))
    return out


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------
def longest_prefix_match(rel_path: str, rows: list[dict]) -> dict | None:
    """Pick the row whose `directory` is the longest prefix of rel_path."""
    best = None
    for row in rows:
        d = row["directory"].rstrip("/") + "/"
        if rel_path.startswith(d) or rel_path == d.rstrip("/"):
            if best is None or len(d) > len(best["directory"].rstrip("/") + "/"):
                best = row
        # A row can also be a single file (e.g. shared/master-knowledge-base.md)
        elif rel_path == row["directory"]:
            if best is None:
                best = row
    return best


def score_content(content_lower: str, keywords: list[str]) -> tuple[float, list[tuple[str, int]]]:
    """Return (normalized_score, [(keyword, hit_count), ...])."""
    hits = []
    total = 0
    for kw in keywords:
        count = content_lower.count(kw)
        if count:
            hits.append((kw, count))
            total += count
    if not keywords:
        return 0.0, []
    return total / len(keywords), hits


# ---------------------------------------------------------------------------
# Report rendering
# ---------------------------------------------------------------------------
def _route_flag_issue(flag: dict) -> str:
    if flag.get("route_confidence") == "shadowed":
        return "shadowed-source"
    if flag.get("route_confidence") == "sensitivity-review":
        return "sensitivity-review"
    return "route-confidence:low"


def render_report(
    misplaced: list[dict],
    exclusions: list[dict],
    level_mismatches: list[dict],
    route_flags: list[dict],
    files_scanned: int,
    window: str,
    generated_iso: str,
) -> str:
    total_flags = len(misplaced) + len(exclusions) + len(level_mismatches) + len(route_flags)
    out = []
    out.append("---")
    out.append(f"generated: {generated_iso}")
    out.append(f"window: {window}")
    out.append(f"files_scanned: {files_scanned}")
    out.append(f"flags: {total_flags}")
    out.append("---")
    out.append("")
    out.append("# Placement Lint Report")
    out.append("")
    out.append(
        "Flags produced by `scripts/lint_placement.py`. Review interactively "
        "with `./kb lint-review`, or ignore findings by adding entries to "
        "`config/placement-lint-ignore.md`."
    )
    out.append("")

    if not misplaced and not exclusions and not level_mismatches and not route_flags:
        out.append("**Clean — 0 flags.**")
        out.append("")
        return "\n".join(out)

    if level_mismatches:
        out.append("## Level mismatches (frontmatter `level:` disagrees with directory tier)")
        out.append("")
        for m in level_mismatches:
            out.append(f"### `{m['path']}`")
            out.append(f"- Declared: `level: {m['declared']}`")
            out.append(f"- Expected (from directory): `level: {m['expected']}`")
            if m.get("route_confidence"):
                out.append(f"- Route confidence: `{m['route_confidence']}`")
            if m.get("route_reason"):
                out.append(f"- Route reason: {m['route_reason']}")
            out.append("- Action: move the file to a directory matching the declared tier, or correct the frontmatter.")
            out.append("")

    if route_flags:
        out.append("## Route review flags")
        out.append("")
        for f in route_flags:
            issue = _route_flag_issue(f)
            out.append(f"### `{f['path']}`")
            out.append(f"- Issue: `{issue}`")
            out.append(f"- Current placement: `{f['current']}`")
            if f.get("route_reason"):
                out.append(f"- Route reason: {f['route_reason']}")
            if issue == "shadowed-source":
                out.append("- Action: move the file into source space, remove provenance frontmatter, or add an intentional lint exception.")
            elif issue == "sensitivity-review":
                out.append("- Action: split/redact the sensitive portion, move the file to a restricted path, or acknowledge if the match is a public-safe false positive.")
            else:
                out.append("- Action: review placement/trust later; move, edit, or acknowledge with `./kb lint-review`.")
            out.append("")

    if misplaced:
        out.append("## Misplaced content")
        out.append("")
        for f in misplaced:
            out.append(f"### `{f['path']}` → probably belongs in `{f['suggested']}`")
            out.append("- Issue: `misplaced`")
            out.append(
                f"- Current dir `{f['current']}` matches: "
                + (", ".join(f"{k} ({n})" for k, n in f["current_hits"]) or "none")
            )
            out.append(
                f"- Best dir `{f['suggested']}` matches: "
                + ", ".join(f"{k} ({n})" for k, n in f["suggested_hits"])
            )
            if f.get("route_confidence"):
                out.append(f"- Route confidence: `{f['route_confidence']}`")
            if f.get("route_reason"):
                out.append(f"- Route reason: {f['route_reason']}")
            if f.get("preview"):
                out.append(f"- Preview: {f['preview']}")
            out.append("- Action: move the file to the suggested directory, keep it, or acknowledge the flag.")
            out.append("")

    if exclusions:
        out.append("## Exclusion pattern hits")
        out.append("")
        for e in exclusions:
            out.append(f"### `{e['path']}`")
            out.append("- Issue: `exclusion-hit`")
            out.append(f"- Matched: `{e['match']}` (reason: {e['reason']})")
            if e.get("line"):
                out.append(f"- Line {e['line_num']}: {e['line']}")
            out.append("- Action: redact, delete, or acknowledge if this is an approved exception.")
            out.append("")

    return "\n".join(line.rstrip() for line in out)


def warnings_from_findings(
    misplaced: list[dict],
    exclusions: list[dict],
    level_mismatches: list[dict],
    route_flags: list[dict],
) -> list[dict]:
    warnings: list[dict] = []

    for item in misplaced:
        suggested = str(item.get("suggested") or "")
        path = str(item.get("path") or "")
        warnings.append(wiki_warnings.make_warning(
            path=path,
            kind="misplaced",
            source="lint_placement",
            anchor=suggested,
            message=(
                f"Placement keywords suggest `{path}` belongs in `{suggested}` "
                f"instead of `{item.get('current', '?')}`"
            ),
            heal_strategy="placement",
            data={
                "current": item.get("current"),
                "suggested": suggested,
                "current_hits": item.get("current_hits", []),
                "suggested_hits": item.get("suggested_hits", []),
                "route_confidence": item.get("route_confidence", ""),
                "route_reason": item.get("route_reason", ""),
                "preview": item.get("preview", ""),
            },
        ))

    for item in exclusions:
        path = str(item.get("path") or "")
        reason = str(item.get("reason") or "exclusion")
        matched = str(item.get("match") or "")
        warnings.append(wiki_warnings.make_warning(
            path=path,
            kind="exclusion_hit",
            source="lint_placement",
            anchor=f"{reason}:{matched}",
            message=f"Exclusion pattern hit in `{path}`: {reason}",
            severity="error",
            heal_strategy="redact_or_ack",
            data={
                "match": matched,
                "reason": reason,
                "line_num": item.get("line_num", 0),
                "line": item.get("line", ""),
            },
        ))

    for item in level_mismatches:
        path = str(item.get("path") or "")
        declared = str(item.get("declared") or "")
        expected = str(item.get("expected") or "")
        warnings.append(wiki_warnings.make_warning(
            path=path,
            kind="level_mismatch",
            source="lint_placement",
            anchor=f"{declared}->{expected}",
            message=(
                f"Frontmatter level `{declared}` disagrees with directory tier "
                f"`{expected}`"
            ),
            heal_strategy="placement",
            data={
                "declared": declared,
                "expected": expected,
                "route_confidence": item.get("route_confidence", ""),
                "route_reason": item.get("route_reason", ""),
            },
        ))

    for item in route_flags:
        path = str(item.get("path") or "")
        issue = _route_flag_issue(item)
        kind = issue.replace("-", "_").replace(":", "_")
        warnings.append(wiki_warnings.make_warning(
            path=path,
            kind=kind,
            source="lint_placement",
            anchor=str(item.get("route_reason") or item.get("route_confidence") or issue),
            message=f"Route review flag for `{path}`: {issue}",
            heal_strategy="placement",
            data={
                "issue": issue,
                "current": item.get("current", ""),
                "route_confidence": item.get("route_confidence", ""),
                "route_reason": item.get("route_reason", ""),
            },
        ))

    return warnings


def append_log_summary(flags_misplaced: int, flags_excl: int, flags_level: int, flags_route: int, log_path: Path) -> None:
    if not log_path.exists():
        return
    today = datetime.now().strftime("%Y-%m-%d")
    total = flags_misplaced + flags_excl + flags_level + flags_route
    summary = (
        f"\n**Placement lint ({today}):** "
        f"{total} flags "
        f"({flags_misplaced} misplaced, {flags_excl} exclusion, "
        f"{flags_level} level-mismatch, {flags_route} route-review). "
        "See wiki/placement-lint.md\n"
    )
    # Avoid duplicate appends when the cron runs twice in a day.
    existing = log_path.read_text(encoding="utf-8")
    if f"Placement lint ({today})" in existing:
        return
    log_path.write_text(existing + summary, encoding="utf-8")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def _frontmatter_lines(content: str) -> list[str]:
    """Return top-of-file YAML frontmatter lines only."""
    lines = content.splitlines()
    first_content = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first_content is None or lines[first_content].strip() != "---":
        return []

    out: list[str] = []
    for line in lines[first_content + 1:]:
        if line.strip() == "---":
            return out
        out.append(line)
    return []


def _extract_restricted_sources(content: str) -> list[str]:
    """Extract restricted teams/* paths from YAML sources: frontmatter array."""
    restricted_paths: list[str] = []
    in_sources = False
    for line in _frontmatter_lines(content):
        stripped = line.strip()
        if stripped.startswith("sources:"):
            in_sources = True
            continue
        if in_sources:
            if stripped.startswith("- "):
                val = stripped[2:].strip().strip('"').strip("'")
                if val.startswith("teams/") and _access.is_restricted_tier(
                    _access.tier_for_path(val, KB_ROOT)
                ):
                    restricted_paths.append(val)
            elif not stripped.startswith("-"):
                in_sources = False
    return restricted_paths


def _extract_frontmatter_fields(content: str) -> dict[str, str]:
    """Return simple scalar YAML frontmatter fields."""
    fields: dict[str, str] = {}
    for line in _frontmatter_lines(content):
        stripped = line.strip()
        m = re.match(r"([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.+)$", stripped)
        if not m:
            continue
        key = m.group(1).strip()
        value = m.group(2).strip().strip('"').strip("'")
        fields[key] = value
    return fields


def _extract_level_frontmatter(content: str) -> str | None:
    """Return the value of a `level:` key in the YAML frontmatter, or None."""
    return _extract_frontmatter_fields(content).get("level", "").lower() or None


def _level_for_path(rel_path: str) -> str:
    return _access.tier_for_path(rel_path, KB_ROOT)


# Privileged counsel is only a placement concern when it relates to
# Etherfuse-private matters (fundraising, M&A, personnel) — NOT when it
# relates to product/instrument/market-entry legal opinions.
_PRIVILEGED_COUNSEL_RE = re.compile(
    r"\b(attorney[- ]client|privileged (?:communication|memo|tax|legal|advice)|tax memo)\b",
    re.IGNORECASE,
)
_PRIVILEGED_COUNSEL_EXEMPT_PATH_PREFIXES = (
    "teams/cfo/legal/",
    "teams/cfo/compliance/",
    "teams/cfo/wiki/legal/",
    "teams/cfo/wiki/compliance/",
)
_PRIVILEGED_FUNDRAISING_CONTEXT_RE = re.compile(
    r"\b(fundraising|cap table|valuation|term sheet|series [abc]|investor side letter|"
    r"acquisition offer|company sale|merger agreement|buyout|personnel|firing|severance|"
    r"employee compensation|salary)\b",
    re.IGNORECASE,
)
_PRIVATE_FINANCE_RE = re.compile(
    r"\b(cash runway|runway in months|burn rate|cash position|valuation cap|"
    r"series [abc] term sheet|safe investor|investor side letter|private financial model|"
    r"cap table|fundraising terms|private valuation|private treasury balance[s]?)\b",
    re.IGNORECASE,
)
_COMPANY_SALE_RE = re.compile(
    r"\b(m&a|merger agreement|acquisition offer|acquire the company|"
    r"acquiring the company|company sale|sale of the company|buyout|"
    r"private strategic alternative[s]?)\b",
    re.IGNORECASE,
)
_PERSONNEL_RE = re.compile(
    r"\b(salary|employee compensation|individual compensation|performance review|"
    r"termination of employment|firing|severance|negative employee information)\b",
    re.IGNORECASE,
)
_FIRST_PARTY_CONTEXT_RE = re.compile(
    r"\b(etherfuse|our company|we|our|founder|co-founder|ceo|board|dave(?: taylor)?|aj(?: taylor)?)\b",
    re.IGNORECASE,
)


def _frontmatter_has_etherfuse_context(frontmatter: dict[str, str]) -> bool:
    for key in ("company", "organization", "entity", "title"):
        if "etherfuse" in (frontmatter.get(key) or "").lower():
            return True
    return False


def _etherfuse_private_context(rel_path: str, frontmatter: dict[str, str], line: str) -> bool:
    """Return whether a sensitive term is specifically about Etherfuse-private data."""
    line_lower = line.lower()
    if "etherfuse" in line_lower or _frontmatter_has_etherfuse_context(frontmatter):
        return True
    if not _FIRST_PARTY_CONTEXT_RE.search(line):
        return False
    return rel_path.startswith((
        "teams/ceo/",
        "teams/cfo/",
        "wiki/entities/people/",
        "wiki/entities/companies/etherfuse",
    ))


def _is_public_safe_private_finance_match(line: str, matched: str) -> bool:
    """Filter private-finance terms that are explicitly non-private in context."""
    if "cap table" not in matched.lower():
        return False
    if re.search(r"\b(no|not|without)\b[^.\n]{0,80}\bcap table\b", line, re.IGNORECASE):
        return True
    if re.search(
        r"\b(register of shareholders|stock ledger|"
        r"evidencing the current ownership structure)\b",
        line,
        re.IGNORECASE,
    ):
        return True
    return False


def _body_without_frontmatter(content: str) -> str:
    lines = content.splitlines()
    first_content = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first_content is None or lines[first_content].strip() != "---":
        return content
    for i in range(first_content + 1, len(lines)):
        if lines[i].strip() == "---":
            return "\n".join(lines[i + 1:])
    return content


def _sensitivity_review_hit(content: str, rel_path: str) -> tuple[str, str, int, str] | None:
    frontmatter = _extract_frontmatter_fields(content)
    content = _body_without_frontmatter(content)
    for i, line in enumerate(content.splitlines(), start=1):
        privileged = _PRIVILEGED_COUNSEL_RE.search(line)
        if privileged:
            # Product/market legal counsel is allowed (general-tier).
            # Only flag if: (a) not in an exempt product-legal path, AND
            # (b) the line also references fundraising/M&A/personnel context,
            # OR the path is outside all CFO legal paths (non-product context).
            path_is_product_legal = rel_path.startswith(_PRIVILEGED_COUNSEL_EXEMPT_PATH_PREFIXES)
            if path_is_product_legal:
                # Only flag if fundraising/M&A/personnel context is present
                if not _PRIVILEGED_FUNDRAISING_CONTEXT_RE.search(line):
                    continue
            return "privileged-counsel", privileged.group(0), i, line.strip()[:200]

        if not _etherfuse_private_context(rel_path, frontmatter, line):
            continue

        for reason, rx in (
            ("company-sale", _COMPANY_SALE_RE),
            ("private-finance", _PRIVATE_FINANCE_RE),
            ("personnel", _PERSONNEL_RE),
        ):
            match = rx.search(line)
            if match:
                if reason == "private-finance" and _is_public_safe_private_finance_match(
                    line, match.group(0)
                ):
                    continue
                return reason, match.group(0), i, line.strip()[:200]
    return None


# Files that define lint/exclusion rules should not be linted themselves
_LINT_SKIP_NAMES = {
    "readme.md",
    "exclude.md", "exclusions.md",
    "citation-lint.md", "placement-lint.md", "placement-heal.md",
    "placement-lint-ignore.md",
}
_WIKI_SKIP_NAMES = _LINT_SKIP_NAMES | {"index.md", "log.md", "lint-report.md", "schema.md"}
# Pure-noise dirs are never even opened. Every other deny-listed dir
# (skills/, lib/, synthesis/, templates/, ...) IS opened so the
# shadowed-source tripwire in main() can flag real content hiding there.
# Must stay a subset of the canonical deny-list in lib/sources.py.
_LINT_SKIP_DIRS = {"logs", "node_modules", "__pycache__",
                   ".git", ".claude", ".agents", ".github"}
# Infrastructure directories that are never routable content — skipped before
# the shadowed-source tripwire so they don't false-positive on provenance frontmatter.
_INFRA_SKIP_DIRS = _LINT_SKIP_DIRS | {"config", "scripts", "docs"}
assert _LINT_SKIP_DIRS <= set(_sources.EXCLUDED_DIR_SEGMENTS)


def _is_root_wiki(rel_path: str) -> bool:
    return rel_path == "wiki" or rel_path.startswith("wiki/")


def _is_wiki_page(rel_path: str) -> bool:
    if _is_root_wiki(rel_path):
        return True
    parts = rel_path.split("/")
    return len(parts) >= 3 and parts[0] == "teams" and parts[2] == "wiki"


def _included_by_target(rel_path: str, target: str) -> bool:
    if target == "wiki":
        return _is_wiki_page(rel_path)
    if target == "both":
        return _is_wiki_page(rel_path) or not _is_generated(rel_path)
    return not _is_generated(rel_path)


def _skip_names_for(rel_path: str) -> set[str]:
    return _WIKI_SKIP_NAMES if _is_wiki_page(rel_path) else _LINT_SKIP_NAMES


def collect_team_files(team: str) -> list[tuple[str, Path]]:
    """Collect all .md files under teams/<team>/ for scoped lint."""
    team_root = KB_ROOT / "teams" / team
    if not team_root.is_dir():
        print(f"[lint_placement] teams/{team}/ not found", file=sys.stderr)
        return []
    out = []
    for p in team_root.rglob("*.md"):
        if ".git" in p.parts:
            continue
        if p.name.lower() in _LINT_SKIP_NAMES:
            continue
        if any(d in _LINT_SKIP_DIRS for d in p.relative_to(team_root).parts):
            continue
        rel = str(p.relative_to(KB_ROOT))
        out.append((rel, p))
    return sorted(out, key=lambda x: x[0])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true",
                        help="Scan every .md file (not just last 24h).")
    parser.add_argument("--target", choices=["raw", "wiki", "both"], default="raw",
                        help="What to scan: raw source files, wiki pages, or both.")
    parser.add_argument("--team", default=None,
                        help="Scope lint to a single team's files (e.g. --team cfo).")
    parser.add_argument("--since", default="24 hours ago",
                        help="Git log --since value (default: 24 hours ago).")
    args = parser.parse_args()

    if not ROUTING_FILE.exists():
        print(f"[lint_placement] {ROUTING_FILE.relative_to(KB_ROOT)} missing — "
              "run build_routing_table.py first", file=sys.stderr)
        return 1

    rows = parse_routing_table(ROUTING_FILE.read_text(encoding="utf-8"))
    if not rows:
        print("[lint_placement] routing table has no parseable rows", file=sys.stderr)
        return 1

    exclusion_rules = parse_exclusions(
        EXCLUSIONS_FILE.read_text(encoding="utf-8") if EXCLUSIONS_FILE.exists() else ""
    )
    ignore = parse_ignore_list(
        IGNORE_FILE.read_text(encoding="utf-8") if IGNORE_FILE.exists() else ""
    )

    if args.team:
        files = collect_team_files(args.team)
    else:
        files = collect_files(full_scan=args.full, target=args.target, since=args.since)

    misplaced: list[dict] = []
    exclusions: list[dict] = []
    level_mismatches: list[dict] = []
    route_flags: list[dict] = []

    for rel, abs_path in files:
        try:
            raw = abs_path.read_bytes()[:MAX_CONTENT_BYTES]
            content = raw.decode("utf-8", errors="replace")
        except Exception:
            continue
        content_lower = content.lower()
        frontmatter = _extract_frontmatter_fields(content)
        route_confidence = (frontmatter.get("route_confidence") or "").lower()
        route_reason = frontmatter.get("route_reason") or ""

        # --- Shadowed-source tripwire ----------------------------------------
        # A raw-space file that is NOT in the compile source space (lib/sources.py
        # deny-list) silently never reaches the wiki. If it carries provenance
        # frontmatter it's real content hiding in a denied dir (skills/, lib/,
        # templates/, ...) — flag it. Either way, denied paths get no other
        # lint checks (they are not routable content).
        if not _is_root_wiki(rel) and not _sources.is_source_path(rel):
            has_provenance = frontmatter.get("source") or frontmatter.get("source_trust")
            reason = "shadowed-by-deny-list"
            if (
                has_provenance
                and not _is_intentional_compile_excluded_output(rel, frontmatter)
                and not is_acked(ignore, rel, reason)
            ):
                route_flags.append({
                    "path": rel,
                    "current": str(Path(rel).parent),
                    "route_confidence": "shadowed",
                    "route_reason": "has provenance frontmatter but is excluded "
                                    "from compile sources (lib/sources.py deny-list)",
                })
            continue

        # --- Route confidence check -----------------------------------------
        # Low-confidence ingest still writes the artifact. Lint turns those
        # writes into a review queue rather than blocking ingest/compile.
        if route_confidence == "low":
            reason = "route-confidence:low"
            if not is_acked(ignore, rel, reason):
                route_flags.append({
                    "path": rel,
                    "current": str(Path(rel).parent),
                    "route_confidence": route_confidence,
                    "route_reason": route_reason,
                })

        # --- Level mismatch check -------------------------------------------
        # If the file has `level:` frontmatter, it must match the directory's
        # inferred access tier. This catches cases where an ingester wrote an
        # executive-classified artifact into a general-tier directory (or
        # vice versa). Server.js enforces tier by directory at runtime, but
        # the mismatch indicates a routing bug we want to surface.
        declared_level = (frontmatter.get("level") or "").lower() or None
        expected_level = _level_for_path(rel)
        if declared_level and declared_level != expected_level:
            reason = f"level-mismatch:{declared_level}-in-{expected_level}"
            if not is_acked(ignore, rel, reason):
                level_mismatches.append({
                    "path": rel,
                    "declared": declared_level,
                    "expected": expected_level,
                    "route_confidence": route_confidence,
                    "route_reason": route_reason,
                })

        # --- Sensitivity review check ---------------------------------------
        # General-tier legal/compliance is allowed, but strong private signals
        # should not silently become generally visible.
        if not _access.is_restricted_tier(expected_level):
            hit = _sensitivity_review_hit(content, rel)
            if hit:
                reason_name, matched, line_num, line_text = hit
                reason = f"sensitivity-review:{reason_name}"
                if not is_acked(ignore, rel, reason):
                    route_flags.append({
                        "path": rel,
                        "current": str(Path(rel).parent),
                        "route_confidence": "sensitivity-review",
                        "route_reason": (
                            f"{reason}; matched `{matched}` on line {line_num}: "
                            f"{line_text}"
                        ),
                    })

        # --- Placement check -------------------------------------------------
        current = longest_prefix_match(rel, rows)
        if current:
            current_score, current_hits = score_content(content_lower, current["keywords"])
            best_row = current
            best_score, best_hits = current_score, current_hits
            for row in rows:
                if row["directory"] == current["directory"]:
                    continue
                score, hits = score_content(content_lower, row["keywords"])
                if score > best_score:
                    best_score, best_hits, best_row = score, hits, row

            best_distinct = len(best_hits)
            current_distinct = len(current_hits)
            if (best_row["directory"] != current["directory"]
                and best_distinct >= MIN_DISTINCT_KEYWORDS
                and best_distinct >= current_distinct + MIN_KEYWORD_DELTA
                and best_score >= SCORE_RATIO * max(current_score, 0.01)
                and not is_acked(ignore, rel, f"misplaced:{best_row['directory']}")):
                preview_line = next(
                    (l for l in content.splitlines()
                     if any(kw in l.lower() for kw, _ in best_hits)),
                    "",
                )
                misplaced.append({
                    "path": rel,
                    "current": current["directory"],
                    "current_hits": current_hits,
                    "suggested": best_row["directory"],
                    "suggested_hits": best_hits,
                    "route_confidence": route_confidence,
                    "route_reason": route_reason,
                    "preview": preview_line.strip()[:160].rstrip(),
                })

        # --- Restricted source leakage check ---------------------------------
        # Hard rule: a public wiki/ file must never list restricted teams/*
        # paths in sources: frontmatter. This catches cases where keyword
        # scoring is too lenient or the file wasn't in the scan window.
        if rel.startswith("wiki/"):
            restricted_sources = _extract_restricted_sources(content)
            if restricted_sources:
                reason = f"restricted-source-leakage:{','.join(restricted_sources[:3])}"
                if not is_acked(ignore, rel, reason):
                    misplaced.append({
                        "path": rel,
                        "current": "wiki/",
                        "current_hits": [],
                        "suggested": "restricted team wiki/",
                        "suggested_hits": [(s, 1) for s in restricted_sources[:3]],
                        "preview": "Restricted source leakage: sources: frontmatter references "
                                   + ", ".join(restricted_sources[:3]),
                    })

        # --- Exclusion check -------------------------------------------------
        for rule in exclusion_rules:
            match = rule["regex"].search(content)
            if not match:
                continue
            matched = match.group(0)
            if is_acked(ignore, rel, matched):
                continue
            # Find the line for display context
            line_num, line_text = 0, ""
            for i, line in enumerate(content.splitlines(), start=1):
                if rule["regex"].search(line):
                    line_num, line_text = i, line.strip()[:200]
                    break
            exclusions.append({
                "path": rel,
                "match": matched,
                "reason": rule["reason"],
                "line_num": line_num,
                "line": line_text,
            })

    window = f"team:{args.team}" if args.team else (
        f"{args.target}:full scan" if args.full else f"{args.target}:{args.since}"
    )
    generated_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    report = render_report(misplaced, exclusions, level_mismatches, route_flags, len(files), window, generated_iso)

    LINT_OUT.parent.mkdir(parents=True, exist_ok=True)
    LINT_OUT.write_text(report, encoding="utf-8")
    wiki_warnings.replace_source_warnings(
        "lint_placement",
        warnings_from_findings(misplaced, exclusions, level_mismatches, route_flags),
        scope_paths={rel for rel, _ in files},
    )
    print(f"[lint_placement] wrote {LINT_OUT.relative_to(KB_ROOT)} — "
          f"{len(misplaced)} misplaced, {len(exclusions)} exclusion, "
          f"{len(level_mismatches)} level-mismatch, {len(route_flags)} route-review "
          f"(scanned {len(files)})")

    append_log_summary(len(misplaced), len(exclusions), len(level_mismatches), len(route_flags), WIKI_LOG)
    return 0


if __name__ == "__main__":
    sys.exit(main())
