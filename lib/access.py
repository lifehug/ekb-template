"""Canonical team, tier, and path access helpers for EKB.

Config decides what a team/tier/path *is*. Local filesystem/git state only
decides whether this machine can read or write that path right now.
"""

from __future__ import annotations

import json
import subprocess
from functools import lru_cache
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
ACCESS_JSON = KB_ROOT / "config" / "access.json"

DEFAULT_TEAM_TIERS = {
    "cfo": "finance",
    "cto": "tech",
    "cmo": "marketing",
    "ceo": "executive",
    "ai": "ai",
}
DEFAULT_PATH_TIERS: dict[str, str] = {}
DEFAULT_LEVELS = ("general", "finance", "tech", "marketing", "executive", "ai")
DEFAULT_PRIVATE_TEAMS = ("cfo", "ceo", "ai")


def _clean_team(team: str) -> str:
    return (team or "").strip().lower()


@lru_cache(maxsize=None)
def load_access_config(kb_root_str: str | None = None) -> dict:
    root = Path(kb_root_str) if kb_root_str else KB_ROOT
    path = root / "config" / "access.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def access_levels(kb_root: Path = KB_ROOT) -> tuple[str, ...]:
    cfg = load_access_config(str(kb_root))
    levels = [
        k for k in (cfg.get("_levels") or {}).keys()
        if not str(k).startswith("_")
    ]
    return tuple(levels or DEFAULT_LEVELS)


def team_tiers(kb_root: Path = KB_ROOT) -> dict[str, str]:
    cfg = load_access_config(str(kb_root))
    configured = {
        _clean_team(k): str(v).strip().lower()
        for k, v in (cfg.get("_team_tiers") or {}).items()
        if not str(k).startswith("_") and str(k).strip()
    }
    return {**DEFAULT_TEAM_TIERS, **configured}


def _clean_prefix(prefix: str) -> str:
    cleaned = str(prefix or "").strip().replace("\\", "/").lstrip("/")
    cleaned = cleaned.removeprefix("./")
    return cleaned


def path_tiers(kb_root: Path = KB_ROOT) -> list[tuple[str, str]]:
    """Explicit path-prefix tier overrides, longest prefix first."""
    cfg = load_access_config(str(kb_root))
    configured = {
        _clean_prefix(k): str(v).strip().lower()
        for k, v in (cfg.get("_path_tiers") or {}).items()
        if not str(k).startswith("_") and _clean_prefix(k)
    }
    merged = {**DEFAULT_PATH_TIERS, **configured}
    return sorted(merged.items(), key=lambda item: len(item[0]), reverse=True)


def declared_teams(kb_root: Path = KB_ROOT) -> set[str]:
    teams = set(team_tiers(kb_root))
    teams_dir = kb_root / "teams"
    if teams_dir.is_dir():
        teams.update(d.name for d in teams_dir.iterdir() if d.is_dir())
    return teams


def private_teams(kb_root: Path = KB_ROOT) -> set[str]:
    cfg = load_access_config(str(kb_root))
    configured = cfg.get("_private_teams")
    if isinstance(configured, list):
        return {_clean_team(t) for t in configured if str(t).strip()}
    return set(DEFAULT_PRIVATE_TEAMS)


def inactive_teams(kb_root: Path = KB_ROOT) -> set[str]:
    cfg = load_access_config(str(kb_root))
    configured = cfg.get("_inactive_teams") or []
    if isinstance(configured, list):
        return {_clean_team(t) for t in configured if str(t).strip()}
    return set()


def team_is_active(team: str, kb_root: Path = KB_ROOT) -> bool:
    return _clean_team(team) not in inactive_teams(kb_root)


def tier_for_team(team: str, kb_root: Path = KB_ROOT) -> str:
    return team_tiers(kb_root).get(_clean_team(team), "general")


def teams_for_tier(tier: str, kb_root: Path = KB_ROOT) -> list[str]:
    wanted = (tier or "").strip().lower()
    return sorted(team for team, team_tier in team_tiers(kb_root).items()
                  if team_tier == wanted)


def primary_team_for_tier(tier: str, kb_root: Path = KB_ROOT) -> str | None:
    teams = teams_for_tier(tier, kb_root)
    return teams[0] if teams else None


def team_for_path(rel_path: str | Path) -> str | None:
    parts = Path(str(rel_path).replace("\\", "/")).parts
    if len(parts) >= 2 and parts[0] == "teams":
        return parts[1]
    return None


