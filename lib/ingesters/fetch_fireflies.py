"""Fireflies transcript fetcher.

Pulls meeting transcripts since `since`, returns one Artifact per transcript
with a markdown-formatted body (title, date, attendees, full transcript).

Requires FIREFLIES_API_KEY in environment or .env.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

from lib.ingesters import Artifact, FetchContext

API_URL = "https://api.fireflies.ai/graphql"

# Pull title, date, attendees, and full sentence-level transcript.
LIST_QUERY = """
query($fromDate: DateTime, $limit: Int) {
  transcripts(fromDate: $fromDate, limit: $limit) {
    id
    title
    date
    duration
    meeting_attendees { email name displayName }
    sentences { text speaker_name start_time }
  }
}
"""


def _graphql(query: str, variables: dict, api_key: str) -> dict:
    req = urllib.request.Request(
        API_URL,
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read())
    if "errors" in payload:
        raise RuntimeError(f"Fireflies GraphQL error: {payload['errors']}")
    return payload["data"]


def _format_body(t: dict) -> str:
    """Render a transcript dict as readable markdown."""
    lines = []
    lines.append(f"# {t.get('title') or '(untitled)'}")
    lines.append("")
    if date := t.get("date"):
        try:
            d = dt.datetime.fromtimestamp(int(date) / 1000, tz=dt.timezone.utc)
            lines.append(f"**Date:** {d.isoformat()}")
        except (ValueError, TypeError):
            lines.append(f"**Date:** {date}")
    if dur := t.get("duration"):
        lines.append(f"**Duration:** {dur} min")
    attendees = t.get("meeting_attendees") or []
    if attendees:
        names = [a.get("displayName") or a.get("name") or a.get("email", "?") for a in attendees]
        lines.append(f"**Attendees:** {', '.join(names)}")
    lines.append("")
    lines.append("## Transcript")
    lines.append("")
    for s in (t.get("sentences") or []):
        speaker = s.get("speaker_name") or "?"
        text = (s.get("text") or "").strip()
        if text:
            lines.append(f"**{speaker}:** {text}")
            lines.append("")
    return "\n".join(lines)


def fetch(since: dt.datetime, config: dict, ctx: FetchContext) -> list[Artifact]:
    api_key = os.environ.get("FIREFLIES_API_KEY")
    if not api_key:
        print("  [fireflies] FIREFLIES_API_KEY not set — skipping", file=sys.stderr)
        return []

    # Fireflies expects ISO 8601 with Z suffix; accept an aware datetime.
    from_date = since.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    limit = int(config.get("limit", 50))

    try:
        data = _graphql(LIST_QUERY, {"fromDate": from_date, "limit": limit}, api_key)
    except (urllib.error.URLError, RuntimeError) as e:
        print(f"  [fireflies] fetch failed: {e}", file=sys.stderr)
        return []

    transcripts = data.get("transcripts") or []
    artifacts: list[Artifact] = []
    for t in transcripts:
        date_ms = t.get("date")
        try:
            source_date = dt.datetime.fromtimestamp(int(date_ms) / 1000, tz=dt.timezone.utc)
        except (ValueError, TypeError):
            source_date = dt.datetime.now(dt.timezone.utc)
        attendees = t.get("meeting_attendees") or []
        external = [
            a for a in attendees
            if (a.get("email") or "") and not (a.get("email") or "").endswith("@etherfuse.com")
        ]
        # Cron defaults to `reported`. Upgrading to `authoritative` requires
        # topic-vs-attendee judgment (see kb-ingest SKILL.md Step 6b table) —
        # only the interactive skill can make that call reliably.
        artifacts.append({
            "source": "fireflies",
            "source_ref": t.get("id", ""),
            "source_date": source_date,
            "title": t.get("title") or "(untitled)",
            "body": _format_body(t),
            "source_trust": "reported",
            "metadata": {
                "duration": t.get("duration"),
                "attendee_count": len(attendees),
                "external_attendees": [a.get("email") for a in external],
            },
        })
    return artifacts


if __name__ == "__main__":
    # Standalone test: python3 -m lib.ingesters.fetch_fireflies
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from lib import ingest as _ing
    _ing._load_env()
    ctx = FetchContext(person_id="test", team="sales", kb_root=Path.cwd(), interactive=True)
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)
    got = fetch(since, {"since": "7d"}, ctx)
    print(f"fetched {len(got)} transcripts")
    for a in got[:3]:
        print(f"  - {a['source_date'].date()} — {a['title']} (trust={a['source_trust']})")
