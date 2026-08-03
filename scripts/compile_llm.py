"""EKB compile LLM layer — role-based, cost-metered, batched model calls.

Wraps model_router with three things every compile mode needs:

- ``CostMeter``: per-call token + dollar accounting with a hard budget cap.
  Budgets are dollar-denominated and supplied by callers (usually
  ``--budget-usd`` flags or the caller's environment-backed default).
- ``chat``: one call path for every compile prompt — resolves the role's
  client once, strips code fences, records cost, raises ``BudgetExceeded``
  when the meter is spent.
- ``batch_items``: splits a corpus into payload-sized batches so nothing is
  ever silently truncated with ``[:N]`` again. A dropped file must be a
  logged decision, never a silent slice.
"""

from __future__ import annotations

import json
import re
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model_router import get_client_and_model_safe, chat_ex  # noqa: E402


class BudgetExceeded(Exception):
    """Raised when the cost meter hits its cap. Unfinished work stays
    unmarked in the ledger, so the next run picks it up — stopping is safe."""


# Estimated list prices, USD per million tokens (input, output). Used for
# budget metering, not billing — close is good enough. Unknown models use the
# Sonnet-class estimate.
_PRICES = [
    ("opus", (5.0, 25.0)),
    ("sonnet", (3.0, 15.0)),
    ("haiku", (1.0, 5.0)),
    ("kimi-k3", (3.0, 15.0)),
    ("kimi-k2", (0.95, 4.0)),
    ("gpt-5.4-mini", (0.6, 2.4)),
    ("gpt-5", (1.25, 10.0)),
    ("gpt-4o-mini", (0.15, 0.6)),
    ("gpt-4o", (2.5, 10.0)),
    ("grok", (0.5, 2.0)),
]
_DEFAULT_PRICE = (3.0, 15.0)


def price_for(model: str) -> tuple[float, float]:
    m = (model or "").lower()
    for needle, price in _PRICES:
        if needle in m:
            return price
    return _DEFAULT_PRICE


class CostMeter:
    """Thread-safe running cost total with an optional hard cap (USD)."""

    def __init__(self, budget_usd: float | None = None, label: str = "compile"):
        self.budget_usd = budget_usd
        self.label = label
        self.usd = 0.0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_write_tokens = 0
        self.cache_read_tokens = 0
        self.calls = 0
        self._lock = threading.Lock()

    def add(self, model: str, usage: dict) -> None:
        pin, pout = price_for(model)
        # Anthropic bills cache writes at 1.25x input and cache reads at 0.10x
        # input; both arrive separately from input_tokens in the usage block.
        cache_w = usage.get("cache_creation_input_tokens", 0) or 0
        cache_r = usage.get("cache_read_input_tokens", 0) or 0
        cost = (usage.get("input_tokens", 0) * pin
                + usage.get("output_tokens", 0) * pout
                + cache_w * 1.25 * pin
                + cache_r * 0.10 * pin) / 1_000_000
        with self._lock:
            self.usd += cost
            self.input_tokens += usage.get("input_tokens", 0)
            self.output_tokens += usage.get("output_tokens", 0)
            self.cache_write_tokens += cache_w
            self.cache_read_tokens += cache_r
            self.calls += 1

    def check(self) -> None:
        """Raise BudgetExceeded if the cap is spent. Call BEFORE starting a
        new unit of work, never mid-write."""
        if self.budget_usd is not None and self.usd >= self.budget_usd:
            raise BudgetExceeded(
                f"{self.label}: budget ${self.budget_usd:.2f} spent "
                f"(${self.usd:.2f} across {self.calls} calls)")

    def summary(self) -> str:
        cap = f" / ${self.budget_usd:.2f} cap" if self.budget_usd is not None else ""
        cache = ""
        if self.cache_write_tokens or self.cache_read_tokens:
            cache = (f" · cache {self.cache_write_tokens:,}w/"
                     f"{self.cache_read_tokens:,}r")
        return (f"{self.calls} calls · {self.input_tokens:,} in / "
                f"{self.output_tokens:,} out tokens{cache} · ${self.usd:.2f}{cap}")



# ---------------------------------------------------------------------------
# Role-cached chat
# ---------------------------------------------------------------------------
_clients: dict[str, tuple[object | None, str]] = {}
_clients_lock = threading.Lock()


def resolve(role: str) -> tuple[object | None, str]:
    with _clients_lock:
        if role not in _clients:
            _clients[role] = get_client_and_model_safe(role)
        return _clients[role]


