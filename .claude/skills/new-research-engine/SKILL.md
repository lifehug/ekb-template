---
name: new-research-engine
description: Scaffold a new EKB research engine that complies with the Research Engine Contract — registry entry, deposit-based template script, optional skill wrapper, cron line, lint until green. Use when the user says "build a research engine/script/scout/watcher", "new research task", "make a script that researches X", or any team asks for a tool that goes out to gather information and store it in the EKB.
---

# New Research Engine

Scaffold a tool that goes out to learn something and stores it in the EKB.
**Authority: `config/research-contract.md`** — read it first; this skill is the
guided path through it.

## Step 1 — Interview (batch these questions, don't drip them)

1. **Name** (lowercase-hyphenated, e.g. `competitor-watch`) and one-line purpose.
2. **Owning team** — shared | cmo | cto | sales | cfo | ceo. Determines output
   location and tier (see contract §3).
3. **Discovery sources** — what does it read? (web, X, LinkedIn, Fireflies, an
   API…) This shapes the engine's unique logic; the contract doesn't constrain it.
4. **Raw deposits** — store fetched context verbatim (default yes), or is this a
   high-volume feed where briefing-only is the right call (`deposits_raw: false`)?
5. **Trust default** — propose it, user confirms: synthesis over cited sources →
   `authoritative`; briefings over social/unverified feeds → `reported`.
6. **Schedule** — cron interval, manual-only, or both (default shape is both).
7. **Deliverables** — besides the deposit (mandatory), does the user want a
   rendered output? (OpenClaw/Telegram message, PDF, Linear comment — flexible,
   always rendered FROM the deposit.)

## Step 2 — Register

Append to `config/research-engines.yaml` (field docs are in the file):

```yaml
  <name>:
    team: <team>
    kind: skill+script
    entry: teams/<team>/skills/<name>/run.py
    deposits_raw: true|false
    trust_default: <confirmed in step 1>
    description: <one line>
```

## Step 3 — Scaffold the script

Default shape: script with `--auto` for cron, importable for the skill.
Template (`teams/<team>/skills/<name>/run.py`):

```python
#!/usr/bin/env python3
"""<name> — <purpose>. Research Engine Contract v1 (config/research-contract.md)."""
import argparse, sys
from datetime import date
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parents[3]  # adjust to reach repo root
sys.path.insert(0, str(KB_ROOT))
from lib.deposit import deposit_raw, deposit_brief, DepositError

ENGINE = "<name>"

def discover() -> list[dict]:
    """YOUR unique logic: fetch from APIs/web/MCP. Return findings as
    [{"content": ..., "source": "web", "source_ref": url, "slug": ...}]."""
    raise NotImplementedError

def synthesize(findings) -> str:
    """YOUR synthesis (use scripts/model_router.py roles if an LLM helps)."""
    raise NotImplementedError

def run(auto: bool = False, dry_run: bool = False) -> Path | None:
    findings = discover()
    if not findings:
        return None
    raw_paths = [deposit_raw(f["content"], engine=ENGINE, source=f["source"],
                             source_ref=f["source_ref"], slug=f["slug"],
                             dry_run=dry_run)
                 for f in findings]          # skip if deposits_raw: false
    brief = synthesize(findings)
    return deposit_brief(
        brief, engine=ENGINE,
        slug=f"{ENGINE}-{date.today().isoformat()}",
        title=f"<Title> — {date.today().isoformat()}",
        sources=[{"label": f["slug"], "ref": f["source_ref"]} for f in findings],
        related=[str(p) for p in raw_paths],
        triggered_by="cron" if auto else "manual", dry_run=dry_run)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    try:
        out = run(auto=args.auto, dry_run=args.dry_run)
        print(out or "nothing new")
    except DepositError as e:
        print(e, file=sys.stderr); sys.exit(1)
```

Rules while filling it in: never construct output paths or write KB files
directly — only `deposit_*`. Deliverables (PDF/message) are rendered from the
deposited markdown afterward. Fix any `DepositError` per its message; never
bypass it.

## Step 4 — Optional skill wrapper

If interactive use is wanted, create `.claude/skills/<name>/SKILL.md` (and the
`.agents/skills/<name>/` mirror + `agents/openai.yaml`) — a thin wrapper that
runs the script and presents results. Keep all logic in the script.

## Step 5 — Certify, wire, hand off

```bash
python3 teams/<team>/skills/<name>/run.py --dry-run   # exercise it
python3 scripts/research.py --lint <name>             # iterate until COMPLIANT
```

Then: suggest the cron line (`0 6 * * * python3 /path/teams/<team>/skills/<name>/run.py --auto`),
remind about any env vars/API keys it needs in `.env`, and `/kb-commit`.
The nightly lint sweep watches the engine for drift from here on.
