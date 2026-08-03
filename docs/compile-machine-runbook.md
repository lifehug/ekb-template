# EKB Compile Machine — Setup Runbook

Goal: one always-on machine that runs the full unattended EKB pipeline and
delivers a **continuously improving knowledge base** — new evidence propagated
nightly (delta), every page revisited and ratcheted upward over time (walk),
and cross-corpus connections accumulating in the ai tier (synthesize) — all
inside a fixed dollar budget.

> **Commissioning via an AI agent:** open a Claude Code / Codex session on the
> target machine and say: *"Set up this machine as the EKB compile machine by
> following docs/compile-machine-runbook.md end to end. Stop and ask me for
> credentials (SSH key approval, ANTHROPIC_API_KEY) when you reach them; run
> every verification step and show me the results before installing the
> crontab."* Everything below is written to be executed by an agent with a
> human supplying secrets.

What this machine runs nightly, unattended:

```
[teammates' machines]  1:00  ingest        → their sources pushed to git
[this machine]         1:00  ingest        → YOUR sources (Gmail/Fireflies/Slack/…)
[this machine]         1:45  research      → queued questions → briefs + raw context
[this machine]         2:00  lint          → advisory placement report
[this machine]         2:15  fresh         → volatile-data deposits + rendered volatile view
[this machine]         2:30  compile delta → propagate new sources to wiki pages
[this machine]         3:00  compile walk  → budgeted maintenance: stale pages,
                                             contradictions, theses re-answered
[this machine]         3:30  synthesize    → neighborhood probes → teams/ai/
                                             (sized for FULL graph coverage monthly)
[Dave's machine]       manual deploy       → fly.dev (host-guarded; NOT here)
```

Each loop is incremental (per-machine ledger), budget-capped (dollars), and
gated (accept-only-if-better) — so every night the wiki is strictly better or
unchanged, never degraded, and spend is predictable.

---

## 0. Machine prerequisites

- Always-on Linux or macOS box (mini PC, home server, or small VPS).
- Python 3.10+, git, cron. ~5 GB disk is plenty.
- Decide the timezone: the cron times below assume the machine's local time
  matches the team's (ingest finishes by ~2:00).

```bash
python3 --version   # >= 3.10
git --version
```

## 1. Clone the repos (main + private nested)

The private repos clone INSIDE the main working tree (they're gitignored
there). Use credentials with push access to all of them — a dedicated GitHub
machine user or fine-grained PATs scoped to the four repos.

```bash
# SSH key for this machine, added to GitHub (or use HTTPS + PATs)
ssh-keygen -t ed25519 -C "ekb-compile-machine"
# → add ~/.ssh/id_ed25519.pub to GitHub

git clone git@github.com:etherfuse/etherfuse-knowledge.git ~/ekb
cd ~/ekb
git clone git@github.com:lifehug/etherfuse-knowledge-cfo.git teams/cfo
git clone git@github.com:lifehug/etherfuse-knowledge-ceo.git teams/ceo
git clone git@github.com:lifehug/etherfuse-knowledge-ai.git  teams/ai

git config --global user.name  "EKB Compile Bot"
git config --global user.email "ekb-bot@etherfuse.com"

# Sanity: pull + push round-trip across all four repos
./kb pull && ./kb push
```

Why all four matter here: compile reads declared source tiers that are
available on this machine. Private teams in `config/access.json`
`_private_teams` participate only when their nested repo is cloned, and
restricted sources never feed general wiki pages. CFO writes
`teams/cfo/wiki/`, CEO writes `teams/ceo/wiki/`; synthesize reads everything
available and writes ONLY `teams/ai/synthesis/`.
Without `teams/ai/`, synth exits without writing — by design.

## 2. Python dependencies

```bash
cd ~/ekb
pip3 install -r requirements.txt
# Optional fallback provider (model router falls back if Anthropic errors):
pip3 install openai
```

## 3. `.env` — keys and budgets

Create `~/ekb/.env` (gitignored):

