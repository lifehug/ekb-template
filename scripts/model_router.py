"""Shared model router for BD/Marketing scripts.

Centralizes model selection so scripts don't hardcode provider strings.
Supports fallback chains, env var overrides, and a YAML config file.

Usage:
    from model_router import get_client_and_model

    client, model = get_client_and_model(role="drafts")
    response = client.chat.completions.create(
        model=model,
        messages=[...],
    )

Roles (configurable):
    - "drafts"    : email/comment/reply writing (voice-sensitive)
    - "summaries" : activity summaries, condensing
    - "analysis"  : meeting notes, KB extraction (reasoning)
    - "search"    : web search (Grok)
    - "default"   : fallback for anything unspecified

Config (first found wins):
    1. Env var MODEL_<ROLE> (e.g. MODEL_DRAFTS=openai/gpt-5)
    2. ~/.bd/models.yaml
    3. ./models.yaml (next to the calling script)
    4. Built-in DEFAULT_CONFIG below

Model spec formats:
    "openclaw"                  → OpenClaw gateway
    "openclaw/<agent>"          → OpenClaw gateway with agent override
    "openai-codex/<model>"      → OpenAI Codex (via OpenClaw gateway)
    "anthropic/<model>"         → Anthropic (via OpenClaw gateway)
    "openai/<model>"            → OpenAI direct API
    "xai/<model>"               → xAI Grok direct API
    "grok-*"                    → xAI Grok (bare name shorthand)
"""

import json
import os
import sys
from pathlib import Path
from typing import Optional, Tuple

# ---------------------------------------------------------------------------
# Built-in defaults (used if no config file found)
# ---------------------------------------------------------------------------
DEFAULT_CONFIG = {
    "drafts": ["openclaw", "openai-codex/gpt-5.4"],
    "summaries": ["openclaw", "openai-codex/gpt-5.4"],
    "analysis": ["openclaw", "openai-codex/gpt-5.4"],
    "search": ["grok-4-1-fast-non-reasoning"],
    "heal_verify": ["openclaw", "openai-codex/gpt-5.4-mini"],
    "heal_repair": ["openclaw", "openai-codex/gpt-5.4"],
    "heal_preserve": ["openclaw", "openai-codex/gpt-5.4"],
    "default": ["openclaw", "openai-codex/gpt-5.4"],
}

# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------
def _candidate_config_paths() -> list[Path]:
    paths = [
        Path.home() / ".bd" / "models.yaml",
        Path.home() / ".config" / "etherfuse" / "models.yaml",
    ]
    # Look next to model_router.py itself (most reliable)
    try:
        here = Path(__file__).resolve().parent
        paths.append(here / "models.yaml")
        paths.append(here.parent / "models.yaml")
    except Exception:
        pass
    # Also check next to the calling script (when invoked via CLI)
    try:
        caller_dir = Path(sys.argv[0]).resolve().parent
        paths.append(caller_dir / "models.yaml")
        paths.append(caller_dir.parent / "models.yaml")
    except Exception:
        pass
    # Dedupe while preserving order
    seen = set()
    out = []
    for p in paths:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def load_config() -> dict:
    """Load model config. Returns DEFAULT_CONFIG if nothing found."""
    for p in _candidate_config_paths():
        if p.exists():
            try:
                import yaml  # type: ignore
                data = yaml.safe_load(p.read_text())
                if isinstance(data, dict):
                    # Merge with defaults so missing roles still work
                    merged = dict(DEFAULT_CONFIG)
                    merged.update(data)
                    return merged
            except Exception as e:
                print(f"[model_router] Warning: failed to load {p}: {e}",
                      file=sys.stderr)
    return DEFAULT_CONFIG


# ---------------------------------------------------------------------------
# Env helpers
# ---------------------------------------------------------------------------
def _read_env_key(name: str) -> Optional[str]:
    """Read an env key from OS env or common .env files."""
    val = os.environ.get(name)
    if val:
        return val.strip()

    env_paths = [
        Path.cwd() / ".env",
        Path.home() / "clawd" / ".env",
        Path.home() / "Workspace" / "bd" / ".env",
        Path.home() / "Workspace" / "marketing" / ".env",
    ]
    for env_path in env_paths:
        if not env_path.exists():
            continue
        try:
            for line in env_path.read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == name:
                    return v.strip().strip('"').strip("'")
        except Exception:
            continue
    return None


