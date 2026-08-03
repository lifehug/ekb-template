#!/usr/bin/env python3
"""EKB Wiki Compile — reads ingested raw sources, compiles wiki pages.

Four modes over ONE source space (lib/sources.py); tier boundary = repo
boundary (private-repo sources compile only into that team's wiki tree):

    delta   (default, nightly) new/changed sources of EVERY tier, capped at
            --delta-cap oldest-first, through every propagation pass:
            companies/people/concepts/markets (general) + finance (cfo) +
            executive (ceo). No archive sweeps, no theses.
    focus   directed maintenance pass over one existing compiled page, or a
            capped legal/compliance domain batch, using the same relevant-source
            slice and accept-only-if-better judge as walk.
    walk    budgeted maintenance tick: score existing pages (staleness ×
            importance × flags + ε-random), maintain the top --walk-cap
            through the accept-only-if-better judge. Covers general + private
            wiki trees present on this machine. Iterative; converges over nights.
    full    rare unfiltered rebuild: all passes + archive sweeps + thesis
            re-reasoning. Synthesis is NOT here — scripts/synthesize.py is
            its own pipeline stage.

Every mode has a hard dollar stop (--budget-usd, default $10) — work-item
caps are the planner, the budget is the circuit breaker.

Usage:
    python3 scripts/wiki_compile.py                       # delta (nightly)
    python3 scripts/wiki_compile.py focus canton-network  # directed page pass
    python3 scripts/wiki_compile.py walk                  # maintenance tick
    python3 scripts/wiki_compile.py full --budget-usd 30
    python3 scripts/wiki_compile.py --dry-run             # no writes
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

try:
    from compile_state import Ledger, sha256_text
except ImportError:
    Ledger = None
    from hashlib import sha256 as _sha256
    def sha256_text(text: str) -> str:
        return _sha256(text.encode("utf-8", errors="replace")).hexdigest()

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
WIKI_DIR = KB_ROOT / "wiki"
WIKI_LOG = WIKI_DIR / "log.md"
WIKI_INDEX = WIKI_DIR / "index.md"

ENTITIES_DIR = WIKI_DIR / "entities"
COMPANIES_DIR = ENTITIES_DIR / "companies"
PEOPLE_DIR = ENTITIES_DIR / "people"
CONCEPTS_DIR = WIKI_DIR / "concepts"
MARKETS_DIR = WIKI_DIR / "markets"
THESES_DIR = WIKI_DIR / "theses"

CFO_DIR = KB_ROOT / "teams" / "cfo"
CFO_WIKI_DIR = CFO_DIR / "wiki"
CFO_LEGAL_WIKI_DIR = CFO_WIKI_DIR / "legal"
CFO_COMPLIANCE_WIKI_DIR = CFO_WIKI_DIR / "compliance"

CEO_DIR = KB_ROOT / "teams" / "ceo"
CEO_WIKI_DIR = CEO_DIR / "wiki"

# Steering docs loaded into the synthesis prompt
CONFIG_DIR = KB_ROOT / "config"
MISSION_DOC = CONFIG_DIR / "MISSION.md"      # how the KB synthesizes
COMPANY_DOC = CONFIG_DIR / "COMPANY.md"      # what Etherfuse is trying to achieve
COMPILE_MEMORY_DOC = CONFIG_DIR / "compile-memory.md"  # distilled lessons from feedback

# Synthesis output lives in the private teams/ai repo (executive access only),
# never in the general wiki/. Its own index + log keep titles out of the general tier.
AI_DIR = KB_ROOT / "teams" / "ai"
SYNTHESIS_DIR = AI_DIR / "synthesis"
SYNTHESIS_INDEX = SYNTHESIS_DIR / "index.md"
SYNTHESIS_LOG = SYNTHESIS_DIR / "log.md"

# Router lives next to this script
sys.path.insert(0, str(SCRIPT_DIR))
# lib/ package (lib.sources is the canonical source-space definition)
sys.path.insert(0, str(KB_ROOT))
from lib import access  # noqa: E402
import wiki_warnings  # noqa: E402
from lib.sources import iter_source_files  # noqa: E402
# Plus bd/scripts for Linear/Fireflies helpers
BD_SCRIPTS = Path.home() / ".openclaw" / "workspace" / "bd" / "scripts"
if BD_SCRIPTS.exists():
    sys.path.insert(0, str(BD_SCRIPTS))

import compile_llm  # noqa: E402
import compile_judge  # noqa: E402
import compile_candidate_repair  # noqa: E402
import page_trust  # noqa: E402
import capsule  # noqa: E402
from compile_llm import BudgetExceeded  # noqa: E402

# Slug→page map for trust propagation, built once per run (paths are stable).
_TRUST_SLUG_MAP = None


def _stamp_page_trust(new_text: str) -> str:
    """Stamp trust_level/trust_rationale frontmatter on a page about to be written.

    Runs after the judge accepts so the trust metadata never influences the
    accept-only-if-better comparison. Synthesis pages with no direct sources
    inherit the trust of their [[linked]] pages from disk.
    """
    global _TRUST_SLUG_MAP
    if _TRUST_SLUG_MAP is None:
        _TRUST_SLUG_MAP = page_trust.build_slug_map(KB_ROOT)
    try:
        return page_trust.stamp_trust(new_text, KB_ROOT, _TRUST_SLUG_MAP)[0]
    except Exception as exc:  # never let trust stamping block a compile write
        log(f"    [trust] stamp skipped: {exc}")
        return new_text

# Every LLM call in this script goes through compile_llm.chat with this meter.
# main() replaces it with a budget-capped one; the unlimited default keeps
# library-style imports (synthesize.py reuses our helpers) working.
METER = compile_llm.CostMeter(budget_usd=None, label="compile")


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)



# ---------------------------------------------------------------------------
# Raw source collection
# ---------------------------------------------------------------------------
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
FM_FIELD_RE = re.compile(r"^(\w+):\s*(.+)$", re.MULTILINE)

# Private repos that require their own .git to be present
_CFO_GIT = KB_ROOT / "teams" / "cfo" / ".git"
_CEO_GIT = KB_ROOT / "teams" / "ceo" / ".git"

# Source directories are NOT enumerated here. lib/sources.py is the single
# source of truth: everything under shared/ and teams/<t>/ minus its deny-lists,
# with private nested repos included only when cloned on this machine.


def _parse_frontmatter(text: str) -> dict:
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}
    fields = {}
    for fm in FM_FIELD_RE.finditer(m.group(1)):
        fields[fm.group(1).strip()] = fm.group(2).strip().strip('"').strip("'")
    return fields


def collect_raw_sources(compile_input_only: bool = False) -> list[dict]:
    """Collect all raw source .md files (per lib/sources.py).

    Reads every file every run — no since-cutoff. The LLM determines what
    to add or update on wiki pages based on the full corpus.

    Private nested repos (teams/cfo, teams/ceo, teams/ai) are included only
    when cloned on this machine. Never reads wiki/ (compiled output).

    The entry dict shape is a hash contract with the compile ledger: do not
    add, remove, or reorder fields — that re-hashes every source and turns
    the next delta into a full recompile.

    compile_input_only: when True (compile passes this), skip files that are
    not worth compiling — `source_trust: opinion` (never surfaces on the wiki
    anyway; extraction already drops it) and any file tagged
    `compile_policy: index_only`/`no_compile`. These stay on disk for QMD and
    remain visible to synthesize (which collects with the default False), but
    no longer pad the delta queue / delta-cap or get hashed-and-marked. The
    skip reads frontmatter only — the entry dict shape is unchanged, so no
    re-hash of the files that DO compile.
    """
    results = []
    skipped = 0
    for p in iter_source_files(KB_ROOT):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue

        fm = _parse_frontmatter(text)
        if compile_input_only and (
            fm.get("source_trust") == "opinion"
            or fm.get("compile_policy", "") in ("index_only", "no_compile")
        ):
            skipped += 1
            continue
        # Build the canonical source entry + hash via the shared builder so an
        # ingest-generated capsule keys on the SAME sha256 (the hash contract
        # lives once, in capsule.source_entry).
        results.append(capsule.source_entry(str(p.relative_to(KB_ROOT)), text))

    if compile_input_only and skipped:
        log(f"  Raw sources: {len(results)} files collected "
            f"({skipped} skipped — opinion / compile_policy:index_only)")
    else:
        log(f"  Raw sources: {len(results)} files collected")
    return results


def _path_team(path_str: str):
    parts = str(path_str).replace("\\", "/").split("/")
    return parts[1] if len(parts) > 1 and parts[0] == "teams" else None


def _split_sources_by_tier(sources: list[dict]) -> tuple[list[dict], dict]:
    """Tier boundary = declared path tier.

    General-tier sources feed the general wiki/. Restricted-tier sources compile
    only into that team's own tree and must NEVER feed general pages. Local repo
    presence decides whether the source was collected, not what tier it is.
    """
    general: list[dict] = []
    private: dict = {}
    for s in sources:
        path = s.get("path", "")
        team = _path_team(path)
        tier = access.tier_for_path(path, KB_ROOT)
        if team and access.is_restricted_tier(tier):
            if (access.team_requires_private_repo(team, KB_ROOT)
                    and not access.team_has_nested_repo(team, KB_ROOT)):
                raise RuntimeError(
                    f"restricted source {path} is visible without teams/{team}/ "
                    "as a nested private repo; refusing to compile it as general"
                )
            private.setdefault(team, []).append(s)
        else:
            general.append(s)
    return general, private


def _source_bucket(path_str: str) -> str:
    """Human-scale source bucket for logs.

    Avoid per-file keys: `shared/partners/foo.md` should roll up to
    `shared/partners`, and private repo sources should roll up by team/domain.
    """
    parts = Path(path_str).parts
    if not parts:
        return "unknown"
    if parts[0] == "shared":
        return "/".join(parts[:2]) if len(parts) >= 2 else "shared"
    if parts[0] == "teams" and len(parts) >= 2:
        team = parts[1]
        if team == "cfo" and len(parts) >= 3:
            return "/".join(parts[:3])
        return f"teams/{team}"
    return parts[0]


def _count_by_source_bucket(sources: list[dict]) -> dict:
    counts: dict = {}
    for s in sources:
        key = _source_bucket(s.get("path", ""))
        counts[key] = counts.get(key, 0) + 1
    return counts


def _format_source_counts(counts: dict, limit: int = 10) -> str:
    if not counts:
        return "none"
    items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    shown = items[:limit]
    parts = [f"{k}={v}" for k, v in shown]
    if len(items) > limit:
        remaining = sum(v for _, v in items[limit:])
        parts.append(f"other={remaining}")
    return " · ".join(parts)


def _format_source_selection(summary: dict) -> str:
    selected = summary.get("selected", 0)
    total = summary.get("total", 0)
    deferred = summary.get("deferred", 0)
    buckets = summary.get("buckets", {})

    line = f"{selected} selected out of {total} total"
    if deferred:
        line += f"; {deferred} deferred"
    bucket_str = _format_source_counts(buckets)
    if bucket_str != "none":
        line += f" ({bucket_str})"
    return line


def _empty_extraction() -> dict:
    return {"companies": [], "people": [], "concepts": [], "markets": [], "contradictions": []}


def _dedupe_key(item: dict, fallback: str) -> str:
    return str(item.get("slug") or item.get("name") or item.get("entity") or fallback)


def _merge_entity_item(existing: dict, incoming: dict) -> dict:
    for key, value in incoming.items():
        if value in (None, "", [], {}):
            continue
        if key not in existing or existing.get(key) in (None, "", [], {}):
            existing[key] = value
            continue
        if isinstance(existing.get(key), list) and isinstance(value, list):
            seen = {json.dumps(v, sort_keys=True, default=str) for v in existing[key]}
            for item in value:
                marker = json.dumps(item, sort_keys=True, default=str)
                if marker not in seen:
                    existing[key].append(item)
                    seen.add(marker)
    return existing


def _merge_extractions(parts: list[dict]) -> dict:
    merged = _empty_extraction()
    by_key: dict[str, dict[str, dict]] = {k: {} for k in ("companies", "people", "concepts", "markets")}
    contradiction_seen: set[str] = set()

    for data in parts:
        for key in ("companies", "people", "concepts", "markets"):
            for item in data.get(key, []) or []:
                if not isinstance(item, dict):
                    continue
                dedupe_key = _dedupe_key(item, json.dumps(item, sort_keys=True))
                if dedupe_key in by_key[key]:
                    _merge_entity_item(by_key[key][dedupe_key], item)
                    continue
                by_key[key][dedupe_key] = dict(item)

        for item in data.get("contradictions", []) or []:
            if not isinstance(item, dict):
                continue
            marker = json.dumps(item, sort_keys=True, default=str)
            if marker in contradiction_seen:
                continue
            contradiction_seen.add(marker)
            merged["contradictions"].append(item)

    for key, items in by_key.items():
        merged[key] = list(items.values())
    return merged


def _chunk_source_for_payload(source: dict, max_chars: int) -> list[dict]:
    """Split a single oversized source into stable content chunks.

    Chunks keep the original path so downstream citations point to a real file.
    """
    content = source.get("content") or ""
    base = {k: v for k, v in source.items() if k != "content"}
    fixed_len = len(json.dumps({**base, "content": ""}, default=str))
    if len(json.dumps(source, default=str)) <= max_chars:
        return [source]

    original_path = source.get("path", "")
    chunk_size = min(60000, max(10000, (max_chars - fixed_len - 1000) // 2))
    while chunk_size > 1000:
        probe = dict(base)
        probe["path"] = original_path
        probe["source_ref"] = source.get("source_ref") or original_path
        probe["chunk"] = "1/?"
        probe["content"] = content[:chunk_size]
        if len(json.dumps(probe, default=str)) <= max_chars:
            break
        chunk_size = max(1000, chunk_size // 2)

    chunks = []
    total = (len(content) + chunk_size - 1) // chunk_size
    pos = 0
    idx = 1
    while pos < len(content):
        chunk = dict(base)
        chunk["path"] = original_path
        chunk["source_ref"] = source.get("source_ref") or original_path
        chunk["chunk"] = f"{idx}/{total}"
        chunk["content"] = content[pos:pos + chunk_size]
        chunks.append(chunk)
        pos += len(chunk["content"])
        idx += 1
    return chunks


def _batch_sources_for_json(sources: list[dict], max_chars: int) -> list[list[dict]]:
    batches, cur, cur_len = [], [], 0
    expanded = []
    for source in sources:
        expanded.extend(_chunk_source_for_payload(source, max_chars))

    for source in expanded:
        item_len = len(json.dumps(source, default=str))
        if cur and cur_len + item_len > max_chars:
            batches.append(cur)
            cur, cur_len = [], 0
        cur.append(source)
        cur_len += item_len
    if cur:
        batches.append(cur)
    return batches


def _clean_json_response(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n", "", text)
        text = re.sub(r"\n```\s*$", "", text)
    return text


def _split_extraction_batch(batch: list[dict]) -> tuple[list[dict], list[dict]] | None:
    if len(batch) > 1:
        mid = len(batch) // 2
        return batch[:mid], batch[mid:]
    if not batch:
        return None
    source = batch[0]
    content = source.get("content") or ""
    if len(content) < 2000:
        return None
    mid = len(content) // 2
    left = dict(source)
    right = dict(source)
    left["source_ref"] = source.get("source_ref") or source.get("path", "")
    right["source_ref"] = source.get("source_ref") or source.get("path", "")
    left["chunk"] = f"{source.get('chunk', 'whole')} retry-a"
    right["chunk"] = f"{source.get('chunk', 'whole')} retry-b"
    left["content"] = content[:mid]
    right["content"] = content[mid:]
    return [left], [right]


# ---------------------------------------------------------------------------
# Entity extraction via model
# ---------------------------------------------------------------------------
EXTRACTION_SYSTEM = """You extract structured knowledge from raw KB source files for a wiki.

TIER GUARD (critical): you are extracting for GENERAL-tier wiki pages visible to every teammate. You should only be shown general-tier sources. `teams/cfo/legal/` and `teams/cfo/compliance/` may be general when they contain public-safe regulatory/compliance knowledge. If any source path is under `teams/ceo/`, `teams/ai/`, or private CFO areas outside opened legal/compliance, skip that source entirely — Etherfuse-private finance, executive-private strategy, personnel, compensation, acquisition/company-sale, Etherfuse fundraising/cap-table counsel, and Etherfuse M&A/company-sale legal strategy must never surface on general pages. Legal counsel about Etherfuse products, token instruments, market-entry regulatory frameworks, and partner matters IS allowed and may be cited as fact.

Each source file has a source_trust field. Apply these rules BEFORE extracting:
- "opinion"       → SKIP entirely. Do not extract anything from this file.
- "reported"      → Extract, but tag every item you extract with "trust": "reported".
- "corroborated"  → Extract, tag with "trust": "corroborated".
- "authoritative" → Extract, tag with "trust": "authoritative".
Files with no source_trust should be treated as "reported".

