#!/usr/bin/env python3
"""EKB Citation Lint — find broken inline [path.md] citations in wiki pages.

100% deterministic, zero LLM cost. Scans every wiki page across all tiers,
extracts inline citations, and checks whether each cited path exists in the
repo. Outputs a report and optionally notifies via Telegram.

Usage:
    python3 scripts/lint_citations.py                  # report to stdout
    python3 scripts/lint_citations.py --notify telegram  # summary to Telegram
    python3 scripts/lint_citations.py --json             # machine-readable output

Two categories of broken citation:
  1. Path does not exist anywhere in the repo (hallucinated or deleted).
  2. Bare filename exists but is cited without its directory prefix
     (e.g. [cbdc.md] instead of [wiki/concepts/cbdc.md]).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KB_ROOT))
from lib.notify_links import page_url  # noqa: E402
import wiki_warnings  # noqa: E402

REPORT_PATH = KB_ROOT / "wiki" / "citation-lint.md"
# Destination chat for pipeline notifications — set EKB_TELEGRAM_CHAT_ID in .env
TELEGRAM_CHAT_ID = os.environ.get("EKB_TELEGRAM_CHAT_ID", "")
_EXCLUDED_REPORTS = {
    KB_ROOT / "wiki" / "citation-lint.md",
    KB_ROOT / "wiki" / "placement-lint.md",
    KB_ROOT / "wiki" / "placement-heal.md",
}

# Match inline citations like [some/path.md] or [some/path.md#section]
_CITATION_RE = re.compile(r"\[([a-zA-Z0-9_./-]+\.md(?:#[^\]]*)?)\]")

# Directories to scan for wiki pages (all tiers)
_WIKI_DIRS = [
    KB_ROOT / "wiki",
    KB_ROOT / "teams" / "cfo" / "wiki",
    KB_ROOT / "teams" / "ceo" / "wiki",
    KB_ROOT / "teams" / "cto" / "wiki",
    KB_ROOT / "teams" / "ai" / "wiki",
]

# Search paths for resolving citations (tried in order)
_SEARCH_ROOTS = [
    KB_ROOT,                          # repo-root-relative (most common)
    KB_ROOT / "wiki",                 # bare filenames might live under wiki/
    KB_ROOT / "wiki" / "concepts",
    KB_ROOT / "wiki" / "entities" / "companies",
    KB_ROOT / "wiki" / "entities" / "people",
    KB_ROOT / "wiki" / "markets",
    KB_ROOT / "wiki" / "theses",
    KB_ROOT / "shared",
    KB_ROOT / "teams" / "cfo",
    KB_ROOT / "teams" / "ceo",
    KB_ROOT / "teams" / "cto",
]


def collect_wiki_pages() -> list[Path]:
    """All .md files under wiki directories across all tiers."""
    pages = []
    for d in _WIKI_DIRS:
        if d.exists():
            pages.extend(sorted(d.rglob("*.md")))
    return [p for p in pages if p not in _EXCLUDED_REPORTS]


def extract_citations(text: str) -> list[str]:
    """All inline [path.md] citations from page text (with fragments stripped)."""
    return [m.group(1).split("#")[0] for m in _CITATION_RE.finditer(text)]


def resolve_path(cited: str) -> Path | None:
    """Try to find the cited file. Returns the resolved Path or None."""
    # Direct (repo-root-relative)
    direct = KB_ROOT / cited
    if direct.is_file():
        return direct
    # Try each search root
    for root in _SEARCH_ROOTS:
        candidate = root / cited
        if candidate.is_file():
            return candidate
    # Bare filename search (last resort — find anywhere in repo)
    name = Path(cited).name
    if name == cited:  # only for bare filenames, not paths with /
        for root in _SEARCH_ROOTS:
            for match in root.rglob(name):
                if match.is_file():
                    return match
    return None


def scan() -> dict:
    """Run the full citation scan. Returns structured results."""
    pages = collect_wiki_pages()
    broken: dict[str, list[dict]] = {}  # page_rel -> [{"cited": ..., "resolution": ...}]
    self_citations: dict[str, list[str]] = {}  # page_rel -> [cited, ...]
    total_citations = 0
    total_broken = 0
    total_self = 0
    resolvable_elsewhere = 0

    # Build a name→path index for suggesting fixes
    name_index: dict[str, list[str]] = {}
    for root in _SEARCH_ROOTS[:1]:  # just KB_ROOT for the full index
        for f in root.rglob("*.md"):
            name_index.setdefault(f.name, []).append(
                str(f.relative_to(KB_ROOT)))

    for page in pages:
        rel = str(page.relative_to(KB_ROOT))
        text = page.read_text(encoding="utf-8", errors="replace")
        citations = extract_citations(text)
        seen_in_page = set()

        for cited in citations:
            if cited in seen_in_page:
                continue
            seen_in_page.add(cited)
            total_citations += 1

            # Self-citation check: page citing itself (full path or bare name)
            if cited == rel or cited == page.name:
                total_self += 1
                self_citations.setdefault(rel, []).append(cited)
                continue

            resolved = resolve_path(cited)
            if resolved:
                # Check if it resolves to the page itself (indirect self-cite)
                try:
                    if resolved.resolve() == page.resolve():
                        total_self += 1
                        self_citations.setdefault(rel, []).append(cited)
                        continue
                except OSError:
                    pass
                continue

            total_broken += 1
            # Check if the bare filename exists somewhere
            name = Path(cited).name
            suggestions = name_index.get(name, [])
            # Filter out suggestions that point back to the page itself
            suggestions = [s for s in suggestions if s != rel]
            if suggestions:
                resolvable_elsewhere += 1

            broken.setdefault(rel, []).append({
                "cited": cited,
                "suggestions": suggestions[:3],
            })

    return {
        "total_pages": len(pages),
        "scanned_pages": [str(p.relative_to(KB_ROOT)) for p in pages],
        "total_unique_citations": total_citations,
        "total_broken": total_broken,
        "total_self_citations": total_self,
        "self_citation_pages": len(self_citations),
        "resolvable_elsewhere": resolvable_elsewhere,
        "truly_missing": total_broken - resolvable_elsewhere,
        "affected_pages": len(broken),
        "broken": broken,
        "self_citations": self_citations,
    }


def warnings_from_results(results: dict) -> list[dict]:
    """Convert citation lint results into normalized warning records."""
    warnings: list[dict] = []
    for page_rel, items in sorted(results.get("broken", {}).items()):
        for item in items:
            cited = str(item.get("cited") or "")
            suggestions = [str(s) for s in item.get("suggestions", [])]
            if suggestions:
                message = f"Broken citation `{cited}`; suggested replacement `{suggestions[0]}`"
            else:
                message = f"Broken citation `{cited}`; file not found anywhere"
            warnings.append(wiki_warnings.make_warning(
                path=page_rel,
                kind="broken_citation",
                source="lint_citations",
                anchor=cited,
                message=message,
                heal_strategy="citation_repair",
                data={
                    "cited": cited,
                    "suggestions": suggestions,
                },
            ))

    for page_rel, cites in sorted(results.get("self_citations", {}).items()):
        for cited in cites:
            cited = str(cited)
            warnings.append(wiki_warnings.make_warning(
                path=page_rel,
                kind="self_citation",
                source="lint_citations",
                anchor=cited,
                message=f"Page cites itself as a source: `{cited}`",
                heal_strategy="citation_repair",
                data={"cited": cited},
            ))
    return warnings


def sync_warning_ledger(results: dict) -> dict:
    """Persist citation warnings to the unified warning ledger."""
    scope = set(str(p) for p in results.get("scanned_pages", []))
    return wiki_warnings.replace_source_warnings(
        "lint_citations",
        warnings_from_results(results),
        scope_paths=scope,
    )


def render_report(results: dict) -> str:
    """Markdown report for wiki/citation-lint.md."""
    lines = [
        "# Citation Lint Report",
        "",
        f"*Auto-generated by `scripts/lint_citations.py`*",
        "",
        f"- **Wiki pages scanned:** {results['total_pages']}",
        f"- **Unique citations checked:** {results['total_unique_citations']}",
        f"- **Broken citations:** {results['total_broken']}",
        f"  - Resolvable (file exists, wrong path): {results['resolvable_elsewhere']}",
        f"  - Truly missing (file not found): {results['truly_missing']}",
        f"- **Affected pages:** {results['affected_pages']}",
        "",
    ]

    if results.get("total_self_citations", 0):
        lines.append(f"- **Self-citations (page cites itself):** {results['total_self_citations']} across {results['self_citation_pages']} pages")
        lines.append("")

    if not results["broken"] and not results.get("self_citations"):
        lines.append("✅ All citations resolve correctly.")
        return "\n".join(lines) + "\n"

    if results.get("self_citations"):
        lines.append("---")
        lines.append("")
        lines.append("## Self-Citations (page cites itself as source)")
        lines.append("")
        for page_rel, cites in sorted(results["self_citations"].items()):
            lines.append(f"- `{page_rel}`: {len(cites)}× `[{cites[0]}]`")
        lines.append("")

    lines.append("---")
    lines.append("")

    # Sort by number of broken citations (worst pages first)
    for page_rel, items in sorted(
        results["broken"].items(), key=lambda x: -len(x[1])
    ):
        lines.append(f"## `{page_rel}` ({len(items)} broken)")
        lines.append("")
        for item in items:
            cited = item["cited"]
            suggestions = item["suggestions"]
            if suggestions:
                fix = f" → **did you mean:** `{suggestions[0]}`"
                if len(suggestions) > 1:
                    fix += f" (or {', '.join(f'`{s}`' for s in suggestions[1:])})"
            else:
                fix = " — **file not found anywhere**"
            lines.append(f"- `[{cited}]`{fix}")
        lines.append("")

    return "\n".join(lines) + "\n"


def render_telegram_summary(results: dict) -> str:
    """Short Telegram summary."""
    if results["total_broken"] == 0 and results.get("total_self_citations", 0) == 0:
        return "✅ Citation lint clean — all citations resolve."

    if results["total_broken"] == 0 and results.get("total_self_citations", 0) > 0:
        return (
            f"⚠️ Citation lint: {results['total_self_citations']} self-citations "
            f"across {results['self_citation_pages']} pages (pages citing themselves as sources)\n"
            f"Full report: wiki/citation-lint.md"
        )

    lines = [
        f"📋 Citation Lint — {results['total_broken']} broken across {results['affected_pages']} pages",
        f"  • {results['resolvable_elsewhere']} fixable (wrong path, file exists)",
        f"  • {results['truly_missing']} truly missing (file not found)",
        "",
        "Top offenders:",
    ]
    # Top 8 worst pages — each links to the offending page on the site.
    for page_rel, items in sorted(
        results["broken"].items(), key=lambda x: -len(x[1])
    )[:8]:
        lines.append(f"  {len(items)}× {page_rel.split('/')[-1]}")
        lines.append(f"  {page_url(page_rel)}")

    lines.append("")
    lines.append("Full report: wiki/citation-lint.md")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
def _get_bot_token() -> str | None:
    for path in (
        Path.home() / ".openclaw" / "openclaw.json",
        Path.home() / ".config" / "openclaw" / "openclaw.json",
    ):
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text())
            token = (data.get("channels", {}).get("telegram") or {}).get("botToken")
            if token:
                return token
        except (json.JSONDecodeError, OSError):
            continue
    return None


def _send_telegram(token: str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "disable_web_page_preview": "true",
    }).encode()
    try:
        req = urllib.request.Request(url, data=payload)
        with urllib.request.urlopen(req, timeout=15) as resp:
            result = json.loads(resp.read())
            return bool(result.get("ok"))
    except Exception as e:
        print(f"[lint_citations] telegram send failed: {e}", file=sys.stderr)
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--notify", choices=["telegram", "summary"], default=None,
                        help="Send summary to Telegram after scanning")
    parser.add_argument("--json", action="store_true",
                        help="Output raw JSON instead of markdown")
    parser.add_argument("--report", action="store_true",
                        help="Write wiki/citation-lint.md report file")
    args = parser.parse_args()

    results = scan()

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        report = render_report(results)
        print(report)

    if args.report:
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(render_report(results), encoding="utf-8")
        sync_warning_ledger(results)
        print(f"[lint_citations] wrote {REPORT_PATH}", file=sys.stderr)

    if args.notify == "telegram":
        token = _get_bot_token()
        if token:
            summary = render_telegram_summary(results)
            ok = _send_telegram(token, summary)
            print(f"[lint_citations] telegram: {'sent' if ok else 'failed'}")
        else:
            print("[lint_citations] no Telegram bot token", file=sys.stderr)
    elif args.notify == "summary":
        print(render_telegram_summary(results))

    return 0


if __name__ == "__main__":
    sys.exit(main())
