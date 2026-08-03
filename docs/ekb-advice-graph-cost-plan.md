# EKB Advice, Relationship Graph, and Cost Plan

Status: draft for discussion. Created 2026-06-27.

## Why This Document Exists

This plan captures the follow-up from reviewing GBrain in the context of the
Etherfuse Knowledge Base. The goal is not to adopt GBrain wholesale, make GPT
the core system, or weaken the existing EKB architecture. The goal is to
identify the few ideas worth stealing because they directly improve what matters
most for Etherfuse:

1. EKB remains the truthful source of company knowledge.
2. EKB becomes better at finding relationships people would miss.
3. EKB gives Dave and the team better advice from that truth.
4. EKB reduces synthesis and compile cost over time.

Speed, UI polish, and broad client support matter, but they are secondary to
truth, relationship intelligence, advice quality, and cost discipline.

## Reference Links

External references reviewed:

- X post/article that triggered the review:
  https://x.com/mem0ai/status/2070541048527609885?s=46
- GBrain repository:
  https://github.com/garrytan/gbrain
- GBrain README:
  https://github.com/garrytan/gbrain/blob/master/README.md
- GBrain company brain tutorial:
  https://github.com/garrytan/gbrain/blob/master/docs/tutorials/company-brain.md
- GBrain recommended schema:
  https://github.com/garrytan/gbrain/blob/master/docs/GBRAIN_RECOMMENDED_SCHEMA.md
- GBrain skillpack reference:
  https://github.com/garrytan/gbrain/blob/master/docs/GBRAIN_SKILLPACK.md
- GBrain guardrails:
  https://github.com/garrytan/gbrain/blob/master/docs/guardrails.md
- GBrain contradiction probe:
  https://github.com/garrytan/gbrain/blob/master/docs/contradictions.md
- GBrain eval bench docs:
  https://github.com/garrytan/gbrain/blob/master/docs/eval-bench.md
- GBrain benchmark snapshot:
  https://github.com/garrytan/gbrain-evals/blob/main/docs/benchmarks/2026-05-23-v0.40.6.0-snapshot.md

Local EKB references:

- [EKB README](../README.md)
- [EKB mission](../config/MISSION.md)
- [EKB operating instructions](../CLAUDE.md)
- [EKB agent instructions](../AGENTS.md)
- [Compile architecture](compile-architecture.md)
- [Compile leanness plan](compile-leanness-plan.md)
- [Research engine contract](../config/research-contract.md)
- [Research engine registry](../config/research-engines.yaml)
- [Access helpers](../lib/access.py)
- [Deposit layer](../lib/deposit.py)
- [User-facing features](user-facing-features.md)

## Current Judgment

Do not replace EKB with GBrain.

EKB is better as the canonical Etherfuse system of record. It has path-derived
access tiers, private nested repos, deposit-only research writes, redaction,
source trust, raw source retention, compile, walk, synthesis, and deploy. Those
are the right primitives for a regulated company knowledge base.

GBrain is better as an agent execution and relationship-query substrate. Its
strongest reusable ideas are:

- query-time "think" answers with citations and gap analysis;
- a typed relationship graph that can answer questions search cannot;
- source-scoped multi-user access surfaces;
- a skillpack / cron / job model for turning memory into actions;
- eval and cost gates around retrieval and synthesis quality.

The plan is to steal those ideas selectively while preserving EKB's invariants.

## Non-Negotiable EKB Invariants

Any implementation must preserve these rules:

1. EKB remains the system of record.
2. Raw source material stays faithful, provenance-backed, and traceable.
3. Access tier is derived from path, not model output and not repo presence.
4. Restricted content never broadens because a private repo is absent.
5. Research and discovered external context enter through `lib.deposit`.
6. Manual in-hand content enters through the ingest/add path, not ad hoc files.
7. Redaction and hard-skip rules remain mandatory.
8. `source_trust` controls what compile may state as fact.
9. Compile maintains canonical wiki pages; advice mode consumes them.
10. Synthesis output must be cited, auditable, and explicit about gaps.
11. Cost savings must not come from deleting truthful source material.

## What EKB Already Does Best

EKB's strongest existing properties:

- It preserves source material as durable Markdown with provenance.
- It compiles raw data into maintained company truth instead of re-deriving
  everything at query time.
- It has access-aware source routing and private team repo support.
- It distinguishes authoritative, corroborated, reported, and opinion sources.
- It has a compile/walk model that improves pages over time.
- It has a synthesis layer that finds non-obvious cross-corpus opportunities.
- It has a research engine contract that makes new external knowledge compound.
- It has an Explorer surface and QMD index for search and browsing.