Return ONLY a JSON object matching this shape (no prose, no markdown fences):
{
  "companies": [
    {
      "name": "Canonical company name",
      "slug": "slug-form-of-name",
      "one_liner": "What they do and why they matter to Etherfuse (<= 25 words)",
      "new_facts": [{"fact": "decision or commitment", "trust": "authoritative|corroborated|reported", "source_ref": "path or id"}],
      "new_contacts": [{"name":"","role":"","email":""}],
      "interactions": [
        {
          "date": "YYYY-MM-DD",
          "source_ref": "path or id",
          "trust": "authoritative|corroborated|reported",
          "summary": "2-4 sentence summary of the meaningful content"
        }
      ],
      "deal_status": "optional — stage, offer, blockers",
      "markets": ["mexico","korea",...],
      "concepts": ["custody","regulatory",...]
    }
  ],
  "people": [{"name":"","slug":"","role":"","company_slug":"","notes":"","trust":""}],
  "concepts": [{"slug":"","name":"","notes":"","trust":""}],
  "markets": [{"slug":"","name":"","notes":"","trust":""}],
  "contradictions": [{"entity":"","description":""}]
}

Rules:
- Only include DEFINITIVE content (decisions, facts, commitments, requirements). No meeting filler, small talk, speculation.
- Business contact info only — never personal.
- Slugs: lowercase, hyphen-separated, no punctuation.
- Dates in YYYY-MM-DD.
- Empty arrays/objects are fine. Do not invent entities.
- If no meaningful new content, return {"companies":[],"people":[],"concepts":[],"markets":[],"contradictions":[]}."""


def extract_entities(sources: list[dict]) -> dict:
    """Call the extraction model to extract structured entities from raw source files."""
    client, model = compile_llm.resolve("extraction")
    if client is None:
        log("  Extraction: no extraction model available")
        return _empty_extraction()

    # opinion sources are filtered here before the LLM ever sees them
    filtered = [s for s in sources if s.get("source_trust") != "opinion"]
    batches = _batch_sources_for_json(filtered, 60000)
    extracted = []
    log(f"  Extraction: {len(filtered)} sources in {len(batches)} batches")

    def extract_batch(batch: list[dict], label: str, depth: int = 0) -> list[dict]:
        user_payload = (
            "Extract entities from the following raw KB source files. Return JSON only.\n\n"
            + json.dumps(batch, default=str)
        )
        try:
            # 16k on extraction: 36+ Linear issues + Attio + Gmail can easily produce
            # 8-10k tokens of structured JSON; we were seeing truncation at 6000.
            text = compile_llm.chat(
                "extraction", EXTRACTION_SYSTEM, user_payload,
                meter=METER, max_tokens=16000, temperature=0.2,
                cache_system=True,
            )
        except BudgetExceeded:
            raise  # never fall into batch-split retries on budget exhaustion
        except Exception as e:
            log(f"  Extraction batch {label}: model call failed ({model}): {e}")
            split = _split_extraction_batch(batch)
            if split and depth < 8:
                left, right = split
                return (
                    extract_batch(left, f"{label}a", depth + 1)
                    + extract_batch(right, f"{label}b", depth + 1)
                )
            log(f"  Extraction batch {label}: giving up after failed retries")
            return []

        text = _clean_json_response(text)

        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            log(f"  Extraction batch {label}: JSON parse failed: {e}")
            log(f"  Raw output head: {text[:500]}")
            split = _split_extraction_batch(batch)
            if split and depth < 8:
                left, right = split
                log(f"  Extraction batch {label}: retrying as {label}a/{label}b")
                return (
                    extract_batch(left, f"{label}a", depth + 1)
                    + extract_batch(right, f"{label}b", depth + 1)
                )
            log(f"  Extraction batch {label}: giving up after failed retries")
            return []

        # Normalize
        for k in ["companies", "people", "concepts", "markets", "contradictions"]:
            data.setdefault(k, [])
        log(f"  Extraction batch {label}: "
            f"{len(data.get('companies', []))} companies, "
            f"{len(data.get('people', []))} people, "
            f"{len(data.get('concepts', []))} concepts, "
            f"{len(data.get('markets', []))} markets")
        return [data]

    for i, batch in enumerate(batches):
        extracted.extend(extract_batch(batch, f"{i + 1}/{len(batches)}"))

    if not extracted:
        return _empty_extraction()
    return _merge_extractions(extracted)


# ---------------------------------------------------------------------------
# Wiki page maintenance
# ---------------------------------------------------------------------------
def _slugify(s: str) -> str:
    s = (s or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


# Company entity-alias collapsing — mirrors _COUNTRY_ALIASES for markets. One
# company referenced under several names (or combined names) otherwise fragments
# into multiple pages. Map every known variant slug to the canonical slug so the
# compiler keeps the entity on one page. Keep explicit (no fuzzy matching) so it
# never collapses two genuinely different companies.
_COMPANY_ALIASES = {
    # B Money / BMoni / BKey / BeKey / Be Money — one relationship (BMoni + b-key)
    "bmoni": "b-money", "bkey": "b-money", "b-key": "b-money", "bekey": "b-money",
    "be-money": "b-money", "bemoney": "b-money", "bmoney": "b-money",
    "bmoni-bkey": "b-money", "bkey-bmoni": "b-money", "bekey-bmoni": "b-money",
    "bekey-be-money": "b-money", "bemoney-bekey": "b-money", "be-money-bekey": "b-money",
}


def _canonical_company_slug(slug: str) -> str:
    """Collapse known company-name variants onto one canonical slug."""
    s = (slug or "").strip().lower()
    return _COMPANY_ALIASES.get(s, s)


def _rel_page_path(page_path: Path) -> str:
    return str(page_path.relative_to(KB_ROOT)).replace("\\", "/")


# Non-file source_ref patterns that the LLM may use as inline citations.
# Must be kept in sync with compile_judge._CITATION_RE and heal._ANY_SOURCE_ID_RE.
_FIREFLIES_ID_RE = re.compile(r"^01K[A-Z0-9]{20,30}$")
_NOTION_ID_RE_COMPILE = re.compile(r"^[0-9a-f]{16}$")
_COLON_PATH_RE = re.compile(r"^[a-z0-9][\w-]*:[0-9]{4}-[0-9]{2}-[0-9]{2}")
_LINEAR_ID_RE_COMPILE = re.compile(r"^(?:SALES|LEA|LEAD|COM\d{2,3}|FIN|ENG|OPS|MKT)-[0-9]+$")


def _is_non_file_source_ref(s: str) -> bool:
    """True when s is a valid non-file source ref (session ID, Notion ID,
    colon-path Telegram/meeting ref, or Linear ticket ID) that the LLM
    is allowed to cite."""
    s = s.strip()
    return bool(
        _FIREFLIES_ID_RE.match(s)
        or _NOTION_ID_RE_COMPILE.match(s)
        or _COLON_PATH_RE.match(s)
        or _LINEAR_ID_RE_COMPILE.match(s)
    )


# ---------------------------------------------------------------------------
# Pre-compile source_ref resolution
# ---------------------------------------------------------------------------

_SOURCE_REF_INDEX: dict[str, str] | None = None


def _get_source_ref_index() -> dict[str, str]:
    """Lazy-load the source_ref index from heal.py logic.
    Scans teams/ and shared/ for source_ref frontmatter, returns
    {source_ref_value: rel_source_path}.  Cached per process."""
    global _SOURCE_REF_INDEX
    if _SOURCE_REF_INDEX is not None:
        return _SOURCE_REF_INDEX
    import re as _re
    index: dict[str, str] = {}
    fm_re = _re.compile(r"^source_ref:\s*[\"']?(.+?)[\"']?\s*$", _re.MULTILINE)
    _any_id = _re.compile(
        r"\b("
        r"01K[A-Z0-9]{20,30}"
        r"|[0-9a-f]{16}"
        r"|[a-z0-9][\w-]*:[0-9]{4}-[0-9]{2}-[0-9]{2}[\w-]*"
        r"|(?:SALES|LEA|LEAD|COM\d{2,3}|FIN|ENG|OPS|MKT)-[0-9]+"
        r")\b"
    )
    _colon = _re.compile(r"^[a-z0-9][\w-]*:[0-9]{4}-[0-9]{2}-[0-9]{2}")
    for scan_dir in (KB_ROOT / "teams", KB_ROOT / "shared"):
        if not scan_dir.is_dir():
            continue
        for md_file in scan_dir.rglob("*.md"):
            try:
                hdr = md_file.read_text(encoding="utf-8", errors="ignore")[:800]
                for m in fm_re.finditer(hdr):
                    ref_val = m.group(1).strip()
                    rel = md_file.relative_to(KB_ROOT).as_posix()
                    for sid in _any_id.findall(ref_val):
                        if sid not in index:
                            index[sid] = rel
                    if _colon.match(ref_val) and ref_val not in index:
                        index[ref_val] = rel
            except Exception:
                pass
    _SOURCE_REF_INDEX = index
    return index


def _build_source_ref_resolution_table(obj) -> dict[str, str]:
    """Walk a source object (dict/list/str) and find any non-file source_ref
    values that cannot be directly cited as .md paths.  For each, look up the
    real backing file in the index.  Returns {phantom_ref: real_file_path}.

    Used to inject a resolution hint into the merge prompt so the LLM cites
    real file paths rather than raw IDs, preventing phantom citations from
    ever reaching the pending stage."""
    index = _get_source_ref_index()
    found: dict[str, str] = {}

    def walk(v):
        if isinstance(v, str):
            s = v.strip()
            if _is_non_file_source_ref(s) and s in index:
                found[s] = index[s]
        elif isinstance(v, dict):
            if "source_ref" in v and isinstance(v["source_ref"], str):
                ref = v["source_ref"].strip()
                if ref and _is_non_file_source_ref(ref) and ref in index:
                    found[ref] = index[ref]
            for item in v.values():
                walk(item)
        elif isinstance(v, list):
            for item in v:
                walk(item)

    walk(obj)
    return found


def _source_ref_resolution_prompt(table: dict[str, str]) -> str:
    """Format a resolution table as a prompt injection block."""
    if not table:
        return ""
    lines = ["SOURCE REF ALIASES (use the file path, not the raw ID, for inline citations):"]
    for ref, path in sorted(table.items()):
        lines.append(f"  {ref}  →  [{path}]")
    return "\n".join(lines)


def _source_paths_from_obj(value) -> list[str]:
    """Best-effort extraction of source paths AND source_ref identifiers from
    LLM extraction objects.  Returns both .md file paths and non-file source
    refs (Fireflies IDs, Notion IDs, colon-path Telegram/meeting refs) so the
    compile judge can validate all citation forms against the allowed list."""
    found: set[str] = set()

    def walk(v):
        if isinstance(v, str):
            p = v.strip()
            if p.endswith(".md") and (p.startswith("shared/") or p.startswith("teams/") or p.startswith("wiki/")):
                found.add(p)
            elif _is_non_file_source_ref(p):
                found.add(p)
        elif isinstance(v, dict):
            # Also capture source_ref values directly from capsule-style dicts
            if "source_ref" in v and isinstance(v["source_ref"], str):
                ref = v["source_ref"].strip()
                if ref:
                    found.add(ref)
            for item in v.values():
                walk(item)
        elif isinstance(v, list):
            for item in v:
                walk(item)

    walk(value)
    return sorted(found)


def _source_paths_from_json(payload: str) -> list[str] | None:
    try:
        return _source_paths_from_obj(json.loads(payload)) if payload else []
    except (TypeError, json.JSONDecodeError):
        return None


def gated_write_page(
    page_path: Path,
    new_text: str,
    page_type: str,
    *,
    dry_run: bool,
    ledger=None,
    merge_source_paths: list[str] | None = None,
    label: str | None = None,
) -> str:
    """Write a compiled page only when the judge gate accepts it.

    Existing-page rewrites pass through the full accept-only-if-better judge.
    Brand-new pages still run deterministic prechecks but skip the comparison
    model because there is no prior page to compare against.
    """
    rel = _rel_page_path(page_path)
    title = label or rel
    existing = page_path.read_text() if page_path.exists() else ""

    if new_text.strip() == existing.strip():
        return "unchanged"

    repair = compile_candidate_repair.repair_compile_candidate(
        existing,
        new_text,
        rel,
        merge_source_paths=merge_source_paths,
        kb_root=KB_ROOT,
    )
    if repair.actions:
        log(f"    {title}: compile repaired candidate — {', '.join(repair.actions[:5])}")
    new_text = repair.text

    if new_text.strip() == existing.strip():
        return "unchanged"

    if repair.escalate_reason:
        reason = f"compile repair precheck: {repair.escalate_reason}"
        if dry_run:
            log(f"    [dry-run] {title}: would hold for review ({reason})")
            return "escalate"
        pending = KB_ROOT / "state" / "pending" / rel
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(_stamp_page_trust(new_text))
        if ledger is not None:
            ledger.mark_page_attempted(rel)
            ledger.add_flag(rel, f"judge_escalated:{reason}")
        wiki_warnings.record_judge_escalation(reason, rel, kb_root=KB_ROOT)
        log(f"    {title}: held for review — {reason}")
        return "escalate"

    verdict, reason = compile_judge.judge(
        existing,
        new_text,
        page_type,
        meter=METER,
        dry_run=dry_run,
        merge_source_paths=merge_source_paths,
    )

    if dry_run:
        log(f"    [dry-run] {title}: would write (judge: {verdict})")
        return verdict

    # Stamp trust after the judge decides, so trust metadata never affects the
    # accept-only-if-better comparison. Applies to both the live and pending write.
    new_text = _stamp_page_trust(new_text)

    if verdict == "accept":
        page_path.parent.mkdir(parents=True, exist_ok=True)
        page_path.write_text(new_text)
        if ledger is not None:
            ledger.mark_page_maintained(rel)
            ledger.clear_flags(rel, prefix="judge_")
            # Record PRECISE source→page edges: only the raw sources that actually
            # fed THIS page (not the run-wide blanket). Powers a clean
            # sources_feeding() reverse index for synth/walk neighborhoods.
            for sp in (merge_source_paths or []):
                if sp.startswith(("shared/", "teams/")):
                    ledger.add_fed_edge(sp, rel)
        wiki_warnings.resolve_judge_escalation(
            rel, resolution="accepted by compile judge", kb_root=KB_ROOT)
        return "accept"

    if ledger is not None:
        ledger.mark_page_attempted(rel)

    if verdict == "escalate":
        pending = KB_ROOT / "state" / "pending" / rel
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(new_text)
        if ledger is not None:
            ledger.add_flag(rel, f"judge_escalated:{reason}")
        wiki_warnings.record_judge_escalation(reason, rel, kb_root=KB_ROOT)
        log(f"    {title}: judge escalated — {reason}")
    else:
        log(f"    {title}: judge rejected — {reason}")
    return verdict


def _gate_counts(stats: dict) -> str:
    return f", rejected: {len(stats.get('rejected', []))}, escalated: {len(stats.get('escalated', []))}"


COMPANY_MERGE_SYSTEM = """You are maintaining a wiki page for a single company.

Given the EXISTING page (may be empty) and NEW FACTS from recent activity, return the updated markdown for the page.

TRUST GATING — apply before writing any fact to the page:
- trust "authoritative" → state as fact with inline citation: "They custody assets at Fireblocks [shared/partners/...]"
- trust "corroborated" + at least one other corroborated/authoritative source agrees → state as fact with citations
- trust "corroborated" alone (no corroboration) → attributed quote: "Per the Mar 12 call, they indicated..."
- trust "reported" alone → attributed quote only: "Per the Apr 15 call, Christos said..." — NEVER a stated fact
- trust "opinion" → never surfaces on the page (should have been filtered at extraction, but skip if present)

Structure rules (these are HARD boundaries — a human reads this page; stay inside them, but you have full freedom in how you write the content within each section):
- Preserve existing content unless clearly superseded. Never silently overwrite.
- The page MUST contain these sections, in this order: # {Name}, ## Overview, ## Our Contacts, ## Interaction Timeline, ## Deal Status, ## Strategic Context, ## Open Questions, ## Related Pages. Never drop a section — if you have nothing for one, keep the header and leave a short placeholder.
- Our Contacts, the Strategic Context (how they relate to us and our company), inline citations/references, and Related Pages are REQUIRED, not optional — they are the core of why this page exists.
- Interaction Timeline: reverse chronological. Each entry: `### YYYY-MM-DD — Source` then bullets. Prepend new entries; never edit or reorder old ones.
- Our Contacts: a markdown table with columns | Name | Role | Email | Notes |. Merge new contacts, dedupe by email.
- Overview: keep to 2-3 paragraphs. Update only if new information materially changes what the company is or why we care.
- Deal Status: replace with the latest understanding.
- One-line summary goes immediately after the H1 as a `>` quote.
- Add [[wiki-links]] where other entities are mentioned.
- Related Pages: a bullet list of [[wiki-links]] with a short reason each (concepts, other companies, markets).
- Flag contradictions with `> ⚠️ Contradiction: ...` rather than overwriting.

