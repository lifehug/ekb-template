"""EKB deposit layer — the single blessed write path for research engines.

Every research engine (kb-research, scouts, meeting-prep, any team script that
goes out to learn something) stores what it learned through this module. The
engine's discovery logic is its own; the DEPOSIT is uniform:

- output paths are COMPUTED from the engine registry, never chosen by callers
- frontmatter provenance contract is filled and validated
- redaction (lib.redact) is applied to every body
- writes are idempotent (re-runs with unchanged content write nothing)
- every file is stamped ``deposited: v1`` so compliance is machine-checkable
- invalid deposits are REFUSED with a verbose error explaining the fix —
  written for the AI that will read it and self-correct. Nothing is written
  on refusal.

Registry: config/research-engines.yaml. Contract: config/research-contract.md.
Compliance check: ``python3 scripts/research.py --lint <engine>``.

CLI (for shell scripts / agent skills):
    echo "$content" | python3 -m lib.deposit raw --engine xscout \\
        --source web --source-ref "https://x.com/..." --slug canton-thread
    cat brief.md | python3 -m lib.deposit brief --engine meeting-prep \\
        --slug northwind-2026-06-12 --title "Meeting prep: Northwind" \\
        --source "Fireflies=01X..." --source "web=https://..."
"""

from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

from lib import access

KB_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = KB_ROOT / "config" / "research-engines.yaml"
CONTRACT_DOC = "config/research-contract.md"

DEPOSIT_VERSION = "v1"

VALID_TRUST = ("authoritative", "corroborated", "reported", "opinion")
VALID_RAW_SOURCES = ("web", "pdf-extract", "google-drive", "fireflies", "gmail",
                     "slack", "telegram", "linear", "attio", "x", "linkedin",
                     "external-research", "authored")


class DepositError(Exception):
    """Refusal with a verbose, self-correcting explanation. Nothing was written."""

    def __init__(self, problem: str, why: str, fix: str):
        self.problem, self.why, self.fix = problem, why, fix
        super().__init__(
            f"DepositError: {problem}\n"
            f"  Why: {why}\n"
            f"  Fix: {fix}\n"
            f"Nothing was written. Contract: {CONTRACT_DOC}"
        )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
def load_registry() -> dict:
    try:
        import yaml
    except ImportError:
        raise DepositError(
            "PyYAML is not installed",
            "the engine registry (config/research-engines.yaml) is YAML",
            "pip install pyyaml",
        )
    if not REGISTRY_PATH.exists():
        raise DepositError(
            f"engine registry not found at {REGISTRY_PATH.relative_to(KB_ROOT)}",
            "deposits are only accepted from registered research engines — the "
            "registry is what makes output paths, trust defaults, and lint checkable",
            "create the registry (see config/research-contract.md §Registry) or "
            "run the /new-research-engine skill",
        )
    data = yaml.safe_load(REGISTRY_PATH.read_text()) or {}
    return data.get("engines") or {}


def engine_config(engine: str) -> dict:
    engines = load_registry()
    if engine not in engines:
        known = ", ".join(sorted(engines)) or "(none registered)"
        raise DepositError(
            f"engine '{engine}' is not registered",
            "unregistered engines have no computed output location, trust "
            "default, or lint coverage — their deposits would be untraceable",
            f"add an entry to config/research-engines.yaml (registered: {known}), "
            f"or run the /new-research-engine skill to scaffold one",
        )
    return engines[engine] or {}


