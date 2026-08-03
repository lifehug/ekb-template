#!/usr/bin/env python3
"""Manage EKB teams and keep team/access config in sync.

Examples:
  python3 scripts/team.py add partnerships --tier general --owner "TBD" --focus "Partner operations" --reads sales,ceo
  python3 scripts/team.py edit cmo --tier marketing --private
  python3 scripts/team.py delete partnerships
  python3 scripts/team.py doctor
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
ACCESS_PATH = KB_ROOT / "config" / "access.json"
TEAMS_MD = KB_ROOT / "config" / "teams.md"
SOURCES_YAML = KB_ROOT / "sources.yaml"

sys.path.insert(0, str(KB_ROOT))
from lib import access  # noqa: E402

TEAM_ORDER = ["ceo", "cfo", "cto", "cmo", "sales"]
SYSTEM_TEAMS = {"ai"}


def _slug_team(value: str) -> str:
    team = re.sub(r"[^a-z0-9_-]+", "-", (value or "").strip().lower()).strip("-")
    if not team:
        raise SystemExit("team name is required")
    if team.startswith("_"):
        raise SystemExit("team names may not start with '_'")
    return team


def _load_access() -> dict:
    return json.loads(ACCESS_PATH.read_text(encoding="utf-8"))


def _save_access(cfg: dict) -> None:
    ACCESS_PATH.write_text(json.dumps(cfg, indent=2, sort_keys=False) + "\n",
                           encoding="utf-8")
    access.clear_caches()


def _parse_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [_slug_team(v) for v in value.split(",") if v.strip()]


def _parse_teams_md() -> dict[str, dict]:
    teams: dict[str, dict] = {}
    if not TEAMS_MD.exists():
        return teams
    current = None
    for line in TEAMS_MD.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            name = m.group(1).strip()
            if name.lower() == "inactive":
                current = None
                continue
            current = _slug_team(name)
            teams[current] = {"name": name, "owner": "TBD", "focus": "", "reads": []}
            continue
        if current and line.startswith("- **Owner:**"):
            teams[current]["owner"] = line.split(":**", 1)[1].strip() or "TBD"
        elif current and line.startswith("- **Focus:**"):
            teams[current]["focus"] = line.split(":**", 1)[1].strip()
        elif current and line.startswith("- **Reads:**"):
            raw = line.split(":**", 1)[1].strip()
            teams[current]["reads"] = [
                _slug_team(part)
                for part in re.split(r"[,\n]", raw)
                if part.strip() and part.strip().lower() != "none"
            ]
    return teams


def _team_sort_key(team: str) -> tuple[int, str]:
    try:
        return TEAM_ORDER.index(team), team
    except ValueError:
        return len(TEAM_ORDER), team


def _render_teams_md(teams: dict[str, dict], inactive: set[str]) -> str:
    lines = [
        "# Team Definitions",
        "",
        "Each team has an owner, a scope, and read access to other teams. "
        "Access tiers live in `config/access.json`; edit teams with "
        "`python3 scripts/team.py` so both files stay in sync.",
        "",
    ]
    for team in sorted((t for t in teams if t not in inactive), key=_team_sort_key):
        data = teams[team]
        reads = data.get("reads") or []
        read_text = ", ".join(r.upper() for r in reads) if reads else "None"
        lines += [
            f"## {team.upper()}",
            f"- **Owner:** {data.get('owner') or 'TBD'}",
            f"- **Focus:** {data.get('focus') or 'TBD'}",
            f"- **Reads:** {read_text}",
            "",
        ]
    if inactive:
        lines += ["## Inactive", ""]
        for team in sorted(inactive):
            lines.append(f"- {team}")
        lines.append("")
    return "\n".join(lines)


def _save_teams_md(teams: dict[str, dict], inactive: set[str]) -> None:
    TEAMS_MD.write_text(_render_teams_md(teams, inactive), encoding="utf-8")


def _scaffold_team(team: str) -> None:
    base = KB_ROOT / "teams" / team
    for rel in ("docs/inbox", "docs/research", "skills", "lib"):
        (base / rel).mkdir(parents=True, exist_ok=True)
    info = base / "information.md"
    if not info.exists():
        info.write_text(
            f"# {team.upper()} Information\n\n"
            "Describe what this team captures and what belongs in its docs.\n",
            encoding="utf-8",
        )
    exclude = base / "exclude.md"
    if not exclude.exists():
        exclude.write_text(
            f"# {team.upper()} Exclusions\n\n"
            "## trust_downgrade\n\n"
            "- Add narrative rules that should lower `source_trust` to `opinion`.\n\n"
            "## hard_skip\n\n"
            "- Add content categories that should never be stored.\n",
            encoding="utf-8",
        )


def _set_private(cfg: dict, team: str, private: bool | None) -> None:
    private_teams = set(cfg.get("_private_teams") or [])
    if private is True:
        private_teams.add(team)
    elif private is False:
        private_teams.discard(team)
    cfg["_private_teams"] = sorted(private_teams)


def _remove_inactive(cfg: dict, team: str) -> None:
    inactive = set(cfg.get("_inactive_teams") or [])
    inactive.discard(team)
    cfg["_inactive_teams"] = sorted(inactive)


def cmd_add(args) -> int:
    team = _slug_team(args.team)
    tier = args.tier.strip().lower()
    if tier not in access.access_levels(KB_ROOT):
        raise SystemExit(f"unknown tier {tier!r}; valid: {', '.join(access.access_levels(KB_ROOT))}")

    cfg = _load_access()
    cfg.setdefault("_team_tiers", {})[team] = tier
    private = args.private
    if private is None and tier in {"finance", "executive", "ai"}:
        private = True
    _set_private(cfg, team, private)
    _remove_inactive(cfg, team)
    _save_access(cfg)

    teams = _parse_teams_md()
    teams[team] = {
        "name": team.upper(),
        "owner": args.owner or teams.get(team, {}).get("owner") or "TBD",
        "focus": args.focus or teams.get(team, {}).get("focus") or "TBD",
        "reads": _parse_csv(args.reads),
    }
    _save_teams_md(teams, set(cfg.get("_inactive_teams") or []))
    _scaffold_team(team)
    print(f"added team {team} tier={tier} private={team in set(cfg.get('_private_teams') or [])}")
    return cmd_doctor(args)


def cmd_edit(args) -> int:
    team = _slug_team(args.team)
    cfg = _load_access()
    if team not in (cfg.get("_team_tiers") or {}):
        raise SystemExit(f"team {team!r} is not in config/access.json")

    if args.tier:
        tier = args.tier.strip().lower()
        if tier not in access.access_levels(KB_ROOT):
            raise SystemExit(f"unknown tier {tier!r}; valid: {', '.join(access.access_levels(KB_ROOT))}")
        cfg["_team_tiers"][team] = tier
    _set_private(cfg, team, args.private)
    if args.activate:
        _remove_inactive(cfg, team)
    _save_access(cfg)

    teams = _parse_teams_md()
    current = teams.setdefault(team, {"name": team.upper(), "owner": "TBD", "focus": "", "reads": []})
    if args.owner is not None:
        current["owner"] = args.owner
    if args.focus is not None:
        current["focus"] = args.focus
    if args.reads is not None:
        current["reads"] = _parse_csv(args.reads)
    _save_teams_md(teams, set(cfg.get("_inactive_teams") or []))
    _scaffold_team(team)
    print(f"edited team {team}")
    return cmd_doctor(args)


def cmd_delete(args) -> int:
    team = _slug_team(args.team)
    cfg = _load_access()
    if team not in (cfg.get("_team_tiers") or {}):
        raise SystemExit(f"team {team!r} is not in config/access.json")
    inactive = set(cfg.get("_inactive_teams") or [])
    inactive.add(team)
    cfg["_inactive_teams"] = sorted(inactive)
    _save_access(cfg)

    teams = _parse_teams_md()
    _save_teams_md(teams, inactive)
    print(f"deactivated team {team}; files preserved and existing path tier remains {cfg['_team_tiers'][team]}")
    return cmd_doctor(args)


def _load_sources_team() -> str | None:
    if not SOURCES_YAML.exists():
        return None
    for line in SOURCES_YAML.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^team:\s*(\S+)", line.strip())
        if m:
            return _slug_team(m.group(1))
    return None


def cmd_doctor(_args) -> int:
    cfg = _load_access()
    levels = set(access.access_levels(KB_ROOT))
    tiers = {k: v for k, v in (cfg.get("_team_tiers") or {}).items() if not k.startswith("_")}
    private = set(cfg.get("_private_teams") or [])
    inactive = set(cfg.get("_inactive_teams") or [])
    teams_md = _parse_teams_md()

    errors: list[str] = []
    warnings: list[str] = []

    for team, tier in sorted(tiers.items()):
        if tier not in levels:
            errors.append(f"team {team}: unknown tier {tier!r}")
        if team not in teams_md and team not in inactive and team not in SYSTEM_TEAMS:
            warnings.append(f"team {team}: missing section in config/teams.md")
        if team in private:
            d = KB_ROOT / "teams" / team
            if d.exists() and not (d / ".git").exists():
                errors.append(f"team {team}: marked private but teams/{team}/ is not a nested git repo")

    for team in sorted(private - set(tiers)):
        errors.append(f"private team {team}: no _team_tiers entry")

    local_team = _load_sources_team()
    if local_team and local_team not in tiers:
        errors.append(f"sources.yaml team {local_team}: not declared in config/access.json")
    if local_team and local_team in inactive:
        errors.append(f"sources.yaml team {local_team}: team is inactive")

    if errors:
        print("team doctor: FAIL")
        for e in errors:
            print(f"  ERROR: {e}")
        for w in warnings:
            print(f"  WARN: {w}")
        return 1
    print("team doctor: OK")
    for w in warnings:
        print(f"  WARN: {w}")
    return 0


def _private_arg(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--private", dest="private", action="store_true",
                       help="Require teams/<team>/ to be a nested private repo for writes")
    group.add_argument("--public", dest="private", action="store_false",
                       help="Team is stored in the main repo but still path-tier filtered")
    parser.set_defaults(private=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    add = sub.add_parser("add", help="Add or reactivate a team")
    add.add_argument("team")
    add.add_argument("--tier", default="general")
    add.add_argument("--owner", default="TBD")
    add.add_argument("--focus", default="TBD")
    add.add_argument("--reads", default="")
    _private_arg(add)
    add.set_defaults(func=cmd_add)

    edit = sub.add_parser("edit", help="Edit team tier/scope/access metadata")
    edit.add_argument("team")
    edit.add_argument("--tier")
    edit.add_argument("--owner")
    edit.add_argument("--focus")
    edit.add_argument("--reads")
    edit.add_argument("--activate", action="store_true")
    _private_arg(edit)
    edit.set_defaults(func=cmd_edit)

    delete = sub.add_parser("delete", help="Deactivate a team; preserve files")
    delete.add_argument("team")
    delete.set_defaults(func=cmd_delete)

    doctor = sub.add_parser("doctor", help="Validate team/access/source config")
    doctor.set_defaults(func=cmd_doctor)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
