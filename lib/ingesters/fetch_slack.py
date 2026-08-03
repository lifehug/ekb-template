"""Slack message fetcher.

Uses `search.messages` (the only method a user OAuth token with `search:read`
can call without needing channel-membership scopes). For each channel listed
in sources.yaml `channels:` (exact names) or `channel_prefixes:` (e.g. ["ext-"])
to auto-discover channels by prefix, queries `in:#<channel> after:<since-date>` and
groups matches by day into one Artifact per (channel, day).

Requires SLACK_USER_TOKEN (xoxp-, with search:read scope) in environment.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from lib.ingesters import Artifact, FetchContext

API_BASE = "https://slack.com/api"


def _call(method: str, params: dict, token: str) -> dict:
    url = f"{API_BASE}/{method}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read())
    if not payload.get("ok"):
        raise RuntimeError(f"Slack API error ({method}): {payload.get('error')}")
    return payload


def _format_messages(channel: str, messages: list[dict]) -> str:
    lines = [f"# Slack — #{channel}", ""]
    for m in messages:
        ts = m.get("ts", "0")
        try:
            when = dt.datetime.fromtimestamp(float(ts), tz=dt.timezone.utc).isoformat()
        except ValueError:
            when = ts
        user = (m.get("username") or m.get("user") or "?")
        text = (m.get("text") or "").strip()
        permalink = m.get("permalink")
        if text:
            lines.append(f"**{user}** — {when}")
            if permalink:
                lines.append(f"[permalink]({permalink})")
            lines.append("")
            lines.append(text)
            lines.append("")
    return "\n".join(lines)


def _search_channel(channel: str, since: dt.datetime, token: str, max_pages: int = 5) -> list[dict]:
    """Search one channel since a date. Paginates up to max_pages of 100 results."""
    # Slack search uses `after:YYYY-MM-DD` (exclusive).
    after = (since - dt.timedelta(days=1)).astimezone(dt.timezone.utc).strftime("%Y-%m-%d")
    query = f"in:#{channel} after:{after}"
    results: list[dict] = []
    for page in range(1, max_pages + 1):
        try:
            payload = _call("search.messages", {
                "query": query,
                "count": "100",
                "page": str(page),
                "sort": "timestamp",
                "sort_dir": "desc",
            }, token)
        except RuntimeError as e:
            print(f"  [slack] search #{channel} failed: {e}", file=sys.stderr)
            break
        msgs = ((payload.get("messages") or {}).get("matches")) or []
        if not msgs:
            break
        results.extend(msgs)
        paging = (payload.get("messages") or {}).get("paging") or {}
        if page >= paging.get("pages", 1):
            break
    return results


def _resolve_channel_prefixes(prefixes: list[str], token: str) -> list[str]:
    """Discover channel names matching any of the given prefixes via search.

    Uses a dummy search query per prefix to find channel names that appear
    in results. Slack's search.messages API exposes channel names in
    match["channel"]["name"], so we collect unique names that start with
    each prefix.
    """
    resolved: list[str] = []
    seen: set[str] = set()
    for prefix in prefixes:
        # Search for any message in channels starting with this prefix.
        # We use a broad query and extract unique channel names.
        query = f"in:#{prefix}*"
        try:
            payload = _call("search.messages", {
                "query": query,
                "count": "100",
                "page": "1",
            }, token)
            msgs = ((payload.get("messages") or {}).get("matches")) or []
            for m in msgs:
                name = (m.get("channel") or {}).get("name", "")
                if name.startswith(prefix) and name not in seen:
                    seen.add(name)
                    resolved.append(name)
        except RuntimeError as e:
            print(f"  [slack] prefix discovery for '{prefix}*' failed: {e}", file=sys.stderr)
    return resolved


def fetch(since: dt.datetime, config: dict, ctx: FetchContext) -> list[Artifact]:
    token = os.environ.get("SLACK_USER_TOKEN")
    if not token:
        print("  [slack] SLACK_USER_TOKEN not set — skipping", file=sys.stderr)
        return []

    channels: list[str] = list(config.get("channels") or [])
    prefixes: list[str] = list(config.get("channel_prefixes") or [])

    # Resolve prefix patterns into concrete channel names
    if prefixes:
        discovered = _resolve_channel_prefixes(prefixes, token)
        if discovered:
            print(f"  [slack] discovered {len(discovered)} channel(s) matching prefix(es) {prefixes}: {discovered}", file=sys.stderr)
        channels = list(dict.fromkeys(channels + discovered))  # dedupe, preserve order

    if not channels:
        print("  [slack] no channels listed in sources.yaml — skipping (add channels: [...] or channel_prefixes: [ext-])", file=sys.stderr)
        return []

    since_ts_floor = since.astimezone(dt.timezone.utc).timestamp()
    artifacts: list[Artifact] = []

    for channel in channels:
        matches = _search_channel(channel, since, token)
        # search.messages returns messages across the full `after:` window, which is
        # (since - 1d) — filter to the exact `since` cutoff client-side.
        matches = [m for m in matches if float(m.get("ts", "0")) >= since_ts_floor]
        if not matches:
            continue
        by_day: dict[str, list[dict]] = {}
        for m in matches:
            try:
                day = dt.datetime.fromtimestamp(float(m.get("ts", "0")), tz=dt.timezone.utc).date().isoformat()
            except ValueError:
                continue
            by_day.setdefault(day, []).append(m)
        for day, day_msgs in by_day.items():
            source_date = dt.datetime.fromisoformat(f"{day}T00:00:00+00:00")
            day_msgs.sort(key=lambda m: float(m.get("ts", "0")))
            artifacts.append({
                "source": "slack",
                "source_ref": f"{channel}:{day}",
                "source_date": source_date,
                "title": f"slack-{channel}-{day}",
                "body": _format_messages(channel, day_msgs),
                "source_trust": "reported",
                "metadata": {"channel": channel, "message_count": len(day_msgs)},
            })
    return artifacts


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from lib import ingest as _ing
    _ing._load_env()
    ctx = FetchContext(person_id="test", team="sales", kb_root=Path.cwd(), interactive=True)
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)
    channels = sys.argv[1:] if len(sys.argv) > 1 else ["bd"]
    got = fetch(since, {"channels": channels}, ctx)
    print(f"fetched {len(got)} day-bundles")
    for a in got[:5]:
        print(f"  - #{a['metadata']['channel']} {a['source_date'].date()} ({a['metadata']['message_count']} msgs)")
