"""Tests for evidence capsules (scripts/capsule.py) + the compile render_source
swap (scripts/wiki_compile.py).

Covers:
1. Deterministic atom guarantee — every figure/date/cite/url/proper-noun in the
   source survives, even when the LLM omits them from its claims.
2. Cache hit/miss keyed on source sha256 + schema_version.
3. render_source: pin → full body, ZERO LLM; default → capsule (no content).
4. Capsule rendering shape carries source_trust/source_ref verbatim.
5. Degraded path (LLM failure) never raises and keeps atoms.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import compile_llm  # noqa: E402
import capsule  # noqa: E402
import wiki_compile  # noqa: E402

METER = compile_llm.CostMeter(budget_usd=None, label="test")

_SOURCE_BODY = (
    "Acme Holding Group signed on 2026-04-13 for US$1.2M at a 12.5% coupon, "
    "973 bps over the benchmark, under Art. 973d and CNBV P/090. "
    "Details at https://example.com/deal. Counterparty: Banco Northwind."
)

# A "good" LLM result that DROPS every figure from its claims — the atom guard
# must still preserve them.
_LOSSY_LLM = {
    "entities": ["Acme Holding Group", "Banco Northwind"],
    "claims": ["Acme Holding Group signed a deal", "There is a coupon and a spread"],
    "dates": [],
    "salience": "high",
}


def _src(content=_SOURCE_BODY, sha="hash-aaa", path="shared/partners/acme-bank.md",
         trust="reported"):
    return {
        "path": path, "source": "gmail", "source_ref": "abc123",
        "source_date": "2026-04-13", "source_trust": trust,
        "content": content, "sha256": sha,
    }


class TestAtomExtraction(unittest.TestCase):
    def test_keeps_all_specifics(self):
        atoms = capsule.extract_atoms(_SOURCE_BODY)
        for needle in ["2026-04-13", "US$1.2M", "12.5%", "973 bps",
                       "Art. 973d", "CNBV P/090", "https://example.com/deal",
                       "Acme Holding Group", "Banco Northwind"]:
            self.assertTrue(any(needle in a for a in atoms),
                            f"atom guard dropped {needle!r}; got {atoms}")

    def test_order_preserving_and_deduped(self):
        atoms = capsule.extract_atoms("Foo Bank. Foo Bank again. 2026-01-01.")
        self.assertEqual(len([a for a in atoms if a == "Foo Bank"]), 1)


class TestCapsuleProvider(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch.object(capsule, "CAPSULE_DIR", Path(self._tmp.name))
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_atom_guarantee_survives_lossy_llm(self):
        with patch.object(compile_llm, "chat_json", return_value=_LOSSY_LLM):
            cap = capsule.capsule(_src(), METER)
        for needle in ["US$1.2M", "12.5%", "Art. 973d", "CNBV P/090", "2026-04-13"]:
            self.assertTrue(any(needle in a for a in cap["atoms"]),
                            f"{needle!r} missing from capsule atoms")

    def test_cache_hit_skips_llm(self):
        with patch.object(compile_llm, "chat_json", return_value=_LOSSY_LLM) as m:
            capsule.capsule(_src(), METER)
            self.assertEqual(m.call_count, 1)
        # Same content+sha → cache hit, no second LLM call.
        with patch.object(compile_llm, "chat_json", return_value=_LOSSY_LLM) as m:
            cap = capsule.capsule(_src(), METER)
            self.assertEqual(m.call_count, 0)
            self.assertEqual(cap["source_sha256"], "hash-aaa")

    def test_cache_miss_on_hash_change(self):
        with patch.object(compile_llm, "chat_json", return_value=_LOSSY_LLM):
            capsule.capsule(_src(sha="hash-aaa"), METER)
        with patch.object(compile_llm, "chat_json", return_value=_LOSSY_LLM) as m:
            capsule.capsule(_src(content="different", sha="hash-bbb"), METER)
            self.assertEqual(m.call_count, 1)  # regenerated

    def test_cache_miss_on_schema_bump(self):
        with patch.object(compile_llm, "chat_json", return_value=_LOSSY_LLM):
            capsule.capsule(_src(), METER)
        # Simulate an old-schema cache file on disk.
        p = capsule._cache_path("shared/partners/acme-bank.md")
        data = json.loads(p.read_text())
        data["schema_version"] = capsule.SCHEMA_VERSION - 1
        p.write_text(json.dumps(data))
        with patch.object(compile_llm, "chat_json", return_value=_LOSSY_LLM) as m:
            capsule.capsule(_src(), METER)
            self.assertEqual(m.call_count, 1)  # regenerated

    def test_degraded_path_never_raises_and_not_cached(self):
        with patch.object(compile_llm, "chat_json", return_value=None):
            cap = capsule.capsule(_src(), METER)
        self.assertTrue(cap.get("degraded"))
        self.assertEqual(cap["claims"], [])
        # Deterministic atoms still carry the load-bearing specifics.
        self.assertTrue(any("US$1.2M" in a for a in cap["atoms"]))
        # Degraded capsules are NOT cached — so the next run (e.g. compile) can
        # redo it ("if ingest messes it up, compile does it then").
        self.assertFalse(capsule._cache_path("shared/partners/acme-bank.md").exists())
        with patch.object(compile_llm, "chat_json", return_value=_LOSSY_LLM) as m:
            capsule.capsule(_src(), METER)
            self.assertEqual(m.call_count, 1)  # retried, not served from cache

    def test_source_entry_hash_stable_and_shape(self):
        text = "---\nsource: gmail\nsource_ref: r1\nsource_trust: reported\n---\n\nBody $5M.\n"
        e1 = capsule.source_entry("shared/x.md", text)
        e2 = capsule.source_entry("shared/x.md", text)
        self.assertEqual(e1, e2)  # deterministic
        self.assertEqual(set(e1), {"path", "source", "source_ref", "source_date",
                                   "source_trust", "content", "sha256"})
        self.assertNotIn("---", e1["content"])  # frontmatter stripped

    def test_render_capsule_shape(self):
        with patch.object(compile_llm, "chat_json", return_value=_LOSSY_LLM):
            cap = capsule.capsule(_src(trust="authoritative"), METER)
        rendered = capsule.render_capsule(cap)
        self.assertNotIn("content", rendered)
        self.assertNotIn("source_sha256", rendered)
        self.assertNotIn("schema_version", rendered)
        self.assertEqual(rendered["source_trust"], "authoritative")  # verbatim
        self.assertEqual(rendered["source_ref"], "abc123")
        self.assertEqual(rendered["path"], "shared/partners/acme-bank.md")
        self.assertIn("atoms", rendered)


class TestRenderSourceSwap(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch.object(capsule, "CAPSULE_DIR", Path(self._tmp.name))
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_pin_full_fidelity_zero_llm(self):
        with patch.object(compile_llm, "chat_json") as m:
            out = wiki_compile.render_source(_src(), full_fidelity=True, meter=METER)
            self.assertEqual(m.call_count, 0)
        self.assertIn("content", out)
        self.assertEqual(out, _src())

    def test_default_renders_capsule(self):
        with patch.object(compile_llm, "chat_json", return_value=_LOSSY_LLM):
            out = wiki_compile.render_source(_src(), full_fidelity=False, meter=METER)
        self.assertNotIn("content", out)       # body dropped — the token win
        self.assertIn("atoms", out)
        self.assertEqual(out["source_trust"], "reported")  # gating preserved
        self.assertEqual(out["path"], "shared/partners/acme-bank.md")

    def test_compiled_wiki_page_left_whole(self):
        # A compiled wiki page (under wiki/) is condensed output, not a raw
        # source — never capsuled, even at default fidelity.
        page = {"path": "wiki/entities/companies/foo.md", "content": "X",
                "source_trust": "authoritative", "sha256": "h"}
        with patch.object(compile_llm, "chat_json") as m:
            out = wiki_compile.render_source(page, full_fidelity=False, meter=METER)
            self.assertEqual(m.call_count, 0)
        self.assertEqual(out, page)


if __name__ == "__main__":
    unittest.main()
