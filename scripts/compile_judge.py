"""EKB accept-only-if-better gate — every LLM page rewrite passes through here.

"Better each iteration" is the system's core promise (MISSION goal 7). Every
merge call is a chance to drop a fact, lose a citation, or flatten nuance —
this gate turns each compile loop from "iterate" into "ratchet": pages get
better or stay put, never silently degrade.

Two layers, cheapest first:

1. Deterministic pre-checks (free): non-empty, H1 present, frontmatter keys
   preserved, timeline entries append-only. Obvious regressions never cost a
   model call.
2. LLM judge (``judge`` role, Haiku-class): compares old vs new against a
   rubric and returns accept / reject / escalate.

Degrades gracefully: if no judge model is available, pre-checks alone decide
(accept on pass) so compile never blocks on the gate.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compile_llm  # noqa: E402

KB_ROOT = Path(__file__).resolve().parent.parent
_JUDGE_ADDITIONS_PATH = KB_ROOT / "config" / "judge-rubric-additions.md"


def _load_judge_extensions() -> str:
    """Load runtime rubric additions from config/judge-rubric-additions.md.
    Returns empty string if file doesn't exist — zero-risk additive."""
    if _JUDGE_ADDITIONS_PATH.exists():
        try:
            text = _JUDGE_ADDITIONS_PATH.read_text(encoding="utf-8").strip()
            return "\n\n" + text
        except Exception:
            return ""
    return ""


FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
FM_KEY_RE = re.compile(r"^(\w+):", re.MULTILINE)
TIMELINE_ENTRY_RE = re.compile(r"^### (\d{4}-\d{2}-\d{2}[^\n]*)$", re.MULTILINE)


def _fm_keys(text: str) -> set:
    m = FRONTMATTER_RE.match(text or "")
    if not m:
        return set()
    return set(FM_KEY_RE.findall(m.group(1)))


def precheck(old: str, new: str) -> tuple[bool, str]:
    """Deterministic regression checks. Returns (ok, reason)."""
    if not (new or "").strip():
        return False, "empty output"
    if not re.search(r"^# .+", new, re.MULTILINE):
        return False, "missing H1"
    # Frontmatter contract: every existing key must survive.
    lost = _fm_keys(old) - _fm_keys(new)
    if lost:
        return False, f"frontmatter keys dropped: {', '.join(sorted(lost))}"
    # Interaction timelines are append-only — old dated entries must survive.
    old_entries = set(TIMELINE_ENTRY_RE.findall(old or ""))
    new_entries = set(TIMELINE_ENTRY_RE.findall(new or ""))
    lost_entries = old_entries - new_entries
    if lost_entries:
        sample = sorted(lost_entries)[:3]
        return False, f"timeline entries dropped: {'; '.join(sample)}"
    return True, ""


JUDGE_SYSTEM = """You are the quality gate for a company wiki. You compare the OLD version of a page with a proposed NEW version and decide whether the NEW version may replace the OLD one.

The NEW version must be an improvement or at worst neutral. Reject regressions.

Rubric — reject if ANY of these hold:
- Facts present in OLD are missing from NEW without being explicitly superseded or corrected.
- Inline [citations] present in OLD were removed (fewer citation coverage).
- A required section was removed or emptied.
- A flagged contradiction or trust caveat (`⚠️ Contradiction` / `⚠️ Trust note` callout) in OLD was silently deleted rather than resolved or carried forward. (Removing a dated `⚠️ Update`/`⚠️ Evidence update` change-log callout is NOT a regression — those are being phased off the page.)
- NEW is materially vaguer or shorter in substance (not just tighter wording).

Accept if NEW preserves OLD's substance and adds, sharpens, corrects, or reorganizes it.

SOURCE-AWARE CITATION RULE (critical):
You may be given a MERGE SOURCE PATHS list — the source documents that the merge model was fed when producing NEW. The wiki's trust system works upstream: sources are ingested with trust levels, and the merge model applies trust gating (authoritative→fact, corroborated→attributed, reported→quote only) and writes inline [citations] to real source paths.

When NEW adds claims with inline [path] citations:
- If the cited path appears in MERGE SOURCE PATHS → the citation is VERIFIED. Accept the addition. Do not escalate just because you haven't read the source yourself — the merge model was fed that document.
- If NEW adds claims with citations to paths NOT in MERGE SOURCE PATHS → flag as suspicious (possible hallucinated citation).
- If NEW adds factual claims with NO inline citation at all → this is the real danger; escalate or reject.

If no MERGE SOURCE PATHS list is provided, fall back to the general rule: accept cited additions conservatively, escalate only genuine judgment calls.

Escalate (instead of reject) ONLY when:
- NEW removes or reverses a prior cited claim, asserting the evidence no longer supports it.
- NEW makes uncited factual assertions (no [path] citation) that were not in OLD.
- NEW fundamentally changes what the page is about (scope change) in a way that may lose the page's original purpose.

Do NOT escalate simply because NEW adds new sources or expands coverage with cited material. Enrichment with citations is the system working as intended.

Return ONLY JSON, no prose:
{"verdict": "accept" | "reject" | "escalate", "reason": "one sentence"}"""