```bash
# Required — compile + synthesize run on Anthropic models
ANTHROPIC_API_KEY=sk-ant-...

# Optional fallback chain (scripts/models.yaml)
# OPENAI_API_KEY=sk-...

# Required only because YOUR ingest runs on this machine (§6b) — one key per
# enabled source in sources.yaml:
KB_TEAM=ceo
PERSON_ID=dave
FIREFLIES_API_KEY=...
SLACK_USER_TOKEN=...
THREADTAP_API_KEY=...
# LINEAR_API_KEY=...   ATTIO_API_KEY=...
# Gmail uses OAuth, not a key — run /setup-gmail once on this machine
```

Budgets need no setup to start. Compile defaults to `$10` per run
(`--budget-usd`, or `EKB_COMPILE_BUDGET_USD` if you need a machine-wide
override); synth defaults to `$4`. Tune spend by putting `--budget-usd` on the
cron line where the schedule is visible. Each run meters its actual token cost
and stops cleanly at the cap; anything unfinished is retried automatically the
next night (the ledger only marks completed work).

## 4. Verify model routing

```bash
cd ~/ekb
python3 scripts/model_router.py --role extraction --ping   # Sonnet
python3 scripts/model_router.py --role merge --ping        # Sonnet
python3 scripts/model_router.py --role judge --ping        # Haiku
python3 scripts/model_router.py --role synthesis --ping    # Opus
```

All four should resolve and answer. If a role falls back to `openclaw`, the
key isn't being picked up — check `.env` is at the repo root.

## 5. Smoke tests (no spend / tiny spend)

```bash
# Free — exercises collection, ledger, batching, orchestration:
python3 scripts/wiki_compile.py delta --dry-run
python3 scripts/wiki_compile.py walk --dry-run --walk-cap 3
python3 scripts/synthesize.py --dry-run --probes 1

# Tiny budget — one real focused compile, end to end through the judge gate:
python3 scripts/wiki_compile.py focus etherfuse --budget-usd 0.50
git -C . diff --stat wiki/   # see what changed; wiki/log.md has the cost line
```

## 6. Seed the ledger (one-time)

The first delta sees the ENTIRE corpus as new (~800+ files with the private
repos present). Run it once, attended, with a one-time budget:

```bash
python3 scripts/wiki_compile.py delta --budget-usd 15
```

If the budget runs out mid-way that is fine — unprocessed sources stay
unmarked and the next run picks them up where it stopped. Re-run with another
budget allowance until it reports a small delta. From then on, nightly deltas
cost roughly $0–2.

Alternative: a true full rebuild instead of delta-seeding —
`python3 scripts/wiki_compile.py full --budget-usd 40` (checkpointed; safe to
interrupt and resume; also runs the concept/finance archive sweeps and all
market + thesis passes). Use this when you want the wiki re-derived from zero
rather than incrementally seeded. Expect ~$25–40.

Check the result:

```bash
tail -40 wiki/log.md                       # cost + what was created/updated
python3 -c "import json; d=json.load(open('state/compile-ledger.json')); \
print(len(d['sources']), 'sources tracked,', len(d['pages']), 'pages tracked')"
./kb commit                                # push the seeded wiki
```

First synthesis sweep: no special action needed — the nightly synth cron
(sized below) covers the entire entity graph over the first month, hottest
neighborhoods first. To compress the first sweep into days instead, run
`python3 scripts/synthesize.py --probes 50 --budget-usd 40` a few evenings.

## 6b. Ingest and this machine

Ingest is the upstream stage and **runs on each person's machine, not here** —
it needs their personal credentials (Gmail OAuth, Fireflies/Slack/Linear/Attio
keys) and their per-person `sources.yaml`. The machines connect only through
git: teammates' 1:00 AM ingests push raw sources; this machine's 2:30 pull
picks them all up. Anything ingest writes (tonight or three weeks from now,
on any machine, via cron or the /kb-ingest skill) is automatically part of
the next delta.

