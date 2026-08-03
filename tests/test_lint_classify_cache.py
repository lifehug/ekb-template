import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(ROOT))

spec = importlib.util.spec_from_file_location("lint_classify", SCRIPT_DIR / "lint_classify.py")
lint_classify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint_classify)


class LintClassifyCacheTests(unittest.TestCase):
    def test_file_digest_invalidates_even_when_sample_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.md"
            prefix = b"a" * lint_classify.MAX_CONTENT_BYTES
            path.write_bytes(prefix + b"old tail")
            digest_a, sample_a = lint_classify._file_digest_and_sample(path)

            path.write_bytes(prefix + b"new tail")
            digest_b, sample_b = lint_classify._file_digest_and_sample(path)

        self.assertEqual(sample_a, sample_b)
        self.assertNotEqual(digest_a, digest_b)

    def test_cached_recommendation_requires_all_invalidation_fields(self):
        cache = {"entries": {}}
        lint_classify._store_recommendation(
            cache,
            "shared/source.md",
            file_sha256="abc",
            current_tier="general",
            model="haiku",
            prompt_sha256="prompt",
            recommended="finance",
        )

        self.assertEqual(
            lint_classify._cached_recommendation(
                cache,
                "shared/source.md",
                file_sha256="abc",
                current_tier="general",
                model="haiku",
                prompt_sha256="prompt",
            ),
            "finance",
        )
        self.assertIsNone(lint_classify._cached_recommendation(
            cache,
            "shared/source.md",
            file_sha256="changed",
            current_tier="general",
            model="haiku",
            prompt_sha256="prompt",
        ))
        self.assertIsNone(lint_classify._cached_recommendation(
            cache,
            "shared/source.md",
            file_sha256="abc",
            current_tier="finance",
            model="haiku",
            prompt_sha256="prompt",
        ))
        self.assertIsNone(lint_classify._cached_recommendation(
            cache,
            "shared/source.md",
            file_sha256="abc",
            current_tier="general",
            model="sonnet",
            prompt_sha256="prompt",
        ))
        self.assertIsNone(lint_classify._cached_recommendation(
            cache,
            "shared/source.md",
            file_sha256="abc",
            current_tier="general",
            model="haiku",
            prompt_sha256="new-prompt",
        ))

    def test_cache_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            cache = {"entries": {}}
            lint_classify._store_recommendation(
                cache,
                "shared/source.md",
                file_sha256="abc",
                current_tier="general",
                model="haiku",
                prompt_sha256="prompt",
                recommended="general",
            )

            lint_classify._save_cache(cache, path)
            loaded = lint_classify._load_cache(path)

        self.assertEqual(loaded["version"], lint_classify.CACHE_VERSION)
        self.assertIn("shared/source.md", loaded["entries"])
        self.assertEqual(loaded["entries"]["shared/source.md"]["recommended"], "general")


if __name__ == "__main__":
    unittest.main()
