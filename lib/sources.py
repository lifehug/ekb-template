"""Single source of truth for the EKB raw source space.

Source space = every ``*.md`` under ``shared/`` and ``teams/<team>/`` (any
depth), minus the deny-lists below. Compile, synthesize, and lint all import
this module — never enumerate source directories anywhere else.

Tier is derived from a file's directory, never from a per-document field:
the classifier sorts content into the right folder at ingest, and the folder
is the tier. Like QMD indexing whatever exists on a machine, pipelines read
whatever team dirs exist locally; private nested repos (own ``.git``) that
aren't cloned simply don't exist here and are skipped silently.

Note on the private-repo guard: ``.gitignore`` lists some team dirs that are
nevertheless still tracked by the main repo (gitignore never applies to
tracked files), so "is it gitignored?" is the wrong question. The uniform
rule is: a team dir counts when it has its own ``.git`` (private clone
present) OR its files are tracked by the main repo. A gitignored dir with
neither is a stale leftover and is excluded. If git itself is unavailable,
directory presence is the signal — safe, because a private clone can't
exist on a machine without git.
"""

from pathlib import Path

from lib import access

KB_ROOT = Path(__file__).resolve().parent.parent

# A path is NOT a source if ANY directory component matches (case-sensitive).
EXCLUDED_DIR_SEGMENTS = frozenset({
    "wiki",            # compiled output (root wiki/ and teams/*/wiki/)
    "synthesis",       # teams/ai/synthesis/ — valid synth output, never compile input
    "skills",          # teams/*/skills/ — research engine code + docs
    "lib",             # teams/*/lib/ — team-local python modules
    "logs",            # ingest/run logs
    "state",           # per-machine state
    "scripts-legacy",  # retired shared/ scripts dir
    "templates",       # boilerplate, not facts
    "node_modules", "__pycache__",
    ".git", ".claude", ".agents", ".github",
})

# Exact filenames (compared lowercased) that are metadata, not sources.
EXCLUDED_FILENAMES = frozenset({
    "readme.md", "agents.md", "claude.md",
    "context.md",                        # generated team context bundles
    "information.md", "exclude.md",      # team routing metadata (classifier input)
    "user.md",                           # per-user scout config
    "index.md", "log.md",                # output-tree artifacts, belt and braces
    "citation-lint.md", "placement-lint.md", "placement-heal.md",
    "placement-lint-ignore.md",
    "exclusions.md",
})


def team_is_private(team: str, kb_root: Path = KB_ROOT) -> bool:
    """True when teams/<team> is a private nested repo present on this machine."""
    return access.team_has_nested_repo(team, kb_root)


def team_included(team: str, kb_root: Path = KB_ROOT) -> bool:
    """Whether teams/<team> participates in the source space on this machine."""
    return access.team_is_available(team, kb_root)


def allowed_roots(kb_root: Path = KB_ROOT) -> "list[Path]":
    """shared/ plus every included team dir, in stable order."""
    roots = []
    shared = kb_root / "shared"
    if shared.is_dir():
        roots.append(shared)
    teams_dir = kb_root / "teams"
    if teams_dir.is_dir():
        roots.extend(access.iter_available_team_dirs(kb_root))
    return roots


def _denied(rel_parts: "tuple[str, ...]") -> bool:
    if any(part in EXCLUDED_DIR_SEGMENTS for part in rel_parts[:-1]):
        return True
    return rel_parts[-1].lower() in EXCLUDED_FILENAMES


def is_source_path(rel_path, kb_root: Path = KB_ROOT) -> bool:
    """Pure-path predicate: is this repo-relative path inside the source space?"""
    p = Path(rel_path)
    if p.suffix.lower() != ".md":
        return False
    parts = p.parts
    if not parts:
        return False
    if parts[0] == "shared":
        return not _denied(parts[1:]) if len(parts) > 1 else False
    if parts[0] == "teams" and len(parts) >= 3:
        if not team_included(parts[1], kb_root):
            return False
        return not _denied(parts[2:])
    return False


def iter_source_files(kb_root: Path = KB_ROOT) -> "list[Path]":
    """Every source file on this machine, as sorted absolute Paths."""
    results = set()
    for root in allowed_roots(kb_root):
        for p in root.rglob("*.md"):
            rel = p.relative_to(root)
            if _denied(rel.parts):
                continue
            results.add(p)
    return sorted(results)
