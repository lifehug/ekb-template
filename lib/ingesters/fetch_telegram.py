"""Telegram message fetcher via ThreadTap MCP.

ThreadTap (https://threadtap.co) is a hosted service exposing an MCP
endpoint that searches a user's Telegram DMs and group chats. We use it
as the source-of-record for Telegram; no MTProto/bot setup is required
on the user's machine.

Requires THREADTAP_API_KEY in environment (picked up from `.env` by
lib.ingest._load_env).

The ThreadTap MCP surface we know about is `search_telegram`, which
requires a query string. To approximate "recent messages" we loop a
configurable list of query terms and union the results. Messages are
grouped by (chat, day) into one Artifact per bundle, mirroring the
Slack fetcher.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from lib.ingesters import Artifact, FetchContext

THREADTAP_MCP_URL = "https://threadtap.co/mcp"

DEFAULT_QUERIES = [
    "partnership",
    "integration",
    "stablebond",
    "treasury",
    "yield",
]


def _mcp_call(api_key: str, name: str, arguments: dict) -> dict:
    """POST a JSON-RPC tools/call to ThreadTap. Returns the `result` payload.

    Re-raises HTTP 429 so the caller can choose to retry, and exits for
    401/404 (permanent config problems). All other errors raise.
    """
    payload = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    req = urllib.request.Request(
        THREADTAP_MCP_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise
        if e.code == 401:
            raise RuntimeError("ThreadTap 401 — THREADTAP_API_KEY invalid or unauthorized")
        if e.code == 404:
            raise RuntimeError(f"ThreadTap 404 — endpoint not found ({THREADTAP_MCP_URL})")
        try:
            detail = e.read().decode("utf-8")
        except Exception:
            detail = ""
        raise RuntimeError(f"ThreadTap HTTP {e.code}: {e.reason} {detail}".strip())
    if "error" in body:
        raise RuntimeError(f"ThreadTap error: {body['error']}")
    return body.get("result", body)


# ThreadTap's `search_telegram` returns a single text blob, not structured
# JSON. Format observed:
#
#   Found N results:
#
#   1. **<sender>** in *<chat>*
#      <message text, may span multiple lines>
#      _<YYYY-MM-DD HH:MM> (relevance: XX%)_
#
#   2. ...
#
# We parse that blob into per-message dicts {chat, sender, text, timestamp}.
_RESULT_SPLIT = re.compile(r"(?m)^\d+\.\s+")
_HEADER_RE = re.compile(r"^\*\*(?P<sender>.+?)\*\*\s+in\s+\*(?P<chat>.+?)\*\s*$")
_FOOTER_RE = re.compile(
    r"_(?P<date>\d{4}-\d{2}-\d{2})\s+(?P<time>\d{2}:\d{2})\s+\(relevance:\s*\d+%\)_\s*$"
)


def _parse_text_blob(text: str) -> list[dict]:
    """Parse a ThreadTap text summary into structured message dicts."""
    if not text or "Found" not in text.split("\n", 1)[0] and text.lstrip().startswith("No results"):
        return []
    chunks = _RESULT_SPLIT.split(text)
    out: list[dict] = []
    for chunk in chunks[1:]:
        lines = [ln.rstrip() for ln in chunk.strip("\n").splitlines()]
        if not lines:
            continue
        h = _HEADER_RE.match(lines[0].strip())
        if not h:
            continue
        sender = h.group("sender").strip()
        chat = h.group("chat").strip()
        footer_idx = None
        footer_match = None
        for i in range(len(lines) - 1, 0, -1):
            m = _FOOTER_RE.match(lines[i].strip())
            if m:
                footer_idx = i
                footer_match = m
                break
        if footer_match is None:
            continue
        body_lines = [ln.strip() if ln.startswith("   ") else ln for ln in lines[1:footer_idx]]
        text_body = "\n".join(body_lines).strip()
        ts_str = f"{footer_match.group('date')}T{footer_match.group('time')}:00+00:00"
        out.append({
            "sender": sender,
            "chat": chat,
            "text": text_body,
            "timestamp": ts_str,
        })
    return out


def _extract_messages(result: dict) -> list[dict]:
    """Normalize ThreadTap MCP result into a list of message dicts.

    ThreadTap returns its matches as a single `type: text` blob formatted
    for human consumption. We parse that. We also keep a structured-item
    branch as a graceful fallback in case the API ever starts returning
    per-message JSON.
    """
    content = result
    if isinstance(result, dict):
        content = result.get("content", result.get("result", result))
    if isinstance(content, dict):
        content = [content]
    if not isinstance(content, list):
        return []
    out: list[dict] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text":
            out.extend(_parse_text_blob(item.get("text") or ""))
            continue
        if item.get("sender") or item.get("chat") or item.get("text") or item.get("message"):
            out.append(item)
    return out


def _msg_key(msg: dict) -> str:
    chat = (msg.get("chat") or "").strip()
    sender = (msg.get("sender") or "").strip()
    ts = str(msg.get("timestamp") or msg.get("date") or "")
    text = (msg.get("text") or msg.get("message") or "").strip()
    h = hashlib.sha1(text.encode("utf-8", errors="replace")).hexdigest()[:12]
    return f"{chat}|{sender}|{ts}|{h}"


def _parse_ts(value) -> dt.datetime | None:
    """Accept ISO strings or unix epoch (seconds or ms)."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        if v > 1e12:
            v /= 1000.0
        try:
            return dt.datetime.fromtimestamp(v, tz=dt.timezone.utc)
        except (OSError, ValueError):
            return None
    if isinstance(value, str):
        try:
            parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    return None


