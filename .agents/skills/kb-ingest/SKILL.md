---
name: kb-ingest
description: Interactive ingest phase of the EKB pipeline — pulls from declared sources (Fireflies, Gmail, Linear, Slack, Attio, Telegram) via lib/ingesters/, classifies and routes each artifact via lib/classify.py, shows decisions for operator confirmation, writes with cross-domain splits when warranted. Shares all routing logic with cron/ingest.sh; the skill's only job is scope negotiation and optional decision overrides. Use when the user says "ingest", "pull [source]", "grab my fireflies", "ingest the meeting I had last Thursday", or wants a filtered/targeted pull.
---

# Interactive ingest — thin shell around `lib/ingest.py`

This skill pulls fresh content from each source listed in `sources.yaml` and routes each artifact to the correct destination based on its content — not the source it came from. The routing decision is made by `lib/classify.py` (LLM-based, default `claude-haiku-4-5`); your job is to negotiate scope with the user, show the classifier's decisions, accept tweaks, and trigger the write.

## Shared code path with cron

`cron/ingest.sh` and this skill **both** call `python3 -m lib.ingest`. Same fetchers (`lib/ingesters/*`), same classifier (`lib/classify.py`), same writer. The difference: cron runs end-to-end without confirmation; this skill runs `--dry-run --save-manifest` first (one LLM call per artifact), shows the operator what the classifier decided, then writes via `--from-manifest` (zero additional LLM calls) after they accept. This guarantees what you approve is exactly what gets written.

Do **not** reimplement classification logic inside this skill. If the classifier is systematically wrong, the fix is to tighten the prompt in `lib/classify.py` or the team configs it reads — not to paper over it here.

## Access tier model (reference)

`config/access.json` and `lib/access.py` define the team → tier map. `ekb-explorer/server.js:levelForPath()` enforces six tiers by directory:

| Tier | Directories | Audience |
|---|---|---|
| `general` | `wiki/`, `shared/`, `teams/sales/`, any team not listed below | Every authenticated `@etherfuse.com` user |
| `finance` | Private CFO paths under `teams/cfo/*` | Explicit grant only |
| `tech` | `teams/cto/*` | Explicit grant only |
| `marketing` | `teams/cmo/*` | Explicit grant only |
| `executive` | `teams/ceo/*` | Explicit grant only |
| `ai` | `teams/ai/*` | Synthesis output only; do not ingest raw artifacts here |

The classifier chooses a destination path; the path determines the tier. The `level:` frontmatter on the written file is derived from the destination directory. `scripts/lint_placement.py` flags any drift from hand edits or legacy files.

Teams listed in `_private_teams` require their nested repo before writes. Today: `cfo`, `ceo`, `ai`. Other tiers can be website-filtered without a private repo unless config says otherwise.

**Leak model:** the failure case is restricted content landing in a broader path and becoming visible too widely. Content determines tier; attendee/source owner is only context. Routine legal/regulatory/compliance knowledge is general-tier by default and may live under opened CFO legal/compliance subtrees. Private finance, treasury posture, runway, fundraising/cap-table, M&A, privileged counsel/tax advice, personnel, or sensitive deal posture requires a sanitized general primary plus a restricted split. If the classifier emits restricted splits but no sanitized primary body, the writer refuses the broader primary instead of storing the full raw artifact.

## `source_trust` (reference)

The classifier also sets `source_trust` on every file. It drives what the wiki compiler is allowed to promote to company-held fact (`authoritative` → facts, `corroborated` → facts with 2+ sources, `reported` → attributed quotes, `opinion` → stays in the raw record). Defaults by source:

| Source | Default | Notes |
|---|---|---|
| Fireflies with external attendee on-topic for their domain | `authoritative` | Classifier inspects attendee list vs meeting topic |
| Fireflies — internal-only, or external attendee off-topic | `reported` | |
| Linear / Attio (structured system of record) | `corroborated` | |
| Gmail general external correspondence | `reported` | |
| Slack / Telegram casual chatter | `opinion` | |
| Authored, research briefs, regulator PDFs | `authoritative` | `/kb-add` and `/kb-research` handle these, not this skill |

Each team's `exclude.md` has a `trust_downgrade` section with narrative rules (interpersonal venting, pre-decision drafts, unverified rumors) that pull the trust down to `opinion`. The classifier applies these.

## Cross-domain splits

When a general-tier artifact contains substantive restricted finance / executive / tech / marketing content, the classifier emits a **sanitized primary** destination plus one or more **splits**. Each split is a standalone file in the more-restrictive tier, with the relevant sub-content extracted into its `body`. Both the primary and every split carry `related:` frontmatter pointing at the others so the connection isn't lost.

Classic example: a partner meeting (general) with jurisdictional legal advice (finance) →
- `shared/partners/<partner>.md` — partner-relationship framing
- `teams/cfo/legal/<country>/YYYY-MM-DD-<topic>.md` — routine public-safe legal/regulatory detail; split privileged/private legal strategy elsewhere

If `teams/cfo/` is missing on a desktop, the safe `shared/` primary can still write; the finance split is deferred. Cron does not silently downgrade restricted writes.

## Steps

### 1. Negotiate scope

From the user's request, derive:

