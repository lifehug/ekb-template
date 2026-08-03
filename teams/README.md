# teams/ — per-person nodes (empty in this template)

One directory per team. Each is both a raw-source tree and the unit of access control:
**tier derives from path**, never from a field inside a document (`config/access.json`
`_team_tiers` for the fallback, `_path_tiers` for longest-prefix overrides).

```
teams/<team>/
├── information.md      # what this person wants captured  (see teams/cto/ for a filled-in example)
├── exclude.md          # trust_downgrade rules + hard_skip rules
├── docs/inbox/<source>/  # fallback landing zone when the classifier can't route an artifact
├── docs/research/      # output from this team's research engines
├── skills/<engine>/    # team-specific research engines (optional)
├── lib/                # team-local Python imported only by that team's engines
└── wiki/               # compiled output for teams that have their own compile pass
```

There is deliberately **no** `scripts/` folder per team — ingest is shared code under
`lib/ingesters/`, driven by each person's root-level `sources.yaml`.

## Private teams live in their own repos

Teams listed in `config/access.json` `_private_teams` are **nested private git repos**
cloned into `teams/<team>/` and listed in the main `.gitignore`. The main repo cannot
see changes inside them, which is why `./kb commit` walks every repo instead of running
one `git commit` at the root. On a fresh clone these directories are simply empty, and
every tool degrades gracefully — missing data is absent, nothing breaks.

## Adding or removing a team

Use `/team add|edit|delete|doctor` (`scripts/team.py`). It keeps `config/access.json`,
`config/teams.md`, the scaffold files above, and local `sources.yaml` validation in sync.
Hand-editing one config file and not the others is the usual way this drifts.
