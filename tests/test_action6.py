"""Tests for Action 6a (routing-table input hash) and 6b (walk dirty-check).

6a: build_routing_table._input_hash, _read_input_hash, _render_document
    - hash is deterministic for identical input
    - hash differs for changed input
    - _read_input_hash round-trips through _render_document
    - main() skips the LLM call when hash matches

6b: wiki_compile._page_dirty, walk_maintain_page "clean" verdict
    - _page_dirty returns False when no known feeding source is in delta
    - _page_dirty returns True when any feeding source is in delta
    - _page_dirty returns True when page has no history (no known fed sources)
    - walk_maintain_page returns "clean" for non-thesis pages with stable sources
"""

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(ROOT))

# ---------------------------------------------------------------------------
# Load build_routing_table
# ---------------------------------------------------------------------------
_brt_spec = importlib.util.spec_from_file_location(
    "build_routing_table", SCRIPT_DIR / "build_routing_table.py"
)
brt = importlib.util.module_from_spec(_brt_spec)
_brt_spec.loader.exec_module(brt)

# ---------------------------------------------------------------------------
# Load wiki_compile
# ---------------------------------------------------------------------------
_wc_spec = importlib.util.spec_from_file_location(
    "wiki_compile", SCRIPT_DIR / "wiki_compile.py"
)
wiki_compile = importlib.util.module_from_spec(_wc_spec)
_wc_spec.loader.exec_module(wiki_compile)


# ===========================================================================
# 6a: routing table input hash
# ===========================================================================

class TestInputHash(unittest.TestCase):
    def test_deterministic(self):
        h1 = brt._input_hash("same prompt")
        h2 = brt._input_hash("same prompt")
        self.assertEqual(h1, h2)

    def test_differs_on_change(self):
        h1 = brt._input_hash("prompt A")
        h2 = brt._input_hash("prompt B")
        self.assertNotEqual(h1, h2)

    def test_length(self):
        h = brt._input_hash("x")
        self.assertEqual(len(h), 16)  # truncated to 16 hex chars


class TestRenderAndReadHash(unittest.TestCase):
    def test_roundtrip(self):
        table = "| Dir | Scope |\n|-----|-------|\n| shared/ | general |"
        doc = brt._render_document(table, "2026-01-01T00:00:00Z", input_hash="abc123")
        recovered = brt._read_input_hash(doc)
        self.assertEqual(recovered, "abc123")

    def test_no_hash_in_legacy_doc(self):
        # Document without input_hash field (pre-6a format)
        doc = "---\ngenerated: 2026-01-01T00:00:00Z\nsource: scripts/build_routing_table.py\ndo_not_edit: true\n---\n\n# Routing\n"
        self.assertIsNone(brt._read_input_hash(doc))

    def test_no_frontmatter(self):
        self.assertIsNone(brt._read_input_hash("plain text"))

    def test_none_hash_omitted_from_frontmatter(self):
        table = "| Dir | Scope |\n|-----|-------|\n| shared/ | general |"
        doc = brt._render_document(table, "2026-01-01T00:00:00Z", input_hash=None)
        self.assertNotIn("input_hash", doc)


