#!/usr/bin/env python3
"""Compute a per-wiki-page trust level from the trust of its cited sources.

The wiki's `source_trust` system already grades each raw source
(authoritative > corroborated > reported > opinion). This rolls those up into a
single page-level posture — `high` / `medium` / `low` — that EKB Explorer renders
as a small colored chip (green / grey / orange) near the page metadata, with the
auto-generated rationale shown on click.

Aggregation is the **balanced** rule:
- gather the page's inline `[path]` citations that point to real (non-wiki)
  source files, and read each source's `source_trust` (default `reported`);
- HIGH if ≥70% of those sources are authoritative/corroborated AND at least one
  is authoritative; LOW if ≤34% are (i.e. mostly reported/opinion, or a single
  weak source, or no citable sources at all); MEDIUM otherwise.

Used by `scripts/backfill_page_trust.py` (stamp all pages) and by
`scripts/wiki_compile.py` (stamp pages as they're written).
"""

from __future__ import annotations

import re

# Canonical trust tiers, best → worst (matches lib/classify.py, lib/deposit.py).
TRUST_TIERS = ("authoritative", "corroborated", "reported", "opinion")
DEFAULT_TRUST = "reported"  # source present but no source_trust field

_CITATION_RE = re.compile(r"\[([a-zA-Z0-9_./-]+\.md(?:#[^\]]*)?)\]")
_FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n?", re.DOTALL)
_FM_LINE_RE = re.compile(r"^([A-Za-z0-9_]+)\s*:\s*(.*)$")

TRUST_KEYS = ("trust_level", "trust_rationale")

# Report/log/index files under wiki trees that are not content pages.
REPORT_FILES = {"index.md", "log.md", "placement-lint.md", "citation-lint.md",
                "placement-heal.md", "lint-report.md", "README.md"}


def _WIKI_TREES(kb_root):
    """Every present wiki output tree: main ``wiki/`` + each ``teams/*/wiki``."""
    trees = []
    if (kb_root / "wiki").is_dir():
        trees.append(kb_root / "wiki")
    teams = kb_root / "teams"
    if teams.is_dir():
        for team in sorted(teams.iterdir()):
            if (team / "wiki").is_dir():
                trees.append(team / "wiki")
    return trees


def _read_frontmatter(text: str) -> dict:
    """Minimal flat-frontmatter reader (enough for source_trust lookups)."""
    m = _FRONTMATTER_RE.match(text or "")
    if not m:
        return {}
    out: dict[str, str] = {}
    for line in m.group(1).split("\n"):
        fm = _FM_LINE_RE.match(line)
        if fm:
            out[fm.group(1)] = fm.group(2).strip().strip('"').strip("'")
    return out


def _is_wiki_path(rel: str) -> bool:
    """A citation that points at compiled wiki output, not a primary source."""
    parts = rel.split("/")
    return parts[0] == "wiki" or (
        len(parts) >= 3 and parts[0] == "teams" and parts[2] == "wiki"
    )


def cited_sources(text: str, kb_root) -> list[str]:
    """Distinct repo-relative paths of real (existing, non-wiki) cited sources."""
    seen: dict[str, None] = {}
    for m in _CITATION_RE.finditer(text or ""):
        rel = m.group(1).split("#")[0]
        if rel in seen or _is_wiki_path(rel):
            continue
        if (kb_root / rel).is_file():
            seen[rel] = None
    return list(seen)


def _classify(counts: dict[str, int], n: int) -> tuple[str, str]:
    solid = counts["authoritative"] + counts["corroborated"]
    share = solid / n
    pct = round(share * 100)
    parts = [f"{counts['authoritative']} authoritative",
             f"{counts['corroborated']} corroborated",
             f"{counts['reported']} reported"]
    if counts["opinion"]:
        parts.append(f"{counts['opinion']} opinion")
    breakdown = ", ".join(parts)
    if share >= 0.70 and counts["authoritative"] >= 1:
        level = "high"
    elif share <= 0.34:
        level = "low"
    else:
        level = "medium"
    rationale = (f"Based on {n} cited source{'s' if n != 1 else ''}: {breakdown}. "
                 f"{solid}/{n} ({pct}%) high-trust (authoritative/corroborated) → {level}.")
    return level, rationale


