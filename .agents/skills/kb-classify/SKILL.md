---
name: kb-classify
description: Run Haiku-based content classification on source files to verify they're in the correct access tier. Use when the user says "classify", "check content tiers", "kb classify", "are files in the right place".
---

# kb-classify — Content Classification

Use an LLM (Haiku) to verify source files are in the correct access tier. Catches semantic misplacement that keyword matching can't.

## What it checks
Canonical source files from `lib/sources.py`: `shared/` plus active, available `teams/<team>/` dirs, excluding generated output, config, logs, scripts, skills, and metadata. New teams participate after `/team add` without editing this skill.

## Tiers
- **general** — products, partners, sales, marketing, public-safe company info, routine legal/regulatory/compliance knowledge, KYB/KYC/AML process docs, partner-safe due diligence
- **finance** — private CFO material: runway/cash/burn, treasury positions, private financial models, valuation/cap table/fundraising terms, sensitive deal economics, privileged legal strategy, privileged tax/legal memos
- **executive** — board materials, strategic/investor, personnel, M&A/acquisition/company-sale discussions, private executive conversations
- **tech** — engineering, architecture, infrastructure
- **marketing** — brand, content, campaigns

## Modes

| Command | What it scans |
|---------|--------------|
| `python3 scripts/lint_classify.py` | Files changed in last 24h |
| `python3 scripts/lint_classify.py --full` | All source files |

## Steps

1. Run `lint_classify.py` with the requested flags
2. For each flag, show:
   - File path
   - Current tier (from directory)
   - Recommended tier (from Haiku)
3. For each flag, ask:
   - **move** — move file to the correct tier directory
   - **keep** — file is fine (suggests keyword additions to routing rules)
   - **split** — file has mixed content, split into public + restricted
   - **skip** — skip for now
4. If "keep": suggest specific additions to the team's `information.md` or `config/exclusions.md` that would prevent this flag
5. After review: `python3 kb commit` if any changes were made

## Notes
- Uses Haiku (cheap, fast) — costs < $0.50 even for a full scan
- This validates routing rules, not just file placement
- Run after `kb-lint` for comprehensive coverage