def strip_fences(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n", "", text)
        text = re.sub(r"\n```\s*$", "", text)
    return text


def chat(role: str, system: str, user: str, *, meter: CostMeter,
         max_tokens: int = 4000, temperature: float = 0.2,
         cache_system: bool = False, **extra) -> str:
    """One metered model call. Returns fence-stripped text, or "" when no
    client is available for the role (caller treats as skip).

    cache_system=True marks the system prompt for Anthropic prompt caching
    (cache_control=ephemeral). Only takes effect on direct Anthropic routes;
    non-Anthropic routes silently ignore it and use the plain string path.
    """
    text, _ = chat_with_stop(role, system, user, meter=meter,
                             max_tokens=max_tokens, temperature=temperature,
                             cache_system=cache_system, **extra)
    return text


def chat_with_stop(role: str, system: str, user: str, *, meter: CostMeter,
                   max_tokens: int = 4000,
                   temperature: float = 0.2,
                   cache_system: bool = False, **extra) -> tuple:
    """Like chat() but returns (text, stop_reason). stop_reason is one of
    'end_turn', 'max_tokens', 'stop_sequence', or None.

    cache_system=True enables Anthropic prompt caching on the system prompt.
    """
    meter.check()
    client, model = resolve(role)
    if client is None:
        return "", None
    # Build the system message. For direct Anthropic routes with cache_system
    # enabled, wrap the system prompt in a content block with cache_control so
    # the provider can cache and reuse it across repeated calls. Non-Anthropic
    # routes receive the plain string (cache_control is provider-specific).
    if cache_system and hasattr(client, "_inner"):
        messages = [
            {"role": "system", "content": [
                {"type": "text", "text": system,
                 "cache_control": {"type": "ephemeral"}}
            ]},
            {"role": "user", "content": user},
        ]
    else:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
    text, usage = chat_ex(
        client, model, messages,
        max_tokens=max_tokens, temperature=temperature, _role=role, **extra)
    meter.add(model, usage)
    # chat_ex wraps the response; stop_reason is on the choice object but
    # chat_ex returns only (text, usage). We stash it in usage as a side-channel.
    stop_reason = usage.get("stop_reason") if isinstance(usage, dict) else None
    return strip_fences(text), stop_reason


def chat_json(role: str, system: str, user: str, *, meter: CostMeter,
              max_tokens: int = 8000, cache_system: bool = False, **extra) -> dict | None:
    """chat() + JSON parse. Returns None on empty output or parse failure."""
    import sys
    text, stop_reason = chat_with_stop(role, system, user, meter=meter,
                                       max_tokens=max_tokens,
                                       cache_system=cache_system, **extra)
    if not text:
        print(f"[compile_llm] chat_json: empty response for role={role} "
              f"stop_reason={stop_reason!r}", file=sys.stderr)
        return None
    if stop_reason == "max_tokens":
        print(f"[compile_llm] chat_json: response truncated (max_tokens hit) for "
              f"role={role} — increase max_tokens or reduce batch size", file=sys.stderr)
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Common failure: model appends prose after the JSON object.
        # Try to extract the first valid JSON object.
        first_brace = text.find("{")
        if first_brace >= 0:
            depth = 0
            in_str = False
            esc = False
            for i, ch in enumerate(text[first_brace:], first_brace):
                if esc:
                    esc = False
                    continue
                if ch == "\\" and in_str:
                    esc = True
                    continue
                if ch == '"' and not esc:
                    in_str = not in_str
                    continue
                if in_str:
                    continue
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[first_brace:i + 1])
                        except json.JSONDecodeError:
                            break
        preview = text[:200].replace('\n', ' ')
        print(f"[compile_llm] chat_json: JSON parse error for role={role} | "
              f"stop_reason={stop_reason!r} | response preview: {preview!r}",
              file=sys.stderr)
        return None


# ---------------------------------------------------------------------------
# Batching
# ---------------------------------------------------------------------------
def batch_items(items: list, max_chars: int = 130_000) -> list[list]:
    """Split items into batches whose json.dumps size stays under max_chars.
    An item larger than max_chars on its own gets its own batch (the model
    sees a truncated view of just that one item rather than losing siblings)."""
    batches: list[list] = []
    cur: list = []
    cur_len = 0
    for item in items:
        size = len(json.dumps(item, default=str))
        if cur and cur_len + size > max_chars:
            batches.append(cur)
            cur, cur_len = [], 0
        cur.append(item)
        cur_len += size
    if cur:
        batches.append(cur)
    return batches
