"""Linear issue + comment fetcher.

Pulls issues updated since `since` along with their recent comments.
Each issue → one Artifact (comments concatenated into the body).

Requires LINEAR_API_KEY in environment.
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

API_URL = "https://api.linear.app/graphql"

ISSUE_QUERY = """
query($filter: IssueFilter, $first: Int) {
  issues(filter: $filter, first: $first, orderBy: updatedAt) {
    nodes {
      id
      identifier
      title
      description
      priority
      state { name type }
      team { key name }
      assignee { email name }
      createdAt
      updatedAt
      url
      comments(first: 50) {
        nodes {
          id
          body
          createdAt
          user { email name }
        }
      }
    }
  }
}
"""


def _graphql(query: str, variables: dict, api_key: str) -> dict:
    req = urllib.request.Request(
        API_URL,
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Authorization": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read())
    if "errors" in payload:
        raise RuntimeError(f"Linear GraphQL error: {payload['errors']}")
    return payload["data"]


def _format_body(issue: dict) -> str:
    lines = []
    ident = issue.get("identifier", "?")
    title = issue.get("title", "(untitled)")
    lines.append(f"# [{ident}] {title}")
    lines.append("")
    team = (issue.get("team") or {}).get("name", "?")
    state = (issue.get("state") or {}).get("name", "?")
    assignee = (issue.get("assignee") or {}).get("name", "unassigned")
    lines.append(f"**Team:** {team}  |  **State:** {state}  |  **Assignee:** {assignee}")
    if url := issue.get("url"):
        lines.append(f"**Link:** {url}")
    lines.append("")
    if desc := (issue.get("description") or "").strip():
        lines.append("## Description")
        lines.append("")
        lines.append(desc)
        lines.append("")
    comments = (issue.get("comments") or {}).get("nodes") or []
    if comments:
        lines.append("## Comments")
        lines.append("")
        for c in comments:
            user = (c.get("user") or {}).get("name", "?")
            created = c.get("createdAt", "")
            body = (c.get("body") or "").strip()
            lines.append(f"### {user} — {created}")
            lines.append("")
            lines.append(body)
            lines.append("")
    return "\n".join(lines)


def fetch(since: dt.datetime, config: dict, ctx: FetchContext) -> list[Artifact]:
    api_key = os.environ.get("LINEAR_API_KEY")
    if not api_key:
        print("  [linear] LINEAR_API_KEY not set — skipping", file=sys.stderr)
        return []

    since_iso = since.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    filt = {"updatedAt": {"gte": since_iso}}
    if team_keys := config.get("teams"):
        filt["team"] = {"key": {"in": team_keys}}

    try:
        data = _graphql(ISSUE_QUERY, {"filter": filt, "first": int(config.get("limit", 100))}, api_key)
    except (urllib.error.URLError, RuntimeError) as e:
        print(f"  [linear] fetch failed: {e}", file=sys.stderr)
        return []

    nodes = ((data.get("issues") or {}).get("nodes")) or []
    artifacts: list[Artifact] = []
    for issue in nodes:
        updated = issue.get("updatedAt", "")
        try:
            source_date = dt.datetime.fromisoformat(updated.replace("Z", "+00:00"))
        except ValueError:
            source_date = dt.datetime.now(dt.timezone.utc)
        artifacts.append({
            "source": "linear",
            "source_ref": issue.get("identifier", issue.get("id", "")),
            "source_date": source_date,
            "title": f"{issue.get('identifier', '?')} — {issue.get('title', '')}",
            "body": _format_body(issue),
            "source_trust": "corroborated",  # Linear is a structured system of record.
            "metadata": {
                "team": (issue.get("team") or {}).get("key"),
                "state": (issue.get("state") or {}).get("name"),
                "priority": issue.get("priority"),
                "url": issue.get("url"),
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
    print(f"fetched {len(got)} issues")
    for a in got[:3]:
        print(f"  - {a['source_ref']} — {a['title'][:60]} (state={a['metadata']['state']})")
