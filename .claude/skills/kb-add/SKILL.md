---
name: kb-add
description: Add in-hand content to the knowledge base — a partner document, pasted notes, an extracted PDF — with the same classifier routing, redaction, and provenance as ingest. Triggers on "add to KB", "save to knowledge base", "store this", or when the user provides content that should be persisted. If any discovery step is involved (searching, fetching), use /kb-research instead.
---

# Add Content to the Knowledge Base

`/kb-add` is **manual ingest**: the data already exists and is in hand (a partner doc, pasted text, a PDF you've extracted) — no fetcher pulls it and no discovery is needed. It runs the SAME code path as automated ingest, so routing, redaction, trust tagging, and idempotency are identical regardless of how content enters.

## Primary path: `lib.ingest --add`

1. Get the content into a markdown/text file (for PDFs: extract text first; keep the extraction faithful — do not summarize).
2. Run it through the standard ingest machinery:

```bash
# A document file
python3 -m lib.ingest --add /path/to/partner-doc.md --add-source pdf-extract

# Pasted content via stdin
echo "<content>" | python3 -m lib.ingest --add - --add-title "Northwind custody terms"

# Preview the routing decision first
python3 -m lib.ingest --add file.md --dry-run
```

Flags:
- `--add-source authored | pdf-extract | external-research` — provenance (default `authored`)
- `--add-title "..."` — title override (else derived from filename)
- `--add-trust authoritative|corroborated|reported|opinion` — trust hint (defaults: authored/external-research → `authoritative`, pdf-extract → `reported`); the classifier makes the final call
- `--dry-run` — show the routing decision without writing

This applies, automatically, everything the old manual checklist required: `config/routing.md` destination matching, `lib.redact` exclusion redaction (with a `redactions:` frontmatter audit block), team `exclude.md` trust_downgrade/hard_skip rules, cross-domain splits, provenance frontmatter, and idempotent writes. If the classifier is unreachable it falls back to the team inbox with `route_confidence: low` for lint to surface.

## Step 2: Review the routing decision

The command prints where each document landed (path, tier, trust, confidence). Sanity-check it:
- Tier looks right? (When ambiguous the classifier biases restrictive — that's intended.)
- For `hard_skip` matches the artifact is discarded — tell the user what was caught and why.
- If the route looks wrong, re-run with `--dry-run`, then either accept, move the file, or use `--no-classify` to force the inbox and route by hand.

## Step 3: Verify + report

```bash
python3 scripts/lint_placement.py   # advisory placement check
```

Tell the user: what file(s) were created and where, the provenance/trust applied, any redactions or splits, and remind them to `/kb-commit`. The nightly compile delta picks the new file up automatically; for an immediate wiki update, run `python3 scripts/wiki_compile.py focus <entity>`.

## When NOT to use this

- **Any discovery involved** (web search, Drive pull, PDF you still need to find) → `/kb-research` — it preserves raw context; this skill does not.
- **Content lives in a connected source** (Fireflies, Gmail, Slack, Linear, Attio, Telegram) → `/kb-ingest` — pull it properly so provenance points at the real source.