FRONTMATTER — PRESERVE, DO NOT ERODE:
- If the EXISTING page has a frontmatter block, carry EVERY field through verbatim. Update only `last_updated`, `sources`, and `sources_count`. Never remove or blank these fields when present: type, title, created, status, tags, linear_lead_id, pipeline_stage, related.
- Always ensure `type: company` is set.
- `pipeline_stage` reflects the company's Linear stage and is set elsewhere (ingest) — do NOT invent, guess, or change it. If it is absent, leave it absent (a company not on Linear correctly has no stage).
- For a BRAND-NEW page (existing is empty), emit the full frontmatter contract; include `pipeline_stage` only if it is given in NEW FACTS, otherwise omit it:
  ---
  title: "{Company Name}"
  type: company
  created: YYYY-MM-DD
  last_updated: YYYY-MM-DD
  status: active
  tags: []
  linear_lead_id: ""
  related: []
  sources:
    - "path/to/source-file.md"
  sources_count: N
  ---

CITATION RULE: Every factual claim must have an inline citation in square brackets, e.g. [shared/partners/foo.md].
The Overview and Strategic Context sections MUST have citations. Use [source needed] if unknown.

Return ONLY the full updated markdown — no commentary, no fences."""


def merge_company_page(company: dict, today: str) -> tuple[str, bool]:
    """Return (merged_markdown, changed). Uses merge role."""
    slug = _canonical_company_slug(company.get("slug") or _slugify(company.get("name", "")))
    if not slug:
        return "", False
    page_path = COMPANIES_DIR / f"{slug}.md"
    existing = page_path.read_text() if page_path.exists() else ""

    # Pre-compile: resolve phantom source_refs to real file paths so the LLM
    # cites real files rather than raw IDs (Fireflies, Notion, Linear, Telegram).
    resolution_table = _build_source_ref_resolution_table(company)
    resolution_hint = _source_ref_resolution_prompt(resolution_table)

    prompt = (
        f"TODAY: {today}\n\n"
        + (f"{resolution_hint}\n\n" if resolution_hint else "")
        + f"EXISTING PAGE ({page_path.name}):\n"
        f"```markdown\n{existing}\n```\n\n"
        f"NEW FACTS (JSON):\n{json.dumps(company, indent=2)}\n\n"
        "Return the full updated markdown for this page."
    )

    try:
        text = compile_llm.chat(
            "merge", COMPANY_MERGE_SYSTEM, prompt,
            meter=METER, max_tokens=4000, temperature=0.2,
            cache_system=True,
        ).strip()
    except BudgetExceeded:
        raise
    except Exception as e:
        log(f"    merge {slug}: model error: {e}")
        return "", False
    if not text:
        return "", False

    changed = text.strip() != existing.strip()
    return text, changed


def write_company_pages(entities: dict, today: str, dry_run: bool, ledger=None) -> dict:
    """Walk extracted companies, merge + write each page. Returns stats."""
    COMPANIES_DIR.mkdir(parents=True, exist_ok=True)
    stats = {"created": [], "updated": [], "skipped": [], "rejected": [], "escalated": []}
    for company in entities.get("companies", []):
        name = company.get("name") or ""
        slug = _canonical_company_slug(company.get("slug") or _slugify(name))
        if not slug:
            continue
        page_path = COMPANIES_DIR / f"{slug}.md"
        existed = page_path.exists()

        merged, changed = merge_company_page(company, today)
        if not merged:
            stats["skipped"].append(slug)
            continue
        if not changed and existed:
            stats["skipped"].append(slug)
            continue

        # Include resolved real file paths alongside raw source_refs so the
        # judge accepts citations in either form.
        _company_src_paths = _source_paths_from_obj(company)
        _company_resolution = _build_source_ref_resolution_table(company)
        _company_src_paths = sorted(
            set(_company_src_paths) | set(_company_resolution.values())
        )
        verdict = gated_write_page(
            page_path,
            merged,
            "company",
            dry_run=dry_run,
            ledger=ledger,
            merge_source_paths=_company_src_paths,
            label=f"company {slug}",
        )
        if verdict == "accept":
            (stats["updated"] if existed else stats["created"]).append(slug)
        elif verdict == "escalate":
            stats["escalated"].append(slug)
        elif verdict == "reject":
            stats["rejected"].append(slug)
        else:
            stats["skipped"].append(slug)

    return stats


# ---------------------------------------------------------------------------
# People pages. People are extracted alongside companies but only
# carry thin fields (name, role, company, notes), so pages are built from a
# deterministic template — no LLM merge. Updates are non-destructive: existing
# pages keep their content and only gain new note bullets + a fresh last_updated.
# ---------------------------------------------------------------------------
def _render_person_page(person: dict, today: str) -> str:
    name = (person.get("name") or "").strip()
    role = (person.get("role") or "").strip()
    company = (person.get("company_slug") or "").strip()
    notes = person.get("notes") or []

    if role and company:
        summary = f"{role} — [[{company}]]"
        role_company = f"{role} — [[{company}]]"
    elif company:
        summary = role_company = f"[[{company}]]"
    elif role:
        summary = role_company = role
    else:
        summary = role_company = "External contact"

    rel = "\n".join(f"- {n}" for n in notes) if notes else "_No notes yet._"
    related = f"- [[{company}]]" if company else "_None yet._"

    return (
        "---\n"
        f'title: "{name}"\n'
        "type: person\n"
        f"created: {today}\n"
        f"last_updated: {today}\n"
        f'role: "{role}"\n'
        f'company: "{company}"\n'
        "tags: []\n"
        "sources: []\n"
        "---\n\n"
        f"# {name}\n\n"
        f"> {summary}\n\n"
        "## Role / Company\n\n"
        f"{role_company}\n\n"
        "## Relationship Context\n\n"
        f"{rel}\n\n"
        "## Interaction Timeline\n\n"
        "_No entries yet._\n\n"
        "## Open Questions\n\n"
        "_None yet._\n\n"
        "## Related Pages\n\n"
        f"{related}\n"
    )


def _refresh_person_page(existing: str, person: dict, today: str) -> tuple[str, bool]:
    """Non-destructive update: dedup-append new notes under Relationship Context
    and bump last_updated. Returns (content, changed)."""
    text = existing
    new_notes = [n for n in (person.get("notes") or []) if n and n not in text]
    if not new_notes:
        return text, False

    bullets = "\n".join(f"- {n}" for n in new_notes)
    m = re.search(r"(## Relationship Context\n\n)(.*?)(\n## )", text, re.DOTALL)
    if not m:
        return text, False

    body = m.group(2).strip()
    body = bullets if body in ("", "_No notes yet._") else f"{body}\n{bullets}"
    text = text[:m.start()] + m.group(1) + body + "\n" + m.group(3) + text[m.end():]
    text, _ = re.subn(r"(?m)^last_updated:.*$", f"last_updated: {today}", text, count=1)
    return text, True


def write_people_pages(entities: dict, today: str, dry_run: bool) -> dict:
    """Walk extracted people, write one deterministic page per person. No LLM."""
    PEOPLE_DIR.mkdir(parents=True, exist_ok=True)
    stats = {"created": [], "updated": [], "skipped": []}

    # Dedupe/merge by slug across all source batches.
    merged = {}
    for p in entities.get("people", []):
        if (p.get("trust") or "").lower() == "opinion":
            continue  # trust gating: opinion never surfaces on the wiki
        slug = p.get("slug") or _slugify(p.get("name", ""))
        if not slug:
            continue
        acc = merged.setdefault(slug, {"name": "", "role": "", "company_slug": "", "notes": []})
        acc["name"] = acc["name"] or (p.get("name") or "")
        acc["role"] = acc["role"] or (p.get("role") or "")
        acc["company_slug"] = acc["company_slug"] or (p.get("company_slug") or "")
        note = (p.get("notes") or "").strip()
        if note and note not in acc["notes"]:
            acc["notes"].append(note)

    for slug, person in merged.items():
        page_path = PEOPLE_DIR / f"{slug}.md"
        existed = page_path.exists()
        if existed:
            content, changed = _refresh_person_page(page_path.read_text(), person, today)
            if not changed:
                stats["skipped"].append(slug)
                continue
        else:
            content = _render_person_page(person, today)

        if dry_run:
            log(f"    [dry-run] would {'update' if existed else 'create'} {page_path.name}")
            (stats["updated"] if existed else stats["created"]).append(slug)
            continue

        page_path.write_text(content)
        (stats["updated"] if existed else stats["created"]).append(slug)

    return stats


# ---------------------------------------------------------------------------
# Maintained pages: Concepts + Theses.
# Concepts are AI-curated domains of knowledge; theses are human-seeded standing
# questions the AI continually re-answers. Both share one principle: the wiki
# exists to find the truth, not to preserve anyone's prior opinion — so when new
# evidence weakens or contradicts a page, the engine surfaces that rather than
# silently keeping (or silently rewriting) it. No page is ever frozen.
# ---------------------------------------------------------------------------
CONCEPT_MERGE_SYSTEM = """You are maintaining a wiki page for a single CONCEPT — a domain of knowledge or framing relevant to Etherfuse (e.g. custody models, corporate treasury, a strategic worldview).

Given the EXISTING page (may be empty) and NEW MATERIAL extracted from recent sources, return the updated markdown for the page.

TRUTH-SEEKING (this is the whole point of the page):
- The page exists to hold our best, current understanding — not to preserve a prior take. If new material weakens, complicates, or contradicts what the page currently says, REVISE the claim. Never silently keep a stale claim. Do NOT add `> ⚠️ Update`/`> ⚠️ Evidence update` change-log callouts to the page body — the per-page record of what changed belongs in the compile log (`wiki/log.md`), not on the page. You MAY still add a `> ⚠️ Trust note: …` caveat when a claim rests on a single reported/uncorroborated source, or a `> ⚠️ Contradiction: …` flag for an unresolved conflict.
- Improve substance: sharpen the definition, add corroborated points, retire claims the evidence no longer supports.

TRUST GATING — apply before writing any fact:
- "authoritative" → state as fact with inline citation, e.g. [shared/partners/foo.md]
- "corroborated" + another source agrees → state as fact with citations
- "corroborated" alone → attributed ("Per the Mar 12 call, …")
- "reported" alone → attributed quote only — NEVER a stated fact
- "opinion" → never surfaces

Structure (HARD boundaries — a human reads this; full freedom within each section):
- Sections, in order: # {Name}, a one-line `>` definition, ## Why It Matters for Etherfuse, ## Key Points, ## Open Questions, ## Related Pages. Keep every header even if a section is thin.
- ## Related Pages: bullet list of [[wiki-links]] with a short reason each.
- Add [[wiki-links]] where other entities are mentioned. Every factual claim carries an inline [citation]; the definition and Why-It-Matters MUST have citations (use [source needed] if unknown).

FRONTMATTER — PRESERVE, DO NOT ERODE:
- Carry EVERY existing frontmatter field through verbatim. Update only `last_updated`, `sources`, `sources_count`. Never remove or blank: type, title, created, status, tags, related, maintain, origin.
- Always ensure `type: concept`.
- `maintain: true` means a human pinned this concept (never to be removed); keep it. `origin` records who created the page; keep it.
- If the existing page is `status: archived` but the NEW MATERIAL now genuinely supports it again, set `status: active` and note the revival.
- For a BRAND-NEW page (existing empty), emit the full frontmatter and set `origin: ai`, `status: active` (do NOT set `maintain` — only humans pin):
  ---
  title: "{Concept Name}"
  type: concept
  origin: ai
  status: active
  created: YYYY-MM-DD
  last_updated: YYYY-MM-DD
  tags: []
  related: []
  sources:
    - "path/to/source-file.md"
  sources_count: N
  ---

Return ONLY the full updated markdown — no commentary, no fences."""


def merge_concept_page(concept: dict, today: str) -> tuple[str, bool, bool]:
    """Return (markdown, changed, existed). Uses merge role; mirrors merge_company_page."""
    slug = concept.get("slug") or _slugify(concept.get("name", ""))
    if not slug:
        return "", False, False
    page_path = CONCEPTS_DIR / f"{slug}.md"
    existed = page_path.exists()
    existing = page_path.read_text() if existed else ""

    prompt = (
        f"TODAY: {today}\n\n"
        f"EXISTING PAGE ({page_path.name}):\n```markdown\n{existing}\n```\n\n"
        f"NEW MATERIAL (JSON):\n{json.dumps(concept, indent=2)}\n\n"
        "Return the full updated markdown for this page."
    )
    try:
        text = compile_llm.chat(
            "merge", CONCEPT_MERGE_SYSTEM, prompt,
            meter=METER, max_tokens=4000, temperature=0.2,
            cache_system=True,
        ).strip()
    except BudgetExceeded:
        raise
    except Exception as e:
        log(f"    concept {slug}: model error: {e}")
        return "", False, existed
    if not text:
        return "", False, existed
    return text, text.strip() != existing.strip(), existed


def _soft_archive_concept(page_path: Path, today: str) -> bool:
    """Mark an AI-added concept archived (kept on disk, dropped from the index).
    Deterministic frontmatter edit — no model call. Returns True if it archived."""
    text = page_path.read_text()
    m = FRONTMATTER_RE.match(text)
    if not m:
        return False
    fm_block = m.group(1)
    if re.search(r"^status:\s*archived\s*$", fm_block, re.M):
        return False  # already archived — don't re-stamp
    if re.search(r"^status:\s*", fm_block, re.M):
        new_fm = re.sub(r"^status:\s*.*$", "status: archived", fm_block, count=1, flags=re.M)
    else:
        new_fm = fm_block.rstrip() + "\nstatus: archived"
    rest = text[m.end():].lstrip()
    note = (f"> ⚠️ Archived {today}: this AI-added concept is no longer corroborated by current "
            f"sources. Retained for history; hidden from the index.\n\n")
    page_path.write_text(f"---\n{new_fm}\n---\n\n{note}{rest}")
    return True


def write_concept_pages(entities: dict, today: str, dry_run: bool,
                        ledger=None,
                        archive: bool = False) -> dict:
    """Create/update concept pages from extracted concepts; soft-archive unsupported
    AI-added ones (archive=True only on full runs — the sweep needs the complete
    extracted set, a delta slice would mass-archive). Never touches human-pinned
    (maintain:true / origin:human) pages."""
    CONCEPTS_DIR.mkdir(parents=True, exist_ok=True)
    stats = {"created": [], "updated": [], "archived": [], "skipped": [], "rejected": [], "escalated": []}

    extracted = entities.get("concepts", []) or []
    extracted_slugs = set()
    for concept in extracted:
        slug = concept.get("slug") or _slugify(concept.get("name", ""))
        if not slug:
            continue
        extracted_slugs.add(slug)
        page_path = CONCEPTS_DIR / f"{slug}.md"

        merged, changed, existed = merge_concept_page(concept, today)
        if not merged:
            stats["skipped"].append(slug)
            continue
        if not changed and existed:
            stats["skipped"].append(slug)
            continue
        _concept_src_paths = _source_paths_from_obj(concept)
        _concept_resolution = _build_source_ref_resolution_table(concept)
        _concept_src_paths = sorted(
            set(_concept_src_paths) | set(_concept_resolution.values())
        )
        verdict = gated_write_page(
            page_path,
            merged,
            "concept",
            dry_run=dry_run,
            ledger=ledger,
            merge_source_paths=_concept_src_paths,
            label=f"concept {slug}",
        )
        if verdict == "accept":
            (stats["updated"] if existed else stats["created"]).append(slug)
        elif verdict == "escalate":
            stats["escalated"].append(slug)
        elif verdict == "reject":
            stats["rejected"].append(slug)
        else:
            stats["skipped"].append(slug)

    # Soft-archive AI-added concepts no longer surfaced by the corpus (full only).
    if not archive:
        return stats
    for page_path in sorted(CONCEPTS_DIR.glob("*.md")):
        if page_path.name == "index.md":
            continue
        slug = page_path.stem
        if slug in extracted_slugs:
            continue
        fm = _parse_frontmatter(page_path.read_text())
        if (str(fm.get("maintain", "")).lower() == "true"
                or str(fm.get("pin", "")).lower() == "true"
                or fm.get("origin") != "ai"):
            continue  # maintained / pinned / human-authored — never auto-archive
        if str(fm.get("status", "")).lower() == "archived":
            continue
        if dry_run:
            log(f"    [dry-run] would archive AI concept {page_path.name}")
            stats["archived"].append(slug)
            continue
        if _soft_archive_concept(page_path, today):
            stats["archived"].append(slug)

    return stats


# ---------------------------------------------------------------------------
# Open legal/compliance pages — same lifecycle as concepts:
# AI may create and soft-archive pages it created; human-pinned pages
# (`maintain: true`) stay and are improved. Raw teams/cfo/legal and
# teams/cfo/compliance files are inputs/citations only, not Explorer sidebar pages.
# ---------------------------------------------------------------------------
def _kind_for_path(spec: dict, path_str: str):
    """Which of this team-pass spec's kinds a source path belongs to, or None."""
    p = str(path_str).replace("\\", "/")
    for kind, conf in spec["kinds"].items():
        if p.startswith(conf["prefix"]):
            return kind
    return None


