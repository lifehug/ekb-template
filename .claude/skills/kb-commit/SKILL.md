---
name: kb-commit
description: Commit and push knowledge base changes to git across the main repo and any nested private repos. Use when the user says "commit", "push", "save to git".
---

# Commit and Push

Thin wrapper around the `kb` script. **It** owns which repos exist and how they're committed — this skill just invokes it and reports.

## Steps

1. Run:
```bash
./kb commit
```
This stages, commits (timestamped message), and pushes the main repo plus every nested private repo present on the machine. Repos with no clone or no changes are skipped silently. Do not enumerate or hardcode the repo list here — `./kb` is the source of truth.

2. Report the result — which repos were committed and how many files changed.

3. If a push is rejected (remote moved), reconcile with the same wrapper:
```bash
./kb pull && ./kb push
```

> **Conflict markers:** if a file shows `UU` (unmerged) from a prior stash-pop/rebase, resolve it before committing (e.g. `git checkout --ours <file>` for generated/log files like `wiki/log.md`, `wiki/placement-lint.md`, `logs/ingest.log`) — otherwise `git add -A` commits the `<<<<<<<` markers into the file.
