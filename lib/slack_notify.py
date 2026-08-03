"""Shared Slack delivery helper for EKB pipeline notifiers.

Token resolution order:
  1. SLACK_BOT_TOKEN env var (xoxb-)
  2. SLACK_USER_TOKEN env var (xoxp-)
  3. .env file at KB root
  4. sources.yaml slack_notify_token key

Channel resolution order:
  1. sources.yaml notify_channels.slack key
  2. EKB_SLACK_CHANNEL env var
  3. Hardcoded default in _DEFAULT_CHANNEL (unset in this template)
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent

_DEFAULT_CHANNEL = ""  # e.g. "C01ABCDEFGH" — the #your-kb-channel Slack channel ID


def _load_env_file() -> dict[str, str]:
    env_file = KB_ROOT / ".env"
    if not env_file.exists():
        return {}
    result: dict[str, str] = {}
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        result[k.strip()] = v.strip().strip("\"'")
    return result


def _get_token() -> str | None:
    # 1. Env vars
    for key in ("SLACK_BOT_TOKEN", "SLACK_USER_TOKEN"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    # 2. .env file
    env = _load_env_file()
    for key in ("SLACK_BOT_TOKEN", "SLACK_USER_TOKEN"):
        val = env.get(key, "").strip()
        if val:
            return val
    # 3. sources.yaml
    try:
        import yaml
        sources = KB_ROOT / "sources.yaml"
        if sources.exists():
            data = yaml.safe_load(sources.read_text(encoding="utf-8")) or {}
            val = (data.get("slack_notify_token") or "").strip()
            if val:
                return val
    except Exception:
        pass
    return None


def _get_channel() -> str:
    # 1. sources.yaml notify_channels.slack
    try:
        import yaml
        sources = KB_ROOT / "sources.yaml"
        if sources.exists():
            data = yaml.safe_load(sources.read_text(encoding="utf-8")) or {}
            ch = (data.get("notify_channels", {}).get("slack") or "").strip()
            if ch:
                return ch
    except Exception:
        pass
    # 2. Env var
    ch = os.environ.get("EKB_SLACK_CHANNEL", "").strip()
    if ch:
        return ch
    return _DEFAULT_CHANNEL


def send(text: str, channel: str | None = None) -> bool:
    """Post text to Slack. Returns True on success."""
    token = _get_token()
    if not token:
        print("[slack_notify] no Slack token found — skipping", file=sys.stderr)
        return False

    ch = channel or _get_channel()
    payload = json.dumps({
        "channel": ch,
        "text": text,
        "unfurl_links": False,
        "unfurl_media": False,
    }).encode("utf-8")

    url = "https://slack.com/api/chat.postMessage"
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read())
            if not result.get("ok"):
                print(f"[slack_notify] API error: {result.get('error')}", file=sys.stderr)
            return bool(result.get("ok"))
    except Exception as e:
        print(f"[slack_notify] send failed: {e}", file=sys.stderr)
        return False
