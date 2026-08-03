"""EKB ingest classifier.

Decides where each fetched artifact belongs in the knowledge base —
destination directory, source_trust, and any cross-domain splits that pull
finance/executive-sensitive content out of a general-tier artifact into its
own file. The destination path determines the access tier.

One implementation, two callers:
- `lib/ingest.py` (cron) — auto-route every artifact using the classifier's
  decision.
- `.claude/skills/kb-ingest/SKILL.md` (interactive) — run the classifier,
  then show decisions to the operator for confirmation / override.

Design notes
------------
- Direct Anthropic SDK (not lib.model_router) so we can use prompt caching
  on the ~4k-token static context (routing.md + all team configs). First
  artifact pays full price; subsequent artifacts in the same run hit the
  cache for ~10x cheaper input tokens.
- Structured output via the Anthropic Tools API. We define a single
  `route_artifact` tool and force the model to call it — no post-hoc JSON
  parsing needed.
- Default model is `claude-haiku-4-5-20251001`. Override via `--model` flag
  in `lib/ingest.py` or the `EKB_CLASSIFIER_MODEL` env var. Any capable
  Anthropic model ID works.
- Any failure (API error, validation error, network) returns a result that
  routes the artifact to the inbox fallback. No artifact is ever lost.

Sensitive environment:
- `ANTHROPIC_API_KEY` (required) — also used by other EKB scripts.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from lib import access
from lib.ingesters import Artifact, FetchContext

_DEFAULT_MODEL = "claude-haiku-4-5-20251001"
_VALID_TIERS = tuple(t for t in access.access_levels() if t != "ai")
_VALID_TRUSTS = ("authoritative", "corroborated", "reported", "opinion")


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------

@dataclass
class Destination:
    """Where a single file should be written."""
    path: str                       # repo-relative, e.g. "teams/sales/2026-04-15-meta.md"
    tier: str                       # one of _VALID_TIERS; lint checks this matches the directory
    source_trust: str               # one of _VALID_TRUSTS
    body_override: str | None = None  # if set, use this content instead of the artifact body (used for splits)
    reason: str = ""                # one-liner, recorded in the log


@dataclass
class ClassifierResult:
    primary: Destination
    splits: list[Destination] = field(default_factory=list)
    skip: str | None = None         # non-None → matched hard_skip; don't write
    confidence: Literal["high", "medium", "low"] = "high"
    reason: str = ""
    error: str | None = None        # populated if we fell back to inbox due to a classifier failure


# ---------------------------------------------------------------------------
# Static context (routing table + team configs)
# ---------------------------------------------------------------------------

@dataclass
class ClassifierContext:
    """Static prompt content reused across every artifact in a run."""
    mission: str
    static_block: str               # routing.md + team configs, cached server-side
    model: str
    _client: object | None = None   # lazily constructed Anthropic client


_TIER_BY_TEAM = access.team_tiers()


def _tier_rules_text() -> str:
    rules = []
    for team, tier in sorted(_TIER_BY_TEAM.items()):
        if tier == "ai":
            continue
        rules.append(f"`teams/{team}/*` -> `{tier}`")
    rules.append("unlisted `teams/<team>/*`, `shared/*`, and `wiki/*` -> `general`")
    return "; ".join(rules)


def _load_team_configs(kb_root: Path) -> str:
    """Concatenate every team's information.md + exclude.md into a labeled block."""
    pieces: list[str] = []
    teams_dir = kb_root / "teams"
    if not teams_dir.exists():
        return ""
    for team_path in sorted(teams_dir.iterdir()):
        if not team_path.is_dir():
            continue
        team = team_path.name
        if not access.team_is_active(team, kb_root):
            continue
        tier = _TIER_BY_TEAM.get(team, "general")
        info = team_path / "information.md"
        excl = team_path / "exclude.md"
        pieces.append(f"## Team: {team}  (tier: {tier})")
        pieces.append("")
        if info.exists():
            pieces.append("### information.md — what this team wants captured")
            pieces.append(info.read_text().strip())
            pieces.append("")
        if excl.exists():
            pieces.append("### exclude.md — trust_downgrade + hard_skip rules")
            pieces.append(excl.read_text().strip())
            pieces.append("")
    return "\n".join(pieces)