FINANCE_TOPIC_EXTRACT_SYSTEM = """You decide which open legal and compliance wiki pages should exist for Etherfuse.

You are shown general-tier raw CFO legal/compliance source files. These raw files are source material only. They must not be sidebar pages. Your job is to choose the durable, human-readable compiled pages that should exist under teams/cfo/wiki/legal/ and teams/cfo/wiki/compliance/.

Return ONLY JSON:
{
  "legal": [
    {
      "slug": "korea-tokenized-bond-regulatory-framework",
      "title": "Korea Tokenized Bond Regulatory Framework",
      "jurisdiction": "Korea",
      "summary": "what this compiled page should answer",
      "source_paths": ["teams/cfo/legal/korea/regulatory-framework.md"]
    }
  ],
  "compliance": [
    {
      "slug": "kyb-onboarding-requirements",
      "title": "KYB Onboarding Requirements",
      "category": "KYB",
      "jurisdiction": "General",
      "summary": "what this compiled page should answer",
      "source_paths": ["teams/cfo/compliance/kyb/foo.md"]
    }
  ]
}

Selection rules:
- Create pages for durable legal frameworks, regulatory interpretations, compliance procedures, AML/PLD/KYB methods, reporting thresholds, and reusable jurisdiction guidance.
- Do not create pages for Etherfuse fundraising/cap-table counsel, Etherfuse M&A/company-sale legal strategy, personnel/HR counsel, private treasury/runway data, or salary/personnel information. Legal opinions about Etherfuse products, token structures, market-entry regulatory frameworks, and partner instruments ARE appropriate wiki content and may be cited as fact.
- Do not create one page per raw file. Cluster related raw files into one compiled topic when useful.
- Prefer jurisdiction-specific legal pages and domain-specific compliance pages.
- Skip thin, duplicate, expired, or one-off operational files unless they support a durable compiled page.
- Use only source_paths that appear in the input.
- Slugs are lowercase hyphenated and stable.
- Keep legal and compliance separate: legal = laws/regulations/counsel/regulatory frameworks; compliance = internal controls, KYB/KYC/AML/PLD/risk/reporting processes."""


def extract_team_topics(spec: dict, sources: list[dict]) -> dict:
    label = spec["label"]
    kinds = list(spec["kinds"].keys())
    empty = {k: [] for k in kinds}

    client, model = compile_llm.resolve("extraction")
    if client is None:
        log(f"  {label.capitalize()} topics: no extraction model available")
        return empty

    team_sources = [
        s for s in sources
        if _kind_for_path(spec, s.get("path", "")) and s.get("source_trust") != "opinion"
    ]
    if not team_sources:
        return empty

    # The team's information.md steers what counts as a durable topic.
    steering = ""
    info_doc = spec.get("steering_doc")
    if info_doc and info_doc.exists():
        steering = (f"TEAM STEERING (what this node captures):\n"
                    f"{info_doc.read_text()[:4000]}\n\n")

    # A team corpus can far exceed one payload, so chunk it and union the
    # topics. A single [:140000] slice silently dropped whole jurisdictions (Mexico,
    # the largest, never reached the model). Batches guarantee every file is considered.
    BATCH_CHARS = 130000
    batches, cur, cur_len = [], [], 0
    for s in team_sources:
        j = len(json.dumps(s, default=str))
        if cur and cur_len + j > BATCH_CHARS:
            batches.append(cur)
            cur, cur_len = [], 0
        cur.append(s)
        cur_len += j
    if cur:
        batches.append(cur)

    merged = {k: {} for k in kinds}
    for i, batch in enumerate(batches):
        payload = json.dumps(batch, default=str)[:140000]
        try:
            text = compile_llm.chat(
                "extraction", spec["topic_system"],
                steering + f"Choose compiled wiki pages from these raw {label} sources:\n\n" + payload,
                meter=METER, max_tokens=12000, temperature=0.2,
                cache_system=True,
            ).strip()
        except BudgetExceeded:
            raise
        except Exception as e:
            log(f"  {label.capitalize()} topics batch {i+1}/{len(batches)}: model error: {e}")
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            log(f"  {label.capitalize()} topics batch {i+1}/{len(batches)}: JSON parse failed: {e}")
            continue
        for kind in kinds:
            for t in data.get(kind, []) or []:
                slug = t.get("slug") or _slugify(t.get("title", ""))
                if not slug:
                    continue
                if slug in merged[kind]:
                    existing = merged[kind][slug].setdefault("source_paths", [])
                    for p in t.get("source_paths", []) or []:
                        if p not in existing:
                            existing.append(p)
                else:
                    merged[kind][slug] = t
        log(f"  {label.capitalize()} topics batch {i+1}/{len(batches)}: "
            + ", ".join(f"{len(merged[k])} {k}" for k in kinds) + " so far")

    return {k: list(merged[k].values()) for k in kinds}


FINANCE_PAGE_MERGE_SYSTEM = """You are maintaining an open legal/compliance compiled wiki page for Etherfuse.

The page is either LEGAL or COMPLIANCE. Raw CFO files are source material only; this compiled page is what humans should read in the Explorer sidebar. The page is general-tier: it may include public-safe regulatory and compliance knowledge, including legal counsel about Etherfuse products, token instruments, and market-entry regulatory frameworks. It must exclude Etherfuse-private finance, Etherfuse fundraising/cap-table counsel, Etherfuse M&A/company-sale legal strategy, personnel/HR counsel, and acquisition/company-sale facts.

TRUST GATING:
- authoritative -> state as fact with inline citation
- corroborated + another source agrees -> state as fact with citations
- corroborated alone -> attributed
- reported alone -> attributed only
- opinion -> never surfaces

STRUCTURE:
- Legal pages: # {Title}, one-line `>` summary, ## Overview, ## Jurisdiction, ## Regulatory Framework, ## Etherfuse Implications, ## Open Questions, ## Related Pages.
- Compliance pages: # {Title}, one-line `>` summary, ## Overview, ## Compliance Domain, ## Requirements / Process, ## Etherfuse Implications, ## Open Questions, ## Related Pages.
- Keep every header. Every factual claim must have an inline citation like [teams/cfo/legal/korea/foo.md].
- Add [[wiki-links]] where useful.
- If new material weakens or changes prior content, revise the claim. Do NOT add `> ⚠️ Update`/`> ⚠️ Evidence update` change-log callouts to the page body (the change record lives in `wiki/log.md`); you MAY still add a `> ⚠️ Trust note: …` caveat for single-source/uncorroborated claims.

FRONTMATTER:
- Preserve every existing frontmatter field. Update only last_updated, sources, sources_count, jurisdiction/category, and status if revival is needed.
- `maintain: true` means a human pinned this page; keep it. `origin` records who created it; keep it.
- If existing is archived but the new material supports it again, set status: active and note the revival.
- For a new page, emit:
  ---
  title: "{Title}"
  type: legal|compliance
  origin: ai
  status: active
  created: YYYY-MM-DD
  last_updated: YYYY-MM-DD
  jurisdiction: "{Jurisdiction or General}"
  category: "{Category or General}"
  tags: []
  related: []
  sources:
    - "teams/cfo/legal/..."
  sources_count: N
  ---

Return ONLY the full updated markdown — no commentary, no fences."""


def merge_team_page(spec: dict, kind: str, topic: dict, source_lookup: dict[str, dict], today: str) -> tuple[str, bool, bool]:
    slug = topic.get("slug") or _slugify(topic.get("title", ""))
    if not slug:
        return "", False, False
    page_path = spec["kinds"][kind]["out_dir"] / f"{slug}.md"
    existed = page_path.exists()
    existing = page_path.read_text() if existed else ""
    # Pinned pages read FULL source bodies; everything else reads capsules.
    full_fidelity = str(_parse_frontmatter(existing).get("pin", "")).lower() == "true"
    selected_sources = []
    for path in topic.get("source_paths", []) or []:
        src = source_lookup.get(path)
        if src and _kind_for_path(spec, path) == kind:
            selected_sources.append(
                render_source(src, full_fidelity=full_fidelity, meter=METER))

    prompt = (
        f"TODAY: {today}\n"
        f"KIND: {kind}\n"
        f"TOPIC JSON:\n{json.dumps(topic, indent=2)}\n\n"
        f"EXISTING PAGE ({page_path.name}):\n```markdown\n{existing}\n```\n\n"
        f"RAW {spec['label'].upper()} SOURCES (path -> content):\n{json.dumps(selected_sources, indent=2, default=str)[:60000]}\n\n"
        "Return the full updated compiled wiki page."
    )
    try:
        text = compile_llm.chat(
            "merge", spec["merge_system"], prompt,
            meter=METER, max_tokens=6000, temperature=0.2,
            cache_system=True,
        ).strip()
    except BudgetExceeded:
        raise
    except Exception as e:
        log(f"    {kind} {slug}: model error: {e}")
        return "", False, existed
    if not text:
        return "", False, existed
    return text, text.strip() != existing.strip(), existed


def _soft_archive_page(page_path: Path, today: str, label: str) -> bool:
    text = page_path.read_text()
    m = FRONTMATTER_RE.match(text)
    if not m:
        return False
    fm_block = m.group(1)
    if re.search(r"^status:\s*archived\s*$", fm_block, re.M):
        return False
    if re.search(r"^status:\s*", fm_block, re.M):
        new_fm = re.sub(r"^status:\s*.*$", "status: archived", fm_block, count=1, flags=re.M)
    else:
        new_fm = fm_block.rstrip() + "\nstatus: archived"
    rest = text[m.end():].lstrip()
    note = (f"> ⚠️ Archived {today}: this AI-added {label} page is no longer "
            f"supported by current source selection. Retained for history; hidden from the index.\n\n")
    page_path.write_text(f"---\n{new_fm}\n---\n\n{note}{rest}")
    return True


EXECUTIVE_TOPIC_EXTRACT_SYSTEM = """You decide which EXECUTIVE-tier wiki pages should exist for Etherfuse.

You are shown raw CEO source files (strategy notes, investor and fundraising material, board matters, org and personnel decisions, high-stakes partnership negotiations). These raw files are source material only. They must not be sidebar pages. Your job is to choose the durable, human-readable compiled pages that should exist under teams/ceo/wiki/.

Return ONLY JSON:
{
  "executive": [
    {
      "slug": "series-b-fundraise",
      "title": "Series B Fundraise",
      "category": "Fundraising",
      "summary": "what this compiled page should answer",
      "source_paths": ["teams/ceo/2026-06-10-series-b-investor-signals.md"]
    }
  ]
}

Selection rules:
- Create pages for durable strategic threads: fundraising rounds, investor relationships, board governance, org design and key personnel policy, M&A or strategic partnership negotiations, company-level positioning decisions.
- Do not create one page per raw file. Cluster related raw files into one compiled topic when useful.
- Skip thin, duplicate, expired, or one-off operational files unless they support a durable compiled page.
- Use only source_paths that appear in the input.
- Slugs are lowercase hyphenated and stable."""


EXECUTIVE_PAGE_MERGE_SYSTEM = """You are maintaining an EXECUTIVE-tier compiled wiki page for Etherfuse. It is visible only to executive-tier readers; raw CEO files are source material only; this compiled page is what the executive should read in the Explorer sidebar.

TRUST GATING:
- authoritative -> state as fact with inline citation
- corroborated + another source agrees -> state as fact with citations
- corroborated alone -> attributed
- reported alone -> attributed only
- opinion -> never surfaces

STRUCTURE:
- # {Title}, one-line `>` summary, ## Overview, ## Current State, ## Key Decisions & Commitments, ## Open Questions, ## Related Pages.
- Keep every header. Every factual claim must have an inline citation like [teams/ceo/2026-06-10-foo.md].
- Add [[wiki-links]] where useful.
- If new material weakens or changes prior content, revise the claim. Do NOT add `> ⚠️ Update`/`> ⚠️ Evidence update` change-log callouts to the page body (the change record lives in `wiki/log.md`); you MAY still add a `> ⚠️ Trust note: …` caveat for single-source/uncorroborated claims.

FRONTMATTER:
- Preserve every existing frontmatter field. Update only last_updated, sources, sources_count, category, and status if revival is needed.
- `maintain: true` means a human pinned this page; keep it. `origin` records who created it; keep it.
- If existing is archived but the new material supports it again, set status: active and note the revival.
- For a new page, emit:
  ---
  title: "{Title}"
  type: executive
  origin: ai
  status: active
  created: YYYY-MM-DD
  last_updated: YYYY-MM-DD
  category: "{Category or General}"
  tags: []
  related: []
  sources:
    - "teams/ceo/..."
  sources_count: N
  ---

Return ONLY the full updated markdown — no commentary, no fences."""


def _team_pass_specs() -> dict:
    """Private-team compile passes: each private nested repo's sources compile
    only into that team's own wiki tree, at that team's tier. teams/ai has no
    pass here — it is written exclusively by the synthesize stage."""
    return {
        "cfo": {
            "label": "finance",
            "guard": _CFO_GIT,
            "steering_doc": CFO_DIR / "information.md",
            "kinds": {
                "legal": {"prefix": "teams/cfo/legal/", "out_dir": CFO_LEGAL_WIKI_DIR},
                "compliance": {"prefix": "teams/cfo/compliance/", "out_dir": CFO_COMPLIANCE_WIKI_DIR},
            },
            "topic_system": FINANCE_TOPIC_EXTRACT_SYSTEM,
            "merge_system": FINANCE_PAGE_MERGE_SYSTEM,
        },
        "ceo": {
            "label": "executive",
            "guard": _CEO_GIT,
            "steering_doc": CEO_DIR / "information.md",
            "kinds": {
                "executive": {"prefix": "teams/ceo/", "out_dir": CEO_WIKI_DIR},
            },
            "topic_system": EXECUTIVE_TOPIC_EXTRACT_SYSTEM,
            "merge_system": EXECUTIVE_PAGE_MERGE_SYSTEM,
        },
    }


def write_team_pages(spec: dict, sources: list[dict], today: str, dry_run: bool,
                     ledger=None,
                     archive: bool = False) -> dict:
    """archive=True only on full runs: the soft-archive sweep compares existing
    pages against the freshly-extracted topic set, which is only complete when
    the whole corpus was extracted. On a delta slice it would mass-archive."""
    label = spec["label"]
    stats = {k: {"created": [], "updated": [], "archived": [], "skipped": [], "rejected": [], "escalated": []}
             for k in spec["kinds"]}
    if not spec["guard"].exists():
        log(f"  {label.capitalize()} pages: private repo absent — skipping")
        return stats

    topics = extract_team_topics(spec, sources)
    source_lookup = {s["path"]: s for s in sources}

    for kind, conf in spec["kinds"].items():
        out_dir = conf["out_dir"]
        if not dry_run:
            out_dir.mkdir(parents=True, exist_ok=True)
        selected_slugs = set()
        for topic in topics.get(kind, []) or []:
            slug = topic.get("slug") or _slugify(topic.get("title", ""))
            if not slug:
                continue
            valid_source_paths = [
                path for path in (topic.get("source_paths", []) or [])
                if source_lookup.get(path) and _kind_for_path(spec, path) == kind
            ]
            if not valid_source_paths:
                stats[kind]["skipped"].append(slug)
                continue
            topic["source_paths"] = valid_source_paths
            selected_slugs.add(slug)
            page_path = out_dir / f"{slug}.md"
            merged, changed, existed = merge_team_page(spec, kind, topic, source_lookup, today)
            if not merged:
                stats[kind]["skipped"].append(slug)
                continue
            if not changed and existed:
                stats[kind]["skipped"].append(slug)
                continue
            verdict = gated_write_page(
                page_path,
                merged,
                kind,
                dry_run=dry_run,
                ledger=ledger,
                merge_source_paths=valid_source_paths,
                label=f"{label} {kind} {slug}",
            )
            if verdict == "accept":
                stats[kind]["updated" if existed else "created"].append(slug)
            elif verdict == "escalate":
                stats[kind]["escalated"].append(slug)
            elif verdict == "reject":
                stats[kind]["rejected"].append(slug)
            else:
                stats[kind]["skipped"].append(slug)

        if not archive or not out_dir.exists():
            continue
        for page_path in sorted(out_dir.glob("*.md")):
            if page_path.name in ("index.md", "log.md"):
                continue
            slug = page_path.stem
            if slug in selected_slugs:
                continue
            fm = _parse_frontmatter(page_path.read_text())
            if (str(fm.get("maintain", "")).lower() == "true"
                    or str(fm.get("pin", "")).lower() == "true"
                    or fm.get("origin") != "ai"):
                continue
            if str(fm.get("status", "")).lower() == "archived":
                continue
            if dry_run:
                log(f"    [dry-run] would archive AI {label} {kind} {page_path.name}")
                stats[kind]["archived"].append(slug)
                continue
            if _soft_archive_page(page_path, today, f"{label} {kind}"):
                stats[kind]["archived"].append(slug)

    return stats