# ---------------------------------------------------------------------------
# Paths — computed, never chosen by callers
# ---------------------------------------------------------------------------
def engine_dirs(engine: str, tier: str | None = None) -> tuple[Path, Path]:
    """(brief_dir, raw_dir) for an engine. Standard layout:

    team == shared        → shared/research/            + shared/research/raw/
    team engine           → teams/<team>/docs/research/<engine>/  + .../raw/
    tier finance/executive→ teams/cfo|ceo/docs/research/<engine>/ + .../raw/
                            (guarded — refused when the private repo is absent)

    Every location sits inside the compile source space (lib/sources.py:
    everything under shared/ and teams/ minus its deny-list) — a deposit
    is by construction visible to the next delta.
    """
    cfg = engine_config(engine)
    team = (cfg.get("team") or "shared").strip().lower()
    tier = (tier or cfg.get("tier") or "").strip().lower() or None

    if tier and access.is_restricted_tier(tier):
        team = access.primary_team_for_tier(tier, KB_ROOT)
        if not team:
            raise DepositError(
                f"tier '{tier}' requested but no team maps to that tier",
                "restricted deposits need a declared team directory so access "
                "is enforced by path",
                "add or edit a team in config/access.json with scripts/team.py",
            )
        repo = f"teams/{team}"
        if (access.team_requires_private_repo(team, KB_ROOT)
                and not access.team_has_nested_repo(team, KB_ROOT)):
            raise DepositError(
                f"tier '{tier}' requested but the private repo {repo}/ is not "
                "on this machine",
                f"{tier}-tier content must only ever exist inside the {repo} "
                "nested repo; writing it anywhere else would leak it to the "
                "general tier",
                f"run this engine on a machine with {repo}/ cloned, or use "
                "tier=general if the content is genuinely general",
            )
        base = KB_ROOT / repo / "docs" / "research" / engine
        return base, base / "raw"

    if team == "shared":
        base = KB_ROOT / "shared" / "research"
        return base, base / "raw"

    team_tier = access.tier_for_team(team, KB_ROOT)
    if (access.team_requires_private_repo(team, KB_ROOT)
            and not access.team_has_nested_repo(team, KB_ROOT)):
        raise DepositError(
            f"engine '{engine}' is configured for restricted team '{team}' but "
            f"teams/{team}/ is not cloned as a nested repo",
            "restricted research output must not be written into the main repo",
            f"run this engine on a machine with teams/{team}/ cloned, or change "
            "the engine to team=shared/tier=general if the output is general",
        )
    base = KB_ROOT / "teams" / team / "docs" / "research" / engine
    return base, base / "raw"


def _slugify(s: str, maxlen: int = 80) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").strip().lower()).strip("-")
    return s[:maxlen].rstrip("-")


# ---------------------------------------------------------------------------
# Validation + write
# ---------------------------------------------------------------------------
def _require(value: str, field: str, why: str, example: str) -> str:
    if not (value or "").strip():
        raise DepositError(f"{field} is required and was empty", why,
                           f"pass {field}=... — example: {example}")
    return str(value).strip()


_FM_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)
_STABLE_FIELDS = ("source", "source_ref", "source_date", "source_trust",
                  "produced_by", "level", "title")


def _unchanged(existing: str, new: str) -> bool:
    def split(t):
        m = _FM_RE.match(t)
        if not m:
            return {}, t.strip()
        fm = {}
        for line in m.group(1).splitlines():
            if ":" in line and not line.startswith((" ", "-")):
                k, v = line.split(":", 1)
                fm[k.strip()] = v.strip()
        return fm, t[m.end():].strip()
    ofm, ob = split(existing)
    nfm, nb = split(new)
    return ob == nb and all(ofm.get(k) == nfm.get(k) for k in _STABLE_FIELDS)


def _yq(s: str) -> str:
    return '"' + str(s).replace('"', "'") + '"'