class TestRoutingTableMain(unittest.TestCase):
    """Verify main() skips the LLM call when the input hash is unchanged."""

    def _make_routing_doc(self, prompt: str) -> str:
        """Build a routing doc with an input_hash matching prompt."""
        h = brt._input_hash(prompt)
        table = "| Dir | Scope |\n|-----|-------|\n| shared/ | general |\n| teams/bd/ | bd |"
        return brt._render_document(table, "2026-01-01T00:00:00Z", input_hash=h)

    def test_skips_llm_when_hash_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            routing_out = Path(tmp) / "config" / "routing.md"
            routing_out.parent.mkdir(parents=True)

            # Simulate the prompt that would be generated
            fake_prompt = "fake team inputs + seed + exclusions"
            routing_out.write_text(self._make_routing_doc(fake_prompt))

            llm_calls = []

            def fake_chat(client, model, messages, **kwargs):
                llm_calls.append(messages)
                return "| Dir | Scope |\n|-----|-------|\n| shared/ | any |"

            import model_router as _mr
            with patch.object(brt, "ROUTING_OUT", routing_out), \
                 patch.object(brt, "_gather_team_inputs", return_value=[]), \
                 patch.object(brt, "_read_if_exists", return_value=""), \
                 patch.object(brt, "_build_prompt", return_value=fake_prompt), \
                 patch.object(_mr, "get_client_and_model_safe",
                              return_value=(MagicMock(), "test-model")), \
                 patch.object(_mr, "chat", side_effect=fake_chat):
                ret = brt.main()

            self.assertEqual(ret, 0)
            self.assertEqual(len(llm_calls), 0, "LLM should not be called when hash matches")

    def test_calls_llm_when_hash_differs(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb_root = Path(tmp)
            routing_out = kb_root / "config" / "routing.md"
            routing_out.parent.mkdir(parents=True)

            # Write a doc with a DIFFERENT hash
            routing_out.write_text(self._make_routing_doc("old prompt"))

            llm_calls = []
            fake_new_prompt = "new prompt — inputs changed"

            def fake_chat(client, model, messages, **kwargs):
                llm_calls.append(messages)
                return "| Dir | Scope |\n|-----|-------|\n| shared/ | any |\n| teams/bd/ | bd |"

            import model_router as _mr
            with patch.object(brt, "ROUTING_OUT", routing_out), \
                 patch.object(brt, "KB_ROOT", kb_root), \
                 patch.object(brt, "_gather_team_inputs", return_value=[]), \
                 patch.object(brt, "_read_if_exists", return_value=""), \
                 patch.object(brt, "_build_prompt", return_value=fake_new_prompt), \
                 patch.object(_mr, "get_client_and_model_safe",
                              return_value=(MagicMock(), "test-model")), \
                 patch.object(_mr, "chat", side_effect=fake_chat):
                brt.main()

            self.assertGreater(len(llm_calls), 0, "LLM should be called when hash differs")


# ===========================================================================
# 6b: walk dirty-check
# ===========================================================================

class FakeLedger:
    def __init__(self, fed_map=None):
        """fed_map: {page_rel: [source_path, ...]}"""
        self._fed = fed_map or {}

    def sources_feeding(self, page_rel: str) -> list[str]:
        return list(self._fed.get(page_rel, []))

    def mark_page_maintained(self, rel): pass
    def mark_page_attempted(self, rel): pass
    def page(self, rel): return {"flags": []}
    def add_flag(self, rel, flag): pass
    def clear_flags(self, rel, prefix=None): pass
    def add_fed_edge(self, src, page): pass


class TestPageDirty(unittest.TestCase):
    def test_dirty_when_feeding_source_in_delta(self):
        ledger = FakeLedger({"wiki/entities/companies/foo.md": ["shared/partners/foo.md"]})
        delta = {"shared/partners/foo.md", "shared/partners/bar.md"}
        self.assertTrue(wiki_compile._page_dirty(
            "wiki/entities/companies/foo.md", delta, ledger))

    def test_clean_when_no_feeding_source_in_delta(self):
        ledger = FakeLedger({"wiki/entities/companies/foo.md": ["shared/partners/foo.md"]})
        delta = {"shared/partners/bar.md", "teams/bd/other.md"}
        self.assertFalse(wiki_compile._page_dirty(
            "wiki/entities/companies/foo.md", delta, ledger))

    def test_dirty_when_no_history(self):
        ledger = FakeLedger({})  # page has no recorded feeding sources
        delta = {"shared/partners/bar.md"}
        self.assertTrue(wiki_compile._page_dirty(
            "wiki/entities/companies/foo.md", delta, ledger))

    def test_dirty_when_delta_none(self):
        ledger = FakeLedger({"wiki/entities/companies/foo.md": ["shared/partners/foo.md"]})
        self.assertTrue(wiki_compile._page_dirty(
            "wiki/entities/companies/foo.md", None, ledger))

    def test_dirty_when_ledger_none(self):
        self.assertTrue(wiki_compile._page_dirty(
            "wiki/entities/companies/foo.md", {"any/source.md"}, None))


class TestWalkMaintainPageClean(unittest.TestCase):
    """walk_maintain_page returns 'clean' when no feeding source is in delta."""

    def _make_cand(self, rel: str, ptype: str = "company") -> dict:
        tmp = Path(tempfile.mkdtemp())
        p = tmp / rel.split("/")[-1]
        p.write_text("# Existing page\n\nSome content.", encoding="utf-8")
        return {
            "path": p,
            "rel": rel,
            "type": ptype,
            "system": "merge system prompt",
            "team": None,
            "fm": {},
            "score": 1.0,
        }

    def test_returns_clean_when_sources_unchanged(self):
        cand = self._make_cand("wiki/entities/companies/acme.md")
        ledger = FakeLedger({
            "wiki/entities/companies/acme.md": ["shared/partners/acme.md"]
        })
        # delta does NOT contain acme's feeding source
        delta = {"shared/partners/other.md"}
        meter_mock = MagicMock()
        meter_mock.check.return_value = None

        with patch.object(wiki_compile, "METER", meter_mock):
            verdict = wiki_compile.walk_maintain_page(
                cand, [], ledger, "2026-06-22",
                dry_run=True, cache={},
                delta_source_set=delta,
            )

        self.assertEqual(verdict, "clean")

    def test_does_not_return_clean_for_thesis(self):
        """Thesis pages always compile regardless of delta."""
        cand = self._make_cand("wiki/theses/icp.md", ptype="thesis")
        ledger = FakeLedger({
            "wiki/theses/icp.md": ["shared/partners/stable.md"]
        })
        # delta does NOT contain the thesis's feeding source
        delta = {"shared/partners/other.md"}
        meter_mock = MagicMock()
        meter_mock.check.return_value = None

        # patch improve_thesis_page to return quickly
        with patch.object(wiki_compile, "METER", meter_mock), \
             patch.object(wiki_compile, "improve_thesis_page",
                          return_value=("", False)):
            verdict = wiki_compile.walk_maintain_page(
                cand, [], ledger, "2026-06-22",
                dry_run=True, cache={},
                delta_source_set=delta,
            )

        # With no new text, it should skip — but NOT via "clean"
        self.assertNotEqual(verdict, "clean")


if __name__ == "__main__":
    unittest.main()