# ---------------------------------------------------------------------------
# Client builders
# ---------------------------------------------------------------------------
def _get_openclaw_client():
    """Local OpenClaw gateway (OpenAI-compatible)."""
    try:
        from openai import OpenAI
        cfg_path = Path.home() / ".openclaw" / "openclaw.json"
        if not cfg_path.exists():
            return None
        cfg = json.loads(cfg_path.read_text())
        token = cfg.get("gateway", {}).get("auth", {}).get("token", "")
        port = cfg.get("gateway", {}).get("port", 18789)
        if not token:
            return None
        return OpenAI(api_key=token, base_url=f"http://127.0.0.1:{port}/v1")
    except Exception:
        return None


def _get_openai_client():
    """Direct OpenAI API."""
    try:
        from openai import OpenAI
        key = _read_env_key("OPENAI_API_KEY")
        if not key:
            return None
        return OpenAI(api_key=key)
    except Exception:
        return None


def _get_xai_client():
    """xAI Grok (OpenAI-compatible)."""
    try:
        from openai import OpenAI
        key = _read_env_key("XAI_API_KEY")
        if not key:
            return None
        return OpenAI(api_key=key, base_url="https://api.x.ai/v1")
    except Exception:
        return None


def _get_kimi_client():
    """Moonshot Kimi (OpenAI-compatible)."""
    try:
        from openai import OpenAI
        key = _read_env_key("MOONSHOT_API_KEY") or _read_env_key("KIMI_API_KEY")
        if not key:
            return None
        return OpenAI(api_key=key, base_url="https://api.moonshot.ai/v1")
    except Exception:
        return None


# Per-role default reasoning_effort for Kimi models. K3 always reasons and
# defaults to effort=max — batch/structured roles must run at "low" or output
# tokens balloon. Only applied when the resolved model is a kimi model and the
# caller did not pass reasoning_effort explicitly.
KIMI_ROLE_EFFORT = {
    "extraction": "low",
    "merge": "low",
    "judge": "low",
    "lint": "low",
    "heal_verify": "low",
    "heal_repair": "low",
    "heal_preserve": "low",
    "summaries": "low",
    "synthesis": "high",
    "analysis": "high",
    "drafts": "high",
}


class _AnthropicOpenAIAdapter:
    """Minimal adapter that makes the Anthropic SDK look like OpenAI's chat.completions.

    Lets the shared router call `client.chat.completions.create(...)` regardless of
    provider. Only implements the subset we use (system+messages, max_tokens,
    temperature, content text).
    """

    def __init__(self, inner):
        self._inner = inner
        self.chat = self
        self.completions = self

    def _coerce_messages(self, messages):
        """Split OpenAI-style messages into (system_content, anthropic_messages).

        system_content is a plain string when no content block carries
        cache_control, or a list of Anthropic content blocks when any does
        (so cache_control reaches the API intact).
        """
        system_parts = []   # plain text accumulator (no-cache path)
        system_blocks = []  # full content blocks (cache path)
        has_cache = False
        msgs = []
        for m in messages or []:
            role = m.get("role")
            content = m.get("content", "")
            if role == "system":
                if isinstance(content, list):
                    for c in content:
                        if isinstance(c, dict):
                            if c.get("cache_control"):
                                has_cache = True
                            if c.get("type") == "text":
                                system_parts.append(c.get("text", ""))
                            system_blocks.append(c)
                else:
                    system_parts.append(content)
                    system_blocks.append({"type": "text", "text": content})
            elif role in ("user", "assistant"):
                if isinstance(content, str):
                    msgs.append({"role": role, "content": content})
                else:
                    msgs.append({"role": role, "content": content})
        if has_cache:
            return system_blocks, msgs
        return ("\n\n".join(p for p in system_parts if p), msgs)

    def create(self, **kwargs):
        model = kwargs.get("model")
        messages = kwargs.get("messages", [])
        max_tokens = kwargs.get("max_tokens") or kwargs.get("max_completion_tokens") or 1024
        temperature = kwargs.get("temperature", 0.7)
        thinking = kwargs.get("thinking")
        output_config = kwargs.get("output_config")

        system_content, ant_messages = self._coerce_messages(messages)

        params = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": ant_messages,
        }
        if system_content:
            # Accepts both str (plain) and list (cache_control blocks)
            params["system"] = system_content

        # Extended/adaptive thinking (Opus 4.6/4.7/4.8). When adaptive thinking is
        # on, the API rejects sampling params (temperature/top_p/top_k) with a 400 —
        # so we forward thinking/output_config and drop sampling entirely.
        adaptive = isinstance(thinking, dict) and thinking.get("type") == "adaptive"
        if thinking is not None:
            params["thinking"] = thinking
        if output_config is not None:
            params["output_config"] = output_config
        if not adaptive and not _model_rejects_sampling(model):
            if temperature is not None:
                params["temperature"] = temperature
            for p in ("top_p", "top_k"):
                if kwargs.get(p) is not None:
                    params[p] = kwargs[p]

        resp = self._inner.messages.create(**params)

        # Collapse content blocks into a single text string
        text = ""
        for block in getattr(resp, "content", []) or []:
            if getattr(block, "type", None) == "text":
                text += getattr(block, "text", "")
            elif hasattr(block, "text"):
                text += block.text

        class _Msg:
            def __init__(self, content):
                self.content = content
                self.role = "assistant"

        class _Choice:
            def __init__(self, message):
                self.message = message
                self.finish_reason = getattr(resp, "stop_reason", None)
                self.index = 0

        class _Wrapped:
            def __init__(self, choices, usage):
                self.choices = choices
                self.usage = usage
                self.model = getattr(resp, "model", model)
                self.id = getattr(resp, "id", "")

        return _Wrapped([_Choice(_Msg(text))], getattr(resp, "usage", None))


