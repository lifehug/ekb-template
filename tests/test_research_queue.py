import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = ROOT / "scripts"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPT_DIR))

spec = importlib.util.spec_from_file_location("research", SCRIPT_DIR / "research.py")
research = importlib.util.module_from_spec(spec)
spec.loader.exec_module(research)


class ResearchQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_root = research.KB_ROOT
        research.KB_ROOT = self.root

    def tearDown(self):
        research.KB_ROOT = self.old_root
        self.tmp.cleanup()

    def write_queue(self, data):
        queue_file = self.root / "queue.yaml"
        queue_file.write_text(yaml.dump(data, default_flow_style=False), encoding="utf-8")
        return queue_file

    def read_queue(self, queue_file):
        return yaml.safe_load(queue_file.read_text(encoding="utf-8"))

    def test_failed_queue_items_remain_queued(self):
        queue_file = self.write_queue({
            "queue": [
                {"question": "success?", "slug": "ok", "requested_by": "ea"},
                {"question": "fail?", "slug": "fail", "requested_by": "ea"},
            ],
            "completed": [{"slug": "already", "question": "done"}],
        })

        def fake_run_research(**kwargs):
            if kwargs["slug"] == "fail":
                return None
            return self.root / "shared" / "research" / f"{kwargs['slug']}.md"

        with mock.patch.object(research, "run_research", side_effect=fake_run_research):
            attempted, completed = research._process_one_queue(queue_file, "team", dry_run=False)

        data = self.read_queue(queue_file)
        self.assertEqual(attempted, 2)
        self.assertEqual(completed, 1)
        self.assertEqual([item["slug"] for item in data["queue"]], ["fail"])
        self.assertEqual([item["slug"] for item in data["completed"]], ["already", "ok"])
        self.assertEqual(data["completed"][-1]["output"], "shared/research/ok.md")

    def test_invalid_queue_items_remain_queued_for_correction(self):
        queue_file = self.write_queue({
            "queue": [
                {"question": "missing slug"},
                {"slug": "missing-question"},
            ],
            "completed": [],
        })

        with mock.patch.object(research, "run_research") as run_research:
            attempted, completed = research._process_one_queue(queue_file, "machine", dry_run=False)

        data = self.read_queue(queue_file)
        self.assertEqual(attempted, 2)
        self.assertEqual(completed, 0)
        self.assertEqual(len(data["queue"]), 2)
        run_research.assert_not_called()

    def test_dry_run_does_not_rewrite_queue_file(self):
        original = {
            "queue": [{"question": "success?", "slug": "ok"}],
            "completed": [],
        }
        queue_file = self.write_queue(original)
        before = queue_file.read_text(encoding="utf-8")

        with mock.patch.object(
            research,
            "run_research",
            return_value=self.root / "shared" / "research" / "ok.md",
        ):
            attempted, completed = research._process_one_queue(queue_file, "team", dry_run=True)

        self.assertEqual(attempted, 1)
        self.assertEqual(completed, 1)
        self.assertEqual(queue_file.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