_MISSION = """You are the routing classifier for the Etherfuse Knowledge Base.

Your job: given one fetched artifact (Fireflies transcript, Gmail thread, Linear issue, Slack day-bundle, Attio note, etc.), decide the primary file destination, whether it needs cross-domain splits, and its source_trust level.

Call the `route_artifact` tool exactly once with your decision. Do not write prose.

Core rules:
- Content determines destination, not source. A sales meeting found via a CEO's Fireflies pull goes to teams/sales/, not teams/ceo/.
- Tier ambiguity → pick a destination path in the MORE RESTRICTIVE tier. Unsure between executive and general? Pick an executive-tier path.
- Legal/compliance/regulatory content is GENERAL by default when it is public-safe operational knowledge, jurisdiction research, process documentation, partner-safe due diligence, or market-entry regulatory analysis.
- Finance-tier content means private CFO material: runway/cash/burn, treasury positions, private financial models, valuation/cap table/fundraising terms, sensitive deal economics, Etherfuse fundraising/M&A legal strategy, or tax/legal counsel about Etherfuse's corporate structure/fundraising/personnel. Legal opinions about Etherfuse products, token instruments, market-entry regulatory frameworks, and partner matters are GENERAL-tier, not finance-tier.
- Cross-domain: if a general-tier artifact contains substantive restricted finance-tier or executive-tier (strategy/investor/personnel) content, emit a sanitized primary at its general-tier home AND a split extract in the restrictive-tier directory. The primary body must omit the restricted sub-content; the split's `body` field must contain ONLY the sensitive sub-content, not the full artifact.
- hard_skip: if the artifact matches a team's hard_skip rule (Etherfuse M&A/fundraising/personnel legal communications, contractually-forbidden PII, etc.), set `skip` with the matched rule and emit no primary/splits. Legal opinions about Etherfuse products and markets do NOT qualify as hard_skip.
- trust_downgrade: if the content matches a team's trust_downgrade rule (interpersonal venting, pre-decision drafts, unverified rumors), drop `source_trust` to `opinion`.
- Default `source_trust` by source: fireflies = `reported` (upgrade to `authoritative` only when an external attendee is on-topic for their domain); gmail general = `reported`; linear/attio (structured) = `corroborated`; slack casual = `opinion`.

File path rules:
- Use repo-relative paths, e.g. `teams/sales/2026-04-15-acme-bank-sync.md`, `shared/partners/northwind-securities.md`, `teams/cfo/legal/brazil/2026-04-15-acme-tax-structuring.md`.
- Path determines tier from config/access.json. Do not output a tier field; the system derives it from the path. Attendees and source owner are context only; content determines tier.
- Do not route raw ingest artifacts to the `ai` tier. `teams/ai/` is synthesis output only.
- Prefer YYYY-MM-DD-<slug>.md naming for raw artifacts under teams/.
- Partner briefings go to `shared/partners/<company-slug>.md`.
- Entity wiki pages (`wiki/entities/companies/…`) are for the compiler — do not route raw artifacts there.
"""


def build_context(
    kb_root: Path,
    *,
    model: str | None = None,
) -> ClassifierContext:
    """Load the static context. Call once per `run_ingest`."""
    routing_md = (kb_root / "config" / "routing.md")
    routing_text = routing_md.read_text() if routing_md.exists() else "(routing.md missing)"
    team_block = _load_team_configs(kb_root)
    static_block = (
        "# Routing table (config/routing.md)\n\n"
        f"{routing_text}\n\n"
        "---\n\n"
        "# Access tier map\n\n"
        f"{_tier_rules_text()}\n\n"
        "---\n\n"
        "# Team configurations\n\n"
        f"{team_block}"
    )
    return ClassifierContext(
        mission=_MISSION,
        static_block=static_block,
        model=model or os.environ.get("EKB_CLASSIFIER_MODEL") or _DEFAULT_MODEL,
    )