def tier_for_path(rel_path: str | Path, kb_root: Path = KB_ROOT) -> str:
    rel = _clean_prefix(str(rel_path))
    for prefix, tier in path_tiers(kb_root):
        if rel == prefix.rstrip("/") or rel.startswith(prefix):
            return tier
    team = team_for_path(rel_path)
    if team:
        return tier_for_team(team, kb_root)
    return "general"


def is_restricted_tier(tier: str) -> bool:
    return (tier or "general").strip().lower() != "general"


def team_dir(team: str, kb_root: Path = KB_ROOT) -> Path:
    return kb_root / "teams" / _clean_team(team)


def team_has_nested_repo(team: str, kb_root: Path = KB_ROOT) -> bool:
    return (team_dir(team, kb_root) / ".git").exists()


def team_requires_private_repo(team: str, kb_root: Path = KB_ROOT) -> bool:
    return _clean_team(team) in private_teams(kb_root)


@lru_cache(maxsize=None)
def _tracked_teams(kb_root_str: str) -> "frozenset[str] | None":
    """Team names with files tracked by the main repo.

    None means git was unavailable, so callers should fall back to directory
    presence. Gitignore cannot answer this because tracked files stay tracked
    after a directory is added to .gitignore.
    """
    try:
        out = subprocess.run(
            ["git", "-C", kb_root_str, "ls-files", "teams"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    teams = set()
    for line in out.stdout.splitlines():
        parts = line.split("/")
        if len(parts) >= 2 and parts[0] == "teams":
            teams.add(parts[1])
    return frozenset(teams)


def team_is_available(team: str, kb_root: Path = KB_ROOT) -> bool:
    """Whether teams/<team> participates on this machine.

    Private teams participate when their nested repo is cloned. Public/general
    teams participate when the main repo tracks files for them. If git is not
    available, directory presence is the fallback.
    """
    d = team_dir(team, kb_root)
    if not team_is_active(team, kb_root):
        return False
    if not d.is_dir():
        return False
    if team_has_nested_repo(team, kb_root):
        return True
    tracked = _tracked_teams(str(kb_root))
    if tracked is None:
        return True
    return _clean_team(team) in tracked


def iter_available_team_dirs(kb_root: Path = KB_ROOT) -> list[Path]:
    teams_dir = kb_root / "teams"
    if not teams_dir.is_dir():
        return []
    return [
        d for d in sorted(teams_dir.iterdir())
        if d.is_dir() and team_is_available(d.name, kb_root)
    ]


def local_repo_paths(kb_root: Path = KB_ROOT) -> list[tuple[Path, str]]:
    """Main plus every locally cloned nested team repo."""
    repos = [(kb_root, "main")]
    teams_dir = kb_root / "teams"
    if not teams_dir.is_dir():
        return repos
    for d in sorted(teams_dir.iterdir()):
        if d.is_dir() and (d / ".git").exists():
            repos.append((d, f"{d.name}-private"))
    return repos


class AccessError(ValueError):
    """A routing/write decision violates the access model."""


def validate_destination(
    rel_path: str | Path,
    declared_tier: str | None = None,
    *,
    kb_root: Path = KB_ROOT,
    require_local_write: bool = True,
) -> str:
    """Validate an ingest/deposit destination and return its path-derived tier."""
    rel = Path(str(rel_path).replace("\\", "/"))
    if rel.is_absolute() or ".." in rel.parts:
        raise AccessError(f"destination must be a repo-relative safe path: {rel_path}")
    if not rel.parts:
        raise AccessError("destination path is empty")
    if rel.parts[0] not in {"shared", "teams"}:
        raise AccessError("destination must live under shared/ or teams/<team>/")
    if rel.parts[0] == "teams" and len(rel.parts) < 3:
        raise AccessError("team destination must be under teams/<team>/...")

    actual_tier = tier_for_path(rel, kb_root)
    if declared_tier and declared_tier.strip().lower() != actual_tier:
        raise AccessError(
            f"declared tier {declared_tier!r} does not match path tier "
            f"{actual_tier!r} for {rel.as_posix()}"
        )

    if require_local_write:
        team = team_for_path(rel)
        if (team and team_requires_private_repo(team, kb_root)
                and not team_has_nested_repo(team, kb_root)):
            raise AccessError(
                f"{actual_tier}-tier destination {rel.as_posix()} requires "
                f"teams/{team}/ to be cloned as a nested private repo"
            )
    return actual_tier


def clear_caches() -> None:
    load_access_config.cache_clear()
    _tracked_teams.cache_clear()