def _write(path: Path, frontmatter: list[str], body: str, dry_run: bool) -> tuple[Path, bool]:
    sys.path.insert(0, str(KB_ROOT))
    from lib import redact
    redacted, redaction_log = redact.apply_exclusions(body, redact.load_default_rules())
    if redaction_log:
        frontmatter = list(frontmatter) + ["redactions:"]
        for r in redaction_log:
            frontmatter += [f"  - category: {r['category']}", f"    count: {r['count']}"]

    content = "---\n" + "\n".join(frontmatter) + "\n---\n\n" + redacted.strip() + "\n"
    if path.exists() and _unchanged(path.read_text(encoding="utf-8", errors="replace"), content):
        return path, False
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return path, True


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def deposit_raw(content: str, *, engine: str, source: str, source_ref: str,
                slug: str, trust: str = "reported", title: str | None = None,
                tier: str | None = None, date: str | None = None,
                dry_run: bool = False) -> Path:
    """Store one piece of fetched external context, verbatim (minimally
    cleaned — never summarized; summaries belong in the brief).
    Returns the written path. Idempotent: unchanged content writes nothing."""
    cfg = engine_config(engine)  # validates registration
    _require(content, "content",
             "an empty raw deposit preserves nothing — the whole point is that "
             "the EKB keeps working when the original URL dies",
             "deposit_raw(page_text, ...)")
    source = _require(source, "source",
                      "compile's trust gating and citations key off provenance",
                      f"one of: {', '.join(VALID_RAW_SOURCES)}")
    if source not in VALID_RAW_SOURCES:
        raise DepositError(
            f"source '{source}' is not a recognized provenance type",
            "provenance must be a known type so trust defaults and lint apply",
            f"use one of: {', '.join(VALID_RAW_SOURCES)}",
        )
    source_ref = _require(source_ref, "source_ref",
                          "every EKB claim must trace to its origin; compile "
                          "cites this field and the wiki inherits it as the "
                          "citation target",
                          'source_ref="https://..." or a transcript id or the '
                          "query that produced this content")
    if trust not in VALID_TRUST:
        raise DepositError(
            f"trust '{trust}' is not a valid source_trust",
            "trust controls whether the wiki may state this as fact or only "
            "quote it (raw external content is almost always 'reported')",
            f"use one of: {', '.join(VALID_TRUST)}",
        )
    slug = _slugify(_require(slug, "slug", "filenames must be deterministic so "
                             "re-runs are idempotent", 'slug="canton-custody-thread"'))
    today = date or dt.date.today().isoformat()

    _, raw_dir = engine_dirs(engine, tier)
    path = raw_dir / f"{today}-{slug}.md"
    fm = [
        f"source: {source}",
        f"source_ref: {_yq(source_ref)}",
        f"source_date: {today}",
        f"source_trust: {trust}",
        f"produced_by: {engine}",
        f"deposited: {DEPOSIT_VERSION}",
    ]
    if title:
        fm.insert(0, f"title: {_yq(title)}")
    path, _ = _write(path, fm, content, dry_run)
    return path