def compute_direct(text: str, kb_root) -> tuple[str | None, str]:
    """Trust from the page's own cited primary sources.

    Returns ``(level, rationale)`` or ``(None, "")`` when the page cites no
    primary sources (a synthesis page) — those are rated by propagation instead.
    """
    counts = {t: 0 for t in TRUST_TIERS}
    n = 0
    for rel in cited_sources(text, kb_root):
        fm = _read_frontmatter((kb_root / rel).read_text(encoding="utf-8", errors="ignore"))
        trust = (fm.get("source_trust") or DEFAULT_TRUST).strip().lower()
        if trust not in counts:
            trust = DEFAULT_TRUST
        counts[trust] += 1
        n += 1
    if n == 0:
        return None, ""
    return _classify(counts, n)


_WIKILINK_RE = re.compile(r"\[\[([^\]|]+?)(?:\|[^\]]*)?\]\]")
_LEVEL_SCORE = {"high": 1.0, "medium": 0.5, "low": 0.0}


def _slugify(s: str) -> str:
    return re.sub(r"[\s_]+", "-", s.strip().lower())


def build_slug_map(kb_root) -> dict[str, str]:
    """Map page slug (filename stem) and title → repo-relative page path.

    Lets us resolve a ``[[wiki-link]]`` to the page it points at.
    """
    out: dict[str, str] = {}
    for tree in _WIKI_TREES(kb_root):
        for f in tree.rglob("*.md"):
            if f.name in REPORT_FILES:
                continue
            rel = str(f.relative_to(kb_root))
            out.setdefault(_slugify(f.stem), rel)
            title = _read_frontmatter(f.read_text(encoding="utf-8", errors="ignore")).get("title")
            if title:
                out.setdefault(_slugify(title), rel)
    return out


def _trust_level_of(kb_root, rel: str) -> str | None:
    p = kb_root / rel
    if not p.is_file():
        return None
    lvl = _read_frontmatter(p.read_text(encoding="utf-8", errors="ignore")).get("trust_level")
    return lvl if lvl in _LEVEL_SCORE else None


def _aggregate_link_levels(counts: dict[str, int]) -> tuple[str | None, str]:
    k = counts["high"] + counts["medium"] + counts["low"]
    if k == 0:
        return None, ""
    score = (counts["high"] + 0.5 * counts["medium"]) / k
    level = "high" if score >= 0.67 else "low" if score <= 0.33 else "medium"
    rationale = (f"Derived from {k} linked page{'s' if k != 1 else ''} "
                 f"({counts['high']} high, {counts['medium']} medium, {counts['low']} low) → {level}.")
    return level, rationale


def _resolve_link(target: str, slug_map: dict[str, str]) -> str | None:
    """Resolve a [[wiki-link]] target to a page path, including path-style links.

    Tries the full slug, then the basename (``[[concepts/stablebonds]]`` →
    ``stablebonds``).
    """
    key = _slugify(target)
    if key in slug_map:
        return slug_map[key]
    return slug_map.get(_slugify(target.split("/")[-1]))


def _linked_level_counts(text: str, slug_map: dict[str, str],
                         level_of) -> dict[str, int]:
    counts = {"high": 0, "medium": 0, "low": 0}
    seen: set[str] = set()
    for m in _WIKILINK_RE.finditer(text or ""):
        rel = _resolve_link(m.group(1), slug_map)
        if not rel or rel in seen:
            continue
        seen.add(rel)
        lvl = level_of(rel)
        if lvl in counts:
            counts[lvl] += 1
    return counts


