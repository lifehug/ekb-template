#!/usr/bin/env python3
"""Redact sensitive spans from content using rules loaded from
`config/exclusions.md`.

All rules are redact rules — matched content is replaced with
`[REDACTED: <category>]` and the surrounding document is preserved.

Rule shape (produced by `parse_exclusions_md`):
    {"category": "phone", "regex": re.Pattern, "scope": "line" | "paragraph",
     "reason": "Personal phone"}

CLI:
  cat doc.md | python3 lib/redact.py               # uses config/exclusions.md
  python3 lib/redact.py --rules-file path --file doc.md
"""

import argparse
import re
import sys
from pathlib import Path


PLACEHOLDER = "[REDACTED: {category}]"


def apply_exclusions(content: str, rules: list[dict]) -> tuple[str, list[dict]]:
    """Return (redacted_content, log).

    log: list of {"category": str, "count": int}, in rule order, only non-zero.
    """
    log = []
    for rule in rules:
        category = rule["category"]
        regex: re.Pattern = rule["regex"]
        scope = rule.get("scope", "line")
        placeholder = PLACEHOLDER.format(category=category)

        if scope == "paragraph":
            content, count = _sub_paragraph(content, regex, placeholder)
        else:
            content, count = regex.subn(placeholder, content)

        if count:
            log.append({"category": category, "count": count})
    return content, log


def _sub_paragraph(content: str, regex: re.Pattern, placeholder: str) -> tuple[str, int]:
    """Replace every paragraph containing a regex match with `placeholder`.

    Paragraphs are blank-line-delimited (`\\n\\n+`). Preserves paragraph
    separators between non-matching neighbours.
    """
    parts = re.split(r"(\n{2,})", content)
    count = 0
    for i in range(0, len(parts), 2):
        para = parts[i]
        if para and regex.search(para):
            parts[i] = placeholder
            count += 1
    return "".join(parts), count


_CELL_SPLIT = re.compile(r"(?<!\\)\|")


def _split_row(line: str) -> list[str]:
    """Split a markdown table row on unescaped `|`, then unescape `\\|` → `|`."""
    inner = line.strip()
    # Drop the leading/trailing pipe delimiters that bracket a table row.
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|"):
        inner = inner[:-1]
    return [c.strip().replace(r"\|", "|") for c in _CELL_SPLIT.split(inner)]


def parse_exclusions_md(text: str) -> list[dict]:
    """Parse `config/exclusions.md` rows: `| category | regex | scope | reason |`.

    Raises ValueError if any data row is missing the regex column.
    Skips the header row and the markdown separator row.
    Handles `\\|` as an escaped pipe inside regex cells.
    """
    rules = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        cells = _split_row(line)
        if len(cells) < 4:
            continue
        category, regex_src, scope, reason = cells[0], cells[1], cells[2], cells[3]
        if category.lower() == "category" or set(category) <= set("- "):
            continue
        # Strip surrounding backticks on regex/scope if the author used code formatting
        regex_src = regex_src.strip("`")
        scope = scope.strip("`") or "line"
        if not regex_src:
            raise ValueError(
                f"exclusions.md row '{category}' has no regex — every rule must provide one"
            )
        try:
            compiled = re.compile(regex_src)
        except re.error as e:
            raise ValueError(f"exclusions.md row '{category}' regex invalid: {e}") from e
        if scope not in ("line", "paragraph"):
            raise ValueError(
                f"exclusions.md row '{category}' scope must be 'line' or 'paragraph', got '{scope}'"
            )
        rules.append({
            "category": category,
            "regex": compiled,
            "scope": scope,
            "reason": reason,
        })
    return rules


def load_default_rules() -> list[dict]:
    repo_root = Path(__file__).resolve().parent.parent
    return parse_exclusions_md((repo_root / "config" / "exclusions.md").read_text())


def render_redactions_frontmatter(log: list[dict]) -> str:
    """Render the audit log as YAML suitable for appending to frontmatter.
    Returns '' if the log is empty."""
    if not log:
        return ""
    lines = ["redactions:"]
    for entry in log:
        lines.append(f"  - category: {entry['category']}")
        lines.append(f"    count: {entry['count']}")
    return "\n".join(lines) + "\n"


def main():
    p = argparse.ArgumentParser(description="Redact content per config/exclusions.md")
    p.add_argument("--rules-file", help="Override rules path (default: repo config/exclusions.md)")
    p.add_argument("--file", help="Input file (default: stdin)")
    p.add_argument("--show-log", action="store_true", help="Print redaction counts to stderr")
    args = p.parse_args()

    if args.rules_file:
        rules = parse_exclusions_md(Path(args.rules_file).read_text())
    else:
        rules = load_default_rules()

    content = Path(args.file).read_text() if args.file else sys.stdin.read()
    redacted, log = apply_exclusions(content, rules)
    sys.stdout.write(redacted)
    if args.show_log and log:
        sys.stderr.write("Redactions:\n")
        for e in log:
            sys.stderr.write(f"  {e['category']}: {e['count']}\n")


if __name__ == "__main__":
    main()
