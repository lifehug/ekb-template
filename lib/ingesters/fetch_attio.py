"""Attio CRM fetcher.

Pulls recent notes (and their parent records) updated since `since`. Each
note → one Artifact. Attio's structured deal/record data is already
captured implicitly via notes that reference it.

Requires ATTIO_API_KEY in environment.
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

API_BASE = "https://api.attio.com/v2"


def _get(path: str, api_key: str) -> dict:
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def _post(path: str, body: dict, api_key: str) -> dict:
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def _format_body(note: dict) -> str:
    lines = []
    title = note.get("title") or "(untitled note)"
    lines.append(f"# {title}")
    lines.append("")
    if created := note.get("created_at"):
        lines.append(f"**Created:** {created}")
    parent_type = note.get("parent_object")
    parent_id = note.get("parent_record_id")
    if parent_type and parent_id:
        lines.append(f"**Parent:** {parent_type}/{parent_id}")
    if author := (note.get("created_by_actor") or {}).get("id"):
        lines.append(f"**Author:** {author}")
    lines.append("")
    content = note.get("content_plaintext") or note.get("content_markdown") or ""
    if content:
        lines.append(content)
    return "\n".join(lines)


def fetch(since: dt.datetime, config: dict, ctx: FetchContext) -> list[Artifact]:
    api_key = os.environ.get("ATTIO_API_KEY")
    if not api_key:
        print("  [attio] ATTIO_API_KEY not set — skipping", file=sys.stderr)
        return []

    limit = int(config.get("limit", 50))
    since_iso = since.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")

    # Attio's /v2/notes doesn't support filter-by-date in a list query directly,
    # so we list recent and filter client-side. Keep limit small (<=500).
    try:
        # Paginate up to 5 pages to cover a reasonable lookback.
        collected: list[dict] = []
        cursor = None
        for _ in range(5):
            path = f"/notes?limit={limit}"
            if cursor:
                path += f"&cursor={cursor}"
            page = _get(path, api_key)
            items = page.get("data") or []
            if not items:
                break
            collected.extend(items)
            cursor = page.get("next_cursor")
            if not cursor:
                break
    except (urllib.error.URLError, RuntimeError) as e:
        print(f"  [attio] fetch failed: {e}", file=sys.stderr)
        return []

    artifacts: list[Artifact] = []
    for note in collected:
        created = note.get("created_at", "")
        try:
            source_date = dt.datetime.fromisoformat(created.replace("Z", "+00:00"))
        except ValueError:
            continue
        if source_date < since:
            continue
        artifacts.append({
            "source": "attio",
            "source_ref": note.get("id", {}).get("note_id", ""),
            "source_date": source_date,
            "title": note.get("title") or "(attio note)",
            "body": _format_body(note),
            "source_trust": "corroborated",
            "metadata": {
                "parent_object": note.get("parent_object"),
                "parent_record_id": note.get("parent_record_id"),
            },
        })
    return artifacts


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from lib import ingest as _ing
    _ing._load_env()
    ctx = FetchContext(person_id="test", team="sales", kb_root=Path.cwd(), interactive=True)
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)
    got = fetch(since, {}, ctx)
    print(f"fetched {len(got)} notes")
    for a in got[:3]:
        print(f"  - {a['source_date'].date()} — {a['title'][:60]}")