The work below should make those strengths easier to query, cheaper to run, and
more useful for advice.

## What To Steal From GBrain

### 1. A First-Class `ekb think` / Advice Mode

GBrain's most important UX pattern is the distinction between raw search and a
"think" answer. EKB should have the same distinction, but grounded in EKB's
compiled wiki, source trust, citations, and access tiers.

Proposed shape:

```text
Question
-> classify intent
-> retrieve compiled wiki pages
-> retrieve relevant raw sources
-> expand through relationship graph
-> synthesize answer with citations
-> show confidence, gaps, stale areas, and next actions
-> optionally save as a deposited research brief
```

This should not replace compile. Compile maintains durable truth. Advice mode
uses that truth to help Dave and the team decide what to do.

Required answer sections:

- Answer: direct answer to the question.
- Recommendation: what to do, if the question asks for advice.
- Evidence: cited pages and source files.
- Relationship path: why these sources/entities are connected.
- Gaps: what EKB does not know, what is stale, or what is only inferred.
- Counterpoint: strongest reason the recommendation may be wrong.
- Next actions: concrete follow-ups, owners when known, and source gaps to fill.
- Confidence: high / medium / low with a short reason.
- Cost receipt: model path, rough token/cost, cache hits if available.

Candidate commands:

```bash
./kb think "What should I do about Airwallex?"
python3 scripts/think.py "What are the best unworked market opportunities?"
python3 scripts/think.py --save --slug airwallex-local-currency-yield
```

Potential surfaces:

- CLI first.
- Explorer Ask integration second.
- Telegram/OpenClaw message third.
- Scoped MCP tool later if team-client access becomes a priority.

### 2. A Materialized Relationship Graph

EKB already contains relationships in prose, wiki links, citations, timelines,
meeting attendees, source refs, and synthesis pages. The missing piece is a
first-class graph index that makes those relationships queryable without paying
an LLM to infer them every time.

Important: the graph is a generated view, not a new source of truth.

Proposed graph edge schema:

```yaml
subject_type: person | company | market | product | source | meeting | concept | team | action | claim
subject_id: "wiki/entities/companies/airwallex.md"
predicate: mentions | works_at | attended | introduced_to | blocks | enables | distributes | competes_with | needs | owns_action | cites | feeds
object_type: person | company | market | product | source | meeting | concept | team | action | claim
object_id: "wiki/markets/philippines.md"
source_path: "shared/meetings/..."
source_ref: "fireflies:..."
source_trust: authoritative | corroborated | reported | opinion
confidence: deterministic | high | medium | low
observed_at: YYYY-MM-DD
valid_from: YYYY-MM-DD
valid_until: YYYY-MM-DD | null
origin: wikilink | citation | frontmatter | source_ref | meeting_attendee | action_item | llm_extraction
```

Deterministic extraction should come first:

- Markdown wiki links.
- Existing citations and source references.
- Frontmatter fields.
- Compile ledger `source -> page` relationships.
- Meeting attendee names where available.
- Checkbox action items.
- Company/person page paths.
- Product/market mentions from known controlled vocabularies.

LLM extraction should be a later phase and should be eval-gated.

Candidate implementation:

```bash
python3 scripts/build_relationship_graph.py --dry-run
python3 scripts/build_relationship_graph.py
python3 scripts/graph_query.py "Which partners unlock several roadmap markets?"
```

Possible storage:

- `state/relationship-graph.sqlite` for generated local graph state.
- `state/relationship-graph.jsonl` for a portable audit export.
- Optional summary pages under `wiki/` only when a human-readable view is useful.

Do not hand-author graph data as truth. Regenerate it from sources and compiled
pages.

### 3. Gap Analysis As A Standard Output

Advice should not only answer. It should say what EKB cannot yet support.

Required gap types:

- Missing source: EKB has no source on the claim.
- Stale source: latest source is older than a threshold for the domain.
- Weak source: answer relies on reported/opinion material.
- Conflict: two sources disagree.
- Access gap: answer may be incomplete because the caller lacks a tier.
- Relationship gap: likely related entity has no edge or no page.
- Action gap: an open thread has no owner, due date, or next step.

This improves trust and creates a work queue for better data.

### 4. Cost And Quality Eval Gates

GBrain's strongest engineering discipline is treating retrieval quality as a
testable product contract. EKB should do the same for advice, graph traversal,
and cost.

Create an EKB eval set with:

- Common questions Dave asks.
- Expected source pages.
- Expected relationship paths.
- Restricted-content negative tests.
- Expected "I do not know" answers.
- Expected advice shape.
- Cost budget per answer type.