def _get_anthropic_client():
    """Direct Anthropic API (wrapped to look like OpenAI chat.completions)."""
    try:
        import anthropic  # type: ignore
    except ImportError:
        return None
    key = _read_env_key("ANTHROPIC_API_KEY")
    if not key:
        return None
    try:
        # Use a 20-minute timeout so large extraction batches (32k max_tokens)
        # don't hit the SDK's "streaming required" guard (triggered when
        # estimated response time > client timeout, default 10 min).
        import httpx
        inner = anthropic.Anthropic(
            api_key=key,
            timeout=httpx.Timeout(1200.0, connect=30.0),
        )
        return _AnthropicOpenAIAdapter(inner)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Main resolver
# ---------------------------------------------------------------------------
def build_client(model_spec: str) -> Tuple[Optional[object], str]:
    """Given a model spec, return (client, model_name_for_api) or (None, '').

    Routing rules:
        openclaw, openclaw/*, openai-codex/*, anthropic/*  → OpenClaw gateway
        openai/*                                            → OpenAI direct
        xai/*, grok-*                                       → xAI direct
        (anything else)                                     → try OpenClaw
    """
    if not model_spec:
        return None, ""

    spec = model_spec.strip()

    # Direct Anthropic (preferred) — try real API first, fall back to OpenClaw gateway
    if spec.startswith("anthropic/"):
        direct = _get_anthropic_client()
        if direct is not None:
            return direct, spec[len("anthropic/"):]
        # Fallback: route through OpenClaw gateway with the full spec
        client = _get_openclaw_client()
        return client, spec

    # OpenClaw gateway routes
    if (spec == "openclaw"
            or spec.startswith("openclaw/")
            or spec.startswith("openai-codex/")):
        client = _get_openclaw_client()
        return client, spec

    # Direct OpenAI
    if spec.startswith("openai/"):
        client = _get_openai_client()
        return client, spec[len("openai/"):]

    # Direct xAI (explicit prefix or bare grok-*)
    if spec.startswith("xai/"):
        client = _get_xai_client()
        return client, spec[len("xai/"):]
    if spec.startswith("grok-") or spec.startswith("grok_"):
        client = _get_xai_client()
        return client, spec

    # Direct Moonshot Kimi
    if spec.startswith("kimi/"):
        client = _get_kimi_client()
        return client, spec[len("kimi/"):]

    # Unknown prefix — try OpenClaw as a last-ditch route
    client = _get_openclaw_client()
    return client, spec


