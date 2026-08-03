# EKB Research — Runbook

How to queue research questions, understand what happens overnight, and get
richer output interactively.

> **Commissioning via an AI agent:** open a Claude Code / Codex session and say:
> *"I want to queue a research question into the EKB. Follow docs/research-runbook.md
> to add it to the right queue and confirm it will run tonight."*

---

## How it works

A research task is a single crisp question. The pipeline:

1. **QMD lookup** — checks what the KB already knows (avoids re-researching)
2. **Web search** — live queries via Grok (built-in search)
3. **Fetch** — pulls content from each relevant result
4. **Store raw** — saves extracted content to `shared/research/raw/`
5. **Synthesize** — writes a brief using the analysis model
6. **Deposit** — routes the brief to `shared/research/<slug>.md`
7. **Compile** — the nightly delta picks it up and propagates it to wiki pages

Output lands in `shared/research/` and is compiled into the wiki the same night
(the research cron runs at 1:45 AM, before the 2:30 AM compile delta).

### Queue vs. standing engines

What's on this page is **Archetype A — the draining queue**: one-off questions,
answered once, then moved to `completed:`. That's the right home for any
"find me X" task — you don't build an engine for it, you queue it.

**Archetype B — standing engines** are not queued. They regenerate their own
work-list from live state every run and never drain. They each have their own
`run.py --auto` + a `cron/<engine>.sh` wrapper (see `config/research-contract.md`
§"Two archetypes"):

- **`fresh`** (`/kb-fresh`, `cron/fresh.sh`) — volatile-data engine. On a TTL
  cadence it deposits raw market snapshots plus
  `shared/research/fresh-volatile-market-data.md`, and renders `shared/volatile.md`
  for existing wiki citations.
- **`upgrade`** (`/kb-upgrade`, `cron/upgrade.sh`) — trust-upgrade engine. Each run
  walks the lowest-trust, highest-importance wiki pages (the same ones
  `scripts/lint_trust.py` flags in the Review Hub → Trust tab), hunts corroborating
  sources (QMD → web), and deposits them so the next compile cites them and
  `scripts/page_trust.py` recomputes the page's trust upward. Deposit-only — it
  never edits pages directly.

Both run **before** the nightly compile delta so their deposits land in the wiki
the same night.

---

## Two ways to run research

### Option A — Shared team queue (simplest, async)

Add a question to `shared/research/queue.yaml`, commit, and push.
The compile machine processes it that night.

```yaml
# shared/research/queue.yaml
queue:
  - question: "What is Brale's revenue model for MXNe?"
    slug: brale-mxne-revenue-model
    sources: [web, ekb]
    for: internal
    tier: general          # general | finance | executive | tech | marketing
    requested_by: your-name
```

Then:
```bash
./kb commit
```

That's it. Check `shared/research/<slug>.md` the next morning.

**Field reference:**

| Field | Required | Description |
|-------|----------|-------------|
| `question` | ✅ | One crisp, answerable question. Narrow beats broad. |
| `slug` | ✅ | Output filename — lowercase, hyphenated (e.g. `brale-revenue-model`) |
| `sources` | ✅ | `[web, ekb]` for unattended. Add `google-drive`, `fireflies`, etc. for interactive only. |
| `for` | | Audience — default `internal` |
| `tier` | | Content tier: `general`, `finance`, `executive`, `tech`, `marketing`. Controls which wiki section it compiles into. Default `general`. |
| `requested_by` | | Your name — appears in the brief's metadata |

**Source options for unattended (cron):** `web`, `ekb`

**Source options for interactive only** (`/kb-research`): `google-drive`, `fireflies`, `gmail`, `linear`, `slack`, `telegram`, `attio`

---

### Option B — Per-machine queue (private questions)

Same format, but in `research-queue.yaml` at the repo root (gitignored).
Only your machine processes this queue — good for sensitive or personal questions
that shouldn't be visible to teammates.

```bash
cp research-queue.yaml.example research-queue.yaml
# Edit research-queue.yaml, add your questions
```

Runs automatically on any machine that has the research cron installed
(compile machine has it at 1:45 AM nightly).

To run it manually right now:
```bash
cd ~/ekb && source .env && python3 scripts/research.py --queue
```

---

### Option C — Interactive skill (richest output)

For questions that need non-web sources (Fireflies transcripts, Drive docs,
emails) or where you want to interact with the research in real time:

```bash
cd ~/ekb && claude
```

Then:
```
/kb-research What is Brale's revenue model for MXNe?
```

The interactive path has full MCP access — it can read Drive files, search
Fireflies transcripts, pull Gmail threads, and combine everything into a brief.
Results are written to `shared/research/` and committed when you're done.

Use this when:
- Your question needs internal sources (meetings, emails, docs)
- You want to iterate on the question in real time
- The unattended run returned a thin brief (web didn't have enough)

---

## Running a single question now (command line)

```bash
cd ~/ekb && source .env && python3 scripts/research.py \
  --question "What is the current KTB yield vs CETES?" \
  --sources web,ekb \
  --slug ktb-vs-cetes-yield \
  --for internal
```

Add `--dry-run` to see the plan without writing anything.

---

## What good questions look like

✅ **Good** — specific, answerable, scoped:
- "What are the top 5 tokenized T-bill providers and their AUM?"
- "What is Brale's custody model and revenue share structure?"
- "What regulatory approvals does Northwind Securities need to distribute KRWQ?"

❌ **Too broad** — split into multiple questions:
- "Tell me everything about tokenized bonds"
- "Research all our competitors"

**Rule of thumb:** if the answer would be longer than one page, split it.

---

## Where output goes

| Tier | Output path |
|------|-------------|
| `general` | `shared/research/<slug>.md` |
| `finance` | `teams/cfo/docs/research/<slug>.md` |
| `executive` | `teams/ceo/docs/research/<slug>.md` |
| `tech` | `teams/cto/docs/research/<slug>.md` |
| `marketing` | `teams/cmo/docs/research/<slug>.md` |

Teams listed in `config/access.json` `_private_teams` only write on machines
that have the matching nested repo cloned. Missing private-team output is
deferred/skipped; it is never downgraded into `shared/`.

---

## Checking on completed research

```bash
# List completed items in the shared queue
grep -A 3 "completed_at" ~/ekb/shared/research/queue.yaml

# Browse recent briefs
ls -lt ~/ekb/shared/research/*.md | head -10

# Search across all research
qmd query "brale revenue model" -c ekb-shared
```

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| Brief is thin / generic | Web didn't have enough — use `/kb-research` with `fireflies` or `google-drive` sources |
| `research.py --queue` does nothing | Check `research-queue.yaml` has items in `queue:` (not `completed:`) |
| Output went to wrong tier | Check `tier:` field in the queue entry; re-run with correct tier |
| Cron didn't run | Check `cron/research.log`; confirm lock isn't stuck (`ls cron/.compile.lock`) |
| QMD returns nothing | Run `qmd embed` to rebuild embeddings |
