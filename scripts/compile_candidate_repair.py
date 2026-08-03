"""Pure, deterministic repairs for compile candidates.

This module intentionally stays much smaller than ``heal.py``.  Compile may
normalize the page it is already about to judge, but it must not search QMD,
call a model, inspect git history, move raw files, or mutate access policy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Iterable

try:
    from lib import access
except ImportError:  # pragma: no cover - direct script imports normally set sys.path
    access = None


FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
TOP_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:")
CITATION_RE = re.compile(r"\[([A-Za-z0-9_./-]+\.md(?:#[^\]]*)?)]")


@dataclass
class CandidateRepairResult:
    text: str
    actions: list[str] = field(default_factory=list)
    escalate_reason: str | None = None


def repair_compile_candidate(
    old_text: str,
    new_text: str,
    page_rel: str,
    *,
    merge_source_paths: Iterable[str] | None = None,
    kb_root: Path | None = None,
) -> CandidateRepairResult:
    """Normalize a proposed compile output before the accept gate sees it.

    The repair is deliberately proposal-local and deterministic:
    - preserve old frontmatter keys the model accidentally dropped
    - align an existing ``level`` field to the page path's access tier
    - remove exact self-citations
    - dedupe/sync frontmatter ``sources`` and ``sources_count``
    - escalate if a newly-added citation crosses the page's access tier
    """
    kb_root = kb_root or Path(__file__).resolve().parent.parent
    page_rel = _normalize_rel(page_rel, kb_root) or str(page_rel).replace("\\", "/")
    allowed_paths = _normalized_set(merge_source_paths or [], kb_root)

    text = new_text
    actions: list[str] = []

    text, step_actions = _restore_missing_frontmatter(old_text, text)
    actions.extend(step_actions)

    text, step_actions = _align_existing_level(text, page_rel, kb_root)
    actions.extend(step_actions)

    text, step_actions = _strip_self_citations(text, page_rel, kb_root)
    actions.extend(step_actions)

    new_bad = _new_cross_tier_citations(old_text, text, page_rel, kb_root)
    if new_bad:
        return CandidateRepairResult(
            text=text,
            actions=actions,
            escalate_reason=(
                "compile candidate added citation(s) outside page tier: "
                + ", ".join(new_bad[:5])
            ),
        )

    inline_sources = [
        cite for cite in _extract_citations(text, kb_root)
        if cite in allowed_paths and _source_tier_allowed_for_page(page_rel, cite, kb_root)
    ]
    text, step_actions = _sync_frontmatter_sources(text, inline_sources, kb_root)
    actions.extend(step_actions)

    return CandidateRepairResult(text=text, actions=actions)


def _split_frontmatter(text: str) -> tuple[str, str, str]:
    match = FRONTMATTER_RE.match(text or "")
    if not match:
        return "", "", text or ""
    return match.group(1), text[:match.end()], text[match.end():]


def _replace_frontmatter(text: str, inner: str) -> str:
    _, raw, body = _split_frontmatter(text)
    if not raw:
        return text
    return f"---\n{inner.rstrip()}\n---\n{body}"


def _frontmatter_blocks(inner: str) -> list[tuple[str, list[str]]]:
    lines = inner.splitlines()
    blocks: list[tuple[str, list[str]]] = []
    current_key: str | None = None
    current_lines: list[str] = []
    for line in lines:
        match = TOP_KEY_RE.match(line)
        if match:
            if current_key is not None:
                blocks.append((current_key, current_lines))
            current_key = match.group(1)
            current_lines = [line]
        elif current_key is not None:
            current_lines.append(line)
    if current_key is not None:
        blocks.append((current_key, current_lines))
    return blocks


def _restore_missing_frontmatter(old_text: str, new_text: str) -> tuple[str, list[str]]:
    old_inner, _, _ = _split_frontmatter(old_text)
    new_inner, _, _ = _split_frontmatter(new_text)
    if not old_inner or not new_inner:
        return new_text, []

    old_blocks = _frontmatter_blocks(old_inner)
    new_blocks = _frontmatter_blocks(new_inner)
    old_by_key = {key: lines for key, lines in old_blocks}
    new_keys = {key for key, _ in new_blocks}
    missing = [key for key, _ in old_blocks if key not in new_keys]
    if not missing:
        return new_text, []

    new_lines: list[str] = []
    for _, lines in new_blocks:
        new_lines.extend(lines)
    for key in missing:
        new_lines.extend(old_by_key[key])
    return (
        _replace_frontmatter(new_text, "\n".join(new_lines)),
        [f"restored frontmatter key {key}" for key in missing],
    )


def _find_block(lines: list[str], key: str) -> tuple[int, int] | None:
    start = None
    for idx, line in enumerate(lines):
        match = TOP_KEY_RE.match(line)
        if match and match.group(1) == key:
            start = idx
            break
    if start is None:
        return None
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        if TOP_KEY_RE.match(lines[idx]):
            end = idx
            break
    return start, end


def _normalize_rel(path: str | Path, kb_root: Path) -> str | None:
    raw = str(path or "").strip().replace("\\", "/")
    if not raw:
        return None
    raw = raw.split("#", 1)[0].removeprefix("./")
    candidate = Path(raw)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(kb_root.resolve()).as_posix()
        except Exception:
            return None
    if raw == ".." or raw.startswith("../") or "/../" in raw:
        return None
    return raw


def _normalized_set(paths: Iterable[str], kb_root: Path) -> set[str]:
    out: set[str] = set()
    for path in paths:
        norm = _normalize_rel(path, kb_root)
        if norm:
            out.add(norm)
    return out


def _page_tier(page_rel: str, kb_root: Path) -> str:
    if access is None:
        return "general"
    return access.tier_for_path(page_rel, kb_root)


def _source_tier_allowed_for_page(page_rel: str, source_rel: str, kb_root: Path) -> bool:
    if not source_rel.startswith(("shared/", "teams/")):
        return True
    if source_rel == page_rel or source_rel.startswith("state/"):
        return False
    if access is None:
        return True
    return access.tier_for_path(source_rel, kb_root) == _page_tier(page_rel, kb_root)


def _extract_citations(text: str, kb_root: Path) -> list[str]:
    citations: list[str] = []
    seen: set[str] = set()
    for match in CITATION_RE.finditer(text or ""):
        norm = _normalize_rel(match.group(1), kb_root)
        if norm and norm not in seen:
            citations.append(norm)
            seen.add(norm)
    return citations


def _new_cross_tier_citations(
    old_text: str,
    new_text: str,
    page_rel: str,
    kb_root: Path,
) -> list[str]:
    old = set(_extract_citations(old_text, kb_root))
    added = [
        cite for cite in _extract_citations(new_text, kb_root)
        if cite not in old and cite.startswith(("shared/", "teams/"))
    ]
    return [
        cite for cite in added
        if not _source_tier_allowed_for_page(page_rel, cite, kb_root)
    ]


def _strip_self_citations(text: str, page_rel: str, kb_root: Path) -> tuple[str, list[str]]:
    actions: list[str] = []

    def replace(match: re.Match[str]) -> str:
        norm = _normalize_rel(match.group(1), kb_root)
        if norm == page_rel:
            actions.append(f"removed self-citation {norm}")
            return ""
        return match.group(0)

    repaired = CITATION_RE.sub(replace, text)
    if not actions:
        return text, []
    repaired, source_actions = _rewrite_sources(repaired, removals={page_rel}, kb_root=kb_root)
    return repaired, [actions[0], *source_actions]


def _source_quote(path: str) -> str:
    escaped = path.replace('"', '\\"')
    return f'  - "{escaped}"'


def _frontmatter_sources(inner: str, kb_root: Path) -> list[str]:
    lines = inner.splitlines()
    block = _find_block(lines, "sources")
    if block is None:
        return []
    start, end = block
    source_lines = lines[start:end]
    if len(source_lines) == 1:
        inline = source_lines[0].split(":", 1)[1].strip()
        if inline in ("[]", ""):
            return []
    out: list[str] = []
    for line in source_lines[1:]:
        match = re.match(r"\s*-\s*(.+?)\s*$", line)
        if not match:
            continue
        value = match.group(1).strip()
        if ((value.startswith('"') and value.endswith('"'))
                or (value.startswith("'") and value.endswith("'"))):
            value = value[1:-1]
        norm = _normalize_rel(value, kb_root) or value
        if norm:
            out.append(norm)
    return out


def _replace_sources_block(inner: str, sources: list[str]) -> str:
    lines = inner.splitlines()
    source_lines = (
        ["sources:", *[_source_quote(path) for path in sources]]
        if sources else ["sources: []"]
    )
    block = _find_block(lines, "sources")
    if block is None:
        lines.extend(source_lines)
    else:
        start, end = block
        lines[start:end] = source_lines

    count_line = f"sources_count: {len(sources)}"
    count_block = _find_block(lines, "sources_count")
    if count_block is None:
        insert_at = _find_block(lines, "sources")
        if insert_at is None:
            lines.append(count_line)
        else:
            lines[insert_at[1]:insert_at[1]] = [count_line]
    else:
        start, end = count_block
        lines[start:end] = [count_line]
    return "\n".join(lines)


def _sync_frontmatter_sources(
    text: str,
    additions: Iterable[str],
    kb_root: Path,
) -> tuple[str, list[str]]:
    inner, raw, _ = _split_frontmatter(text)
    if not raw:
        return text, []

    existing = _frontmatter_sources(inner, kb_root)
    seen: set[str] = set()
    deduped: list[str] = []
    deduped_existing = False
    changed = False
    for source in existing:
        if source in seen:
            changed = True
            deduped_existing = True
            continue
        seen.add(source)
        deduped.append(source)

    added: list[str] = []
    for source in additions:
        norm = _normalize_rel(source, kb_root)
        if norm and norm not in seen:
            seen.add(norm)
            deduped.append(norm)
            added.append(norm)

    new_inner = _replace_sources_block(inner, deduped)
    if new_inner != inner:
        changed = True
    if not changed:
        return text, []

    actions = []
    if deduped_existing:
        actions.append("deduplicated frontmatter sources")
    actions.extend(f"added source {source}" for source in added)
    if f"sources_count: {len(deduped)}" not in inner:
        actions.append("updated sources_count")
    return _replace_frontmatter(text, new_inner), actions


def _rewrite_sources(
    text: str,
    *,
    removals: set[str],
    kb_root: Path,
) -> tuple[str, list[str]]:
    inner, raw, _ = _split_frontmatter(text)
    if not raw:
        return text, []
    existing = _frontmatter_sources(inner, kb_root)
    kept = [source for source in existing if source not in removals]
    if kept == existing:
        return text, []
    return (
        _replace_frontmatter(text, _replace_sources_block(inner, kept)),
        [f"removed source {source}" for source in sorted(removals & set(existing))],
    )


def _align_existing_level(text: str, page_rel: str, kb_root: Path) -> tuple[str, list[str]]:
    inner, raw, _ = _split_frontmatter(text)
    if not raw:
        return text, []
    lines = inner.splitlines()
    block = _find_block(lines, "level")
    if block is None:
        return text, []
    expected = _page_tier(page_rel, kb_root)
    start, end = block
    current = lines[start].split(":", 1)[1].strip().strip('"').strip("'").lower()
    if current == expected:
        return text, []
    lines[start:end] = [f"level: {expected}"]
    return (
        _replace_frontmatter(text, "\n".join(lines)),
        [f"aligned level {current or '<empty>'} -> {expected}"],
    )
