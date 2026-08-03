import importlib.util
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

from lib import access


def load_team_module():
    path = Path(__file__).resolve().parent.parent / "scripts" / "team.py"
    spec = importlib.util.spec_from_file_location("team_script", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TeamScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "teams").mkdir()
        (self.root / "config" / "access.json").write_text(json.dumps({
            "_levels": {
                "general": "",
                "finance": "",
                "marketing": "",
                "executive": "",
                "ai": "",
            },
            "_team_tiers": {"ai": "ai"},
            "_private_teams": ["ai"],
            "_inactive_teams": [],
            "users": {},
            "_default": ["general"],
        }))
        (self.root / "config" / "teams.md").write_text("# Team Definitions\n\n")
        self.mod = load_team_module()
        self.patches = [
            mock.patch.object(self.mod, "KB_ROOT", self.root),
            mock.patch.object(self.mod, "ACCESS_PATH", self.root / "config" / "access.json"),
            mock.patch.object(self.mod, "TEAMS_MD", self.root / "config" / "teams.md"),
            mock.patch.object(self.mod, "SOURCES_YAML", self.root / "sources.yaml"),
        ]
        for p in self.patches:
            p.start()
        access.clear_caches()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        access.clear_caches()
        self.tmp.cleanup()

    def test_add_edit_delete_team_lifecycle(self):
        rc = self.mod.cmd_add(Namespace(
            team="Partnerships",
            tier="general",
            owner="EA",
            focus="Partner operations",
            reads="sales,ceo",
            private=False,
        ))
        self.assertEqual(rc, 0)
        cfg = json.loads((self.root / "config" / "access.json").read_text())
        self.assertEqual(cfg["_team_tiers"]["partnerships"], "general")
        self.assertNotIn("partnerships", cfg["_private_teams"])
        self.assertTrue((self.root / "teams" / "partnerships" / "information.md").exists())

        rc = self.mod.cmd_edit(Namespace(
            team="partnerships",
            tier="marketing",
            owner=None,
            focus="Partner marketing",
            reads=None,
            private=None,
            activate=False,
        ))
        self.assertEqual(rc, 0)
        cfg = json.loads((self.root / "config" / "access.json").read_text())
        self.assertEqual(cfg["_team_tiers"]["partnerships"], "marketing")

        rc = self.mod.cmd_delete(Namespace(team="partnerships"))
        self.assertEqual(rc, 0)
        cfg = json.loads((self.root / "config" / "access.json").read_text())
        self.assertIn("partnerships", cfg["_inactive_teams"])
        self.assertEqual(cfg["_team_tiers"]["partnerships"], "marketing")


if __name__ == "__main__":
    unittest.main()
