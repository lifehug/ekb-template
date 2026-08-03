#!/usr/bin/env python3
"""Shared classifier for wiki ``> ⚠️`` blockquote callouts.

Single source of truth for what counts as a *change-log* callout (ephemeral
"what changed this compile" notes — clutter we strip) versus a *keep-worthy*
caveat (trust/evidence caveats, contradiction flags, archived markers — which
stay on the page). Imported by the one-time strip script and by ``heal.py`` so
the regex and the keep/remove rule never drift apart.

The EKB Explorer renders any blockquote starting with ``⚠️`` as a yellow warning
box (``ekb-explorer/index.html``). Change-log callouts have no downstream
consumer — ``wiki/log.md`` already records per-page change one-liners — so they
are write-once/read-never clutter that accumulates on every compile.

Classification is **keep-when-ambiguous**: anything that reads like a trust
caveat is kept regardless of date, and only dated ``Update/Evidence/Note``
callouts with no caveat language are removed.
"""

from __future__ import annotations

import re

# Matches a full blockquote callout block: the leading ``> ⚠️ …`` line plus any
# following ``>`` continuation lines. Mirrors heal.py's historic CALLOUT_RE.
CALLOUT_RE = re.compile(r"^>\s*⚠️?.*(?:\n>.*)*", re.MULTILINE)

# Standing-caveat language. If a callout carries any of these it is a
# reader-facing trust/evidence/contradiction/archived signal and is KEPT even
# when dated. Deliberately specific to *caveat* phrasing: a bare mention of
# "reported" or "attributed" is NOT enough — change-narration like "New reported
# material adds …" must still be strippable. Negative-corroboration phrasing
# ("not corroborated") is a caveat; positive "corroborates" is not.
KEEP_SIGNALS = re.compile(
    r"""
      contradiction
    | archived
    | trust\ note
    | reported\ only
    | no\ detailed\ (?:regulatory\ )?analysis
    | further\ regulatory\ analysis
    | newly\ created
    | page\ created
    | this\ page\ is\ new
    | all\ claims\ above
    | all\ key\ (?:facts|points)\ above
    | uncorroborated
    | not\ (?:yet\ )?(?:been\ )?(?:independently\ )?corroborated
    | no\ (?:independent(?:ly)?\ )?corroborat
    | should\ not\ be\ treated
    | treat(?:ed)?\ as\ attributed
    | from\ a\ single\ "?reported"?\ source
    | single\ "reported"\ source
    | single\ reported\ source
    | directional\ until
    | remains?\ to\ be\ confirmed
    """,
    re.IGNORECASE | re.VERBOSE,
)

# A dated change-log opener: ``⚠️ Update|Evidence update|Evidence|Note … YYYY-MM-DD``.
CHANGELOG_FIRST_LINE = re.compile(
    r"⚠️?\s*(?:Update|Evidence update|Evidence|Note)\b.*\d{4}-\d{2}-\d{2}",
    re.IGNORECASE,
)

# Change-narration: a callout that leads by describing newly-ingested material
# ("New reported material adds …", "Additional material reconfirms …"). This is
# a per-compile change record, not a standing caveat — strip it even though it
# often mentions "reported"/"material".
NARRATION = re.compile(
    r"^\W*(?:new|additional|the\ new|further)\b.{0,40}\bmaterial\b",
    re.IGNORECASE,
)

# Strip the ``⚠️ Update/Evidence update/Note YYYY-MM-DD:`` prefix to test what follows.
_OPENER_PREFIX = re.compile(
    r"^\W*⚠️?\s*(?:Update|Evidence update|Evidence|Note)\b[^:]*:\s*",
    re.IGNORECASE,
)


def _callout_body(callout_text: str) -> str:
    """Strip the leading blockquote ``>`` markers so we test the prose."""
    return re.sub(r"(?m)^>\s?", "", callout_text)


def is_changelog_callout(callout_text: str) -> bool:
    """True for change-log / change-narration callouts; False for standing caveats.

    Keep-when-ambiguous: an explicit standing caveat is always kept; otherwise a
    dated ``Update/Evidence/Note`` opener or "New material …" narration is
    treated as a change record and stripped.
    """
    body = _callout_body(callout_text).strip()
    if not body:
        return False
    first_line = body.splitlines()[0]
    after_opener = _OPENER_PREFIX.sub("", first_line)
    # A change-narration LEAD ("New reported material adds …") is a change record
    # even if it appends a trust tag — strip it before honoring KEEP_SIGNALS.
    if NARRATION.match(after_opener) or NARRATION.match(first_line):
        return True
    # Standing caveats (page-level trust, contradiction, archived, gap) are kept.
    if KEEP_SIGNALS.search(body):
        return False
    # A dated opener with no caveat is a plain change-log.
    return bool(CHANGELOG_FIRST_LINE.search(first_line))


def strip_changelog_callouts(text: str) -> tuple[str, list[str]]:
    """Remove change-log callouts from ``text``; keep caveats untouched.

    Returns ``(new_text, removed_blocks)``. Splices out each removed block and
    collapses the blank-line gap it leaves behind.
    """
    matches = list(CALLOUT_RE.finditer(text))
    if not matches:
        return text, []
    removed: list[str] = []
    out = text
    for m in reversed(matches):
        block = m.group(0)
        if not is_changelog_callout(block):
            continue
        removed.append(block.strip())
        out = out[: m.start()] + out[m.end():]
    if not removed:
        return text, []
    out = re.sub(r"\n{3,}", "\n\n", out)
    removed.reverse()
    return out, removed
