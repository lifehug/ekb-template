"""Per-source fetchers used by lib.ingest.

Every fetcher in this package exposes:

    def fetch(since: datetime, config: dict, ctx: FetchContext) -> list[Artifact]

where:
    - since: lower bound on source_date (UTC). Fetcher returns nothing older.
    - config: the source's sub-dict from sources.yaml (e.g. slack channels list).
    - ctx: FetchContext with person_id, team, kb_root — so fetchers can
           read .env, existing ingest logs, team config, etc.

Each fetcher returns a list of Artifact dicts. lib.ingest handles the
redaction + write step uniformly — fetchers only pull and shape.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class FetchContext:
    """Runtime context handed to every fetcher."""
    person_id: str
    team: str
    kb_root: Path
    interactive: bool


Artifact = dict[str, Any]
# Expected keys on every Artifact:
#   source: str            — "gmail" | "fireflies" | "linear" | "attio" | "slack" | "telegram"
#   source_ref: str        — stable source-side identifier (thread id, transcript id, etc.)
#   source_date: datetime  — UTC timestamp of the artifact
#   title: str             — short human-readable label for filenames
#   body: str              — markdown body to write (fetcher already formats it)
#   metadata: dict         — any source-specific fields useful to a later classifier
#                            (attendees, channel, sender, etc.)
#
# Optional:
#   suggested_path: Path | None  — optional fetcher hint. lib.ingest still
#                                  runs the classifier and writes the best
#                                  route; inbox is only a failure fallback.


# Registry — maps source key in sources.yaml to fetcher module path.
# lib.ingest imports lazily so a missing optional dep doesn't break the whole run.
FETCHERS: dict[str, str] = {
    "gmail":     "lib.ingesters.fetch_gmail",
    "fireflies": "lib.ingesters.fetch_fireflies",
    "linear":    "lib.ingesters.fetch_linear",
    "attio":     "lib.ingesters.fetch_attio",
    "slack":     "lib.ingesters.fetch_slack",
    "telegram":  "lib.ingesters.fetch_telegram",
}