def write_finance_pages(sources: list[dict], today: str, dry_run: bool,
                        ledger=None,
                        archive: bool = False) -> dict:
    return write_team_pages(_team_pass_specs()["cfo"], sources, today, dry_run, ledger, archive)


def write_executive_pages(sources: list[dict], today: str, dry_run: bool,
                          ledger=None,
                          archive: bool = False) -> dict:
    return write_team_pages(_team_pass_specs()["ceo"], sources, today, dry_run, ledger, archive)


# ---------------------------------------------------------------------------
# Theses — human-seeded standing questions, continually
# re-answered. Humans own the list (AI never creates/deletes thesis files);
# the AI improves each one. Theses live in the GENERAL tier, so they are fed a
# strictly general corpus (shared/ + compiled wiki/) — never finance/exec/ai.
# ---------------------------------------------------------------------------
def _is_general_path(path_str: str) -> bool:
    """True only for paths whose configured access tier is general."""
    p = str(path_str).replace("\\", "/")
    return access.tier_for_path(p, KB_ROOT) == "general"


def collect_general_corpus(sources: list[dict]) -> list[dict]:
    """General-tier corpus for theses: general raw sources + compiled general wiki
    pages. Deliberately EXCLUDES private tiers — theses are general-tier pages."""
    corpus = [s for s in sources if _is_general_path(s.get("path", ""))]
    seen = {s["path"] for s in corpus}
    for item in _gather_md(WIKI_DIR):  # wiki/ is general; teams/ai is not under it
        if item["path"] in seen or not _is_general_path(item["path"]):
            continue
        seen.add(item["path"])
        corpus.append(item)
    log(f"  Thesis corpus: {len(corpus)} general-tier documents")
    return corpus


THESIS_IMPROVE_SYSTEM = """You are maintaining a THESIS page — a standing strategic question Etherfuse has committed to continually re-answer (e.g. "Ideal Customer Profile", "Next 5 Markets to Enter", "Top 10 Targets").

Given the EXISTING page, the STEERING docs (mission + company goals), and a general-tier CORPUS, return the improved markdown.

YOUR JOB:
- Re-answer the standing question with the current evidence. Improve our answer; do NOT change or widen the human-framed question itself.
- TRUTH-SEEKING: if the evidence now points to a different answer than the page currently gives, change the answer. The point is to find the truth, not to defend the prior answer. Do NOT add `> ⚠️ Update` change-log callouts explaining what shifted — that record belongs in the compile log (`wiki/log.md`), not on the page. A `> ⚠️ Trust note: …` caveat for a single-source/uncorroborated claim is still fine.
- Be concrete and decision-useful. Rank/prioritize where the question asks for it.

TRUST GATING: authoritative→fact w/ citation; corroborated+agreement→fact; corroborated alone→attributed; reported alone→attributed quote only; opinion→never.

TIER GUARD (critical): this is a GENERAL-tier page. Every inline citation MUST be a configured general-tier path. You are only shown general-tier sources. If a claim cannot be supported by a general-tier source, omit it. Never cite teams/ceo, teams/ai, private CFO finance, Etherfuse fundraising/cap-table counsel, Etherfuse M&A/company-sale legal strategy, personnel/HR counsel, compensation, or Etherfuse acquisition/company-sale sources. Legal opinions about Etherfuse products, token instruments, and markets ARE citable as fact.

STRUCTURE:
- Keep the page's existing section structure and its leading `>` standing-question line. Every factual claim carries an inline [citation].
- CONSUMER FORMAT: if the frontmatter has a `consumed_by` field, a downstream tool parses this page — preserve its exact list structure and headers (e.g. a numbered/ranked top-N list); update only the entries' content and ordering, never the format.

FRONTMATTER — PRESERVE, DO NOT ERODE: carry every existing field through verbatim; update only `last_updated`, `sources`, `sources_count`. Always keep `type: thesis`, `maintain`, `origin`, `consumed_by`, `title`, `created`.

Return ONLY the full updated markdown — no commentary, no fences."""


def improve_thesis_page(page_path: Path, corpus_payload: str, steering: str, today: str) -> tuple[str, bool]:
    """Re-answer one thesis from the general corpus. Uses analysis role (large context)."""
    existing = page_path.read_text()
    prompt = (
        f"TODAY: {today}\n\n{steering}\n\n"
        f"EXISTING THESIS PAGE ({page_path.name}):\n```markdown\n{existing}\n```\n\n"
        f"=== GENERAL-TIER CORPUS (path → content) ===\n{corpus_payload}\n\n"
        "Return the full improved markdown for this thesis page."
    )
    try:
        text = compile_llm.chat(
            "analysis", THESIS_IMPROVE_SYSTEM, prompt,
            meter=METER, max_tokens=6000, temperature=0.2,
            cache_system=True,
        ).strip()
    except BudgetExceeded:
        raise
    except Exception as e:
        log(f"    thesis {page_path.name}: model error: {e}")
        return "", False
    if not text:
        return "", False
    return text, text.strip() != existing.strip()


def write_thesis_pages(sources: list[dict], today: str, dry_run: bool, ledger=None) -> dict:
    """Improve every existing thesis page. Humans own the file list; AI never
    creates or deletes thesis files."""
    stats = {"updated": [], "skipped": [], "rejected": [], "escalated": []}
    if not THESES_DIR.exists():
        return stats
    pages = [p for p in sorted(THESES_DIR.glob("*.md")) if p.name not in ("index.md", "log.md")]
    if not pages:
        return stats

    corpus = collect_general_corpus(sources)
    steering = _load_steering()
    # Build the corpus payload per fidelity, lazily — a pinned thesis reads full
    # bodies; the rest read capsules. Most runs only ever build one variant.
    payload_cache: dict[bool, str] = {}

    def _payload(full_fidelity: bool) -> str:
        if full_fidelity not in payload_cache:
            rendered = [render_source(d, full_fidelity=full_fidelity, meter=METER)
                        for d in corpus]
            payload_cache[full_fidelity] = json.dumps(rendered, default=str)[:120000]
        return payload_cache[full_fidelity]

    for page_path in pages:
        page_fm = _parse_frontmatter(page_path.read_text())
        corpus_payload = _payload(str(page_fm.get("pin", "")).lower() == "true")
        improved, changed = improve_thesis_page(page_path, corpus_payload, steering, today)
        if not improved or not changed:
            stats["skipped"].append(page_path.stem)
            continue
        verdict = gated_write_page(
            page_path,
            improved,
            "thesis",
            dry_run=dry_run,
            ledger=ledger,
            merge_source_paths=_source_paths_from_json(corpus_payload),
            label=f"thesis {page_path.stem}",
        )
        if verdict == "accept":
            stats["updated"].append(page_path.stem)
        elif verdict == "escalate":
            stats["escalated"].append(page_path.stem)
        elif verdict == "reject":
            stats["rejected"].append(page_path.stem)
        else:
            stats["skipped"].append(page_path.stem)
    return stats


# ---------------------------------------------------------------------------
# Markets — one page per country. AI-curated like concepts:
# a country page is auto-created once the corpus shows real signal (insight
# accumulates even pre-launch / pre-token), and every existing market is enriched
# as new information arrives. Live/pipeline markets are human-pinned. Markets are
# NOT auto-archived — country insight only accumulates. Markets draw on the
# configured general-tier corpus, including public-safe CFO legal/compliance
# path overrides, but never private CFO/CEO/AI content.
# ---------------------------------------------------------------------------
def collect_market_corpus(sources: list[dict]) -> list[dict]:
    """General corpus plus compiled root wiki pages."""
    corpus = [s for s in sources if _is_general_path(s.get("path", ""))]
    seen = {s["path"] for s in corpus}
    for item in _gather_md(WIKI_DIR):
        if item["path"] in seen or not _is_general_path(item["path"]):
            continue
        seen.add(item["path"])
        corpus.append(item)
    log(f"  Market corpus: {len(corpus)} general-tier documents")
    return corpus


def render_source(source_dict: dict, *, full_fidelity: bool, meter) -> dict:
    """Compile-input representation of one corpus doc.

    Pinned pages (``full_fidelity=True``) get the doc unchanged — full body,
    ZERO LLM. Otherwise a RAW SOURCE is rendered as a compact evidence capsule
    (drops the body for ~200-800 tokens of load-bearing evidence + a
    deterministic atom list). Already-compiled wiki pages, and any dict without
    the raw-source shape (no ``sha256``/``source_trust``), are left whole — they
    are condensed output, not raw sources. Every returned dict keeps ``path``
    and ``source_trust`` so allowed-path parsing and trust gating still work.
    """
    if full_fidelity:
        return source_dict
    p = str(source_dict.get("path", "")).replace("\\", "/")
    if (p.startswith("wiki/") or "/wiki/" in p
            or not source_dict.get("sha256") or not source_dict.get("source_trust")):
        return source_dict
    return capsule.render_capsule(capsule.capsule(source_dict, meter))


def _render_capped(hits: list[dict], cap: int, *, full_fidelity: bool, meter) -> str:
    """Render selected sources to a JSON payload bounded by ``cap`` chars.

    Renders most-relevant-first and STOPS once the next doc would exceed the
    cap, so on a cold cache we never pay to capsule sources that would be
    truncated away. Always returns VALID JSON (whole objects only) — unlike a
    raw ``json.dumps(hits)[:cap]`` byte-slice, which can cut an object in half
    and break the downstream ``json.loads`` allowed-paths parse."""
    out: list[dict] = []
    size = 2  # "[]"
    for d in hits:
        rendered = render_source(d, full_fidelity=full_fidelity, meter=meter)
        s = len(json.dumps(rendered, default=str)) + 1
        if out and size + s > cap:
            break
        out.append(rendered)
        size += s
    return json.dumps(out, default=str)


def _market_terms(slug: str, fm: dict) -> list[str]:
    """Country/token search terms for slicing the corpus to one market."""
    terms = set()
    for part in slug.split("-"):
        if len(part) > 2:
            terms.add(part.lower())
    for key in ("market", "token", "title"):
        v = str(fm.get(key, "")).lower()
        for tok in re.split(r"[^a-z0-9]+", v):
            if len(tok) > 2:
                terms.add(tok)
    tags = fm.get("tags")
    if isinstance(tags, str):
        for tok in re.split(r"[^a-z0-9]+", tags.lower()):
            if len(tok) > 2:
                terms.add(tok)
    terms.discard("stablebond")
    return sorted(terms)


def _market_relevant(terms: list[str], corpus: list[dict], cap: int = 60000,
                     *, full_fidelity: bool = False, meter=None) -> str:
    """Slice the market corpus to docs whose path or content mentions a country
    term, then render each via ``render_source`` (capsule unless pinned)."""
    hits = []
    for doc in corpus:
        hay = (doc.get("path", "") + " " + doc.get("content", "")[:1500]).lower()
        if any(t in hay for t in terms):
            hits.append(doc)
    return _render_capped(hits, cap, full_fidelity=full_fidelity, meter=meter or METER)


_COUNTRY_ALIASES = {
    "uk": "uk", "united kingdom": "uk", "great britain": "uk", "britain": "uk", "gb": "uk",
    "us": "us", "usa": "us", "united states": "us", "united states of america": "us", "america": "us",
    "korea": "korea", "south korea": "korea", "republic of korea": "korea", "s korea": "korea",
    "eu": "eu", "european union": "eu", "europe": "eu", "eurozone": "eu", "euro area": "eu",
    "uae": "uae", "united arab emirates": "uae",
}


def _normalize_country(s: str) -> str:
    """Canonical key for a country, collapsing aliases (UK/US/Korea/EU/UAE)."""
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    s = re.sub(r"\s+", " ", s).strip()
    return _COUNTRY_ALIASES.get(s, s)


MARKET_MERGE_SYSTEM = """You are maintaining a wiki page for a single MARKET — a country/jurisdiction Etherfuse operates in, is building toward, or is gathering early insight on (we intend to launch everywhere eventually, so insight on a country is valuable even before any token exists there).

Given the EXISTING page (may be empty), the extracted MARKET ENTRY, and a country-relevant CORPUS, return the updated markdown.

TRUTH-SEEKING: hold the best current understanding of this market. If new evidence changes the picture (regulatory shift, partner change, sizing update), revise the facts. Never silently keep stale facts. Do NOT add `> ⚠️ Update` change-log callouts to the page body — the change record belongs in the compile log (`wiki/log.md`). A `> ⚠️ Trust note: …` caveat for single-source/uncorroborated claims is still fine.

TRUST GATING: authoritative→fact w/ citation; corroborated+agreement→fact; corroborated alone→attributed; reported alone→attributed quote only; opinion→never.

SOURCES & TIER: this market page may cite only configured general-tier sources, including public-safe CFO legal/compliance sources when present. You will NOT be shown private treasury, executive-private, ai, personnel, compensation, Etherfuse acquisition/company-sale, Etherfuse fundraising/cap-table counsel, or Etherfuse M&A/company-sale legal strategy — do not cite those. Legal opinions about Etherfuse products, token instruments, and market-entry regulatory matters ARE citable as fact. Every factual claim carries an inline [citation] to a path you were shown.

STRUCTURE (HARD boundaries; full freedom within each):
- Sections, in order: # {Title}, a one-line `>` summary, ## Product / Instrument (the local sovereign instrument; what the token wraps — or "No token yet" for insight-only markets), ## Market & Opportunity (sizing, demand, use cases), ## Regulatory & Custody (path, key rules, custody partners — reference [[regulatory-landscape]]/[[custody-models]]), ## Partners & Players, ## Status & Next Steps, ## Related Pages. Keep every header even if thin.
- Add [[wiki-links]] where other entities are mentioned.

FRONTMATTER — PRESERVE, DO NOT ERODE:
- Carry EVERY existing field through verbatim. Update only `last_updated`, `sources`, `sources_count`. Never remove or blank: type, title, market, token, origin, status, created, tags, related.
- Always ensure `type: market`.
- Markets are NEVER removed or archived — there is a fixed universe of countries and the set only grows. Do NOT use a `maintain` field on market pages (it is unnecessary; nothing here is ever pruned).
- `market` is the country name. `token` is the name of an Etherfuse Stablebond that ACTUALLY EXISTS for this market (CETES, TESOURO, USTRY, GILTS, EUROB, KTB, MEKKAM, GKV, …). Set `token:` ONLY when the corpus shows Etherfuse has actually issued or formally named a Stablebond here. NEVER invent a ticker. For research / pre-launch / insight-only countries with no Etherfuse token yet, OMIT `token:` entirely — the sidebar should show just the country.
- For a BRAND-NEW page (existing empty), emit full frontmatter, set `origin: ai`, choose `status:` (research | pre-launch | active), set `market:` to the country, and include `token:` only if a real Etherfuse token exists:
  ---
  title: "{Country}{ — TOKEN if any}"
  type: market
  market: "{Country}"
  origin: ai
  status: research | pre-launch | active
  created: YYYY-MM-DD
  last_updated: YYYY-MM-DD
  tags: []
  related: []
  sources:
    - "path/to/source.md"
  sources_count: N
  ---

Return ONLY the full updated markdown — no commentary, no fences."""


def merge_market_page(slug: str, market_entry: dict, relevant_corpus: str, today: str) -> tuple[str, bool, bool]:
    """Return (markdown, changed, existed). Uses merge role."""
    page_path = MARKETS_DIR / f"{slug}.md"
    existed = page_path.exists()
    existing = page_path.read_text() if existed else ""
    prompt = (
        f"TODAY: {today}\n\n"
        f"EXISTING PAGE ({page_path.name}):\n```markdown\n{existing}\n```\n\n"
        f"EXTRACTED MARKET ENTRY (JSON, may be empty):\n{json.dumps(market_entry, indent=2)}\n\n"
        f"=== COUNTRY-RELEVANT CORPUS (path → content) ===\n{relevant_corpus}\n\n"
        "Return the full updated markdown for this market page."
    )
    try:
        text = compile_llm.chat(
            "merge", MARKET_MERGE_SYSTEM, prompt,
            meter=METER, max_tokens=4500, temperature=0.2,
            cache_system=True,
        ).strip()
    except BudgetExceeded:
        raise
    except Exception as e:
        log(f"    market {slug}: model error: {e}")
        return "", False, existed
    if not text:
        return "", False, existed
    return text, text.strip() != existing.strip(), existed