# ---------------------------------------------------------------------------
# Tool schema (structured output)
# ---------------------------------------------------------------------------

_DESTINATION_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "Repo-relative file path, e.g. teams/sales/2026-04-15-acme-bank-sync.md"},
        "source_trust": {"type": "string", "enum": list(_VALID_TRUSTS)},
        "body": {"type": "string", "description": "Optional sanitized body override. Required for a general primary when restricted splits are emitted."},
    },
    "required": ["path", "source_trust"],
}

_SPLIT_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string"},
        "source_trust": {"type": "string", "enum": list(_VALID_TRUSTS)},
        "body": {"type": "string", "description": "Extracted sub-content for this split; must be a coherent standalone document, not just a snippet."},
        "reason": {"type": "string", "description": "Why this sub-content warrants its own file in a different tier."},
    },
    "required": ["path", "source_trust", "body", "reason"],
}

_TOOL = {
    "name": "route_artifact",
    "description": "Emit a routing decision for one EKB artifact.",
    "input_schema": {
        "type": "object",
        "properties": {
            "primary": _DESTINATION_SCHEMA,
            "splits": {"type": "array", "items": _SPLIT_SCHEMA},
            "skip": {"type": "string", "description": "If this artifact matches a hard_skip rule, explain the match here and emit NO primary/splits. Omit otherwise."},
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
            "reason": {"type": "string", "description": "One-line explanation of the primary routing decision."},
        },
        "required": ["confidence", "reason"],
    },
}


# ---------------------------------------------------------------------------
# Artifact → user prompt
# ---------------------------------------------------------------------------

_BODY_MAX_CHARS = 16000  # ~4k tokens


def _render_artifact(artifact: Artifact) -> str:
    lines = [
        f"source: {artifact.get('source', '?')}",
        f"source_ref: {artifact.get('source_ref', '?')}",
        f"source_date: {artifact['source_date'].date().isoformat() if artifact.get('source_date') else '?'}",
        f"title: {artifact.get('title', '(untitled)')}",
    ]
    metadata = artifact.get("metadata") or {}
    if metadata:
        lines.append("metadata:")
        for k, v in metadata.items():
            if isinstance(v, list) and len(v) > 10:
                lines.append(f"  {k}: [{len(v)} items: {', '.join(str(x) for x in v[:5])}, ...]")
            else:
                lines.append(f"  {k}: {v}")
    body = (artifact.get("body") or "").strip()
    if len(body) > _BODY_MAX_CHARS:
        body = body[:_BODY_MAX_CHARS] + f"\n\n[... body truncated at {_BODY_MAX_CHARS} chars; original was {len(artifact['body'])}]"
    return "\n".join(lines) + "\n\n---\n\n" + body


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def _inbox_fallback(artifact: Artifact, team: str, error: str) -> ClassifierResult:
    """Produce a result that routes to the team inbox — used when the
    classifier can't run or its output is invalid."""
    source = artifact.get("source", "unknown")
    date = artifact["source_date"].date().isoformat() if artifact.get("source_date") else "undated"
    slug = (artifact.get("title") or artifact.get("source_ref") or "untitled")
    # Mirror _slugify in lib/ingest.py
    import re
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", str(slug).strip()).strip("-").lower()[:80] or "untitled"
    path = f"teams/{team}/docs/inbox/{source}/{date}-{slug}.md"
    tier = access.tier_for_team(team)
    return ClassifierResult(
        primary=Destination(path=path, tier=tier, source_trust="reported", reason="inbox fallback"),
        confidence="low",
        reason="inbox fallback",
        error=error,
    )


def _get_client(ctx: ClassifierContext):
    if ctx._client is not None:
        return ctx._client
    try:
        import anthropic
    except ImportError as e:
        raise RuntimeError("anthropic SDK not installed — `pip install anthropic`") from e
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY not set")
    ctx._client = anthropic.Anthropic(api_key=api_key)
    return ctx._client


