#!/usr/bin/env python3
"""Regenerate config/routing.md from every team's information.md + exclude.md.

Runs nightly during the compile stage. Output is a single markdown document with a
table of destination directories, what belongs in each, and keyword cues the
lint pass uses to catch misplaced content.

Idempotent: if the newly-synthesized document is byte-identical to the
existing one, no write happens (so the cron's git commit step has nothing
to commit).

Safe on machines without the private CFO repo cloned — CFO rows are simply
omitted when teams/cfo/information.md is absent.
"""
from __future__ import annotations

import hashlib
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
KB_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

ROUTING_OUT = KB_ROOT / "config" / "routing.md"
TEAMS_DIR = KB_ROOT / "teams"
CFO_DIR = TEAMS_DIR / "cfo"
CEO_DIR = TEAMS_DIR / "ceo"
GLOBAL_EXCLUSIONS = KB_ROOT / "config" / "exclusions.md"


# Destinations that aren't team-scoped. Rarely change. Kept as a constant so
# the routing table always includes them even if the LLM isn't sure.
SEED_DESTINATIONS = [
    {
        "dir": "shared/partners/",
        "access": "general",
        "scope": (
            "Partner briefings, meeting notes, partnership proposals, "
            "partner-specific due diligence summaries, relationship history"
        ),
        "not": "Compliance/AML internals, treasury figures, personal compensation",
    },
    {
        "dir": "shared/master-knowledge-base.md",
        "access": "general",
        "scope": "Consolidated public knowledge base — products, yields, use cases",
        "not": "Raw meeting notes, sensitive financial details",
    },
    {
        "dir": "shared/recent-news.md",
        "access": "general",
        "scope": "Public announcements, press, product releases, external mentions",
        "not": "Internal-only plans, embargoed content, pre-launch details",
    },
    {
        "dir": "shared/team.md",
        "access": "general",
        "scope": "Team composition, public roles, headcount, fundraising (announced)",
        "not": "Individual compensation, performance reviews",
    },
    {
        "dir": "shared/technical.md",
        "access": "general",
        "scope": "Public-facing technical architecture, chain support, infrastructure overview",
        "not": "Credentials, exploit details, API keys",
    },
    {
        "dir": "wiki/entities/companies/",
        "access": "general",
        "scope": "Synthesized company pages — leads, partners, competitors",
        "not": "Raw meeting transcripts, compliance due diligence",
    },
    {
        "dir": "wiki/concepts/",
        "access": "general",
        "scope": "Cross-cutting concept pages — custody, market-making, regulatory landscape (high-level only)",
        "not": (
            "Jurisdiction-specific legal opinions, country regulatory frameworks, "
            "legislation analysis, foreign jurisdiction laws, compliance methodology, "
            "specific law names (VAUPA, DABA, LFPIORPI, etc.)"
        ),
    },
    {
        "dir": "wiki/markets/",
        "access": "general",
        "scope": "Per-market product pages — Mexico CETES, Korea KTB, etc.",
        "not": "Partner-specific briefings",
    },
    {
        "dir": "teams/ceo/",
        "access": "executive",
        "scope": (
            "Executive-private content: strategic decisions (fundraising, market entry, "
            "pivots, senior hires, org changes), investor & board conversations, "
            "Etherfuse acquisition/company-sale discussions, fundraising and cap-table "
            "terms, personnel decisions (hiring/firing/comp/org), board-level insights, "
            "key private metrics (precise runway, unreleased revenue)"
        ),
        "not": (
            "Public partner briefings (→ shared/partners/), general company status (→ teams/ for "
            "that domain), public-safe regulatory or compliance content (→ teams/cfo/legal/ or "
            "teams/cfo/compliance/), engineering status (→ teams/cto/), marketing campaign details "
            "(→ teams/cmo/), pipeline updates (→ teams/sales/)"
        ),
    },
    {
        "dir": "teams/cfo/compliance/",
        "access": "general",
        "scope": (
            "Public-safe AML/PLD/KYC processes for jurisdictions where Etherfuse issues assets "
            "(Mexico, Kazakhstan), onboarding due diligence requirements, VASP thresholds, "
            "suspicious activity framework summaries, institutional audit matrix, and reusable "
            "compliance process documentation"
        ),
        "not": "Treasury numbers, runway, private financials, Etherfuse fundraising/cap-table counsel, Etherfuse M&A/company-sale legal strategy, acquisition/company-sale discussions about Etherfuse, salary or personnel data",
    },
    {
        "dir": "teams/cfo/legal/",
        "access": "general",
        "scope": (
            "Laws in ALL countries where Etherfuse assets exist — jurisdiction legal opinions "
            "(Mexico, US, Switzerland, Kazakhstan, Brazil, Korea), regulatory framework analysis, "
            "contract summaries, bankruptcy-remoteness opinions, legislation text, public-safe counsel correspondence"
        ),
        "not": "Etherfuse fundraising/cap-table counsel, Etherfuse M&A/company-sale legal strategy, personnel/HR counsel, cap table/valuation, runway, acquisition/company-sale discussions about Etherfuse, salary or personnel data — product/market legal opinions and regulatory analyses ARE in scope",
    },
    {
        "dir": "teams/cfo/wiki/legal/",
        "access": "general",
        "scope": "Public-safe compiled legal pages synthesizing jurisdiction rules, regulatory frameworks, token structures, custody constraints, and market-entry legal context",
        "not": "Etherfuse fundraising/cap-table legal strategy, Etherfuse M&A/company-sale legal strategy, runway, private financials — product/market legal pages ARE in scope",
    },
    {
        "dir": "teams/cfo/wiki/compliance/",
        "access": "general",
        "scope": "Public-safe compiled compliance pages synthesizing KYB/KYC/AML/PLD process requirements, risk methodology, onboarding requirements, and reporting obligations",
        "not": "Private customer dossiers, treasury figures, runway, Etherfuse fundraising/cap-table counsel, salary or personnel data",
    },
    {
        "dir": "teams/cfo/wiki/",
        "access": "finance",
        "scope": "Restricted CFO-sourced synthesized wiki pages not explicitly opened under legal/ or compliance/",
        "not": "Raw compliance or legal source files; public-safe legal/compliance wiki pages",
    },
]


