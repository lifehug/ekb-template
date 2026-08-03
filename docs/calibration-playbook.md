# EKB Calibration Playbook

Point an AI at this document to tune the pipeline's budgets against reality:
*"Run the calibration playbook (docs/calibration-playbook.md) and recommend
budget changes."* It walks from **actuals → per-unit costs → coverage math →
a recommendation with the tradeoff stated** ("raise X, expect Y" / "you can
cut X and still complete in Z days"). Estimates below are the 2026-06-10
baselines; replace them with measured numbers as they accumulate in the
§Calibration Log.

## Baseline estimates (2026-06-10 — unmeasured, replace with actuals)

Reference prices: Haiku $1/$5, Sonnet $3/$15, Opus $5/$25 per MTok in/out.

| Unit of work | Model | Est. cost | Notes |
|---|---|---|---|
| Delta, per night | Sonnet+Haiku | $0–2 | scales with new sources (~5–40/night) |
| Walk page pass | Sonnet + Haiku judge | $0.15–0.25 | thesis re-answer on Opus ≈ $0.60 |
| Synthesis probe | Opus + thinking | ~$0.30 avg | light ~$0.10–0.20, dense (capped) ~$0.75–1.25 |
| Judge call | Haiku | ~$0.01 | rides every accepted/rejected write |
| Full rebuild (one-time) | mixed | $25–40 | checkpointed |

| Dial (cron flag) | Setting | Coverage target |
|---|---|---|
| `compile.sh delta` | default cap $10; tune with `--budget-usd` | all new sources, nightly |
| `compile.sh walk` | default cap $10; tune with `--budget-usd` and `--walk-cap 30` | full wiki (~580 pages) every ~3 weeks; hot pages every few days |
| `synth.sh --probes 20 --budget-usd 6` | $6 | full graph (~530 neighborhoods) every ~30 days |
| **Total** | | **~$11–13/day ceiling** |

## Step 1 — Gather actuals (run these)

```bash
cd ~/ekb
# Per-run cost lines (calls · tokens · $ / cap), newest last:
grep -h "Wiki compile complete" cron/compile.log | tail -30
grep -h "Synthesize complete"  cron/synth.log   | tail -30
# What each run did (created/updated/rejected/skipped + cost):
grep -A3 "Wiki compile · mode=" wiki/log.md | tail -60
# Coverage state:
python3 - << 'EOF'
import json
d = json.load(open("state/compile-ledger.json"))
pages = d["pages"]; synth = d["synthesis"]["neighborhoods_visited"]
flags = sum(len(p.get("flags", [])) for p in pages.values())
print(f"pages tracked: {len(pages)}  open flags: {flags}")
print(f"neighborhoods probed: {len(synth)}")
EOF
```

Compute per-unit actuals: **walk $/page** = run cost ÷ pages maintained;
**synth $/probe** = run cost ÷ probes; **delta $/night** = mean of last 14;
**duplicate-claim rate** = "duplicate claim skipped" lines ÷ probes;
**gate rejection rate** = rejected ÷ (maintained + rejected).

## Step 2 — Recompute coverage from actuals

```
walk:  pages/night  = min(max_pages, walk_budget / $per_page)
       cycle_days   = total_pages / pages_per_night
synth: probes/night = min(--probes, synth_budget / $per_probe)
       sweep_days   = neighborhoods / probes_per_night
```

Present both against the targets (wiki ≤ 21 days, graph ≤ 30 days).

## Step 3 — Decision guide (the tradeoffs, per dial)

State every recommendation in this form: **change → expected effect → cost
delta → what you give up.** Examples of the reasoning to apply:

**Walk**
- `cycle_days` well under 21 AND skip-rate high (most passes "no material
  change") → **cut budget**: "reduce walk to $X; full cycle still completes in
  ~Y days; saves ~$Z/month; tradeoff: stale-page latency rises from A to B
  days." High skip-rate means money is re-reading clean pages — cutting is
  nearly free.
- `cycle_days` > 21 OR open flags growing week-over-week → **raise budget or
  max-pages**: "raise walk to $X → cycle drops to ~Y days and the flag backlog
  clears in ~Z nights; +$W/month." Flags aging past ~7 days is the strongest
  raise signal — contradictions are the queue that must not back up.
- Gate rejection rate > ~15% → **not a budget problem**: rejections waste the
  merge call but signal prompt/model issues; inspect `judge_rejected` reasons
  in the ledger before touching dollars.

**Synthesis**
- `sweep_days` > 30 → raise `--budget-usd` (and `--probes` — remember the
  count cap binds too): "to hit 30 days you need ~N probes/night ≈ $X."
- Duplicate-claim rate climbing past ~50% on re-sweeps → the graph is
  saturating between visits → **cut**: "drop to --probes N / $X; sweep
  lengthens to ~45 days; new-findings/month roughly unchanged because probes
  were mostly rediscovering." New-findings-per-probe is the real KPI — spend
  should track it, not coverage for its own sake.
- A few dense neighborhoods eating the budget (one probe ≈ $1+) → consider a
  lower `cap_chars` before more dollars.

**Delta**
- Hitting the $2 cap on most nights → backlog carries over safely (unmarked
  sources retry), but freshness slips a day → raise to actual nightly need;
  this dial should simply equal reality, it has no quality tradeoff.
- Far under cap → leave it; delta cost is demand-driven.

**Cross-checks before recommending more spend anywhere:** prompt caching and
Batches API (~50% off overnight work) are unimplemented multipliers — if the
ask is >1.5× current spend, implementing those first may be the better
recommendation.

## Step 4 — Apply + record

Changes go on the **cron lines** (visible next to the schedule), never env
vars. Append every change here:

## Calibration Log

| Date | Dial | Old → New | Measured basis | Expected effect |
|---|---|---|---|---|
| 2026-06-10 | synth | $4/4 probes → $6/20 probes | estimate only | full graph sweep ~30 days |
| _(next calibration here)_ | | | | |

Cadence: first calibration after **7 nights** of cron runs; second at 30 days
(first full sweep done); then quarterly or whenever the corpus grows ~2×.