- **Sources** (default: all enabled in `sources.yaml`; filter with `--source fireflies`, etc.)
- **Time range** (default: `7d` or each source's `since` field; override via user's natural-language time — "since last Thursday" → resolved to an absolute date)
- **Single-artifact mode** — if the user describes one specific thing ("the Meta meeting yesterday"), either:
  - Use an MCP tool to find that exact artifact (see below), or
  - Run `lib/ingest.py` with a tight `--since` window and then filter to the matching one.

**Confirm scope back to the user before running.**

### 2. Fetch + classify (dry-run + save manifest)

```bash
MANIFEST=$(mktemp /tmp/ekb-ingest-XXXXXX.jsonl)
python3 -m lib.ingest --source <name> --since <lookback> --dry-run --save-manifest "$MANIFEST"
```

This runs the full pipeline once — classifies every artifact, prints the decision table, writes nothing to the KB. The manifest captures the exact `(artifact, ClassifierResult)` pairs so the live write can replay them without re-calling the LLM.

Output shows, per artifact: the classifier's primary destination, path-derived tier, source_trust, confidence, reason, and any splits. Use this as the decision table to show the user.

For truly scoped single-artifact pulls the MCP tools can be more precise:
- Fireflies → `mcp__claude_ai_Fireflies__fireflies_search` / `fireflies_get_transcript`
- Attio → `mcp__claude_ai_Attio__search-*` / `semantic-search-*`
- Telegram → `mcp__claude_ai_Threadtap__search_telegram`
- Slack → the Slack MCP search tools

If you go the MCP route, hand the result back to `lib/classify.classify()` to get a routing decision (don't invent one). The invocation pattern is in `lib/classify.py:__main__`.

### 3. Review + override with the user

Show the decision table. Let them override:

- **Change a destination:** edit the manifest JSON (it's a `.jsonl` file — one line per artifact) to update `result.primary.path`, then proceed to step 4. The tier is derived from the path during manifest replay.
- **Override tier:** change the destination path to one in the intended tier. Do not edit tier as a separate field; lint will still review low-confidence/overridden routes.
- **Force a skip:** set `result.skip` to a non-empty string on the relevant manifest line.
- **Force a split or merge:** rare; best handled by re-running the dry-run after editing `teams/<team>/exclude.md` or `information.md` to make the rule explicit (it applies next run).
- **Drop to inbox:** only use `--no-classify` when the classifier is unavailable or the user explicitly wants an inbox fallback. Normal ingest writes the best route and lets lint report concerns later.

Always show the user the decisions before you write. Don't write silently.

### 4. Write (from manifest — no re-classification)

```bash
python3 -m lib.ingest --from-manifest "$MANIFEST"
```

Replays the exact decisions captured in the manifest — no LLM call, no non-determinism. Writes each primary + splits, applies redaction via `lib/redact.py`, and emits frontmatter with route confidence.

Delete the manifest after a successful write: `rm "$MANIFEST"`.

### 5. Surface lint flags

Ingest does not run lint automatically. Offer `/kb-lint` as the next desktop skill if the user wants a review queue now. The canary flags are `level-mismatch` and `route-confidence:low`.

### 6. Remind to commit

Say: "Ingest complete. Run `/kb-commit` to push. Private teams write to their nested repos when present; general/main writes stay in the main repo — `/kb-commit` handles every local repo."

Do **not** auto-commit, especially not executive content.

## Inbox promotion

If there are artifacts in `teams/<team>/docs/inbox/<source>/` from a previous cron run where the classifier fell back to inbox (usually because of an API outage), you can walk them manually:

```bash
ls teams/<team>/docs/inbox/*/
```

For each: read the frontmatter, decide the real destination, `git mv` the file, fix the `level:` frontmatter to match, and delete the `inbox` path component. The classifier won't re-classify files already on disk — that's a manual step.

## Examples

**"Ingest my fireflies from the last 3 days"**
→ `python3 -m lib.ingest --source fireflies --since 3d --dry-run`; show decisions; confirm; drop `--dry-run` to commit writes.

**"Pull the Meta meeting I had yesterday"**
→ Single-artifact mode. Use `mcp__claude_ai_Fireflies__fireflies_search` with keyword "Meta" and yesterday's date. Confirm the match. Run the artifact through `lib/classify.classify()` (not a manual guess). Memory says Meta is a sensitive partnership — expect `executive` tier. Write to wherever the classifier lands it.

**"Ingest linear and gmail since last Monday"**
→ `python3 -m lib.ingest --source linear --source gmail --since 2026-04-06 --dry-run`; show the decision table; confirm; write.

**"Ingest the Korea KTB stuff for tomorrow's prep"**
→ `python3 -m lib.ingest --source fireflies --source gmail --source linear --since 7d --dry-run`; then narrow the list to Korea-relevant artifacts (either by re-filtering or asking the user which matter); write only those. Expected destinations: `shared/partners/northwind-securities.md`, `teams/cfo/legal/korea/...`, possibly `wiki/markets/korea-ktb.md` for anything worth promoting.

## What this skill does NOT do

- Does not reimplement routing logic. All classification lives in `lib/classify.py`.
- Does not auto-commit. Finish by suggesting `/kb-commit`.
- Does not write to directories the user doesn't have write access to.
- Does not pull sources the user hasn't declared in `sources.yaml` (or a source with an explicit MCP tool available).
- Does not touch research engines (xscout, linkedin-scout, etc.). Those live in `teams/<team>/skills/` and run independently.
