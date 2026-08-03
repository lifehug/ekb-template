import argparse
import unittest

from scripts import heal_all


def _args(**overrides):
    values = {
        "apply": False,
        "phase_budget_usd": 2.0,
        "limit": 20,
        "lint_target": "both",
        "lint_type": "placement",
        "lint_full": True,
        "no_llm": False,
        "restore_deleted_sources": False,
        "allow_review_notes": False,
        "preserve_full_context": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


class HealAllTests(unittest.TestCase):
    def test_phase_order_runs_deterministic_before_model_heavy(self):
        phases = heal_all.phase_specs(_args())

        self.assertEqual(
            [phase.name for phase in phases],
            [
                "lint placement",
                "lint citations",
                "escalation frontmatter",
                "escalation citations",
                "escalation truncation",
                "escalation preserve",
                "escalation missing",
                "escalation all",
            ],
        )

    def test_heal_command_apply_promotes_escalations_only(self):
        escalation = heal_all.build_heal_command(
            _args(apply=True),
            "escalation",
            "frontmatter",
        )
        lint = heal_all.build_heal_command(
            _args(apply=True),
            "lint",
            "citations",
        )

        self.assertIn("--apply", escalation)
        self.assertIn("--promote-accepted", escalation)
        self.assertIn("--apply", lint)
        self.assertNotIn("--promote-accepted", lint)

    def test_restore_deleted_sources_is_opt_in_for_lint_citations(self):
        default_cmd = heal_all.build_heal_command(
            _args(),
            "lint",
            "citations",
        )
        enabled_cmd = heal_all.build_heal_command(
            _args(restore_deleted_sources=True),
            "lint",
            "citations",
        )
        escalation_cmd = heal_all.build_heal_command(
            _args(restore_deleted_sources=True),
            "escalation",
            "citations",
        )

        self.assertNotIn("--restore-deleted-sources", default_cmd)
        self.assertIn("--restore-deleted-sources", enabled_cmd)
        self.assertNotIn("--restore-deleted-sources", escalation_cmd)

    def test_lint_refresh_defaults_to_full_placement(self):
        command = heal_all.build_lint_refresh_command(_args())

        self.assertIn("--target", command)
        self.assertIn("both", command)
        self.assertIn("--type", command)
        self.assertIn("placement", command)
        self.assertIn("--full", command)

    def test_json_parser_tolerates_surrounding_output(self):
        parsed = heal_all._parse_json_object('noise\n{"summary": {"applied": 2}}\n')

        self.assertEqual(parsed["summary"]["applied"], 2)

    def test_summary_change_count_prefers_applied_changes(self):
        self.assertEqual(
            heal_all.summary_change_count({
                "changed": 100,
                "applied": 2,
                "promoted": 1,
                "applied_moves": 3,
                "applied_fixes": 4,
            }),
            10,
        )
        self.assertEqual(heal_all.summary_change_count({"changed": 3}), 3)


if __name__ == "__main__":
    unittest.main()