Example eval categories:

| Eval family | What it protects |
|---|---|
| Source recall | Does the right page/source appear? |
| Relationship recall | Does the graph surface the non-obvious connection? |
| Citation grounding | Is every important claim cited? |
| Gap honesty | Does the answer admit missing/stale data? |
| Access isolation | Does restricted content stay hidden? |
| Cost regression | Did a change make answers materially more expensive? |
| Advice quality | Does the recommendation follow from the evidence? |

Candidate files:

```text
evals/advice/questions.yaml
evals/advice/qrels.yaml
evals/advice/access-negative.yaml
scripts/eval_advice.py
scripts/eval_graph.py
```

Candidate commands:

```bash
python3 scripts/eval_advice.py --limit 25
python3 scripts/eval_graph.py --qrels evals/advice/qrels.yaml
python3 scripts/eval_advice.py --cost-report
```

Do not ship graph LLM extraction or a new advice model path until the relevant
eval gates exist.

### 5. Cost-Aware Model Routing

The goal is not simply cheaper output. The goal is cheaper output that keeps or
improves truth and advice quality.

Recommended routing order:

1. Deterministic path: exact wiki/source lookup, graph traversal, cached answer.
2. Cheap retrieval: QMD lexical/vector, BM25, path/title aliases.
3. Small model: classify intent, summarize small source sets, detect gaps.
4. Strong model: synthesize strategic advice, resolve conflicts, reason across
   many relationship paths.
5. Extended thinking: only for synthesis probes or high-stakes strategic advice.

Strong model escalation should require one of:

- strategic/advice question;
- conflicting evidence;
- cross-domain graph traversal;
- low confidence from cheap path;
- explicit user request for deeper reasoning.

Cost receipt should be persisted in logs, not source artifacts.

Potential log path:

```text
logs/advice-runs/YYYY-MM.jsonl
```

The log should contain metadata only: timestamp, question hash, mode, model,
tokens, approximate cost, retrieved paths, answer confidence. It must not store
private answer bodies unless routed through the normal source/deposit rules.

### 6. Team Execution Surfaces

GBrain's company tutorial is useful less because of its exact stack and more
because it describes a better adoption/execution shape.

EKB should eventually give each teammate:

- scoped access to Ask/Think;
- a personal or team context profile;
- recurring digests;
- open-loop review;
- meeting prep and follow-up workflows;
- role-specific skills;
- clear write paths that always go through EKB ingest/deposit.

Possible per-person/team context shape:

```text
teams/<team>/user.md                 # team or user operating context
teams/<team>/docs/digests/           # generated digests if appropriate
teams/<team>/docs/open-loops/        # follow-ups and action queues
teams/<team>/docs/research/<engine>/ # existing research output pattern
```

Do not create private per-person areas until access/tier implications are clear.
Use existing team tiers first.

### 7. Optional Read-Only GBrain Pilot

This is optional and lower priority.

If tested, GBrain should be run read-only against a safe subset of EKB:

- `wiki/`
- `shared/research/`
- selected public-safe `shared/` files

Do not point it at private nested repos for the first pilot. Do not let it write
back into EKB. Measure whether its graph/search/think output beats QMD plus the
future `ekb think` prototype.

Pilot questions:

- Does GBrain retrieve better relationship paths than QMD?
- Does its answer quality beat a simple EKB Think prototype?
- Does its graph extraction find useful edges we do not already compile?
- Is the added operational stack worth it?

Default answer until proven otherwise: borrow ideas, not infrastructure.

## Things Not To Steal

Do not copy these blindly:

- Direct writes outside EKB deposit/ingest.
- Fail-open guardrails for sensitive content.
- A generic schema that conflicts with EKB routing/access tiers.
- A new database as the system of record.
- Personal-brain conventions that weaken company source trust.
- A broad public OSS dependency in the core EKB path without eval proof.
- Query-time synthesis as a replacement for durable compiled truth.

## Implementation Phases

### Phase 0: Baseline And Guardrails

Goal: create the measurement and safety boundary before building new features.

Tasks:

1. Define 25-50 real EKB questions Dave asks.
2. For each question, record expected source pages and expected restricted
   behavior.
3. Add cost logging for current Explorer Ask / QMD answer paths if available.
4. Create negative tests for finance/executive/ai tier leakage.
5. Document the difference between compile truth and advice output.

Done when:

- There is a repeatable eval command.
- At least one access-leak negative test fails if filtering is removed.
- Current average answer cost has a baseline.

### Phase 1: Deterministic Relationship Graph

Goal: materialize relationships that already exist in EKB without LLM calls.

Tasks:

