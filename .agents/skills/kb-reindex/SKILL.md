---
name: kb-reindex
description: Re-index QMD so searches reflect the current markdown — runs `qmd update` (keyword index) then `qmd embed` (semantic embeddings). Use when the user says "reindex qmd", "re-index", "rebuild the search index", "update qmd", or after editing markdown outside the automated ingest/research/fresh flows.
---

# Re-index QMD

Thin wrapper around the `kb` script. **It** owns how QMD is re-indexed — this skill just invokes it and reports. Normally QMD re-indexing happens automatically inside the nightly ingest/research/fresh crons; this skill is for running it on demand on a desktop machine.

## Steps

1. Run:
```bash
./kb reindex
```
This runs `qmd update` (rescans registered collections, keyword index) then `qmd embed` (regenerates semantic embeddings), against the repo root. If QMD isn't installed it no-ops with a message. Do not inline the qmd commands here — `./kb` is the source of truth.

2. Report the result — whether the reindex completed, and surface any failure output verbatim.

3. To confirm it's working, run a quick query and check the snippets are fresh:
```bash
qmd query "etherfuse products and yields" -n 3
```
