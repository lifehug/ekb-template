import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lib import access
from lib import sources


class SourceSpaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "shared").mkdir()
        (self.root / "teams").mkdir()
        access.clear_caches()

    def tearDown(self):
        access.clear_caches()
        self.tmp.cleanup()

    def write(self, rel, text="content"):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def mock_ls_files(self, tracked):
        output = "\n".join(tracked)
        completed = subprocess.CompletedProcess(["git"], 0, output, "")
        return mock.patch("lib.access.subprocess.run", return_value=completed)

    def test_private_nested_repo_is_included_when_present(self):
        self.write("teams/cfo/.git/config")
        self.write("teams/cfo/legal/mexico.md")

        self.assertTrue(sources.team_included("cfo", self.root))
        self.assertTrue(sources.is_source_path("teams/cfo/legal/mexico.md", self.root))

    def test_main_repo_tracked_team_is_included_without_nested_git(self):
        self.write("teams/sales/2026-06-17-note.md")

        with self.mock_ls_files(["teams/sales/2026-06-17-note.md"]):
            self.assertTrue(sources.team_included("sales", self.root))
            self.assertTrue(sources.is_source_path("teams/sales/2026-06-17-note.md", self.root))

    def test_untracked_team_dir_is_excluded_when_git_is_available(self):
        self.write("teams/cfo/legal/mexico.md")

        with self.mock_ls_files([]):
            self.assertFalse(sources.team_included("cfo", self.root))
            self.assertFalse(sources.is_source_path("teams/cfo/legal/mexico.md", self.root))

    def test_source_iterator_excludes_outputs_code_and_metadata(self):
        kept = self.write("shared/research/brief.md")
        self.write("shared/research/raw.md")
        self.write("shared/wiki/generated.md")
        self.write("teams/sales/wiki/generated.md")
        self.write("teams/sales/skills/tool.md")
        self.write("teams/sales/information.md")
        self.write("teams/sales/2026-06-17-note.md")

        with self.mock_ls_files(["teams/sales/2026-06-17-note.md"]):
            rels = {p.relative_to(self.root).as_posix() for p in sources.iter_source_files(self.root)}

        self.assertIn(kept.relative_to(self.root).as_posix(), rels)
        self.assertIn("teams/sales/2026-06-17-note.md", rels)
        self.assertNotIn("shared/wiki/generated.md", rels)
        self.assertNotIn("teams/sales/wiki/generated.md", rels)
        self.assertNotIn("teams/sales/skills/tool.md", rels)
        self.assertNotIn("teams/sales/information.md", rels)


if __name__ == "__main__":
    unittest.main()