def _slug(text: str, maxlen: int = 40) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip()).strip("-").lower()
    return (s[:maxlen] or "chat")


def _format_bundle(chat: str, messages: list[dict]) -> str:
    lines = [f"# Telegram — {chat or '(unknown chat)'}", ""]
    for m in messages:
        ts = _parse_ts(m.get("timestamp") or m.get("date"))
        ts_str = ts.isoformat() if ts else str(m.get("timestamp") or m.get("date") or "")
        sender = m.get("sender") or "?"
        text = (m.get("text") or m.get("message") or "").strip()
        if not text:
            continue
        lines.append(f"**{sender}** — {ts_str}")
        lines.append("")
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def _search_once(
    api_key: str,
    query: str,
    *,
    limit: int,
    date_from: str,
    chat_filter: str | None,
) -> list[dict]:
    args = {"query": query, "limit": min(max(1, int(limit)), 50), "date_from": date_from}
    if chat_filter:
        args["chat_filter"] = chat_filter
    try:
        result = _mcp_call(api_key, "search_telegram", args)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            print(f"  [telegram] 429 rate-limited on '{query}', retrying in 10s", file=sys.stderr)
            time.sleep(10)
            try:
                result = _mcp_call(api_key, "search_telegram", args)
            except Exception as e2:
                print(f"  [telegram] '{query}' still failing: {e2}", file=sys.stderr)
                return []
        else:
            print(f"  [telegram] '{query}' failed: {e}", file=sys.stderr)
            return []
    except Exception as e:
        print(f"  [telegram] '{query}' failed: {e}", file=sys.stderr)
        return []
    return _extract_messages(result)


def fetch(since: dt.datetime, config: dict, ctx: FetchContext) -> list[Artifact]:
    api_key = os.environ.get("THREADTAP_API_KEY")
    if not api_key:
        print("  [telegram] THREADTAP_API_KEY not set — skipping", file=sys.stderr)
        return []

    queries: list[str] = list(config.get("queries") or DEFAULT_QUERIES)
    chats = config.get("chats") or [None]
    if not isinstance(chats, list):
        chats = [chats]
    limit = int(config.get("limit_per_query") or 20)

    since_utc = since.astimezone(dt.timezone.utc)
    date_from = since_utc.date().isoformat()
    since_floor = since_utc.timestamp()

    seen: dict[str, dict] = {}
    queries_matched: dict[str, set[str]] = {}

    for query in queries:
        for chat_filter in chats:
            msgs = _search_once(
                api_key,
                query,
                limit=limit,
                date_from=date_from,
                chat_filter=chat_filter,
            )
            for m in msgs:
                ts = _parse_ts(m.get("timestamp") or m.get("date"))
                if ts and ts.timestamp() < since_floor:
                    continue
                key = _msg_key(m)
                if key not in seen:
                    seen[key] = m
                queries_matched.setdefault(key, set()).add(query)

    if not seen:
        return []

    by_bucket: dict[tuple[str, str], list[dict]] = {}
    for key, m in seen.items():
        ts = _parse_ts(m.get("timestamp") or m.get("date"))
        day = (ts or since_utc).date().isoformat()
        chat = (m.get("chat") or "unknown").strip() or "unknown"
        by_bucket.setdefault((chat, day), []).append(m)

    artifacts: list[Artifact] = []
    for (chat, day), bucket in by_bucket.items():
        bucket.sort(key=lambda m: (_parse_ts(m.get("timestamp") or m.get("date")) or since_utc))
        chat_slug = _slug(chat)
        source_date = dt.datetime.fromisoformat(f"{day}T00:00:00+00:00")
        matched = sorted({
            q
            for m in bucket
            for q in queries_matched.get(_msg_key(m), set())
        })
        artifacts.append({
            "source": "telegram",
            "source_ref": f"{chat_slug}:{day}",
            "source_date": source_date,
            "title": f"telegram-{chat_slug}-{day}",
            "body": _format_bundle(chat, bucket),
            "source_trust": "opinion",
            "metadata": {
                "chat": chat,
                "message_count": len(bucket),
                "queries_matched": matched,
            },
        })

    return artifacts


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from lib import ingest as _ing
    _ing._load_env()
    ctx = FetchContext(person_id="test", team="ceo", kb_root=Path.cwd(), interactive=True)
    since_dt = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)
    queries_arg = sys.argv[1:] if len(sys.argv) > 1 else DEFAULT_QUERIES
    got = fetch(since_dt, {"queries": queries_arg, "limit_per_query": 20}, ctx)
    print(f"fetched {len(got)} bundle(s)")
    for a in got[:5]:
        meta = a["metadata"]
        print(
            f"  - {meta['chat']} {a['source_date'].date()} "
            f"({meta['message_count']} msg, matched={meta['queries_matched']})"
        )
