import unittest

from lib.classify import _normalize_result


class ClassifierNormalizationTests(unittest.TestCase):
    def test_primary_tier_is_derived_from_path(self):
        result = _normalize_result({
            "primary": {
                "path": "shared/partners/acme.md",
                "tier": "executive",  # ignored legacy/model field
                "source_trust": "reported",
            },
            "confidence": "high",
            "reason": "partner briefing",
        })

        self.assertEqual(result.primary.path, "shared/partners/acme.md")
        self.assertEqual(result.primary.tier, "general")

    def test_split_tier_is_derived_from_path(self):
        result = _normalize_result({
            "primary": {
                "path": "shared/partners/acme.md",
                "source_trust": "reported",
                "body": "Sanitized partner notes.",
            },
            "splits": [{
                "path": "teams/ceo/docs/acme-strategy.md",
                "tier": "general",  # ignored legacy/model field
                "source_trust": "reported",
                "body": "Executive strategy extract.",
                "reason": "contains strategic posture",
            }],
            "confidence": "medium",
            "reason": "general primary with executive split",
        })

        self.assertEqual(result.primary.tier, "general")
        self.assertEqual(result.splits[0].tier, "executive")

    def test_ai_tier_is_not_valid_for_raw_ingest(self):
        with self.assertRaises(ValueError):
            _normalize_result({
                "primary": {
                    "path": "teams/ai/synthesis/raw-artifact.md",
                    "source_trust": "reported",
                },
                "confidence": "high",
                "reason": "invalid raw ingest target",
            })


if __name__ == "__main__":
    unittest.main()
