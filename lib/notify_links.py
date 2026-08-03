"""Shared helpers for building EKB Explorer deep links in notifications.

Every pipeline-stage notifier (synth_notify, judge_notify, lint_notify, …)
leads its Telegram messages with a page title and a clickable link to the
deployed site. The URL scheme and base URL live here so they never drift.

Site URL scheme: pages are addressed by their filename-derived id (the basename
without the .md extension), e.g.
  wiki/entities/companies/acme-bank.md  ->  https://…fly.dev/#acme-bank
This mirrors how ekb-explorer/server.js indexes pages and how the front-end
hash router resolves them.
"""
from __future__ import annotations

import os
from pathlib import Path

try:
    import yaml as _yaml
    _YAML_OK = True
except ImportError:
    _YAML_OK = False

KB_ROOT = Path(__file__).resolve().parent.parent


def _load_deploy_url() -> str:
    """Resolve base URL: sources.yaml deploy_url > EKB_DEPLOY_URL env > hardcoded default."""
    default = "https://your-ekb-app.fly.dev"
    # 1. sources.yaml (per-machine config, gitignored)
    if _YAML_OK:
        sources = KB_ROOT / "sources.yaml"
        if sources.exists():
            try:
                data = _yaml.safe_load(sources.read_text(encoding="utf-8")) or {}
                url = (data.get("deploy_url") or "").strip()
                if url:
                    return url.rstrip("/")
            except Exception:
                pass
    # 2. Env var (CI / deploy scripts)
    env_url = os.environ.get("EKB_DEPLOY_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    return default


SITE_BASE = _load_deploy_url()


def page_id(path_or_slug: str | Path) -> str:
    """Filename-derived page id: basename without the .md extension."""
    name = Path(str(path_or_slug)).name
    if name.endswith(".md"):
        name = name[:-3]
    return name


def page_url(path_or_slug: str | Path) -> str:
    """Deep link to a compiled page: {SITE_BASE}/#<id>."""
    return f"{SITE_BASE}/#{page_id(path_or_slug)}"


def hub_url(section: str = "") -> str:
    """Deep link into the Review Hub, optionally a section (lint | escalations)."""
    section = (section or "").strip("/")
    return f"{SITE_BASE}/#review/{section}" if section else f"{SITE_BASE}/#review"


def _humanize(slug: str) -> str:
    words = slug.replace("-", " ").replace("_", " ").split()
    return " ".join(w[:1].upper() + w[1:] for w in words) if words else slug


def page_title(path: str | Path) -> str:
    """Best-effort page title: frontmatter `title:`, else first H1, else humanized id.

    `path` may be absolute or repo-relative. Falls back gracefully if the file
    cannot be read (e.g. a notifier runs on a machine without that tree).
    """
    p = Path(str(path))
    if not p.is_absolute():
        p = KB_ROOT / p
    slug = page_id(path)
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return _humanize(slug)

    lines = text.splitlines()
    # Frontmatter title
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                break
            stripped = lines[i].strip()
            if stripped.lower().startswith("title:"):
                val = stripped[len("title:"):].strip().strip("'\"")
                if val:
                    return val
    # First H1
    for line in lines:
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip()
    return _humanize(slug)