1. Build graph from wiki links, citations, compile ledger, source refs, and
   frontmatter.
2. Add edge provenance and source trust to every edge.
3. Add a small CLI for graph inspection.
4. Add evals for expected relationship paths.
5. Add graph export for Explorer or Think consumption.

Done when:

- Common relationship questions can be answered without a model call.
- Every edge points back to a source path or compiled page.
- Eval covers at least 20 expected relationships.

### Phase 2: `ekb think` Prototype

Goal: answer strategic/advice questions using EKB truth plus graph context.

Tasks:

1. Build `scripts/think.py` around QMD, wiki pages, raw citations, and graph
   neighborhoods.
2. Enforce the answer schema: answer, recommendation, evidence, relationships,
   gaps, counterpoint, next actions, confidence, cost receipt.
3. Route by access tier before synthesis.
4. Add cheap/strong model routing.
5. Add `--save` only through deposit or research brief workflow.

Done when:

- Dave can ask 10 real strategic questions and get cited recommendations.
- The answer explicitly says what EKB does not know.
- No answer body becomes source material unless saved through deposit.

### Phase 3: Cost Optimization

Goal: make synthesis cheaper without reducing truth.

Tasks:

1. Prefer compiled wiki and graph before raw source chunks.
2. Cache stable prompts and source bundles.
3. Add query/result cache keyed by question class, access tier, and source
   freshness.
4. Use small models for intent/gap classification.
5. Use strong models only for strategic synthesis and conflicts.
6. Report per-answer cost.

Done when:

- Advice eval quality is flat or better.
- Cost per common answer falls materially.
- Expensive model calls have an explainable escalation reason.

### Phase 4: Team Execution

Goal: turn EKB advice into team workflows.

Candidate workflows:

- Daily open-loop digest.
- Pre-meeting prep.
- Post-meeting follow-up.
- Deal/account "what changed" digest.
- Research queue triage.
- Trust-upgrade recommendations.
- Synthesis opportunity review.

Tasks:

1. Pick one team workflow to prototype.
2. Ensure it reads EKB first.
3. Ensure writes go through ingest/deposit.
4. Add a role/access check.
5. Add a human review step before external messages are sent.

Done when:

- A teammate can use EKB to decide what to do next without learning repo internals.
- The workflow deposits or cites everything it learns.

### Phase 5: Explorer / MCP Surface

Goal: make Think and graph usable without local shell access.

Possible surfaces:

- Explorer Ask: advice mode toggle.
- Explorer graph-neighborhood view on company/person pages.
- Scoped MCP tools for Codex/Claude/Cursor.
- Telegram/OpenClaw command for Dave.

This phase should wait until the CLI prototype and access evals are solid.

## Proposed Priority Order

P0:

1. Advice eval set and cost baseline.
2. Deterministic relationship graph.
3. `ekb think` CLI prototype.

P1:

4. Gap analysis standard output.
5. Cost-aware model routing.
6. Explorer Ask integration.

P2:

7. Team execution skills/digests.
8. Scoped MCP tools.
9. Read-only GBrain pilot.

## Open Questions For Dave

1. What are the 25 questions EKB must answer exceptionally well?
2. Should advice output be saved by default, or only on explicit `--save`?
3. Which relationship types matter most first: partner-product, partner-market,
   person-company, open-loop-owner, or source-page?
4. Should the first advice mode optimize for Dave only, or team-wide use?
5. What is an acceptable cost per strategic advice answer?
6. Should graph state be local generated state only, or should a summary be
   committed for Explorer/deploy?
7. Which team workflow would produce the fastest execution win?
8. What confidence threshold should trigger "ask a human" instead of advice?
9. Should synthesis findings feed advice directly, or require a compile/review
   pass first?
10. Should private-tier advice ever cite source filenames to users without that
    tier, or should it say only that restricted context exists?

## Acceptance Criteria

This plan is successful if:

1. EKB remains the trusted source of truth.
2. Advice answers are more useful than search results.
3. Relationship paths expose non-obvious connections.
4. Every claim remains traceable.
5. Gaps are explicit, not hidden.
6. Restricted content stays restricted.
7. Cost per useful answer drops or becomes predictable.
8. Team workflows produce concrete next actions.
9. The system gets better through evals, not vibes.

## Short Version

Keep EKB as the truth layer. Steal from GBrain only the parts that make truth
more actionable:

- a typed relationship graph;
- a `think` / advice surface;
- explicit gap analysis;
- retrieval and advice evals;
- cost-aware model routing;
- teammate execution workflows.

Do not replace EKB. Make EKB smarter, cheaper, and more useful for decisions.
