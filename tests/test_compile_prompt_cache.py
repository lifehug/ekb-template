"""Tests for Action 5: compile prompt caching (cache_system=True).

Verifies:
1. _AnthropicOpenAIAdapter._coerce_messages preserves cache_control blocks.
2. compile_llm.chat_with_stop builds structured system messages for Anthropic
   routes when cache_system=True.
3. Non-Anthropic routes get plain string system messages regardless of
   cache_system.
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from model_router import _AnthropicOpenAIAdapter  # noqa: E402
import compile_llm  # noqa: E402


# ---------------------------------------------------------------------------
# _AnthropicOpenAIAdapter._coerce_messages
# ---------------------------------------------------------------------------

class TestCoerceMessages(unittest.TestCase):
    def setUp(self):
        # Minimal inner object — _coerce_messages doesn't touch it
        self.adapter = _AnthropicOpenAIAdapter(MagicMock())

    def test_plain_string_system_returns_string(self):
        messages = [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "Hello"},
        ]
        system_content, msgs = self.adapter._coerce_messages(messages)
        self.assertIsInstance(system_content, str)
        self.assertEqual(system_content, "You are helpful.")
        self.assertEqual(msgs, [{"role": "user", "content": "Hello"}])

    def test_list_content_without_cache_control_returns_string(self):
        messages = [
            {"role": "system", "content": [
                {"type": "text", "text": "Part A."},
                {"type": "text", "text": "Part B."},
            ]},
            {"role": "user", "content": "Hi"},
        ]
        system_content, msgs = self.adapter._coerce_messages(messages)
        self.assertIsInstance(system_content, str)
        self.assertIn("Part A.", system_content)
        self.assertIn("Part B.", system_content)

    def test_list_content_with_cache_control_returns_list(self):
        messages = [
            {"role": "system", "content": [
                {"type": "text", "text": "Cached system prompt.",
                 "cache_control": {"type": "ephemeral"}},
            ]},
            {"role": "user", "content": "Query"},
        ]
        system_content, msgs = self.adapter._coerce_messages(messages)
        self.assertIsInstance(system_content, list)
        self.assertEqual(len(system_content), 1)
        self.assertEqual(system_content[0]["text"], "Cached system prompt.")
        self.assertEqual(system_content[0]["cache_control"], {"type": "ephemeral"})

    def test_mixed_blocks_with_cache_control_returns_list(self):
        """First block plain text, last block cached — both preserved."""
        messages = [
            {"role": "system", "content": [
                {"type": "text", "text": "Static preamble."},
                {"type": "text", "text": "Big static block.",
                 "cache_control": {"type": "ephemeral"}},
            ]},
            {"role": "user", "content": "Go"},
        ]
        system_content, msgs = self.adapter._coerce_messages(messages)
        self.assertIsInstance(system_content, list)
        self.assertEqual(len(system_content), 2)
        self.assertNotIn("cache_control", system_content[0])
        self.assertEqual(system_content[1]["cache_control"], {"type": "ephemeral"})

    def test_no_system_message(self):
        messages = [{"role": "user", "content": "Hello"}]
        system_content, msgs = self.adapter._coerce_messages(messages)
        self.assertEqual(system_content, "")
        self.assertEqual(msgs, [{"role": "user", "content": "Hello"}])


# ---------------------------------------------------------------------------
# compile_llm.chat_with_stop message construction
# ---------------------------------------------------------------------------

class FakeMeter(compile_llm.CostMeter):
    def check(self): pass
    def add(self, model, usage): pass


class TestChatWithStopMessageShape(unittest.TestCase):
    def _make_anthropic_client(self):
        """Return an object that looks like _AnthropicOpenAIAdapter."""
        mock_inner = MagicMock()
        return _AnthropicOpenAIAdapter(mock_inner)

    def _make_openai_client(self):
        """Return a plain mock without _inner (simulates OpenAI route)."""
        # MagicMock() has every attribute, so use a simple class instead.
        class _FakeOpenAI:
            pass
        return _FakeOpenAI()

    def _make_chat_ex_capture(self):
        """Return (capture_list, side_effect_fn) for patching compile_llm.chat_ex."""
        captured = []

        def _fake(client, model, messages, **kwargs):
            captured.append(messages)
            return "", {"input_tokens": 0, "output_tokens": 0,
                         "cache_creation_input_tokens": 0,
                         "cache_read_input_tokens": 0,
                         "stop_reason": "end_turn"}

        return captured, _fake

    def test_cache_system_true_anthropic_sends_content_block(self):
        client = self._make_anthropic_client()
        meter = FakeMeter()
        captured, fake = self._make_chat_ex_capture()

        with patch.object(compile_llm, "resolve", return_value=(client, "claude-sonnet")), \
             patch.object(compile_llm, "chat_ex", side_effect=fake):
            compile_llm.chat_with_stop(
                "merge", "Big system prompt.", "User query",
                meter=meter, cache_system=True,
            )

        self.assertEqual(len(captured), 1)
        system_msg = captured[0][0]
        self.assertEqual(system_msg["role"], "system")
        self.assertIsInstance(system_msg["content"], list)
        block = system_msg["content"][0]
        self.assertEqual(block["type"], "text")
        self.assertEqual(block["text"], "Big system prompt.")
        self.assertEqual(block["cache_control"], {"type": "ephemeral"})

    def test_cache_system_false_anthropic_sends_plain_string(self):
        client = self._make_anthropic_client()
        meter = FakeMeter()
        captured, fake = self._make_chat_ex_capture()

        with patch.object(compile_llm, "resolve", return_value=(client, "claude-sonnet")), \
             patch.object(compile_llm, "chat_ex", side_effect=fake):
            compile_llm.chat_with_stop(
                "merge", "Big system prompt.", "User query",
                meter=meter, cache_system=False,
            )

        system_msg = captured[0][0]
        self.assertIsInstance(system_msg["content"], str)
        self.assertEqual(system_msg["content"], "Big system prompt.")

    def test_cache_system_true_non_anthropic_sends_plain_string(self):
        """Non-Anthropic route (no _inner): cache_system=True silently degrades."""
        client = self._make_openai_client()  # no _inner attribute
        meter = FakeMeter()
        captured, fake = self._make_chat_ex_capture()

        with patch.object(compile_llm, "resolve", return_value=(client, "gpt-5")), \
             patch.object(compile_llm, "chat_ex", side_effect=fake):
            compile_llm.chat_with_stop(
                "merge", "System text.", "User query",
                meter=meter, cache_system=True,
            )

        system_msg = captured[0][0]
        # Still a plain string — no cache blocks sent to non-Anthropic provider
        self.assertIsInstance(system_msg["content"], str)
        self.assertEqual(system_msg["content"], "System text.")


if __name__ == "__main__":
    unittest.main()