def _read_if_exists(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except Exception:
        return ""


def _gather_team_inputs() -> list[dict]:
    """Collect information.md + exclude.md per team. Silently skips missing dirs."""
    sys.path.insert(0, str(KB_ROOT))
    from lib.access import tier_for_team
    teams = []
    if TEAMS_DIR.exists():
        for team_dir in sorted(TEAMS_DIR.iterdir()):
            if not team_dir.is_dir():
                continue
            info = _read_if_exists(team_dir / "information.md").strip()
            excl = _read_if_exists(team_dir / "exclude.md").strip()
            if not info and not excl:
                # Team with no descriptors (e.g. freshly-created, empty) — skip.
                continue
            teams.append({
                "team": team_dir.name,
                "team_dir": f"teams/{team_dir.name}/",
                "access": tier_for_team(team_dir.name, KB_ROOT),
                "information": info,
                "exclude": excl,
            })
    return teams


def _build_prompt(teams: list[dict], seed: list[dict], global_exclusions: str) -> str:
    parts = [
        "You are building a routing table for a knowledge base. "
        "Every piece of content has one correct destination directory; a lint "
        "pass will use keyword cues from this table to detect misplaced content.",
        "",
        "## Seed destinations (ALWAYS include these rows verbatim — fill in keyword cues):",
        "",
    ]
    for s in seed:
        parts.append(
            f"- `{s['dir']}` (access: {s['access']}) — BELONGS: {s['scope']} — DOES NOT: {s['not']}"
        )
    parts.append("")
    parts.append("## Team directories (include one row per team):")
    parts.append("")
    for t in teams:
        parts.append(f"### {t['team']} → `{t['team_dir']}` (access: {t['access']})")
        if t["information"]:
            parts.append("BELONGS (from information.md):")
            parts.append(t["information"])
        if t["exclude"]:
            parts.append("DOES NOT (from exclude.md):")
            parts.append(t["exclude"])
        parts.append("")
    parts.append("## Global exclusions (apply to every row's 'what doesn't belong'):")
    parts.append(global_exclusions or "(none)")
    parts.append("")
    parts.append(
        "## Output requirements\n"
        "Return ONLY a markdown table with exactly these columns, in this order:\n"
        "| Directory | Access | What belongs here | What does NOT | Keyword cues |\n\n"
        "Rules:\n"
        "- Directory column uses backticks: `teams/cfo/compliance/`\n"
        "- Access column is one of: general, finance, tech, marketing, executive. "
        "For team directories, use the access level shown in the heading (from access.json) — do NOT override it.\n"
        "- 'What belongs' / 'What does NOT' are short phrases separated by semicolons (one sentence max)\n"
        "- Keyword cues: 5-10 lowercase phrases (letters, digits, spaces only — no punctuation), "
        "comma-separated. Each phrase must be a substring the lint pass will look for in file content. "
        "Pick distinctive phrases, not generic ones (e.g. 'aml tiering' beats 'risk'). No quotes, no backticks.\n"
        "- For a piece of content that could belong in multiple directories, the FIRST matching row wins. "
        "Order rows so more specific destinations (e.g. `teams/cfo/compliance/`) appear BEFORE broader ones "
        "(e.g. `shared/master-knowledge-base.md`). Restricted tiers (executive, finance, tech, marketing) "
        "MUST appear before general-tier destinations so ambiguous content defaults to more-restrictive placement.\n"
        "- Do NOT invent directories. Use only the ones listed above.\n"
        "- Do NOT include any prose, preamble, or trailing commentary. Just the table."
    )
    return "\n".join(parts)


def _extract_table(text: str) -> str:
    """Pull out the first markdown table block from the model's response."""
    # Strip code fences if the model wrapped the table in ```markdown ... ```
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n", "", text, count=1)
        text = re.sub(r"\n```\s*$", "", text, count=1)
    lines = text.splitlines()
    # Keep from the first row that starts with a pipe through the last such row.
    start = None
    end = None
    for i, line in enumerate(lines):
        if line.lstrip().startswith("|"):
            if start is None:
                start = i
            end = i
    if start is None:
        return ""
    return "\n".join(lines[start:end + 1])


_KEYWORD_CUE_BLOCKLIST = {
    "wiki/markets/": {
        "cetes",
        "ktb",
        "tesouro",
        "ustry",
        "eurob",
        "gilts",
        "sovereign bond",
        "local currency yield",
        "mexico yield",
        "korea bond",
    },
    "teams/cfo/legal/": {
        "cnbv resolution",
        "dlt act",
        "genius act",
        "law 14478",
        "lfpiorpi",
        "nbk sandbox",
        "regulatory framework",
        "legal opinion",
    },
    "teams/cfo/compliance/": {
        "suspicious activity",
        "reporting obligations",
        "institutional audit matrix",
    },
    "teams/cto/": {
        "architecture decision",
        "integration blocker",
        "rfc",
    },
}

_KEYWORD_CUE_FALLBACKS = {
    "wiki/markets/": [
        "per market page",
        "market overview",
        "market specific yield",
        "product page",
        "market product",
    ],
    "teams/cfo/legal/": [
        "bankruptcy remoteness",
        "comision mercantil",
        "jurisdiction legal",
        "public safe counsel",
        "contract summary",
    ],
    "teams/cfo/compliance/": [
        "aml process",
        "pld obligations",
        "kyc onboarding",
        "vasp threshold",
        "compliance audit",
    ],
    "teams/cto/": [
        "sprint progress",
        "uptime incident",
        "technical debt",
        "security audit",
        "system reliability",
    ],
}


def _sanitize_keyword_cues(table_md: str) -> str:
    """Remove broad keyword cues that create recurring placement false positives."""
    out: list[str] = []
    for line in table_md.splitlines():
        if not line.startswith("| `"):
            out.append(line)
            continue
        parts = line.split("|")
        if len(parts) < 7:
            out.append(line)
            continue
        directory = parts[1].strip().strip("`")
        blocklist = _KEYWORD_CUE_BLOCKLIST.get(directory)
        if not blocklist:
            out.append(line)
            continue
        cues = [cue.strip() for cue in parts[5].split(",") if cue.strip()]
        filtered = [cue for cue in cues if cue.lower() not in blocklist]
        for fallback in _KEYWORD_CUE_FALLBACKS.get(directory, []):
            if len(filtered) >= 5:
                break
            if fallback not in {cue.lower() for cue in filtered}:
                filtered.append(fallback)
        parts[5] = " " + ", ".join(filtered) + " "
        out.append("|".join(parts))
    return "\n".join(out)


def _input_hash(prompt: str) -> str:
    """Stable SHA-256 of the prompt that feeds the LLM call. Used to skip
    the call entirely when inputs haven't changed since last run."""
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]


