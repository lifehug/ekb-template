---
name: team
description: Manage EKB teams — add, edit, delete/deactivate, or validate team/access/source configuration. Use when the user says "add a team", "edit team access", "delete a team", "team doctor", or asks how to keep team source files and access config in sync.
argument-hint: "add|edit|delete|doctor <team> [--tier T] [--owner O] [--focus F] [--reads a,b] [--private|--public]"
---

# Team Lifecycle

This skill manages team metadata and access routing through the canonical script:

```bash
python3 scripts/team.py add <team> --tier <tier> --owner "<name>" --focus "<scope>" --reads ceo,cfo [--private|--public]
python3 scripts/team.py edit <team> [--tier <tier>] [--owner "<name>"] [--focus "<scope>"] [--reads ceo,cfo] [--private|--public]
python3 scripts/team.py delete <team>
python3 scripts/team.py doctor
```

Equivalent wrapper:

```bash
./kb team add|edit|delete|doctor ...
```

## Model

- Content tier is declared by path via `config/access.json`.
- `sources.yaml` is local per person/machine and says what that person pulls.
- Repo presence only says whether this machine can touch a team now.
- Teams in `_private_teams` require `teams/<team>/` to be cloned as a nested repo before writes.
- Delete means deactivate by default: existing files stay in place and keep their access tier, but the team stops participating in new source scanning/routing context.

## Add

Collect:

- team slug
- tier: `general`, `finance`, `tech`, `marketing`, `executive`, or `ai`
- owner
- scope/focus
- readable teams
- whether it requires a nested private repo

Run the script. It updates `config/access.json`, `config/teams.md`, scaffolds `teams/<team>/information.md`, `exclude.md`, `docs/inbox`, `docs/research`, `skills`, and `lib`, then runs doctor.

## Edit

Use edit for owner/scope/access/tier/private-repo changes. If the tier changes, remind the user to review existing files because path-derived `level:` and Explorer visibility may change.

## Delete

Use delete to deactivate. Do not remove files manually. If the user wants physical file removal or migration, treat that as a separate explicit migration plan after doctor passes.

## Doctor

Run doctor after any team change and before committing. It validates:

- team tiers use known access levels
- private teams have matching tier entries
- private team dirs are nested git repos when present
- local `sources.yaml` team is declared and active
- active teams are represented in `config/teams.md`

## Output

Summarize changed config and any doctor warnings/errors. Finish by suggesting `/kb-commit` only after doctor passes.