Overlapping ingest windows are free: ingest re-pulls with lookback windows
(e.g. `since: 2d` nightly) and skips rewriting artifacts whose body and
compile-relevant frontmatter are unchanged, and the delta hash covers only
the compile-visible content — so a re-fetched-but-unchanged artifact costs
zero compile budget. A grown transcript or a changed source_trust still
re-enters the delta, as it should.

**YOUR ingest runs on this machine** (decided 2026-06-10 — the box is
self-contained for Dave's sources). Setup, once:

1. Source credentials into `.env` (see §3) — one key per source you enable.
2. `./kb onboard` to generate `sources.yaml` (or copy your tuned one from
   another machine — it's gitignored, per-machine). Set every source's
   `since: 2d` for the nightly cadence — the code default (7d) is for ad-hoc
   runs and would re-fetch + re-classify six stale days every night
   (harmless to the KB thanks to idempotent writes, but wasted API and
   classifier calls).
3. Gmail: run `/setup-gmail` in a Claude Code session on this machine
   (OAuth flow; writes `~/.ekb_gmail_credentials.json`).
4. Test: `python3 -m lib.ingest --dry-run` — shows what would be pulled and
   where the classifier routes it, writes nothing.
5. The Stage 1 cron line is in §7.

**What to tell teammates** (their sources stay on THEIR machines — their
credentials never live here):

> Run `./kb onboard` on your machine — it sets up your sources and offers to
> install the nightly ingest cron (1:00 AM Mon–Sat). That's it. Your ingest
> must finish + push by ~2:15 so the 2:30 compile picks it up; if your machine
> is asleep, nothing is lost — your content rides the next night's compile.
> You can also `/kb-ingest` interactively any time (re-pulls are free).

Timing contract for ALL ingests (yours + theirs): pushed before the 2:30
pull → compiled that night. Later → next night, or run an on-demand
`python3 scripts/wiki_compile.py focus <entity>` for an existing page, or
`python3 scripts/wiki_compile.py delta` to create/propagate new pages.

**Fresh (volatile data) runs HERE, not on teammates' machines** —
`cron/fresh.sh` at 2:15 runs the Fresh research engine, deposits raw source
snapshots plus `shared/research/fresh-volatile-market-data.md`, renders
`shared/volatile.md`, commits, and pushes. Because the delta keys off
compile-visible content, the 2:30 run then propagates the new numbers to every
wiki page citing them. Manual-refresh entries it can't scrape are flagged in
the deposited brief and short status output.

## 7. Install the crontab

```bash
crontab -e
```

```cron
# ---- EKB pipeline (compile machine) — see docs/compile-architecture.md ----
# Stage 1: YOUR ingest (teammates run theirs on their own machines at the
# same hour via kb onboard)
0 1 * * 1-6 /home/USER/ekb/cron/ingest.sh
# Research queue (team queue: shared/research/queue.yaml) — before delta so
# fresh briefs compile the same night
45 1 * * *  /home/USER/ekb/cron/research.sh
# Stage 2: advisory lint report
0 2 * * *   /home/USER/ekb/cron/lint.sh
# Volatile data research engine (yields/rates/TVL) — before delta so updated
# numbers propagate to the wiki pages that cite them the same night
15 2 * * *  /home/USER/ekb/cron/fresh.sh
# Stage 3: propagate new sources (cheap; scales with ingest volume)
30 2 * * *  /home/USER/ekb/cron/compile.sh delta
# Stage 3: maintenance walk — the continuous-improvement loop
# (tune spend here, e.g.: compile.sh walk --budget-usd 8)
0 3 * * *   /home/USER/ekb/cron/compile.sh walk
# Stage 3b: synthesis probes (ai tier; downstream of compile)
# Sized for FULL graph coverage monthly: ~530 neighborhoods / 30 nights ≈ 18-20
# probes/night at ~$0.30 avg → $6 cap. (Lighter default: bare synth.sh = 4
# probes/$4.) Calibrate after week one: grep "Synthesize complete" cron/synth.log
30 3 * * *  /home/USER/ekb/cron/synth.sh --probes 20 --budget-usd 6

# Later, to move toward real-time: hourly daytime ticks (same total budget,
# spread out). Uncomment when wanted — no code change needed.
# 0 9-18 * * 1-5  /home/USER/ekb/cron/compile.sh walk --budget-usd 0.50
```

Notes:
- `compile.sh` and `synth.sh` share a lockfile (`cron/.compile.lock`) — if a
  run overlong, the next stage exits silently and catches up tomorrow. No
  babysitting needed.
- `cron/compile.log` rotates before each compile run when it exceeds 5 MiB,
  keeping 5 old files by default. Override with `EKB_COMPILE_LOG_MAX_BYTES`
  and `EKB_COMPILE_LOG_ROTATIONS` in the cron environment. `wiki/log.md`
  remains append-only because it is the durable compile changelog.
- Every cron pulls all repos first and `./kb commit`s after, so the wiki,
  finance wiki, and ai-tier findings all land in git automatically.
- **Do NOT add deploy here.** Deploy stays manual on Dave's machine
  (host-guarded) — the fly.dev image COPYs private team repos from local disk
  and multiple deployers would race.
- If cron's environment doesn't load your shell profile, the scripts read
  `.env` at the repo root themselves — no PATH gymnastics required beyond
  `python3` being resolvable.

## 8. What "continuous improvement" looks like, mechanically

- **Delta** keeps the wiki current: a Fireflies transcript ingested at 1:00 is
  on the company page by ~2:35.
- **Walk** ratchets quality: each tick takes ~25–30 pages — flagged
  contradictions first, then active deals and pinned pages, then the stalest
  pages, with a 15% random slice so nothing starves. Every rewrite must pass
  the judge gate, so a page can only improve or stay put. At default budget
  the entire ~580-page wiki cycles every ~3 weeks while hot pages refresh
  every few days.
- **Synthesize** compounds: 3–4 neighborhood probes/night ≈ the whole entity
  graph covered monthly, forever, with claim-hash dedup so only NEW
  connections are written. `teams/ai/synthesis/` is the curve that should
  keep bending up.

## 9. Monitoring (5 minutes a week)

```bash
tail -100 ~/ekb/cron/compile.log     # nightly runs + per-run cost
ls -lh ~/ekb/cron/compile.log*       # runtime log rotation state
tail -50  ~/ekb/cron/synth.log
tail -60  ~/ekb/wiki/log.md          # cost lines, GATE rejections, contradictions
grep -c "judge_escalated" ~/ekb/state/compile-ledger.json   # human-review queue
```

Weekly checklist:
1. Scan `wiki/log.md` for **GATE rejections/escalations** — escalations are
   judgment calls the AI deliberately left to a human (e.g. removing a claim).
   Review the flagged pages; edit by hand or `focus` them.
2. Skim new `teams/ai/synthesis/` findings — graduate the good ones, delete
   the duds (deleting is fine; the claim hash prevents re-creation).
3. `./kb lint-review` for placement flags.
4. Glance at the cost lines. If walk consistently exhausts its budget with a
   long queue, add `--budget-usd <n>` to its cron line; if it finishes under
   budget, you're at steady state.
5. Synth calibration (week one): `grep "Synthesize complete" cron/synth.log`
   shows probes run + actual $/night. Tune `--budget-usd` on the synth cron
   line so ~18-20 probes/night actually complete (monthly full coverage).
   Total pipeline spend at these settings: ~$11-13/day.

## 10. Recovery and growth

- **Machine dies / ledger lost:** clone everything again per §1–3 and re-seed
  per §6. The ledger is disposable state — the wiki and sources in git are
  the truth. Worst case is one expensive re-seed run.
- **Wiki page went bad anyway:** `git log -p wiki/entities/companies/x.md`
  and revert; then `focus x` to rebuild it properly.
- **Schema change / deep corruption:** `python3 scripts/wiki_compile.py full`
  (checkpointed — safe to interrupt and resume).
- **Toward real time:** uncomment the daytime walk line; later, shrink the
  delta interval. Budgets, not code, are the throttle.
- **One compile machine only.** Never run these crons on a second host —
  compile writes would race. The lockfile only protects same-host overlap.