def _read_input_hash(doc: str) -> str | None:
    """Extract `input_hash:` from the frontmatter of an existing routing doc.
    Returns None if the frontmatter is absent or has no input_hash field."""
    m = re.match(r"^---\n([\s\S]*?)\n---\n", doc or "")
    if not m:
        return None
    for line in m.group(1).splitlines():
        key, _, val = line.partition(":")
        if key.strip() == "input_hash":
            return val.strip() or None
    return None


def _render_document(table_md: str, generated_iso: str,
                     input_hash: str | None = None) -> str:
    ih_line = f"input_hash: {input_hash}\n" if input_hash else ""
    header = (
        "---\n"
        f"generated: {generated_iso}\n"
        "source: scripts/build_routing_table.py\n"
        "do_not_edit: true\n"
        f"{ih_line}"
        "---\n\n"
        "# Knowledge Base Routing Table\n\n"
        "Auto-regenerated nightly by `scripts/build_routing_table.py`. Source of "
        "truth is each team's `information.md` + `exclude.md` and `config/exclusions.md`. "
        "To change rules, edit those files — do NOT edit this one.\n\n"
        "Before placing new research content, find the row whose \"What belongs here\" "
        "best matches the content domain. Keyword cues are used by `scripts/lint_placement.py` "
        "to flag misplaced files during the nightly cron.\n\n"
    )
    return header + table_md.rstrip() + "\n"


