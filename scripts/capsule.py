"""Evidence capsules — compact per-source compile input.

A capsule distills ONE raw source document into the load-bearing evidence the
wiki compiler needs (entities, claims, dates, salience) so a per-page merge can
read ~200-800 tokens instead of a multi-thousand-token body. The raw source is
NOT replaced — it stays on disk, QMD-indexed; the capsule is an alternative
*representation* used only at compile-time prompt assembly.

Two layers, by design (see docs/compile-leanness-plan.md, issue #6):

  - LLM comprehension  — which claims matter, phrased concisely (one Haiku-class
    call, metered under the compile budget).
  - DETERMINISTIC atom guarantee — every figure, percentage, currency amount,
    date, legal citation, URL, and proper-noun phrase is regex-extracted from the
    FULL source body and appended verbatim as `atoms`. This makes a dropped or
    altered number impossible without trusting the model — the failure mode the
    A/B spike surfaced on dense legal pages.

Cache: `state/capsules/<source_rel_path>.json`, keyed on the source's existing
`sha256` (the compile hash contract) plus a `schema_version`. A cache entry is
valid only when BOTH match, so a capsule regenerates exactly when its source
changes — free composition with the compile delta. `state/capsules/` is a
derived, machine-local cache (gitignored); it warms lazily or via
`scripts/warm_capsules.py`.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compile_llm  # noqa: E402
try:
    from compile_state import sha256_text  # the exact hash compile feeds the ledger
except ImportError:  # pragma: no cover
    from hashlib import sha256 as _sha256
    def sha256_text(text: str) -> str:
        return _sha256(text.encode("utf-8", errors="replace")).hexdigest()

SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
CAPSULE_DIR = KB_ROOT / "state" / "capsules"

SCHEMA_VERSION = 1

# Frontmatter parsing — kept byte-identical to wiki_compile so source_entry()
# produces the SAME sha256 the compile ledger keys on (the hash contract).
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_FM_FIELD_RE = re.compile(r"^(\w+):\s*(.+)$", re.MULTILINE)


def _parse_frontmatter(text: str) -> dict:
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}
    fields = {}
    for fm in _FM_FIELD_RE.finditer(m.group(1)):
        fields[fm.group(1).strip()] = fm.group(2).strip().strip('"').strip("'")
    return fields


def source_entry(rel_path: str, text: str) -> dict:
    """Canonical compile source-dict + sha256 for one file's text.

    This IS the compile hash contract: the dict shape and hash MUST match what
    wiki_compile feeds the ledger, so a capsule generated here (e.g. at ingest)
    keys identically to one generated at compile. Do not add/remove/reorder
    fields — that re-hashes every source and forces a full recompile."""
    fm = _parse_frontmatter(text)
    content = _FRONTMATTER_RE.sub("", text, count=1).strip()
    entry = {
        "path": rel_path,
        "source": fm.get("source", "authored"),
        "source_ref": fm.get("source_ref", ""),
        "source_date": fm.get("source_date", ""),
        "source_trust": fm.get("source_trust", "reported"),
        "content": content,
    }
    entry["sha256"] = sha256_text(json.dumps(entry, sort_keys=True))
    return entry

# Atom guard caps — keep the guarantee net from eroding the token savings.
_MAX_ATOMS = 200
_MAX_ATOM_CHARS = 4000

CAPSULE_SYSTEM = (
    "You distill ONE source document into a compact EVIDENCE CAPSULE for a "
    "knowledge-base compiler. The capsule REPLACES the full document as compile "
    "input, so it must carry every load-bearing fact a wiki page would need — "
    "named entities, concrete claims with their figures/terms, and dated events — "
    "while dropping prose, pleasantries, quoted history, and repetition.\n\n"
    "Return ONLY a JSON object, no prose, with this exact shape:\n"
    "{\n"
    '  "entities": ["proper names of companies/people/products/regulations mentioned"],\n'
    '  "claims": ["one concise load-bearing factual statement each; keep numbers, '
    'rates, amounts, legal article refs, and names exactly as written"],\n'
    '  "dates": ["YYYY-MM-DD: what happened on that date"],\n'
    '  "salience": "high | medium | low — how important this source is overall"\n'
    "}\n"
    "Be faithful: never invent. Prefer more short claims over fewer vague ones. "
    "Do not summarize away specifics — the figures ARE the value."
)

# ---------------------------------------------------------------------------
# Deterministic atom extraction
# ---------------------------------------------------------------------------
_MONTHS = (r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
           r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t)?(?:ember)?|Oct(?:ober)?|"
           r"Nov(?:ember)?|Dec(?:ember)?")

# Each pattern captures an atom that cannot be paraphrased without information
# loss. Order here is irrelevant — final atoms are sorted by first appearance.
_ATOM_PATTERNS = [
    re.compile(r"https?://\S+"),                                   # URLs
    re.compile(r"(?:US?\$|MX?\$|R\$|C\$|A\$|S\$|€|£|¥|₩)\s?\d[\d,.]*"
               r"\s?(?:[KkMmBb]|bps|bn|mn|million|billion|trillion|thousand)?"),  # currency
    re.compile(r"\b\d+(?:\.\d+)?\s?%"),                            # percentages
    re.compile(r"\b\d[\d,.]*\s?(?:bps|bn|mn|million|billion|trillion|thousand)\b",
               re.IGNORECASE),                                     # scaled numbers
    re.compile(rf"\b(?:{_MONTHS})\.?\s+\d{{1,2}},?\s+\d{{4}}\b"),  # Mon DD, YYYY
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),                          # ISO date
    re.compile(r"\bQ[1-4]\s?\d{4}\b"),                            # quarter
    re.compile(r"\bArt(?:icle|\.)?\s?\d+[A-Za-z\-]*\b"),          # Art. 973d
    re.compile(r"\b[A-Z]{2,6}\s?[A-Z]?/?\d{2,}(?:[\-/]\d+)*\b"),  # CNBV P/090, resolutions
    # Proper-noun runs: internal . - & only join alphanumerics (U.S, ACME.MX),
    # so a trailing sentence period can't bridge into the next word.
    re.compile(r"\b[A-Z][A-Za-z0-9]*(?:[.\-&][A-Za-z0-9]+)*"
               r"(?:\s+[A-Z][A-Za-z0-9]*(?:[.\-&][A-Za-z0-9]+)*){1,4}\b"),
    re.compile(r"\b[A-Z]{3,}\b"),                                  # acronyms (LFPIORPI, FATF)
]

# Multiword proper-noun runs that start with a sentence-initial filler word add
# noise; drop a leading token only when it's one of these.
_LEADING_STOP = {
    "The", "This", "That", "These", "Those", "A", "An", "It", "We", "They",
    "He", "She", "Per", "In", "On", "At", "For", "As", "If", "When", "While",
    "And", "But", "Or", "Our", "Their", "His", "Her", "Its", "Note", "See",
}


def extract_atoms(body: str) -> list[str]:
    """Every un-paraphrasable atom in `body`, in first-appearance order, deduped.

    Figures, %, currency, dates, legal citations, URLs, and proper-noun phrases.
    Capped at _MAX_ATOMS / _MAX_ATOM_CHARS so the guarantee net stays small.
    """
    found: list[tuple[int, str]] = []
    for pat in _ATOM_PATTERNS:
        for m in pat.finditer(body or ""):
            atom = m.group(0).strip().strip(".,;:")
            if not atom:
                continue
            # Trim a leading filler word from proper-noun runs ("The Foo Bank").
            parts = atom.split()
            if len(parts) > 1 and parts[0] in _LEADING_STOP:
                atom = " ".join(parts[1:])
            if len(atom) < 2:
                continue
            found.append((m.start(), atom))

    found.sort(key=lambda t: t[0])
    seen: set[str] = set()
    atoms: list[str] = []
    chars = 0
    truncated = False
    for _, atom in found:
        key = atom.lower()
        if key in seen:
            continue
        if len(atoms) >= _MAX_ATOMS or chars + len(atom) > _MAX_ATOM_CHARS:
            truncated = True
            break
        seen.add(key)
        atoms.append(atom)
        chars += len(atom)
    if truncated:
        print(f"[capsule] atom list truncated at {len(atoms)} atoms "
              f"({chars} chars) — source denser than the guard cap", file=sys.stderr)
    return atoms


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
def _cache_path(source_rel: str) -> Path:
    return CAPSULE_DIR / (source_rel + ".json")


def _read_cache(source_rel: str, sha256: str) -> dict | None:
    p = _cache_path(source_rel)
    if not p.exists():
        return None
    try:
        cap = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None  # garbled cache self-heals on regenerate
    if cap.get("source_sha256") != sha256 or cap.get("schema_version") != SCHEMA_VERSION:
        return None
    return cap


def _write_cache(source_rel: str, cap: dict) -> None:
    p = _cache_path(source_rel)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(cap, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)  # atomic
    except OSError as e:
        print(f"[capsule] cache write failed for {source_rel}: {e}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------
def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _provenance(source_dict: dict) -> dict:
    """Fields copied VERBATIM from the source — trust gating in merge prompts
    depends on source_trust surviving the swap, and citation-edge recording
    depends on path."""
    return {
        "path": source_dict.get("path", ""),
        "source_ref": source_dict.get("source_ref", ""),
        "source_trust": source_dict.get("source_trust", "reported"),
        "source_date": source_dict.get("source_date", ""),
    }


def capsule(source_dict: dict, meter) -> dict:
    """Return the cached capsule for this source, or generate + cache one.

    Cache key = the source's existing `sha256` + SCHEMA_VERSION, so a capsule
    regenerates exactly when the source content changes. Never raises into the
    compile loop: on LLM failure returns a degraded atoms-only capsule (the
    deterministic facts still survive).
    """
    rel = source_dict.get("path", "")
    sha = source_dict.get("sha256", "")
    body = source_dict.get("content", "") or ""

    cached = _read_cache(rel, sha)
    if cached is not None:
        return cached

    atoms = extract_atoms(body)
    prov = _provenance(source_dict)

    obj = compile_llm.chat_json(
        "lint", CAPSULE_SYSTEM, body[:40000], meter=meter, max_tokens=8000)
    if obj is None:
        # Degraded (no model / unparseable). Deterministic atoms still carry the
        # specifics, BUT do NOT cache it — leave the slot empty so the next run
        # (e.g. compile) gets a clean shot at a full capsule. "If ingest messes
        # it up, compile redoes it" depends on this not persisting.
        return {
            **prov, "source_sha256": sha, "schema_version": SCHEMA_VERSION,
            "generated": _now(), "degraded": True,
            "entities": [], "claims": [], "dates": [], "salience": "low",
            "atoms": atoms,
        }

    cap = {
        **prov, "source_sha256": sha, "schema_version": SCHEMA_VERSION,
        "generated": _now(),
        "entities": obj.get("entities", []) or [],
        "claims": obj.get("claims", []) or [],
        "dates": obj.get("dates", []) or [],
        "salience": obj.get("salience", "medium") or "medium",
        "atoms": atoms,
    }
    _write_cache(rel, cap)
    return cap


def render_capsule(cap: dict) -> dict:
    """Project a cached capsule to the compact dict injected into a merge prompt.

    Drops cache bookkeeping (source_sha256, schema_version, generated) and keeps
    `path` (citation-edge recording / allowed-paths parsing need it) plus the
    provenance and evidence fields.
    """
    out = {
        "path": cap.get("path", ""),
        "source_ref": cap.get("source_ref", ""),
        "source_trust": cap.get("source_trust", "reported"),
        "source_date": cap.get("source_date", ""),
        "entities": cap.get("entities", []),
        "claims": cap.get("claims", []),
        "dates": cap.get("dates", []),
        "salience": cap.get("salience", "medium"),
        "atoms": cap.get("atoms", []),
    }
    return out