def derive_from_links(text: str, kb_root, slug_map: dict[str, str]) -> tuple[str | None, str]:
    """Trust inherited from the on-disk ``trust_level`` of linked pages.

    Used incrementally (e.g. the compile hook) where neighbours were already
    stamped by a prior backfill/compile.
    """
    counts = _linked_level_counts(text, slug_map, lambda rel: _trust_level_of(kb_root, rel))
    return _aggregate_link_levels(counts)


def compute_corpus_trust(kb_root, slug_map: dict[str, str] | None = None,
                         pages=None) -> dict[str, tuple[str, str]]:
    """Rate every wiki page: direct sources, then iterative link propagation.

    Deterministic multi-hop — each round derives still-unrated pages from the
    levels fixed in earlier rounds until nothing new resolves; the remainder
    fall to ``low``. Returns ``{repo_rel_path: (level, rationale)}``.
    """
    if slug_map is None:
        slug_map = build_slug_map(kb_root)
    if pages is None:
        pages = [f for t in _WIKI_TREES(kb_root) for f in t.rglob("*.md")
                 if f.name not in REPORT_FILES]
    texts = {str(p.relative_to(kb_root)): p.read_text(encoding="utf-8", errors="ignore")
             for p in pages}

    result: dict[str, tuple[str, str]] = {}
    pending = []
    for rel, text in texts.items():
        level, rationale = compute_direct(text, kb_root)
        if level:
            result[rel] = (level, rationale)
        else:
            pending.append(rel)

    while pending:
        frozen = {rel: lvl for rel, (lvl, _) in result.items()}
        newly = {}
        for rel in pending:
            counts = _linked_level_counts(texts[rel], slug_map, frozen.get)
            level, rationale = _aggregate_link_levels(counts)
            if level:
                newly[rel] = (level, rationale)
        if not newly:
            break
        result.update(newly)
        pending = [r for r in pending if r not in newly]

    for rel in pending:
        result[rel] = ("low", "No citable primary sources or rated linked pages; "
                              "treated as low confidence.")
    return result


def compute_trust(text: str, kb_root, slug_map: dict[str, str] | None = None) -> tuple[str, str]:
    """Final trust: direct sources → propagated links → low fallback."""
    level, rationale = compute_direct(text, kb_root)
    if level:
        return level, rationale
    if slug_map is not None:
        level, rationale = derive_from_links(text, kb_root, slug_map)
        if level:
            return level, rationale
    return "low", "No citable primary sources or rated linked pages; treated as low confidence."


def _yaml_scalar(value: str) -> str:
    """Double-quote a string scalar for safe single-line frontmatter."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def set_frontmatter_keys(text: str, updates: dict[str, str]) -> str:
    """Insert/replace flat keys in the frontmatter, preserving body + other keys.

    Creates a frontmatter block if the page somehow lacks one.
    """
    m = _FRONTMATTER_RE.match(text or "")
    if not m:
        block = "\n".join(f"{k}: {_yaml_scalar(v)}" for k, v in updates.items())
        return f"---\n{block}\n---\n\n{text or ''}"
    raw = m.group(1)
    body = text[m.end():]
    lines = raw.split("\n")
    for key, value in updates.items():
        new_line = f"{key}: {_yaml_scalar(value)}"
        for i, line in enumerate(lines):
            if re.match(rf"^{re.escape(key)}\s*:", line):
                lines[i] = new_line
                break
        else:
            lines.append(new_line)
    return "---\n" + "\n".join(lines).strip("\n") + "\n---\n" + body


def stamp_trust(text: str, kb_root, slug_map: dict[str, str] | None = None) -> tuple[str, str, bool]:
    """Compute trust and write trust_level/trust_rationale into frontmatter.

    Returns ``(new_text, level, changed)``. ``changed`` is False when the page
    already carries the same level and rationale.
    """
    level, rationale = compute_trust(text, kb_root, slug_map)
    existing = _read_frontmatter(text)
    if existing.get("trust_level") == level and existing.get("trust_rationale") == rationale:
        return text, level, False
    new_text = set_frontmatter_keys(text, {"trust_level": level, "trust_rationale": rationale})
    return new_text, level, new_text != text