def deposit_brief(body: str, *, engine: str, slug: str, title: str,
                  sources: list, related: list | None = None,
                  trust: str | None = None, tier: str | None = None,
                  audience: str = "internal", triggered_by: str = "ad-hoc",
                  draft: bool = False, date: str | None = None,
                  dry_run: bool = False) -> Path:
    """Store an engine's synthesized output (brief, briefing, prep doc).

    The deposit is the mandatory output of every research task. Deliverables
    (PDF, OpenClaw message, Linear comment) are optional and should be RENDERED
    FROM this deposit, never written instead of it.

    sources: list of {label, ref} dicts or "label=ref" strings — at least one.
    draft=True marks a brief produced without its primary source pass
    (trust forced to 'reported', status: draft, route_confidence: low).
    """
    cfg = engine_config(engine)
    _require(body, "body", "an empty brief feeds compile nothing",
             "deposit_brief(markdown_body, ...)")
    title = _require(title, "title", "the brief's human-readable name",
                     'title="Meeting prep: Northwind"')
    slug = _slugify(_require(slug, "slug", "filenames must be deterministic so "
                             "revisions overwrite instead of accumulating",
                             'slug="korea-ktb-distribution-options"'))

    norm_sources = []
    for s in sources or []:
        if isinstance(s, dict) and s.get("ref"):
            norm_sources.append({"label": s.get("label", "source"), "ref": s["ref"]})
        elif isinstance(s, str) and s.strip():
            label, _, ref = s.partition("=")
            norm_sources.append({"label": label.strip(), "ref": (ref or label).strip()})
    if not norm_sources:
        raise DepositError(
            "sources is required and was empty",
            "a brief with no sources is an unsupported assertion — every "
            "finding must trace to at least one labeled source",
            'pass sources=[{"label": "Fireflies", "ref": "01X..."}] or '
            'CLI --source "label=ref" (repeatable)',
        )

    trust = trust or cfg.get("trust_default") or "reported"
    if trust not in VALID_TRUST:
        raise DepositError(
            f"trust '{trust}' is not a valid source_trust",
            "trust controls whether the wiki may state findings as fact",
            f"use one of: {', '.join(VALID_TRUST)}",
        )
    if draft:
        trust = "reported"

    today = date or dt.date.today().isoformat()
    brief_dir, _ = engine_dirs(engine, tier)
    path = brief_dir / f"{slug}.md"

    team = (cfg.get("team") or "shared").strip().lower()
    level = (tier or cfg.get("tier") or
             ("general" if team == "shared" else access.tier_for_team(team, KB_ROOT)))

    fm = [
        f"title: {_yq(title)}",
        "type: research",
        "source: external-research",
        f"source_ref: {_yq(f'{engine}: {slug}')}",
        f"source_date: {today}",
        f"source_trust: {trust}",
        f"level: {level}",
        f"produced_by: {engine}",
        f"deposited: {DEPOSIT_VERSION}",
        f"audience: {_yq(audience)}",
        f"triggered_by: {_yq(triggered_by)}",
    ]
    if draft:
        fm += ["status: draft"]
    if related:
        fm.append("related:")
        fm += [f"  - {_yq(str(r))}" for r in related]
    fm.append("sources:")
    for s in norm_sources:
        fm += [f"  - label: {_yq(s['label'])}", f"    ref: {_yq(s['ref'])}"]

    path, _ = _write(path, fm, body, dry_run)
    return path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _main() -> int:
    import argparse
    p = argparse.ArgumentParser(
        prog="python3 -m lib.deposit",
        description="EKB deposit layer — store research engine output (body on stdin)")
    sub = p.add_subparsers(dest="kind", required=True)

    pr = sub.add_parser("raw", help="store fetched external context, verbatim")
    pr.add_argument("--engine", required=True)
    pr.add_argument("--source", required=True)
    pr.add_argument("--source-ref", required=True)
    pr.add_argument("--slug", required=True)
    pr.add_argument("--trust", default="reported")
    pr.add_argument("--title", default=None)
    pr.add_argument("--tier", default=None)
    pr.add_argument("--dry-run", action="store_true")

    pb = sub.add_parser("brief", help="store the engine's synthesized output")
    pb.add_argument("--engine", required=True)
    pb.add_argument("--slug", required=True)
    pb.add_argument("--title", required=True)
    pb.add_argument("--source", action="append", default=[],
                    help='repeatable: "label=ref"')
    pb.add_argument("--related", action="append", default=[])
    pb.add_argument("--trust", default=None)
    pb.add_argument("--tier", default=None)
    pb.add_argument("--audience", default="internal")
    pb.add_argument("--triggered-by", default="ad-hoc")
    pb.add_argument("--draft", action="store_true")
    pb.add_argument("--dry-run", action="store_true")

    args = p.parse_args()
    body = sys.stdin.read()
    try:
        if args.kind == "raw":
            path = deposit_raw(body, engine=args.engine, source=args.source,
                               source_ref=args.source_ref, slug=args.slug,
                               trust=args.trust, title=args.title,
                               tier=args.tier, dry_run=args.dry_run)
        else:
            path = deposit_brief(body, engine=args.engine, slug=args.slug,
                                 title=args.title, sources=args.source,
                                 related=args.related, trust=args.trust,
                                 tier=args.tier, audience=args.audience,
                                 triggered_by=args.triggered_by,
                                 draft=args.draft, dry_run=args.dry_run)
    except DepositError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(path.relative_to(KB_ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
