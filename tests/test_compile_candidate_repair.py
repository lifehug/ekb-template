import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(ROOT))

from lib import access
import compile_candidate_repair


class CompileCandidateRepairTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "config" / "access.json").write_text(json.dumps({
            "_levels": {
                "general": "",
                "finance": "",
                "executive": "",
                "ai": "",
            },
            "_team_tiers": {
                "cfo": "finance",
                "ceo": "executive",
                "ai": "ai",
            },
            "_private_teams": ["cfo", "ceo", "ai"],
            "_inactive_teams": [],
            "_default": ["general"],
            "users": {},
        }))
        access.clear_caches()

    def tearDown(self):
        access.clear_caches()
        self.tmp.cleanup()

    def test_restores_frontmatter_and_syncs_allowed_inline_sources(self):
        old = """---
title: "Custody"
type: concept
created: 2026-06-01
related:
  - "[[Markets]]"
sources:
  - "shared/old.md"
sources_count: 1
---

# Custody
Old fact. [shared/old.md]
"""
        new = """---
title: "Custody"
type: concept
created: 2026-06-01
sources:
  - "shared/old.md"
  - "shared/old.md"
sources_count: 9
---

# Custody
Old fact. [shared/old.md]
New fact. [shared/new.md]
"""

        result = compile_candidate_repair.repair_compile_candidate(
            old,
            new,
            "wiki/concepts/custody.md",
            merge_source_paths=["shared/old.md", "shared/new.md"],
            kb_root=self.root,
        )

        self.assertIsNone(result.escalate_reason)
        self.assertIn("related:\n  - \"[[Markets]]\"", result.text)
        self.assertIn('  - "shared/old.md"', result.text)
        self.assertIn('  - "shared/new.md"', result.text)
        self.assertIn("sources_count: 2", result.text)
        self.assertIn("restored frontmatter key related", result.actions)
        self.assertIn("deduplicated frontmatter sources", result.actions)
        self.assertIn("added source shared/new.md", result.actions)

    def test_strips_exact_self_citation_and_source(self):
        text = """---
title: "Custody"
sources:
  - "wiki/concepts/custody.md"
sources_count: 1
---

# Custody
Self reference. [wiki/concepts/custody.md]
"""

        result = compile_candidate_repair.repair_compile_candidate(
            "",
            text,
            "wiki/concepts/custody.md",
            merge_source_paths=["wiki/concepts/custody.md"],
            kb_root=self.root,
        )

        self.assertIsNone(result.escalate_reason)
        self.assertNotIn("[wiki/concepts/custody.md]", result.text)
        self.assertIn("sources: []", result.text)
        self.assertIn("sources_count: 0", result.text)

    def test_aligns_existing_level_without_adding_new_level_key(self):
        with_level = """---
title: "Deal"
level: finance
sources: []
sources_count: 0
---

# Deal
"""
        result = compile_candidate_repair.repair_compile_candidate(
            "",
            with_level,
            "wiki/concepts/deal.md",
            kb_root=self.root,
        )
        self.assertIn("level: general", result.text)
        self.assertIn("aligned level finance -> general", result.actions)

        without_level = """---
title: "Deal"
sources: []
sources_count: 0
---

# Deal
"""
        result = compile_candidate_repair.repair_compile_candidate(
            "",
            without_level,
            "wiki/concepts/deal.md",
            kb_root=self.root,
        )
        self.assertNotIn("level:", result.text)

    def test_escalates_new_cross_tier_citation(self):
        new = """---
title: "Sensitive"
sources: []
sources_count: 0
---

# Sensitive
This leaked finance detail. [teams/cfo/private/source.md]
"""

        result = compile_candidate_repair.repair_compile_candidate(
            "",
            new,
            "wiki/concepts/sensitive.md",
            merge_source_paths=["teams/cfo/private/source.md"],
            kb_root=self.root,
        )

        self.assertIsNotNone(result.escalate_reason)
        self.assertIn("teams/cfo/private/source.md", result.escalate_reason)


if __name__ == "__main__":
    unittest.main()