# Regex to extract inline citations from page text.
# Matches: [path.md], [01KFIREFLIESID], [19abcdef12345678], [entity-etherfuse:2026-06-04]
_CITATION_RE = re.compile(r"\[([a-zA-Z0-9_./-]+\.md(?:#[^\]]*)?)]")
_NONFILE_CITATION_RE = re.compile(
    r"\["
    r"("
    r"01K[A-Z0-9]{20,30}"                              # Fireflies session ID
    r"|[0-9a-f]{16}"                                   # Notion page ID
    r"|[a-z0-9][\w-]*:[0-9]{4}-[0-9]{2}-[0-9]{2}[^\]]*"  # colon-path ref
    r"|(?:SALES|LEA|LEAD|COM\d{2,3}|FIN|ENG|OPS|MKT)-[0-9]+"  # Linear ticket
    r")"
    r"\]"
)


def _extract_citations(text: str) -> set[str]:
    """Extract all inline citations from page text — both .md file paths and
    non-file source refs (Fireflies IDs, Notion IDs, colon-path refs)."""
    found: set[str] = set()
    for m in _CITATION_RE.finditer(text or ""):
        found.add(m.group(1).split("#")[0])
    for m in _NONFILE_CITATION_RE.finditer(text or ""):
        found.add(m.group(1))
    return found


def _check_hallucinated_citations(old: str, new: str,
                                   merge_source_paths: list[str] | None
                                   ) -> list[str] | None:
    """Deterministic check: do any newly-added citations point to paths NOT
    in the merge source list?  Returns the list of bad paths, or None if clean."""
    if not merge_source_paths:
        return None  # no source list to check against
    old_cites = _extract_citations(old)
    new_cites = _extract_citations(new)
    added = new_cites - old_cites
    if not added:
        return None
    # Normalise: strip leading ./ or trailing #fragment; match basename too
    allowed = set(merge_source_paths)
    allowed |= {p.lstrip("./") for p in merge_source_paths}
    allowed |= {p.rsplit("/", 1)[-1] for p in merge_source_paths}  # basename
    bad = sorted(c for c in added if c not in allowed
                 and c.lstrip("./") not in allowed
                 and c.rsplit("/", 1)[-1] not in allowed)
    return bad or None


def judge(old: str, new: str, page_type: str, *, meter, dry_run: bool = False,
          merge_source_paths: list[str] | None = None) -> tuple[str, str]:
    """Full gate: prechecks then LLM judge. Returns (verdict, reason) where
    verdict is accept | reject | escalate.

    merge_source_paths: optional list of source file paths that were fed to
    the merge model. When provided, the judge can verify that new citations
    point to real sources rather than escalating blindly."""
    ok, reason = precheck(old, new)
    if not ok:
        return "reject", f"precheck: {reason}"
    if not (old or "").strip():
        return "accept", "new page (no prior version)"
    if dry_run:
        return "accept", "dry-run (judge skipped)"

    # Deterministic citation check — catches hallucinated citations before
    # the LLM judge (saves the model call). Escalates with a specific reason
    # so the prompt can be iterated on.
    bad_cites = _check_hallucinated_citations(old, new, merge_source_paths)
    if bad_cites:
        return ("escalate",
                f"hallucinated citation(s) added: {', '.join(bad_cites)} "
                f"(not in source list for this merge)")

    # Build the source-awareness section for the judge prompt
    source_section = ""
    if merge_source_paths:
        source_section = (
            "\n\n=== MERGE SOURCE PATHS (documents fed to the merge model) ===\n"
            + "\n".join(merge_source_paths[:200])  # cap to keep payload reasonable
            + "\n"
        )

    payload = (
        f"PAGE TYPE: {page_type}\n\n"
        f"=== OLD VERSION ===\n{old[:24000]}\n\n"
        f"=== PROPOSED NEW VERSION ===\n{new[:24000]}"
        f"{source_section}\n"
    )
    judge_system = JUDGE_SYSTEM + _load_judge_extensions()
    data = compile_llm.chat_json("judge", judge_system, payload,
                                 meter=meter, max_tokens=3000,
                                 cache_system=True)
    if not data:
        # Judge failed (truncated response or API error) — escalate rather than
        # silently accept. A failed gate should never bypass human review.
        return "escalate", "judge unavailable — escalated for human review"
    verdict = str(data.get("verdict", "accept")).lower()
    if verdict not in ("accept", "reject", "escalate"):
        verdict = "accept"
    return verdict, str(data.get("reason", ""))
