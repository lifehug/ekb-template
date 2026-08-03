import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(ROOT))

from lib import access

spec = importlib.util.spec_from_file_location("wiki_compile", SCRIPT_DIR / "wiki_compile.py")
wiki_compile = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wiki_compile)


class FakeLedger:
    def __init__(self):
        self.maintained = []
        self.attempted = []
        self.flags = []
        self.cleared = []
        self.fed_edges = []

    def mark_page_maintained(self, rel):
        self.maintained.append(rel)

    def mark_page_attempted(self, rel):
        self.attempted.append(rel)

    def add_flag(self, rel, flag):
        self.flags.append((rel, flag))

    def clear_flags(self, rel, prefix=None):
        self.cleared.append((rel, prefix))

    def add_fed_edge(self, source_path, page_rel):
        self.fed_edges.append((source_path, page_rel))


class GatedWritePageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_root = wiki_compile.KB_ROOT
        self.old_judge = wiki_compile.compile_judge.judge
        self.old_trust_slug_map = wiki_compile._TRUST_SLUG_MAP
        wiki_compile.KB_ROOT = self.root
        wiki_compile._TRUST_SLUG_MAP = None
        access.clear_caches()

    def tearDown(self):
        wiki_compile.KB_ROOT = self.old_root
        wiki_compile.compile_judge.judge = self.old_judge
        wiki_compile._TRUST_SLUG_MAP = self.old_trust_slug_map
        access.clear_caches()
        self.tmp.cleanup()

    def set_judge(self, verdict, reason="test reason"):
        calls = []

        def fake_judge(old, new, page_type, **kwargs):
            calls.append({
                "old": old,
                "new": new,
                "page_type": page_type,
                "kwargs": kwargs,
            })
            return verdict, reason

        wiki_compile.compile_judge.judge = fake_judge
        return calls

    def test_accept_replaces_existing_page_and_clears_flags(self):
        calls = self.set_judge("accept", "better")
        page = self.root / "wiki" / "concepts" / "custody.md"
        page.parent.mkdir(parents=True)
        page.write_text("old", encoding="utf-8")
        ledger = FakeLedger()

        verdict = wiki_compile.gated_write_page(
            page,
            "new",
            "concept",
            dry_run=False,
            ledger=ledger,
            merge_source_paths=["shared/source.md"],
        )

        self.assertEqual(verdict, "accept")
        # body is written (trust-stamping may prepend a frontmatter block)
        self.assertIn("new", page.read_text(encoding="utf-8"))
        self.assertEqual(ledger.maintained, ["wiki/concepts/custody.md"])
        self.assertEqual(ledger.cleared, [("wiki/concepts/custody.md", "judge_")])
        # precise source→page edge recorded for the page's real source
        self.assertEqual(ledger.fed_edges, [("shared/source.md", "wiki/concepts/custody.md")])
        self.assertEqual(calls[0]["old"], "old")
        self.assertEqual(calls[0]["kwargs"]["merge_source_paths"], ["shared/source.md"])

    def test_reject_keeps_existing_page_and_marks_attempted(self):
        self.set_judge("reject", "worse")
        page = self.root / "wiki" / "concepts" / "custody.md"
        page.parent.mkdir(parents=True)
        page.write_text("old", encoding="utf-8")
        ledger = FakeLedger()

        verdict = wiki_compile.gated_write_page(
            page,
            "bad new",
            "concept",
            dry_run=False,
            ledger=ledger,
        )

        self.assertEqual(verdict, "reject")
        self.assertEqual(page.read_text(encoding="utf-8"), "old")
        self.assertEqual(ledger.attempted, ["wiki/concepts/custody.md"])
        self.assertEqual(ledger.maintained, [])

    def test_escalate_keeps_existing_page_and_writes_pending_version(self):
        self.set_judge("escalate", "needs review")
        page = self.root / "wiki" / "concepts" / "custody.md"
        page.parent.mkdir(parents=True)
        page.write_text("old", encoding="utf-8")
        ledger = FakeLedger()

        verdict = wiki_compile.gated_write_page(
            page,
            "pending new",
            "concept",
            dry_run=False,
            ledger=ledger,
        )

        pending = self.root / "state" / "pending" / "wiki" / "concepts" / "custody.md"
        self.assertEqual(verdict, "escalate")
        self.assertEqual(page.read_text(encoding="utf-8"), "old")
        # pending body is written (trust-stamping may prepend a frontmatter block)
        self.assertIn("pending new", pending.read_text(encoding="utf-8"))
        self.assertEqual(ledger.flags, [("wiki/concepts/custody.md", "judge_escalated:needs review")])
        # escalate must NOT record fed edges (page not accepted to live wiki)
        self.assertEqual(ledger.fed_edges, [])

    def test_cross_tier_candidate_is_held_before_judge(self):
        calls = self.set_judge("accept", "should not be called")
        page = self.root / "wiki" / "concepts" / "sensitive.md"
        page.parent.mkdir(parents=True)
        page.write_text("""---
title: "Sensitive"
sources: []
sources_count: 0
---

# Sensitive
Old public text.
""", encoding="utf-8")
        ledger = FakeLedger()

        verdict = wiki_compile.gated_write_page(
            page,
            """---
title: "Sensitive"
sources: []
sources_count: 0
---

# Sensitive
Old public text.
New finance detail. [teams/cfo/private/source.md]
""",
            "concept",
            dry_run=False,
            ledger=ledger,
            merge_source_paths=["teams/cfo/private/source.md"],
        )

        pending = self.root / "state" / "pending" / "wiki" / "concepts" / "sensitive.md"
        self.assertEqual(verdict, "escalate")
        self.assertEqual(calls, [])
        self.assertIn("Old public text.", page.read_text(encoding="utf-8"))
        self.assertIn("teams/cfo/private/source.md", pending.read_text(encoding="utf-8"))
        self.assertEqual(ledger.attempted, ["wiki/concepts/sensitive.md"])
        self.assertEqual(len(ledger.flags), 1)
        self.assertIn("compile repair precheck", ledger.flags[0][1])


if __name__ == "__main__":
    unittest.main()