def main() -> int:
    # Lazy import so this script's --help / tests don't require the router.
    try:
        from model_router import get_client_and_model_safe, chat as router_chat
    except ImportError as e:
        print(f"[build_routing_table] could not import model_router: {e}", file=sys.stderr)
        return 1

    teams = _gather_team_inputs()
    global_exclusions = _read_if_exists(GLOBAL_EXCLUSIONS).strip()

    # Drop CFO/CEO-specific seed rows if the private repo isn't cloned on
    # this host — without the clone, those directories don't exist locally
    # and the lint can't validate against them. Keep them when present so
    # the routing table matches what's actually served in production.
    has_cfo = (CFO_DIR / ".git").exists() or (CFO_DIR / "information.md").exists()
    has_ceo = (CEO_DIR / ".git").exists() or (CEO_DIR / "information.md").exists()
    seed = [
        s for s in SEED_DESTINATIONS
        if (not s["dir"].startswith("teams/cfo/") or has_cfo)
        and (not s["dir"].startswith("teams/ceo/") or has_ceo)
    ]

    if not teams and not seed:
        print("[build_routing_table] no inputs — skipping")
        return 0

    client, model = get_client_and_model_safe("drafts")
    if client is None:
        print("[build_routing_table] no drafts model available — skipping", file=sys.stderr)
        return 1

    prompt = _build_prompt(teams, seed, global_exclusions)

    # 6a: hash the prompt inputs BEFORE the LLM call. If the inputs are
    # identical to last time, the output will be too — skip the call.
    current_hash = _input_hash(prompt)
    if ROUTING_OUT.exists():
        existing_hash = _read_input_hash(ROUTING_OUT.read_text(encoding="utf-8"))
        if existing_hash and existing_hash == current_hash:
            print(f"[build_routing_table] inputs unchanged (hash {current_hash}) "
                  f"— skipping LLM call")
            return 0

    try:
        response = router_chat(
            client,
            model,
            [
                {
                    "role": "system",
                    "content": (
                        "You produce deterministic, concise routing tables for a "
                        "knowledge base. You never invent destinations and you "
                        "return ONLY markdown table content."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=3000,
            temperature=0.1,
        )
    except Exception as e:
        print(f"[build_routing_table] model call failed: {e}", file=sys.stderr)
        return 1

    table = _sanitize_keyword_cues(_extract_table(response))
    if not table or table.count("\n") < 3:
        print("[build_routing_table] model returned no usable table", file=sys.stderr)
        print(f"  raw head: {response[:300]!r}", file=sys.stderr)
        return 1

    generated_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    new_doc = _render_document(table, generated_iso, input_hash=current_hash)

    # Idempotency: skip the write (and therefore the commit) if only the
    # generated-at timestamp changed. Compare everything BELOW the frontmatter.
    if ROUTING_OUT.exists():
        existing = ROUTING_OUT.read_text(encoding="utf-8")
        existing_body = _strip_frontmatter(existing)
        new_body = _strip_frontmatter(new_doc)
        if existing_body == new_body:
            print(f"[build_routing_table] no change — {ROUTING_OUT.relative_to(KB_ROOT)}")
            return 0

    ROUTING_OUT.parent.mkdir(parents=True, exist_ok=True)
    ROUTING_OUT.write_text(new_doc, encoding="utf-8")
    print(f"[build_routing_table] wrote {ROUTING_OUT.relative_to(KB_ROOT)} "
          f"({len(table.splitlines())} rows)")
    return 0


def _strip_frontmatter(text: str) -> str:
    """Return the document body with any leading --- ... --- block removed."""
    m = re.match(r"^---\n[\s\S]*?\n---\n+", text)
    return text[m.end():] if m else text


if __name__ == "__main__":
    sys.exit(main())