def get_client_and_model(role: str = "default") -> Tuple[object, str]:
    """Return (client, model) for the given role, using fallback chain.

    Env override: MODEL_<ROLE>=<spec> prepends a candidate to the list.

    Raises RuntimeError if no provider is available.
    """
    config = load_config()
    candidates = list(config.get(role) or config.get("default") or ["openclaw"])

    env_override = os.environ.get(f"MODEL_{role.upper()}")
    if env_override:
        candidates = [env_override] + candidates

    tried = []
    for spec in candidates:
        client, model = build_client(spec)
        if client is not None:
            return client, model
        tried.append(spec)

    raise RuntimeError(
        f"model_router: no provider available for role '{role}'. "
        f"Tried: {tried}"
    )


def get_client_and_model_safe(role: str = "default") -> Tuple[Optional[object], str]:
    """Like get_client_and_model but returns (None, '') instead of raising."""
    try:
        return get_client_and_model(role)
    except RuntimeError as e:
        print(f"[model_router] {e}", file=sys.stderr)
        return None, ""


# ---------------------------------------------------------------------------
# Convenience chat() wrapper that handles model-specific quirks
# ---------------------------------------------------------------------------
def _model_uses_max_completion_tokens(model: str) -> bool:
    """Newer OpenAI models (gpt-5.x, o1, o3) require max_completion_tokens."""
    m = (model or "").lower()
    if m.startswith("o1") or m.startswith("o3") or m.startswith("o4"):
        return True
    if m.startswith("gpt-5"):
        return True
    return False


def _model_rejects_sampling(model: str) -> bool:
    """Opus 4.7/4.8 removed temperature/top_p/top_k — sending them returns a 400,
    regardless of whether thinking is enabled. Kimi models only accept
    temperature=1, so we never send sampling params to them either."""
    m = (model or "").lower()
    return "opus-4-8" in m or "opus-4-7" in m or "kimi" in m


def _is_kimi_model(model: str) -> bool:
    return "kimi" in (model or "").lower()


def _apply_kimi_quirks(kwargs: dict, model: str, role: Optional[str] = None) -> None:
    """Move reasoning_effort into extra_body (OpenAI SDK requirement for
    non-standard params) and apply the per-role default effort for kimi models."""
    if not _is_kimi_model(model):
        return
    effort = kwargs.pop("reasoning_effort", None)
    if effort is None and role:
        effort = KIMI_ROLE_EFFORT.get(role)
    if effort:
        extra_body = kwargs.setdefault("extra_body", {})
        extra_body["reasoning_effort"] = effort


def chat(client, model: str, messages: list, max_tokens: int = 1024,
         temperature: float = 0.7, **extra) -> str:
    """Unified chat call that smooths over OpenAI API differences.

    Handles the max_tokens vs max_completion_tokens split for newer models.
    Returns the assistant message content as a string.
    """
    kwargs = dict(extra)
    kwargs["model"] = model
    kwargs["messages"] = messages
    # Adaptive thinking and Opus 4.7/4.8 reject sampling params — don't inject temperature.
    _thinking = extra.get("thinking")
    _adaptive = isinstance(_thinking, dict) and _thinking.get("type") == "adaptive"
    if _model_uses_max_completion_tokens(model):
        kwargs["max_completion_tokens"] = max_tokens
        # gpt-5.x reasoning models do not support custom temperature
        kwargs.pop("temperature", None)
    elif _adaptive or _model_rejects_sampling(model):
        kwargs["max_tokens"] = max_tokens
        kwargs.pop("temperature", None)
    else:
        kwargs["max_tokens"] = max_tokens
        kwargs["temperature"] = temperature
    _apply_kimi_quirks(kwargs, model, role=extra.get("_role"))
    kwargs.pop("_role", None)

    resp = client.chat.completions.create(**kwargs)
    return resp.choices[0].message.content or ""


