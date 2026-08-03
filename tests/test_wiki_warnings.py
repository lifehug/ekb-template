import tempfile
import unittest
from pathlib import Path

from scripts import wiki_warnings


class WikiWarningsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ledger_path = self.root / "state" / "wiki-warnings.json"

    def tearDown(self):
        self.tmp.cleanup()

    def warning(self, path="wiki/a.md", anchor="x"):
        return wiki_warnings.make_warning(
            path=path,
            kind="broken_citation",
            source="lint_citations",
            anchor=anchor,
            message="broken citation",
            heal_strategy="citation_repair",
        )

    def test_replace_source_warnings_closes_only_scanned_scope(self):
        wiki_warnings.replace_source_warnings(
            "lint_citations",
            [self.warning("wiki/a.md"), self.warning("wiki/b.md")],
            scope_paths={"wiki/a.md", "wiki/b.md"},
            path=self.ledger_path,
        )

        wiki_warnings.replace_source_warnings(
            "lint_citations",
            [],
            scope_paths={"wiki/a.md"},
            path=self.ledger_path,
        )

        ledger = wiki_warnings.load(self.ledger_path)
        statuses = {
            record["path"]: record["status"]
            for record in ledger["warnings"].values()
        }
        self.assertEqual(statuses["wiki/a.md"], "closed")
        self.assertEqual(statuses["wiki/b.md"], "open")

    def test_warning_reopens_with_stable_id(self):
        warning = self.warning("wiki/a.md", "missing.md")
        first_id = warning["id"]
        wiki_warnings.replace_source_warnings(
            "lint_citations",
            [warning],
            scope_paths={"wiki/a.md"},
            path=self.ledger_path,
        )
        wiki_warnings.replace_source_warnings(
            "lint_citations",
            [],
            scope_paths={"wiki/a.md"},
            path=self.ledger_path,
        )
        wiki_warnings.replace_source_warnings(
            "lint_citations",
            [self.warning("wiki/a.md", "missing.md")],
            scope_paths={"wiki/a.md"},
            path=self.ledger_path,
        )

        ledger = wiki_warnings.load(self.ledger_path)
        record = ledger["warnings"][first_id]
        self.assertEqual(record["status"], "open")
        self.assertEqual(record["occurrences"], 2)
        self.assertIn("reopened_at", record)

    def test_judge_helpers_open_and_resolve_warning(self):
        wiki_warnings.record_judge_escalation(
            "needs review",
            "wiki/concepts/custody.md",
            kb_root=self.root,
        )
        self.assertEqual(wiki_warnings.summary(self.ledger_path)["open"], 1)

        closed = wiki_warnings.resolve_judge_escalation(
            "wiki/concepts/custody.md",
            resolution="accepted",
            kb_root=self.root,
        )

        self.assertEqual(closed, 1)
        self.assertEqual(wiki_warnings.summary(self.ledger_path)["open"], 0)


if __name__ == "__main__":
    unittest.main()
