# state/ — pipeline state (empty in this template)

Machine-written bookkeeping. None of it is knowledge; all of it is what makes the
pipeline incremental, resumable, and cheap.

```
state/
├── compile-ledger.json      # source hashes, fed-pages index, per-page flags — drives `delta`
├── capsules/                # per-source evidence capsules read by compile instead of full text
├── pending/                 # page writes escalated for human review
├── research-engines/        # per-engine run state
└── *.json                   # linter caches, distill history, notification dedup
```

Two behaviours worth knowing:

- **The ledger is what makes `delta` mean anything.** Compile hashes every source; only
  new or changed ones are propagated, oldest-first, up to `--delta-cap`. Delete the
  ledger and the next run behaves like a full rebuild.
- **Capsules are the default compile input.** Compile reads compact evidence capsules
  rather than full documents; pages that need full fidelity are pinned (`./kb pin`,
  `/kb-pin`) and then read whole.

In the live repo `state/` is committed so the compile machine and the deploy host share
it. Whether that suits you depends on how many machines write to it — see
`docs/compile-machine-runbook.md`.