def write_market_pages(entities: dict, sources: list[dict], today: str, dry_run: bool,
                       ledger=None,
                       extracted_only: bool = False) -> dict:
    """Auto-create/update country pages from extraction; on full runs also re-merge
    every existing market against the corpus. extracted_only=True (delta) touches
    only markets the new sources surfaced — walk handles routine maintenance.
    AI-curated like concepts, corpus-aware like theses; markets are never auto-archived."""
    MARKETS_DIR.mkdir(parents=True, exist_ok=True)
    stats = {"created": [], "updated": [], "skipped": [], "rejected": [], "escalated": []}

    # Map each existing market page to its country key, so an extracted market
    # resolves to the page that already exists (e.g. "Brazil" → brazil-tesouro)
    # instead of creating a country-name duplicate. Prefer origin:human on collision.
    existing_slugs = set()
    existing_by_country = {}
    for p in MARKETS_DIR.glob("*.md"):
        if p.name == "index.md":
            continue
        existing_slugs.add(p.stem)
        fm = _parse_frontmatter(p.read_text())
        key = _normalize_country(fm.get("market") or p.stem.split("-")[0])
        if not key:
            continue
        if key not in existing_by_country or str(fm.get("origin", "")) == "human":
            existing_by_country[key] = p.stem

    extracted = {}
    for m in entities.get("markets", []) or []:
        name = m.get("name") or m.get("market") or ""
        key = _normalize_country(name) or _normalize_country((m.get("slug") or "").replace("-", " "))
        canonical = existing_by_country.get(key) or m.get("slug") or _slugify(name)
        if canonical:
            extracted[canonical] = m

    if extracted_only:
        all_slugs = sorted(extracted.keys())
        if not all_slugs:
            return stats
    else:
        all_slugs = sorted(existing_slugs | set(extracted.keys()))

    corpus = collect_market_corpus(sources)
    for slug in all_slugs:
        page_path = MARKETS_DIR / f"{slug}.md"
        fm = _parse_frontmatter(page_path.read_text()) if page_path.exists() else {}
        entry = extracted.get(slug, {})
        terms = _market_terms(slug, fm) or [slug.split("-")[0]]
        relevant = _market_relevant(
            terms, corpus,
            full_fidelity=str(fm.get("pin", "")).lower() == "true", meter=METER)

        merged, changed, existed = merge_market_page(slug, entry, relevant, today)
        if not merged:
            stats["skipped"].append(slug)
            continue
        if not changed and existed:
            stats["skipped"].append(slug)
            continue
        verdict = gated_write_page(
            page_path,
            merged,
            "market",
            dry_run=dry_run,
            ledger=ledger,
            merge_source_paths=_source_paths_from_json(relevant),
            label=f"market {slug}",
        )
        if verdict == "accept":
            (stats["updated"] if existed else stats["created"]).append(slug)
        elif verdict == "escalate":
            stats["escalated"].append(slug)
        elif verdict == "reject":
            stats["rejected"].append(slug)
        else:
            stats["skipped"].append(slug)
    return stats


# ---------------------------------------------------------------------------
# Shared corpus helpers (theses, markets, walk; also imported by synthesize.py).
# Synthesis itself is its own pipeline stage — scripts/synthesize.py.
# ---------------------------------------------------------------------------
def _gather_md(root: Path, cap: int = 6000) -> list[dict]:
    """Collect *.md under root with frontmatter parsed and content capped."""
    out = []
    if not root.exists():
        return out
    for p in root.rglob("*.md"):
        if ".git" in p.parts:
            continue
        if p.name in (
            "index.md", "log.md", "SCHEMA.md",
            "citation-lint.md", "placement-lint.md", "placement-heal.md",
        ):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        fm = _parse_frontmatter(text)
        content = FRONTMATTER_RE.sub("", text, count=1).strip()
        out.append({
            "path": str(p.relative_to(KB_ROOT)),
            "source_trust": fm.get("source_trust", "reported"),
            "content": content[:cap],
        })
    return out


