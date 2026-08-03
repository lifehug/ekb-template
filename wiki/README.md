# wiki/ — compiled output (empty in this template)

**Nothing here is hand-written.** Every page in this tree is written and maintained by
`scripts/wiki_compile.py`, which reads the raw sources under `shared/` and `teams/`
and synthesizes them into cross-referenced pages. Humans curate sources and direct
analysis; the compiler owns the prose.

`wiki/SCHEMA.md` is the exception — it is the governance document the compiler and any
agent must read before writing a page. It ships filled in.

```
wiki/
├── SCHEMA.md              # page templates, citation rules, trust gating (read this first)
├── index.md               # master index — generated
├── log.md                 # append-only compilation changelog — generated
├── entities/companies/    # one page per lead, partner, or competitor
├── entities/people/       # key external contacts
├── concepts/              # domains of knowledge (custody, regulatory, …) — AI-maintained
├── markets/               # one page per country
├── comparisons/           # head-to-head analyses
└── theses/                # human-seeded standing questions, continually re-answered
```

`wiki/` is **output, never compile input** — the compiler must not read its own writing
back as a source. The same rule applies to each `teams/<team>/wiki/`.

To populate it: get sources in (`/kb-ingest`, `/kb-research`, `/kb-add`), then run
`cron/compile.sh delta` or `/kb-compile`.
