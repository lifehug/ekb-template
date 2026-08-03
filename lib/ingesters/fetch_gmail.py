"""Gmail thread fetcher.

Thin wrapper around lib.gmail. Uses the standard OAuth flow + credentials
resolution chain documented in lib/gmail.py. Each matched thread → one
Artifact containing the full thread as markdown.

Requires ~/.ekb_gmail_credentials.json (or fallback paths) + an authenticated
token at ~/.ekb_gmail_token.json. Run `/setup-gmail` if neither exists.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import re
import sys
from pathlib import Path

from lib.ingesters import Artifact, FetchContext
from lib import gmail as _gmail


_QUOTE_LINE = re.compile(r"^\s*>")
# "On Tue, Mar 10, 2026 at 11:45 AM Foo <foo@x.com> wrote:" — single or wrapped.
_ATTRIB_1LINE = re.compile(r"(?m)^[ \t]*On\b[^\n]*\bwrote:[ \t]*$")
_ATTRIB_2LINE = re.compile(r"(?m)^[ \t]*On\b[^\n]*\n[^\n>]*\bwrote:[ \t]*$")
_BLANKS = re.compile(r"\n[ \t]*\n[ \t]*\n+")


def strip_quoted_text(body: str) -> str:
    """Remove quoted reply history from a single email message body.

    Drops lines beginning with ``>`` (the quoted copy of earlier messages) and
    the ``On ... wrote:`` attribution that introduces them, then collapses the
    blank lines left behind. Genuine message text never starts with ``>`` so it
    is preserved, and in a normal reply chain every earlier message still
    appears once as its own block elsewhere in the thread — so no distinct
    content is lost.

    Only lines beginning with ``>`` are dropped, so genuine forwarded content —
    which Gmail places UNquoted at the top of a message (``---------- Forwarded
    message ---------``) — is left untouched; only its ``>``-quoted duplicate
    copies are removed.

    Safety guard: if stripping would leave the body empty (a message that is
    nothing but quoted history), the original is returned unchanged so a message
    is never blanked out entirely.
    """
    if not body or ">" not in body:
        return body
    kept = [ln for ln in body.split("\n") if not _QUOTE_LINE.match(ln)]
    text = "\n".join(kept)
    text = _ATTRIB_2LINE.sub("", text)
    text = _ATTRIB_1LINE.sub("", text)
    text = _BLANKS.sub("\n\n", text).strip("\n")
    # Guard: never reduce a message to nothing (pure-quote body) — keep original.
    if not text.strip():
        return body
    return text


def _parse_date(raw: str) -> dt.datetime:
    """Parse RFC 2822 Date header → aware UTC datetime."""
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except (TypeError, ValueError):
        return dt.datetime.now(dt.timezone.utc)


def _format_thread(messages: list[dict]) -> tuple[str, str, dt.datetime]:
    """Return (title, body_markdown, latest_date) for a thread-as-list-of-msg-dicts.

    The list shape is what lib.gmail.get_thread returns — each element has
    `id`, `date` (string), `subject`, `from`, `to`, `cc`, `snippet`, `body`.
    """
    if not messages:
        return "(empty thread)", "", dt.datetime.now(dt.timezone.utc)

    title = messages[0].get("subject", "(no subject)")
    dates: list[dt.datetime] = []
    lines = [f"# {title}", ""]
    for m in messages:
        date_str = m.get("date", "")
        try:
            d = dt.datetime.strptime(date_str, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)
        except ValueError:
            d = dt.datetime.now(dt.timezone.utc)
        dates.append(d)
        who = m.get("from", "?")
        to = m.get("to", "")
        lines.append(f"## {who} → {to}")
        lines.append(f"**Date:** {d.isoformat()}")
        lines.append("")
        body = (m.get("body") or m.get("snippet") or "").strip()
        body = strip_quoted_text(body)
        lines.append(body or "(no text body)")
        lines.append("")

    latest = max(dates) if dates else dt.datetime.now(dt.timezone.utc)
    return title, "\n".join(lines), latest


def fetch(since: dt.datetime, config: dict, ctx: FetchContext) -> list[Artifact]:
    try:
        service = _gmail.get_gmail_service()
    except (FileNotFoundError, RuntimeError, Exception) as e:
        print(f"  [gmail] auth failed: {e}", file=sys.stderr)
        return []

    # Gmail query date syntax: after:YYYY/MM/DD.
    after = since.astimezone(dt.timezone.utc).strftime("%Y/%m/%d")
    user_query = config.get("query", "").strip()
    query = f"after:{after}"
    if user_query:
        query = f"{user_query} {query}"
    max_results = int(config.get("limit", 50))

    try:
        messages = _gmail.search_emails(service, query, max_results=max_results)
    except Exception as e:
        print(f"  [gmail] search failed: {e}", file=sys.stderr)
        return []

    # Dedupe by thread id — a thread may surface multiple times in the list.
    thread_ids: dict[str, None] = {}
    for m in messages:
        tid = m.get("threadId")
        if tid and tid not in thread_ids:
            thread_ids[tid] = None

    artifacts: list[Artifact] = []
    for tid in thread_ids:
        try:
            thread = _gmail.get_thread(service, tid)
        except Exception as e:
            print(f"  [gmail] get_thread {tid} failed: {e}", file=sys.stderr)
            continue
        title, body, latest = _format_thread(thread)
        if latest < since:
            continue
        artifacts.append({
            "source": "gmail",
            "source_ref": tid,
            "source_date": latest,
            "title": title,
            "body": body,
            "source_trust": "reported",
            "metadata": {"message_count": len(thread)},
        })
    return artifacts


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from lib import ingest as _ing
    _ing._load_env()
    ctx = FetchContext(person_id="test", team="sales", kb_root=Path.cwd(), interactive=True)
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)
    got = fetch(since, {"limit": 10}, ctx)
    print(f"fetched {len(got)} threads")
    for a in got[:5]:
        print(f"  - {a['source_date'].date()} — {a['title'][:60]}")
