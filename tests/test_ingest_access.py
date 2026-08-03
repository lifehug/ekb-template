import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lib import access
from lib.classify import ClassifierResult, Destination
from lib import ingest


class IngestAccessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "shared").mkdir()
        (self.root / "teams").mkdir()
        (self.root / "config" / "access.json").write_text(json.dumps({
            "_levels": {"general": "", "finance": "", "executive": "", "ai": ""},
            "_team_tiers": {"cfo": "finance", "ceo": "executive", "ai": "ai"},
            "_private_teams": ["cfo", "ceo", "ai"],
            "_inactive_teams": [],
            "users": {},
            "_default": ["general"],
        }))
        access.clear_caches()
        self.kb_patch = mock.patch("lib.ingest.KB_ROOT", self.root)
        self.kb_patch.start()

    def tearDown(self):
        self.kb_patch.stop()
        access.clear_caches()
        self.tmp.cleanup()

    def artifact(self):
        return {
            "source": "fireflies",
            "source_ref": "meeting-1",
            "source_date": dt.datetime(2026, 6, 17, tzinfo=dt.timezone.utc),
            "title": "Brazil market meeting",
            "body": "General Brazil market notes. Sensitive CFO legal detail.",
            "metadata": {},
        }

    def test_sanitized_general_primary_writes_when_private_split_repo_missing(self):
        result = ClassifierResult(
            primary=Destination(
                path="shared/markets/brazil.md",
                tier="general",
                source_trust="reported",
                body_override="General Brazil market notes.",
            ),
            splits=[
                Destination(
                    path="teams/cfo/legal/brazil.md",
                    tier="finance",
                    source_trust="reported",
                    body_override="Sensitive CFO legal detail.",
                )
            ],
        )

        written = ingest._emit_artifact(self.artifact(), result, dry_run=False)

        self.assertEqual(
            [p.relative_to(self.root).as_posix() for p in written],
            ["shared/markets/brazil.md"],
        )
        text = (self.root / "shared/markets/brazil.md").read_text()
        self.assertIn("General Brazil market notes.", text)
        self.assertNotIn("Sensitive CFO legal detail.", text)
        self.assertFalse((self.root / "teams" / "cfo" / "legal" / "brazil.md").exists())

    def test_unsanitized_general_primary_is_refused_when_restricted_split_exists(self):
        result = ClassifierResult(
            primary=Destination(
                path="shared/markets/brazil.md",
                tier="general",
                source_trust="reported",
            ),
            splits=[
                Destination(
                    path="teams/cfo/legal/brazil.md",
                    tier="finance",
                    source_trust="reported",
                    body_override="Sensitive CFO legal detail.",
                )
            ],
        )

        written = ingest._emit_artifact(self.artifact(), result, dry_run=False)

        self.assertEqual(written, [])
        self.assertFalse((self.root / "shared" / "markets" / "brazil.md").exists())
        self.assertFalse((self.root / "teams" / "cfo" / "legal" / "brazil.md").exists())

    def test_manifest_replay_derives_tier_from_path(self):
        result = ingest._result_from_dict({
            "primary": {
                "path": "shared/markets/brazil.md",
                "tier": "executive",
                "source_trust": "reported",
            },
            "splits": [{
                "path": "teams/cfo/legal/private/brazil.md",
                "tier": "general",
                "source_trust": "reported",
                "body_override": "Sensitive CFO legal detail.",
            }],
            "confidence": "high",
            "reason": "legacy manifest with stale tiers",
        })

        self.assertEqual(result.primary.tier, "general")
        self.assertEqual(result.splits[0].tier, "finance")


if __name__ == "__main__":
    unittest.main()
