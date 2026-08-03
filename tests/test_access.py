import json
import tempfile
import unittest
from pathlib import Path

from lib import access


class AccessModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "teams").mkdir()
        (self.root / "shared").mkdir()
        (self.root / "config" / "access.json").write_text(json.dumps({
            "_levels": {
                "general": "",
                "finance": "",
                "marketing": "",
                "executive": "",
                "ai": "",
            },
            "_team_tiers": {
                "cfo": "finance",
                "cmo": "marketing",
                "ceo": "executive",
                "ai": "ai",
            },
            "_private_teams": ["cfo", "ceo", "ai"],
            "_inactive_teams": [],
            "users": {},
            "_default": ["general"],
        }))
        access.clear_caches()

    def tearDown(self):
        access.clear_caches()
        self.tmp.cleanup()

    def test_tier_derives_from_path_config(self):
        self.assertEqual(access.tier_for_path("teams/cfo/legal/foo.md", self.root), "finance")
        self.assertEqual(access.tier_for_path("teams/cmo/brief.md", self.root), "marketing")
        self.assertEqual(access.tier_for_path("teams/sales/brief.md", self.root), "general")
        self.assertEqual(access.tier_for_path("shared/partners/foo.md", self.root), "general")

    def test_path_tier_overrides_team_tier_by_longest_prefix(self):
        (self.root / "config" / "access.json").write_text(json.dumps({
            "_levels": {
                "general": "",
                "finance": "",
                "marketing": "",
                "executive": "",
                "ai": "",
            },
            "_team_tiers": {
                "cfo": "finance",
                "cmo": "marketing",
                "ceo": "executive",
                "ai": "ai",
            },
            "_path_tiers": {
                "teams/cfo/legal/private/": "finance",
                "teams/cfo/legal/": "general",
            },
            "_private_teams": ["cfo", "ceo", "ai"],
            "_inactive_teams": [],
            "users": {},
            "_default": ["general"],
        }))
        access.clear_caches()

        self.assertEqual(access.tier_for_path("teams/cfo/legal/foo.md", self.root), "general")
        self.assertEqual(access.tier_for_path("teams/cfo/legal/private/foo.md", self.root), "finance")
        self.assertEqual(access.tier_for_path("teams/cfo/treasury/foo.md", self.root), "finance")

    def test_private_team_write_requires_nested_repo(self):
        with self.assertRaises(access.AccessError):
            access.validate_destination(
                "teams/cfo/legal/foo.md",
                "finance",
                kb_root=self.root,
                require_local_write=True,
            )

        (self.root / "teams" / "cfo" / ".git").mkdir(parents=True)
        self.assertEqual(
            access.validate_destination(
                "teams/cfo/legal/foo.md",
                "finance",
                kb_root=self.root,
                require_local_write=True,
            ),
            "finance",
        )

    def test_restricted_public_team_does_not_require_nested_repo(self):
        self.assertEqual(
            access.validate_destination(
                "teams/cmo/docs/research/foo.md",
                "marketing",
                kb_root=self.root,
                require_local_write=True,
            ),
            "marketing",
        )

    def test_declared_tier_must_match_path_tier(self):
        with self.assertRaises(access.AccessError):
            access.validate_destination(
                "teams/cfo/legal/foo.md",
                "general",
                kb_root=self.root,
                require_local_write=False,
            )


if __name__ == "__main__":
    unittest.main()