def chat_ex(client, model: str, messages: list, max_tokens: int = 1024,
            temperature: float = 0.7, **extra) -> Tuple[str, dict]:
    """Like chat(), but also returns normalized token usage for cost accounting.

    Returns (text, {"input_tokens": int, "output_tokens": int}). When the
    provider reports no usage (e.g. some gateway routes), tokens are estimated
    from character counts (~4 chars/token).
    """
    kwargs = dict(extra)
    kwargs["model"] = model
    kwargs["messages"] = messages
    _thinking = extra.get("thinking")
    _adaptive = isinstance(_thinking, dict) and _thinking.get("type") == "adaptive"
    if _model_uses_max_completion_tokens(model):
        kwargs["max_completion_tokens"] = max_tokens
        kwargs.pop("temperature", None)
    elif _adaptive or _model_rejects_sampling(model):
        kwargs["max_tokens"] = max_tokens
        kwargs.pop("temperature", None)
    else:
        kwargs["max_tokens"] = max_tokens
        kwargs["temperature"] = temperature
    _apply_kimi_quirks(kwargs, model, role=extra.get("_role"))
    kwargs.pop("_role", None)

    resp = client.chat.completions.create(**kwargs)
    text = resp.choices[0].message.content or ""

    usage = getattr(resp, "usage", None)
    in_tok = out_tok = None
    cache_w = cache_r = 0
    openai_shape = False
    if usage is not None:
        # OpenAI shape
        in_tok = getattr(usage, "prompt_tokens", None)
        out_tok = getattr(usage, "completion_tokens", None)
        if in_tok is not None:
            openai_shape = True
        # Anthropic shape (passed through the adapter)
        if in_tok is None:
            in_tok = getattr(usage, "input_tokens", None)
        if out_tok is None:
            out_tok = getattr(usage, "output_tokens", None)
        # Anthropic cache tokens — billed separately from input_tokens.
        # OpenAI-shape responses don't carry these fields; default 0.
        cache_w = getattr(usage, "cache_creation_input_tokens", 0) or 0
        cache_r = getattr(usage, "cache_read_input_tokens", 0) or 0
        # Kimi shape: automatic prefix cache reported under
        # prompt_tokens_details.cached_tokens (OpenAI SDK exposes it via
        # model_dump; getattr chain covers both pydantic objects and dicts).
        if cache_r == 0:
            details = getattr(usage, "prompt_tokens_details", None)
            if details is not None:
                cached = getattr(details, "cached_tokens", None)
                if cached is None and isinstance(details, dict):
                    cached = details.get("cached_tokens")
                cache_r = int(cached or 0)
        # OpenAI-shape prompt_tokens INCLUDES cached tokens (Anthropic's
        # input_tokens excludes them). Subtract so CostMeter doesn't bill
        # cache hits at full input price plus the cache-read surcharge.
        if openai_shape and cache_r and in_tok is not None:
            in_tok = max(0, int(in_tok) - cache_r)
    if in_tok is None:
        in_tok = sum(len(str(m.get("content", ""))) for m in messages) // 4
    if out_tok is None:
        out_tok = len(text) // 4
    # Include stop_reason so callers (chat_with_stop) can detect truncation.
    stop_reason = None
    if resp.choices:
        stop_reason = getattr(resp.choices[0], "finish_reason", None) or \
                      getattr(resp.choices[0], "stop_reason", None)
    return text, {"input_tokens": int(in_tok), "output_tokens": int(out_tok),
                  "cache_creation_input_tokens": int(cache_w),
                  "cache_read_input_tokens": int(cache_r),
                  "stop_reason": stop_reason}


# ---------------------------------------------------------------------------
# CLI test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Test model_router resolution")
    parser.add_argument("--role", default="default",
                        help="Role to resolve (drafts/summaries/analysis/search/default)")
    parser.add_argument("--ping", action="store_true",
                        help="Send a 'hi' test message to confirm the client works")
    args = parser.parse_args()

    config = load_config()
    print(f"Config paths checked:")
    for p in _candidate_config_paths():
        marker = "✓" if p.exists() else " "
        print(f"  [{marker}] {p}")
    print()
    print(f"Resolved config for role '{args.role}':")
    print(f"  {config.get(args.role, config.get('default'))}")
    print()

    client, model = get_client_and_model_safe(args.role)
    if client is None:
        print(f"❌ No client resolved for role '{args.role}'")
        sys.exit(1)

    print(f"✓ Resolved client, model = '{model}'")

    if args.ping:
        print(f"\nPinging {model}...")
        try:
            text = chat(client, model, [{"role": "user", "content": "Say 'ok' and nothing else."}], max_tokens=10)
            print(f"✓ Response: {text}")
        except Exception as e:
            print(f"❌ Ping failed: {e}")
            sys.exit(1)