def _normalize_result(raw: dict) -> ClassifierResult:
    """Validate + convert the tool-call input into a ClassifierResult."""
    if skip := raw.get("skip"):
        return ClassifierResult(
            primary=Destination(path="", tier="general", source_trust="reported"),
            skip=skip,
            confidence=raw.get("confidence", "high"),
            reason=raw.get("reason", skip),
        )

    primary_raw = raw.get("primary")
    if not primary_raw:
        raise ValueError("route_artifact tool call missing `primary` (and no `skip`)")

    def _destination_from_raw(d: dict, *, reason: str = "") -> Destination:
        path = d["path"]
        tier = access.validate_destination(
            path,
            require_local_write=False,
        )
        if tier not in _VALID_TIERS:
            raise ValueError(f"invalid path-derived tier {tier!r}")
        source_trust = d["source_trust"]
        if source_trust not in _VALID_TRUSTS:
            raise ValueError(f"invalid source_trust {source_trust!r}")
        return Destination(
            path=path,
            tier=tier,
            source_trust=source_trust,
            body_override=d.get("body"),
            reason=reason,
        )

    primary = _destination_from_raw(primary_raw, reason=raw.get("reason", ""))

    splits = []
    for s in raw.get("splits") or []:
        splits.append(_destination_from_raw(s, reason=s.get("reason", "")))

    return ClassifierResult(
        primary=primary,
        splits=splits,
        confidence=raw.get("confidence", "medium"),
        reason=raw.get("reason", ""),
    )


def classify(artifact: Artifact, ctx: ClassifierContext, *, team: str) -> ClassifierResult:
    """Classify one artifact. On any error, returns an inbox-fallback result."""
    try:
        client = _get_client(ctx)
    except Exception as e:
        return _inbox_fallback(artifact, team, str(e))

    try:
        user_prompt = _render_artifact(artifact)
        response = client.messages.create(
            model=ctx.model,
            max_tokens=2000,
            system=[
                {"type": "text", "text": ctx.mission},
                {
                    "type": "text",
                    "text": ctx.static_block,
                    "cache_control": {"type": "ephemeral"},
                },
            ],
            messages=[{"role": "user", "content": user_prompt}],
            tools=[_TOOL],
            tool_choice={"type": "tool", "name": "route_artifact"},
        )
    except Exception as e:
        return _inbox_fallback(artifact, team, f"anthropic error: {e}")

    # Extract the tool_use block
    tool_input = None
    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == "route_artifact":
            tool_input = block.input
            break
    if tool_input is None:
        return _inbox_fallback(artifact, team, "classifier returned no tool_use block")

    try:
        return _normalize_result(tool_input)
    except (KeyError, ValueError, TypeError) as e:
        return _inbox_fallback(artifact, team, f"invalid tool output: {e} — raw={json.dumps(tool_input)[:300]}")


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # Quick sanity: classify one Fireflies transcript and print the decision.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from lib import ingest as _ing
    from lib.ingesters import fetch_fireflies
    import datetime as dt

    _ing._load_env()
    ctx = build_context(_ing.KB_ROOT)
    print(f"Model: {ctx.model}")
    print(f"Static context: {len(ctx.static_block)} chars / ~{len(ctx.static_block)//4} tokens")
    print()

    fetch_ctx = FetchContext(person_id="dave", team="ceo", kb_root=_ing.KB_ROOT, interactive=False)
    arts = fetch_fireflies.fetch(
        dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2),
        {"limit": 3},
        fetch_ctx,
    )
    for a in arts[:3]:
        print(f"--- {a['title']} ({a['source_ref']}) ---")
        result = classify(a, ctx, team="ceo")
        if result.error:
            print(f"  ERROR: {result.error}")
            print(f"  fallback path: {result.primary.path}")
        else:
            print(f"  primary: {result.primary.path}")
            print(f"    tier={result.primary.tier} trust={result.primary.source_trust}")
            print(f"  confidence: {result.confidence}")
            print(f"  reason: {result.reason}")
            if result.splits:
                for s in result.splits:
                    print(f"  split: {s.path} (tier={s.tier}, trust={s.source_trust})")
                    print(f"    reason: {s.reason}")
            if result.skip:
                print(f"  SKIP: {result.skip}")
        print()
