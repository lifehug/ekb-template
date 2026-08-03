# shared/ — general-tier raw sources (empty in this template)

Raw, full-fidelity source documents that every team can read. This is one half of the
compiler's input space (the other half is `teams/<team>/`); the definition lives in
`lib/sources.py` and is declared exactly once, there.

```
shared/
├── partners/       # per-partner notes and meeting records
├── products/       # product and instrument descriptions
├── meetings/       # general-tier meeting records
├── research/       # synthesized briefs from /kb-research
│   └── raw/        # verbatim fetched context behind those briefs
├── ecosystems/     # ecosystem and chain landscape notes
├── events/         # conferences, launches
└── volatile.md     # rendered by the Fresh engine; the citation target for volatile figures
```

Every file needs provenance frontmatter — ingest writes it, hand-authored files must
include it:

```yaml
---
source: fireflies | linear | gmail | slack | attio | authored | external-research | pdf-extract
source_ref: "transcript-id, issue-id, path, or description"
source_date: YYYY-MM-DD
source_trust: authoritative | corroborated | reported | opinion
---
```

`source_trust` is the epistemic gate: `authoritative` can become stated fact on a wiki
page, `reported` can only ever be an attributed quote, `opinion` never surfaces. A file
missing the field is treated as `reported`.

Where a given piece of content belongs is decided by `config/routing.md`, not by
preference.