def _load_steering() -> str:
    parts = []
    for label, doc in (
        ("KB MISSION", MISSION_DOC),
        ("COMPANY GOALS", COMPANY_DOC),
        ("COMPILE MEMORY (distilled lessons — apply these)", COMPILE_MEMORY_DOC),
    ):
        if doc.exists():
            parts.append(f"=== {label} ===\n{doc.read_text(encoding='utf-8').strip()}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Walk mode — budgeted page-maintenance ticks (docs/compile-architecture.md).
# No corpus extraction: existing wiki pages are scored from the ledger
# (staleness × importance × open flags, plus an ε-random exploration slice),
# the top --walk-cap are popped, and each gets one focused maintenance pass
# gated by the accept-only-if-better judge. Cost scales with the cap, not the
# corpus; a full pass over P pages at cap N completes in ~P/N ticks.
# ---------------------------------------------------------------------------
def _walk_sections():
    """(page_type, folder, merge_system, team) — team None = general tier.
    Private wiki trees walk only on machines with that repo cloned; their
    corpus slice is restricted to the team's own sources (tier boundary)."""
    sections = [
        ("company", COMPANIES_DIR, COMPANY_MERGE_SYSTEM, None),
        ("concept", CONCEPTS_DIR, CONCEPT_MERGE_SYSTEM, None),
        ("market", MARKETS_DIR, MARKET_MERGE_SYSTEM, None),
        ("thesis", THESES_DIR, THESIS_IMPROVE_SYSTEM, None),
    ]
    if _CFO_GIT.exists():
        sections += [
            ("legal", CFO_LEGAL_WIKI_DIR, FINANCE_PAGE_MERGE_SYSTEM, "cfo"),
            ("compliance", CFO_COMPLIANCE_WIKI_DIR, FINANCE_PAGE_MERGE_SYSTEM, "cfo"),
        ]
    if _CEO_GIT.exists():
        sections.append(("executive", CEO_WIKI_DIR, EXECUTIVE_PAGE_MERGE_SYSTEM, "ceo"))
    return tuple(sections)


def _walk_candidate_for_page(page_path: Path, ptype: str, system: str, team: str | None,
                             ledger) -> dict | None:
    """Build the candidate shape consumed by walk/focus for one compiled page."""
    if page_path.name in ("index.md", "log.md"):
        return None
    rel = str(page_path.relative_to(KB_ROOT))
    try:
        fm = _parse_frontmatter(page_path.read_text())
    except Exception:
        fm = {}
    if str(fm.get("status", "")).lower() == "archived":
        return None
    importance = 3.0 if ptype == "thesis" else (
        2.0 if str(fm.get("maintain", "")).lower() == "true" else 1.0)
    n_flags = len(ledger.page(rel).get("flags", []))
    score = ledger.staleness_days(rel) * importance * (1 + 2 * n_flags)
    return {"path": page_path, "rel": rel, "type": ptype, "system": system,
            "team": team, "fm": fm, "score": score}


def walk_candidates(ledger) -> list[dict]:
    """Score every maintainable wiki page — general tree plus any private team
    wiki cloned on this machine. People pages are deterministic templates
    (no LLM merge) and are not walked."""
    out = []
    for ptype, folder, system, team in _walk_sections():
        if not folder.exists():
            continue
        for p in sorted(folder.glob("*.md")):
            cand = _walk_candidate_for_page(p, ptype, system, team, ledger)
            if cand is not None:
                out.append(cand)
    out.sort(key=lambda c: (-c["score"], c["rel"]))
    return out


def pick_walk_pages(candidates: list[dict], n: int, epsilon: float = 0.2) -> list[dict]:
    """Top-scored picks plus an ε-random exploration slice so low-priority
    pages can't starve (same pattern as synthesize.pick_neighborhoods)."""
    import random
    if len(candidates) <= n:
        return list(candidates)
    n_random = max(1, int(n * epsilon))
    randoms = random.Random().sample(candidates, n_random)
    picked: list[dict] = []
    for c in candidates:
        if len(picked) >= n - len(randoms):
            break
        if c not in randoms:
            picked.append(c)
    picked += [r for r in randoms if r not in picked]
    return picked[:n]


def walk_relevant_sources(cand: dict, corpus: list[dict], fed: set, cap: int = 60000,
                          *, full_fidelity: bool = False, meter=None) -> str:
    """Corpus slice for one page: sources that previously fed it (ledger
    reverse index) first, then term-matched docs, capped like _market_relevant.

    Each selected source is rendered via ``render_source`` — a compact evidence
    capsule unless the page is pinned (``full_fidelity``). Term-matching runs on
    the FULL body BEFORE rendering, so capsuling never changes which sources are
    selected — only how they're represented in the prompt."""
    terms = _market_terms(cand["path"].stem, cand["fm"]) or [cand["path"].stem.split("-")[0]]
    hits = [d for d in corpus if d.get("path") in fed]
    seen = {d.get("path") for d in hits}
    for d in corpus:
        if d.get("path") in seen:
            continue
        hay = (d.get("path", "") + " " + d.get("content", "")[:1500]).lower()
        if any(t in hay for t in terms):
            hits.append(d)
    return _render_capped(hits, cap, full_fidelity=full_fidelity, meter=meter or METER)


def _page_dirty(rel: str, delta_source_set: set | None, ledger) -> bool:
    """Return True when this page needs a merge pass this run.

    A page is CLEAN when:
    - its known feeding sources are non-empty (it has compile history), AND
    - none of those sources appear in ``delta_source_set`` (nothing it depends
      on changed this run).

    Falls back to True (dirty) when delta_source_set is None (unknown) or the
    page has no feeding-source history yet.
    """
    if delta_source_set is None:
        return True
    if ledger is None:
        return True
    fed = set(ledger.sources_feeding(rel))
    if not fed:
        return True  # no history → compile it
    return bool(fed & delta_source_set)


def walk_maintain_page(cand: dict, all_sources: list[dict], ledger, today: str,
                       dry_run: bool, cache: dict, *,
                       delta_source_set: set | None = None) -> str:
    """One focused maintenance pass over one page, judge-gated. Returns the
    verdict: accept | unchanged | reject | escalate | skip | clean.

    ``clean`` means the page was skipped because none of its known feeding
    sources changed this run (6b dirty-check). The ledger is still updated so
    the page isn't over-prioritised next walk.
    """
    METER.check()  # unit-of-work boundary — stop BEFORE a page, never mid-write
    page_path, rel, ptype = cand["path"], cand["rel"], cand["type"]
    existing = page_path.read_text()
    # Pinned pages read FULL source bodies; everything else reads capsules.
    full_fidelity = str(cand["fm"].get("pin", "")).lower() == "true"

    # 6b: skip the LLM merge when no known feeding source is in this run's delta.
    # thesis pages are re-answered from the full corpus and have no per-source
    # edges, so they always run.
    if ptype != "thesis" and not _page_dirty(rel, delta_source_set, ledger):
        if not dry_run:
            ledger.mark_page_maintained(rel)
        return "clean"

    if "general" not in cache:
        cache["general"] = [s for s in all_sources if _is_general_path(s.get("path", ""))]

    if ptype == "thesis":
        # Theses already have a per-page improver — reuse it verbatim. Cache the
        # corpus payload per fidelity so a pinned thesis gets full bodies while
        # the default capsule payload is shared across the rest.
        ck = "thesis_corpus_full" if full_fidelity else "thesis_corpus_capsule"
        if ck not in cache:
            corpus = [render_source(d, full_fidelity=full_fidelity, meter=METER)
                      for d in collect_general_corpus(cache["general"])]
            cache[ck] = json.dumps(corpus, default=str)[:120000]
            cache["steering"] = _load_steering()
        new_text, changed = improve_thesis_page(
            page_path, cache[ck], cache["steering"], today)
    else:
        # Corpus per tier: restricted pages see only their own team's sources;
        # general pages, including opened legal/compliance path overrides, use
        # the configured general corpus.
        team = cand.get("team")
        page_tier = access.tier_for_path(rel, KB_ROOT)
        if team and access.is_restricted_tier(page_tier):
            corpus_key = f"team_{team}"
            if corpus_key not in cache:
                cache[corpus_key] = [s for s in all_sources
                                     if s.get("path", "").startswith(f"teams/{team}/")]
        elif ptype == "market":
            corpus_key = "market_corpus"
            if corpus_key not in cache:
                cache[corpus_key] = collect_market_corpus(cache["general"])
        else:
            corpus_key = "general"
        fed = set(ledger.sources_feeding(rel))
        relevant = walk_relevant_sources(
            cand, cache[corpus_key], fed,
            full_fidelity=full_fidelity, meter=METER)
        # Extract the source paths actually provided so the prompt can
        # explicitly constrain citations to this list.
        try:
            _rel_docs = json.loads(relevant) if relevant else []
            _allowed_paths = sorted({d.get("path", "") for d in _rel_docs
                                     if isinstance(d, dict) and d.get("path")})
        except (json.JSONDecodeError, TypeError):
            _allowed_paths = []
        _allowed_block = "\n".join(_allowed_paths) if _allowed_paths else "(none)"
        prompt = (
            f"TODAY: {today}\n\n"
            f"EXISTING PAGE ({page_path.name}):\n```markdown\n{existing}\n```\n\n"
            f"=== RELEVANT SOURCES (path → content) ===\n{relevant}\n\n"
            f"=== ALLOWED CITATION PATHS ===\n{_allowed_block}\n\n"
            "MAINTENANCE PASS: re-verify this page against the sources above. "
            "Fold in anything missing and correct stale facts. Do NOT add `> ⚠️ Update`/"
            "`> ⚠️ Evidence update` change-log callouts — the change record lives in "
            "`wiki/log.md`, not on the page (a `> ⚠️ Trust note:` caveat for a single-source "
            "claim is still fine). If nothing material changed, return the page unchanged.\n\n"
            "CITATION RULE (critical): You may ONLY add inline [path] citations "
            "to paths listed in ALLOWED CITATION PATHS above. Do NOT reference, "
            "cite, or invent paths not in that list — even if you believe they "
            "exist elsewhere in the knowledge base. If a fact cannot be supported "
            "by the provided sources, do not add it.\n\n"
            "Return the COMPLETE updated page: begin with the existing `---` frontmatter "
            "block carried through verbatim (update only last_updated/sources/sources_count), "
            "then the full markdown body. A page without its frontmatter is rejected."
        )
        try:
            new_text = compile_llm.chat(
                "merge", cand["system"], prompt,
                meter=METER, max_tokens=6000, temperature=0.2,
                cache_system=True,
            ).strip()
        except BudgetExceeded:
            raise
        except Exception as e:
            log(f"    walk {rel}: model error: {e}")
            return "skip"
        changed = bool(new_text) and new_text.strip() != existing.strip()

    if not new_text:
        return "skip"
    if not changed:
        # Verified current against its sources — counts as maintained.
        if not dry_run:
            ledger.mark_page_maintained(rel)
        return "unchanged"

    # Collect the source paths that were actually fed to the merge model
    # so the judge can verify citations against real sources (Option A).
    # We extract paths from the `relevant` JSON that walk_relevant_sources
    # built — this is exactly what the merge model saw, not the full corpus.
    _merge_paths: list[str] | None = None
    if ptype == "thesis":
        # Theses are fed the general corpus — extract paths from cache
        _merge_paths = [d.get("path", "") for d in cache.get("general", [])
                        if d.get("path")]
    else:
        # Extract paths from the relevant sources JSON that was fed to merge
        try:
            _relevant_docs = json.loads(relevant) if relevant else []
            _merge_paths = [d.get("path", "") for d in _relevant_docs
                           if isinstance(d, dict) and d.get("path")]
        except (json.JSONDecodeError, TypeError):
            _merge_paths = None
        # Also include ledger reverse index (sources known to feed this page)
        if _merge_paths is not None:
            _fed_paths = set(ledger.sources_feeding(rel))
            _merge_paths = list(set(_merge_paths) | _fed_paths)

    repair = compile_candidate_repair.repair_compile_candidate(
        existing,
        new_text,
        rel,
        merge_source_paths=_merge_paths,
        kb_root=KB_ROOT,
    )
    if repair.actions:
        log(f"    walk {rel}: compile repaired candidate — {', '.join(repair.actions[:5])}")
    new_text = repair.text

    if new_text.strip() == existing.strip():
        if not dry_run:
            ledger.mark_page_maintained(rel)
        return "unchanged"

    if repair.escalate_reason:
        reason = f"compile repair precheck: {repair.escalate_reason}"
        if dry_run:
            log(f"    [dry-run] walk {rel}: would hold for review ({reason})")
            return "escalate"
        pending = KB_ROOT / "state" / "pending" / rel
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(_stamp_page_trust(new_text))
        ledger.add_flag(rel, f"judge_escalated:{reason}")
        wiki_warnings.record_judge_escalation(reason, rel, kb_root=KB_ROOT)
        ledger.mark_page_attempted(rel)
        log(f"    walk {rel}: held for review — {reason}")
        return "escalate"

    verdict, reason = compile_judge.judge(existing, new_text, ptype,
                                          meter=METER, dry_run=dry_run,
                                          merge_source_paths=_merge_paths)
    if dry_run:
        log(f"    [dry-run] walk {rel}: would write (judge: {verdict})")
        return verdict
    new_text = _stamp_page_trust(new_text)
    if verdict == "accept":
        page_path.write_text(new_text)
        ledger.mark_page_maintained(rel)
        ledger.clear_flags(rel, prefix="judge_")
        wiki_warnings.resolve_judge_escalation(
            rel, resolution="accepted by walk judge", kb_root=KB_ROOT)
    elif verdict == "escalate":
        pending = KB_ROOT / "state" / "pending" / rel
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(new_text)
        ledger.add_flag(rel, f"judge_escalated:{reason}")
        wiki_warnings.record_judge_escalation(reason, rel, kb_root=KB_ROOT)
        ledger.mark_page_attempted(rel)
        log(f"    walk {rel}: escalated — {reason}")
    else:  # reject
        ledger.mark_page_attempted(rel)
        log(f"    walk {rel}: judge rejected — {reason}")
    return verdict


def run_walk(all_sources: list[dict], ledger, today: str, args, *,
             delta_source_set: set | None = None) -> dict:
    """One walk tick: pick --walk-cap pages, maintain each, save the ledger
    after every page (killing a tick loses at most one page)."""
    candidates = walk_candidates(ledger)
    fresh = [c for c in candidates if not ledger.page_attempted_today(c["rel"])]
    log(f"  Walk: {len(candidates)} candidate pages "
        f"({len(candidates) - len(fresh)} already attempted today)")
    picked = pick_walk_pages(fresh, args.walk_cap)
    for c in picked:
        log(f"    pick: {c['rel']} (score {c['score']:.0f})")

    stats = {"accept": [], "unchanged": [], "reject": [], "escalate": [], "skip": [], "clean": []}
    stopped_by_budget = False
    cache: dict = {}
    for c in picked:
        try:
            verdict = walk_maintain_page(
                c, all_sources, ledger, today, args.dry_run, cache,
                delta_source_set=delta_source_set,
            )
        except BudgetExceeded as e:
            log(f"  BUDGET STOP: {e}")
            stopped_by_budget = True
            break
        stats.setdefault(verdict, []).append(c["rel"])
        if not args.dry_run:
            try:
                ledger.save()
            except Exception as e:
                log(f"  WARNING: Could not save ledger: {e}")

    processed = sum(len(v) for v in stats.values())
    log(f"  Walk tick: {len(stats['accept'])} accepted, {len(stats['unchanged'])} unchanged, "
        f"{len(stats['reject'])} rejected, {len(stats['escalate'])} escalated, "
        f"{len(stats['skip'])} skipped, {len(stats['clean'])} clean (sources unchanged)")
    return {"stats": stats, "stopped_by_budget": stopped_by_budget,
            "total_pages": len(candidates), "processed": processed}


def _focus_candidate_for_path(page_path: Path, ledger) -> dict | None:
    """Return a maintainable candidate for an explicit page path, if supported."""
    try:
        resolved = page_path.resolve()
    except Exception:
        resolved = page_path

    for ptype, folder, system, team in _walk_sections():
        if not folder.exists():
            continue
        try:
            rel_to_folder = resolved.relative_to(folder.resolve())
        except ValueError:
            continue
        if len(rel_to_folder.parts) != 1:
            continue
        if not resolved.exists():
            return None
        return _walk_candidate_for_page(resolved, ptype, system, team, ledger)
    return None


def _people_page_matches(slug: str) -> list[Path]:
    if not PEOPLE_DIR.exists():
        return []
    exact = PEOPLE_DIR / f"{slug}.md"
    if exact.exists():
        return [exact]
    return [p for p in sorted(PEOPLE_DIR.glob("*.md"))
            if slug and slug in p.stem and p.name not in ("index.md", "log.md")]


def resolve_focus_candidates(target: str, ledger) -> tuple[list[dict], bool]:
    """Resolve a focus target to one page, or a capped domain batch.

    Supported targets:
    - explicit compiled page path: wiki/concepts/foo.md
    - slug/name fragment: canton -> wiki/entities/companies/canton-network.md
    - cfo domains: legal or compliance -> that domain's existing pages
    """
    raw = (target or "").strip()
    if not raw:
        raise ValueError("focus requires a target, e.g. `focus canton-network`")

    slug = _slugify(raw)
    sections = list(_walk_sections())

    if slug in {"legal", "compliance"}:
        domain = []
        for ptype, folder, system, team in sections:
            if ptype != slug or not folder.exists():
                continue
            for p in sorted(folder.glob("*.md")):
                cand = _walk_candidate_for_page(p, ptype, system, team, ledger)
                if cand is not None:
                    domain.append(cand)
        domain.sort(key=lambda c: (-c["score"], c["rel"]))
        if not domain:
            raise ValueError(
                f"focus target '{raw}' matched the {slug} domain, but no pages are "
                "available on this machine"
            )
        return domain, True

    if "/" in raw or raw.endswith(".md"):
        p = Path(raw)
        page_path = p if p.is_absolute() else KB_ROOT / p
        if page_path.suffix != ".md":
            page_path = page_path.with_suffix(".md")
        cand = _focus_candidate_for_path(page_path, ledger)
        if cand is not None:
            return [cand], False
        if str(page_path).startswith(str(PEOPLE_DIR)):
            raise ValueError("focus does not rebuild people pages; run delta for people updates")
        raise ValueError(
            f"focus target path '{raw}' is not an existing maintainable compiled page"
        )

    exact: list[dict] = []
    fuzzy: list[dict] = []
    for ptype, folder, system, team in sections:
        if not folder.exists():
            continue
        exact_path = folder / f"{slug}.md"
        if exact_path.exists():
            cand = _walk_candidate_for_page(exact_path, ptype, system, team, ledger)
            if cand is not None:
                exact.append(cand)
        if exact:
            continue
        for p in sorted(folder.glob("*.md")):
            if p.name in ("index.md", "log.md"):
                continue
            if slug and slug in p.stem:
                cand = _walk_candidate_for_page(p, ptype, system, team, ledger)
                if cand is not None:
                    fuzzy.append(cand)

    matches = exact or fuzzy
    people_matches = _people_page_matches(slug)
    if not matches and people_matches:
        raise ValueError("focus does not rebuild people pages; run delta for people updates")
    if not matches:
        raise ValueError(
            f"no existing focus page found for '{raw}'. Run delta first for new pages, "
            "or pass an explicit compiled page path."
        )
    if len(matches) > 1:
        candidates = "\n".join(f"  - {m['rel']}" for m in matches[:20])
        suffix = "\n  ..." if len(matches) > 20 else ""
        raise ValueError(
            f"focus target '{raw}' is ambiguous; pass an explicit path:\n"
            f"{candidates}{suffix}"
        )
    return matches, False


def run_focus(all_sources: list[dict], ledger, today: str, args, *,
              delta_source_set: set | None = None) -> dict:
    candidates, is_domain = resolve_focus_candidates(args.focus_target, ledger)
    total = len(candidates)
    if is_domain and args.walk_cap and total > args.walk_cap:
        log(f"  Focus domain '{args.focus_target}': {total} pages found; "
            f"processing {args.walk_cap} by staleness score")
        candidates = candidates[:args.walk_cap]
    else:
        label = "domain" if is_domain else "page"
        log(f"  Focus {label}: {total} target(s)")

    for c in candidates:
        log(f"    focus pick: {c['rel']} (score {c['score']:.0f})")

    stats = {"accept": [], "unchanged": [], "reject": [], "escalate": [], "skip": [], "clean": []}
    stopped_by_budget = False
    cache: dict = {}
    for c in candidates:
        try:
            verdict = walk_maintain_page(
                c, all_sources, ledger, today, args.dry_run, cache,
                delta_source_set=delta_source_set,
            )
        except BudgetExceeded as e:
            log(f"  BUDGET STOP: {e}")
            stopped_by_budget = True
            break
        stats.setdefault(verdict, []).append(c["rel"])
        if not args.dry_run:
            try:
                ledger.save()
            except Exception as e:
                log(f"  WARNING: Could not save ledger: {e}")

    processed = sum(len(v) for v in stats.values())
    log(f"  Focus: {len(stats['accept'])} accepted, {len(stats['unchanged'])} unchanged, "
        f"{len(stats['reject'])} rejected, {len(stats['escalate'])} escalated, "
        f"{len(stats['skip'])} skipped")
    private_targets = len([c for c in candidates if c["rel"].startswith("teams/")])
    return {"stats": stats, "stopped_by_budget": stopped_by_budget,
            "target": args.focus_target, "domain": is_domain,
            "total_pages": total, "processed": processed,
            "private_targets": private_targets}


def append_walk_log(today: str, result: dict, dry_run: bool) -> None:
    """Compact walk entry in wiki/log.md. Private page names (teams/*) must
    never appear here — wiki/log.md is general tier; they're counted only."""
    if dry_run:
        log("  [dry-run] would append walk entry to wiki/log.md")
        return
    WIKI_LOG.parent.mkdir(parents=True, exist_ok=True)
    if not WIKI_LOG.exists():
        WIKI_LOG.write_text("# Wiki Compile Log\n\nChronological record of all wiki compilation runs.\n\n---\n\n")
    s = result["stats"]
    general = [r for r in s["accept"] if not r.startswith("teams/")]
    n_private = len(s["accept"]) - len(general)
    names = ", ".join(Path(r).stem for r in general) or "none"
    if n_private:
        names += f" (+{n_private} private-tier)"
    entry = [
        f"## [{today}] Walk tick",
        "",
        f"- Maintained ({len(s['accept'])}): {names}",
        f"- Unchanged: {len(s['unchanged'])} · rejected: {len(s['reject'])} · "
        f"escalated: {len(s['escalate'])} · skipped: {len(s['skip'])}",
    ]
    if result.get("stopped_by_budget"):
        entry.append("- ⚠️ Stopped early: budget cap reached")
    entry.append("")
    with WIKI_LOG.open("a") as fh:
        fh.write("\n".join(entry) + "\n")


def append_focus_log(today: str, result: dict, dry_run: bool) -> None:
    """Compact focus entry in wiki/log.md. Private page names stay redacted."""
    if dry_run:
        log("  [dry-run] would append focus entry to wiki/log.md")
        return
    WIKI_LOG.parent.mkdir(parents=True, exist_ok=True)
    if not WIKI_LOG.exists():
        WIKI_LOG.write_text("# Wiki Compile Log\n\nChronological record of all wiki compilation runs.\n\n---\n\n")
    s = result["stats"]
    touched = [r for bucket in s.values() for r in bucket]
    private = [r for r in touched if r.startswith("teams/")]
    accepted_general = [r for r in s["accept"] if not r.startswith("teams/")]
    names = ", ".join(Path(r).stem for r in accepted_general) or "none"
    target = "(private-tier target)" if result.get("private_targets") else result.get("target", "")
    entry = [
        f"## [{today}] Focus compile",
        "",
        f"- Target: {target}",
        f"- Accepted ({len(s['accept'])}): {names}",
        f"- Private-tier pages touched: {len(private)}",
        f"- Unchanged: {len(s['unchanged'])} · rejected: {len(s['reject'])} · "
        f"escalated: {len(s['escalate'])} · skipped: {len(s['skip'])}",
    ]
    if result.get("stopped_by_budget"):
        entry.append("- ⚠️ Stopped early: budget cap reached")
    entry.append("")
    with WIKI_LOG.open("a") as fh:
        fh.write("\n".join(entry) + "\n")


# ---------------------------------------------------------------------------
# Spend telemetry + projection
# ---------------------------------------------------------------------------
def _record_run(ledger, mode: str, budget_usd: float, units: int,
                stopped_by_budget: bool) -> None:
    if ledger is None or not hasattr(ledger, "record_run"):
        return
    ledger.record_run({
        "mode": mode,
        "budget_usd": budget_usd,
        "usd": round(METER.usd, 4),
        "calls": METER.calls,
        "input_tokens": METER.input_tokens,
        "output_tokens": METER.output_tokens,
        "cache_write": METER.cache_write_tokens,
        "cache_read": METER.cache_read_tokens,
        "units": units,
        "stopped_by_budget": stopped_by_budget,
    })


def _per_unit_usd(ledger, mode: str, this_usd: float, this_units: int) -> float:
    """Blend this run with recent same-mode runs for a steadier $/unit estimate."""
    tot_usd, tot_units = this_usd, this_units
    if ledger is not None and hasattr(ledger, "recent_runs"):
        for r in ledger.recent_runs(mode):
            if r.get("units"):
                tot_usd += r.get("usd", 0.0)
                tot_units += r["units"]
    return tot_usd / tot_units if tot_units else 0.0


def log_projection(ledger, mode: str, units: int, cap: int,
                   backlog: int, unit_name: str) -> None:
    """The trust line: given this cap, how many nights and dollars to finish."""
    import math
    log(f"  Spend: {METER.summary()}")
    per = _per_unit_usd(ledger, mode, METER.usd, units)
    if not per or not cap:
        return
    nights = math.ceil(backlog / cap) if backlog else 0
    log(f"  Projection: ${per:.3f}/{unit_name} · {backlog} {unit_name}s in backlog "
        f"≈ {nights} night(s) at cap {cap} ≈ ${per * cap:.2f}/night "
        f"≈ ${per * backlog:.2f} to clear")


# ---------------------------------------------------------------------------
# Index regeneration (deterministic)
# ---------------------------------------------------------------------------
def regenerate_index(today: str, dry_run: bool = False) -> None:
    if dry_run:
        log("  [dry-run] would regenerate wiki/index.md")
        return

    sections = [
        ("Companies", COMPANIES_DIR, "entities/companies"),
        ("People", PEOPLE_DIR, "entities/people"),
        ("Concepts", CONCEPTS_DIR, "concepts"),
        ("Markets", MARKETS_DIR, "markets"),
        ("Theses", THESES_DIR, "theses"),
    ]

    lines = [
        "# Etherfuse Knowledge Base — Wiki Index",
        "",
        "> Auto-maintained by wiki-compile. Do not edit manually.",
        "",
    ]
    for title, folder, rel in sections:
        lines.append(f"## {title}")
        lines.append("")
        if not folder.exists():
            lines.append("_No pages yet._")
            lines.append("")
            continue
        pages = sorted(p for p in folder.glob("*.md") if p.name != "index.md")
        if not pages:
            lines.append("_No pages yet._")
        else:
            for p in pages:
                name = p.stem.replace("-", " ").title()
                lines.append(f"- [{name}]({rel}/{p.name})")
        lines.append("")

    lines.append("---")
    lines.append(f"*Last compiled: {today}*")
    WIKI_INDEX.write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Log append
# ---------------------------------------------------------------------------
def append_log(today: str, summary: dict, dry_run: bool = False) -> None:
    if dry_run:
        log("  [dry-run] would append to wiki/log.md")
        return

    WIKI_LOG.parent.mkdir(parents=True, exist_ok=True)
    if not WIKI_LOG.exists():
        WIKI_LOG.write_text("# Wiki Compile Log\n\nChronological record of all wiki compilation runs.\n\n---\n\n")

    created = summary.get("created", [])
    updated = summary.get("updated", [])
    skipped = summary.get("skipped", [])
    sources = summary.get("sources", {})
    contradictions = summary.get("contradictions", [])
    if isinstance(sources, dict) and {"selected", "total"} & set(sources):
        sources_str = _format_source_selection(sources)
    elif isinstance(sources, dict):
        sources_str = _format_source_counts(sources)
    else:
        sources_str = str(sources or "none")
    entry = [
        f"## [{today}] Nightly wiki compile",
        "",
        f"- Sources: {sources_str or 'none'}",
        f"- Companies created ({len(created)}): {', '.join(created) if created else 'none'}",
        f"- Companies updated ({len(updated)}): {', '.join(updated) if updated else 'none'}",
        f"- Skipped (no material change): {len(skipped)}",
        f"- Gate — rejected: {len(summary.get('rejected', []))}; escalated: {len(summary.get('escalated', []))}",
    ]
    people = summary.get("people")
    if people is not None:
        entry.append(
            f"- People — created: {', '.join(people['created']) or 'none'}; "
            f"updated: {', '.join(people['updated']) or 'none'}"
        )
    if contradictions:
        entry.append(f"- Contradictions flagged ({len(contradictions)}):")
        for c in contradictions:
            entry.append(f"    - {c.get('entity','?')}: {c.get('description','')}")
    concepts = summary.get("concepts")
    if concepts is not None:
        entry.append(
            f"- Concepts — created: {', '.join(concepts['created']) or 'none'}; "
            f"updated: {', '.join(concepts['updated']) or 'none'}; "
            f"archived: {', '.join(concepts['archived']) or 'none'}; "
            f"rejected: {len(concepts.get('rejected', []))}; "
            f"escalated: {len(concepts.get('escalated', []))}"
        )
    theses = summary.get("theses")
    if theses is not None:
        entry.append(
            f"- Theses — updated: {', '.join(theses['updated']) or 'none'}; "
            f"skipped: {len(theses['skipped'])}; "
            f"rejected: {len(theses.get('rejected', []))}; "
            f"escalated: {len(theses.get('escalated', []))}"
        )
    finance = summary.get("finance")
    if finance is not None:
        # Counts only: wiki/log.md is general tier, so finance page slugs
        # (topic titles) must not appear here — same rule as synthesis/executive.
        for kind in ("legal", "compliance"):
            data = finance.get(kind, {})
            entry.append(
                f"- Finance {kind} — created: {len(data.get('created', []))}; "
                f"updated: {len(data.get('updated', []))}; "
                f"archived: {len(data.get('archived', []))}; "
                f"rejected: {len(data.get('rejected', []))}; "
                f"escalated: {len(data.get('escalated', []))}"
            )
    markets = summary.get("markets")
    if markets is not None:
        entry.append(
            f"- Markets — created: {', '.join(markets['created']) or 'none'}; "
            f"updated: {', '.join(markets['updated']) or 'none'}; "
            f"skipped: {len(markets['skipped'])}; "
            f"rejected: {len(markets.get('rejected', []))}; "
            f"escalated: {len(markets.get('escalated', []))}"
        )
    if summary.get("stopped_by_budget"):
        entry.append("- ⚠️ Stopped early: budget cap reached — unfinished sources resume next run")
    entry.append("")

    with WIKI_LOG.open("a") as fh:
        fh.write("\n".join(entry) + "\n")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    import os
    parser = argparse.ArgumentParser(description="EKB wiki compiler")
    parser.add_argument("--dry-run", action="store_true", help="Collect + extract but do not write wiki")
    parser.add_argument(
        "--delta-cap",
        type=int,
        default=int(os.environ.get("EKB_DELTA_CAP", "150")),
        help="delta only: max new/changed sources compiled per run, oldest "
             "source_date first; the rest defer to the next run. 0 = unlimited. "
             "Default from EKB_DELTA_CAP env, else 150.",
    )
    parser.add_argument(
        "--walk-cap",
        type=int,
        default=int(os.environ.get("EKB_WALK_CAP", "40")),
        help="walk only: max pages maintained per tick. "
             "Also caps focus domain targets such as `focus legal`. "
             "Default from EKB_WALK_CAP env, else 40.",
    )
    parser.add_argument(
        "--budget-usd",
        type=float,
        default=float(os.environ.get("EKB_COMPILE_BUDGET_USD", "10")),
        help="Hard dollar stop for this run (circuit breaker — the work-item "
             "caps are the primary bound). When spent, the run stops cleanly "
             "and unfinished sources stay unmarked so the next run resumes them. "
             "Default from EKB_COMPILE_BUDGET_USD env, else $10.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        help="Mode: delta, walk, full, or focus. Omit for delta.",
    )
    parser.add_argument(
        "target",
        nargs="?",
        help="focus only: page slug, name fragment, domain, or compiled page path.",
    )
    args = parser.parse_args()

    valid_modes = {"delta", "walk", "full"}
    mode = args.command or "delta"
    args.focus_target = None
    if mode == "focus":
        if not args.target:
            parser.error("focus requires a target, e.g. `focus canton-network`")
        args.mode = "focus"
        args.focus_target = args.target
    elif mode in valid_modes:
        if args.target:
            parser.error(f"mode '{mode}' does not accept a positional target")
        args.mode = mode
    else:
        parser.error(
            f"unknown compile mode or command: {mode!r} "
            "(expected: delta, walk, full, or focus <target>)"
        )

    global METER
    METER = compile_llm.CostMeter(budget_usd=args.budget_usd,
                                  label=f"compile-{args.mode}")

    today = datetime.now().strftime("%Y-%m-%d")
    target_note = f" · target={args.focus_target}" if args.mode == "focus" else ""
    log(f"=== Wiki compile ({today}) · mode={args.mode}{target_note} · "
        f"budget ${args.budget_usd:.2f} ===")

    # --- Ledger for incremental compile ---
    ledger = None
    if Ledger is not None:
        try:
            ledger = Ledger.load(KB_ROOT / "state" / "compile-ledger.json")
        except Exception as e:
            log(f"  WARNING: Could not load compile ledger: {e} — running full scan")

    log("Step 1: Collecting raw sources...")
    all_sources = collect_raw_sources(compile_input_only=True)
    all_source_counts = _count_by_source_bucket(all_sources)
    log(f"  Source buckets: {_format_source_counts(all_source_counts)}")

    # Walk: budgeted maintenance tick over existing pages — no extraction,
    # no whole-corpus compile. Cost scales with --walk-cap, not corpus size.
    if args.mode == "walk":
        if ledger is None:
            log("ERROR: walk requires the compile ledger (compile_state.py) — aborting")
            return
        # 6b: compute which sources changed since last compile so walk_maintain_page
        # can skip pages whose feeding sources are all unchanged this run.
        walk_delta_set: set | None = None
        if ledger is not None:
            walk_delta_set = {s["path"] for s in ledger.delta_sources(all_sources)}
            log(f"  Walk dirty-check: {len(walk_delta_set)} changed sources "
                f"out of {len(all_sources)} total")
        result = run_walk(all_sources, ledger, today, args, delta_source_set=walk_delta_set)
        append_walk_log(today, result, args.dry_run)
        if not args.dry_run:
            _record_run(ledger, "walk", args.budget_usd, result["processed"],
                        result["stopped_by_budget"])
            try:
                ledger.save()
            except Exception as e:
                log(f"  WARNING: Could not save ledger: {e}")
        log_projection(ledger, "walk", result["processed"], args.walk_cap,
                       result["total_pages"], "page")
        log("=== Walk tick complete ===")
        return

    if args.mode == "focus":
        if ledger is None:
            log("ERROR: focus requires the compile ledger (compile_state.py) — aborting")
            return
        # 6b: same dirty-check as walk — skip pages with no changed feeding sources.
        focus_delta_set: set | None = None
        if ledger is not None:
            focus_delta_set = {s["path"] for s in ledger.delta_sources(all_sources)}
        try:
            result = run_focus(all_sources, ledger, today, args,
                               delta_source_set=focus_delta_set)
        except ValueError as e:
            log(f"ERROR: {e}")
            return
        append_focus_log(today, result, args.dry_run)
        if not args.dry_run:
            _record_run(ledger, "focus", args.budget_usd, result["processed"],
                        result["stopped_by_budget"])
            try:
                ledger.save()
            except Exception as e:
                log(f"  WARNING: Could not save ledger: {e}")
        log(f"  Spend: {METER.summary()}")
        log("=== Focus compile complete ===")
        return

    # Delta filter: only new/changed sources, capped oldest-first. Full is the
    # unfiltered rebuild and sees the complete corpus.
    delta_deferred = 0
    if args.mode == "delta" and ledger is not None:
        sources = ledger.delta_sources(all_sources)
        log(f"  Delta filter: {len(sources)} new/changed out of {len(all_sources)} total")
        if args.delta_cap and len(sources) > args.delta_cap:
            sources.sort(key=lambda s: (s.get("source_date") or "0000-00-00", s["path"]))
            delta_deferred = len(sources) - args.delta_cap
            log(f"  Delta cap: compiling {args.delta_cap} oldest of {len(sources)}; "
                f"{delta_deferred} deferred to next run")
            sources = sources[:args.delta_cap]
    else:
        sources = all_sources
        if args.mode == "delta" and ledger is None:
            log("  WARNING: No ledger available — delta filter disabled, running full scan")

    if not sources:
        log("No new source files to compile. Exiting.")
        # Still save ledger so hashes are recorded even when nothing changed
        if ledger is not None:
            try:
                ledger.save()
            except Exception:
                pass
        append_log(
            today,
            {
                "created": [],
                "updated": [],
                "skipped": [],
                "sources": {
                    "selected": 0,
                    "total": len(all_sources),
                    "buckets": {},
                },
            },
            args.dry_run,
        )
        return

    # Tier boundary = declared path tier: general passes see only general-tier
    # sources; restricted team slices feed only that team's own wiki tree.
    general_sources, private_sources = _split_sources_by_tier(sources)
    if private_sources:
        log("  Tier split: {} general; ".format(len(general_sources))
            + ", ".join(f"{t}: {len(v)} (private)" for t, v in sorted(private_sources.items())))

    # All LLM steps run inside the budget breaker. On BudgetExceeded the run
    # stops cleanly: sources stay UNMARKED in the ledger so the next run
    # resumes exactly where this one stopped (the compile_llm contract).
    #
    # Every propagation pass runs at BOTH delta and full — any new source of
    # any tier produces its compiled delta. Full additionally runs the archive
    # sweeps (they need the complete extracted set), the full market sweep,
    # and thesis re-reasoning (walk handles theses iteratively otherwise).
    is_full = args.mode == "full"
    entities = _empty_extraction()
    page_stats = {"created": [], "updated": [], "skipped": []}
    people_stats = None
    concept_stats = None
    thesis_stats = None
    finance_stats = None
    executive_stats = None  # noqa: F841 — counts go to stdout only; executive page
    # names must never reach the general-tier wiki/log.md
    market_stats = None
    stopped_by_budget = False

    try:
        log("Step 2: Extracting entities...")
        entities = extract_entities(general_sources)
        log(f"  Entities: {len(entities.get('companies',[]))} companies, "
            f"{len(entities.get('people',[]))} people, "
            f"{len(entities.get('concepts',[]))} concepts, "
            f"{len(entities.get('markets',[]))} markets")

        log("Step 3: Updating wiki pages...")
        page_stats = write_company_pages(entities, today, args.dry_run, ledger=ledger)
        log(f"  Created: {len(page_stats['created'])}, Updated: {len(page_stats['updated'])}, "
            f"Skipped: {len(page_stats['skipped'])}{_gate_counts(page_stats)}")
        people_stats = write_people_pages(entities, today, args.dry_run)
        log(f"  People — created: {len(people_stats['created'])}, "
            f"updated: {len(people_stats['updated'])}, skipped: {len(people_stats['skipped'])}")

        log("Step 3a: Updating concept pages...")
        concept_stats = write_concept_pages(entities, today, args.dry_run, ledger=ledger, archive=is_full)
        log(f"  Concepts — created: {len(concept_stats['created'])}, updated: {len(concept_stats['updated'])}, "
            f"archived: {len(concept_stats['archived'])}, skipped: {len(concept_stats['skipped'])}"
            f"{_gate_counts(concept_stats)}")

        cfo_spec = _team_pass_specs()["cfo"]
        open_cfo_sources = [
            s for s in general_sources
            if _kind_for_path(cfo_spec, s.get("path", ""))
        ]
        log("Step 3b: Updating open legal/compliance pages...")
        finance_stats = write_finance_pages(open_cfo_sources, today,
                                            args.dry_run, ledger=ledger, archive=is_full)
        log(
            "  Legal — created: {lc}, updated: {lu}, archived: {la}; "
            "compliance — created: {cc}, updated: {cu}, archived: {ca}; "
            "gate — rejected: {rej}, escalated: {esc}".format(
                lc=len(finance_stats["legal"]["created"]),
                lu=len(finance_stats["legal"]["updated"]),
                la=len(finance_stats["legal"]["archived"]),
                cc=len(finance_stats["compliance"]["created"]),
                cu=len(finance_stats["compliance"]["updated"]),
                ca=len(finance_stats["compliance"]["archived"]),
                rej=sum(len(finance_stats[k].get("rejected", [])) for k in ("legal", "compliance")),
                esc=sum(len(finance_stats[k].get("escalated", [])) for k in ("legal", "compliance")),
            )
        )
        log("Step 3c: Updating executive pages...")
        executive_stats = write_executive_pages(private_sources.get("ceo", []), today,
                                                args.dry_run, ledger=ledger, archive=is_full)
        log("  Executive — created: {c}, updated: {u}, archived: {a}; rejected: {r}, escalated: {e}".format(
            c=len(executive_stats["executive"]["created"]),
            u=len(executive_stats["executive"]["updated"]),
            a=len(executive_stats["executive"]["archived"]),
            r=len(executive_stats["executive"].get("rejected", [])),
            e=len(executive_stats["executive"].get("escalated", [])),
        ))

        log("Step 3d: Updating market pages...")
        market_stats = write_market_pages(entities, general_sources, today,
                                          args.dry_run, ledger=ledger, extracted_only=not is_full)
        log(f"  Markets — created: {len(market_stats['created'])}, updated: {len(market_stats['updated'])}, "
            f"skipped: {len(market_stats['skipped'])}{_gate_counts(market_stats)}")

        if is_full:
            log("Step 3e: Improving theses (full only — walk maintains them otherwise)...")
            thesis_stats = write_thesis_pages(general_sources, today, args.dry_run, ledger=ledger)
            log(f"  Theses — updated: {len(thesis_stats['updated'])}, skipped: {len(thesis_stats['skipped'])}"
                f"{_gate_counts(thesis_stats)}")
    except BudgetExceeded as e:
        stopped_by_budget = True
        log(f"  BUDGET STOP: {e}")
        log("  Run stopped cleanly — sources left unmarked; the next run resumes them.")

    # --- Mark compiled sources in ledger (only what a pass actually consumed) ---
    if ledger is not None and not args.dry_run:
        if stopped_by_budget:
            log("  Ledger: skipping source marking (budget stop — work incomplete)")
        else:
            # General pages touched this run (general-tier paths only — these
            # also go in the general fed_pages index).
            general_pages = []
            for name in page_stats.get("created", []) + page_stats.get("updated", []):
                general_pages.append(f"wiki/entities/companies/{name}.md")
            if people_stats:
                for name in people_stats.get("created", []) + people_stats.get("updated", []):
                    general_pages.append(f"wiki/entities/people/{name}.md")
            if concept_stats:
                for name in concept_stats.get("created", []) + concept_stats.get("updated", []):
                    general_pages.append(f"wiki/concepts/{name}.md")
            if market_stats:
                for name in market_stats.get("created", []) + market_stats.get("updated", []):
                    general_pages.append(f"wiki/markets/{name}.md")
            # Private pages touched this run, with real repo paths — powers the
            # sources_feeding reverse index + walk staleness for private wikis.
            private_pages = {"cfo": [], "ceo": []}
            if finance_stats:
                for kind, out in (("legal", "teams/cfo/wiki/legal"),
                                  ("compliance", "teams/cfo/wiki/compliance")):
                    for name in finance_stats[kind]["created"] + finance_stats[kind]["updated"]:
                        private_pages["cfo"].append(f"{out}/{name}.md")
            if executive_stats:
                for name in (executive_stats["executive"]["created"]
                             + executive_stats["executive"]["updated"]):
                    private_pages["ceo"].append(f"teams/ceo/wiki/{name}.md")

            # Mark every consumed source as compiled (records hash + last_compiled
            # so delta drains). fed_pages is intentionally EMPTY here: the precise
            # source→page edges were already recorded per page in gated_write_page
            # (ledger.add_fed_edge), replacing the old blanket "every source fed
            # every page this run" marking that polluted sources_feeding().
            for s in general_sources:
                ledger.mark_source_compiled(s, fed_pages=[])
            consumed_private_teams = {"cfo", "ceo"}
            for team in consumed_private_teams:
                for s in private_sources.get(team, []):
                    ledger.mark_source_compiled(s, fed_pages=[])
            # Other restricted teams do not yet have compile passes, and ai is
            # human-read-only synthesis output. Mark them seen so they do not
            # loop in the delta backlog, but never feed them to general pages.
            for team, bucket in sorted(private_sources.items()):
                if team in consumed_private_teams:
                    continue
                for s in bucket:
                    ledger.mark_source_compiled(s, fed_pages=[])
                if bucket:
                    log(f"  {team}-tier: {len(bucket)} sources, no compile pass — marked seen")
            # Pages refreshed by this run count as maintained — feeds walk
            # staleness scoring so walk doesn't redo tonight's work.
            for p in general_pages + private_pages["cfo"] + private_pages["ceo"]:
                ledger.mark_page_maintained(p)
        _record_run(ledger, args.mode, args.budget_usd, len(sources), stopped_by_budget)
        try:
            ledger.save()
            if not stopped_by_budget:
                log(f"  Ledger updated: {len(sources)} sources marked compiled")
        except Exception as e:
            log(f"  WARNING: Could not save ledger: {e}")

    log("Step 4: Regenerating index...")
    regenerate_index(today, args.dry_run)

    log("Step 5: Appending log...")
    append_log(
        today,
        {
            **page_stats,
            "sources": {
                "selected": len(sources),
                "total": len(all_sources),
                "deferred": delta_deferred,
                "buckets": _count_by_source_bucket(sources),
            },
            "contradictions": entities.get("contradictions", []),
            "people": people_stats,
            "concepts": concept_stats,
            "theses": thesis_stats,
            "finance": finance_stats,
            "markets": market_stats,
            "stopped_by_budget": stopped_by_budget,
        },
        args.dry_run,
    )

    if args.mode == "delta":
        log_projection(ledger, "delta", len(sources), args.delta_cap,
                       delta_deferred, "doc")
    else:
        log(f"  Spend: {METER.summary()}")

    log("=== Wiki compile complete ===")


if __name__ == "__main__":
    main()
