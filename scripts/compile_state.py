"""EKB compile ledger — per-machine state that makes compile incremental.

The ledger is the memory behind every compile mode (see
docs/compile-architecture.md):

- ``sources``: per raw-source file — content hash, when it was last compiled,
  and which wiki pages it fed (the reverse index that powers ``focus``).
- ``pages``: per wiki page — when it was last maintained, and open flags
  (contradictions, judge rejections) that raise its walk priority, plus
  optional per-pass input fingerprints so unchanged page/source neighborhoods
  can skip redundant maintenance calls.
- ``synthesis``: per-neighborhood probe timestamps + claim hashes so the
  synth stage never rediscovers a connection it already wrote.

Lives at ``state/compile-ledger.json`` (gitignored, per-machine). Losing it is
safe: the next ``full`` run rebuilds everything; the next ``delta`` simply
treats the whole corpus as new and re-marks it.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

LEDGER_VERSION = 1


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.data = {
            "version": LEDGER_VERSION,
            "sources": {},
            "pages": {},
            "synthesis": {"neighborhoods_visited": {}, "claim_hashes": []},
            "runs": [],
        }

    # -- persistence --------------------------------------------------------
    @classmethod
    def load(cls, path: Path) -> "Ledger":
        ledger = cls(path)
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in ("sources", "pages", "synthesis"):
                    if isinstance(raw.get(key), dict):
                        ledger.data[key] = raw[key]
                if isinstance(raw.get("runs"), list):
                    ledger.data["runs"] = raw["runs"]
                ledger.data["synthesis"].setdefault("neighborhoods_visited", {})
                ledger.data["synthesis"].setdefault("claim_hashes", [])
        except FileNotFoundError:
            pass
        except Exception as e:  # corrupted ledger: start fresh, keep the old file
            backup = Path(path).with_suffix(".corrupt.json")
            try:
                Path(path).rename(backup)
            except Exception:
                pass
            print(f"[ledger] could not parse {path} ({e}); starting fresh "
                  f"(old file kept at {backup.name})")
        return ledger

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    # -- sources ------------------------------------------------------------
    def delta_sources(self, sources: list[dict]) -> list[dict]:
        """Return the subset of collected sources that are new or changed
        since they were last compiled (by content hash)."""
        out = []
        for s in sources:
            rec = self.data["sources"].get(s["path"])
            digest = s.get("sha256") or sha256_text(s.get("content", ""))
            s["sha256"] = digest
            if rec is None or rec.get("sha256") != digest:
                out.append(s)
        return out

    def mark_source_compiled(self, source: dict, fed_pages: list[str]) -> None:
        path = source["path"]
        digest = source.get("sha256") or sha256_text(source.get("content", ""))
        rec = self.data["sources"].setdefault(path, {"first_compiled": _now()})
        rec["sha256"] = digest
        rec["last_compiled"] = _now()
        existing = rec.setdefault("fed_pages", [])
        for p in fed_pages:
            if p not in existing:
                existing.append(p)

    def add_fed_edge(self, source_path: str, page_rel: str) -> None:
        """Record a PRECISE source→page edge: this raw source actually fed this
        page. Called from gated_write_page on accept, where the real per-page
        source list is known — replacing the old blanket "every source fed every
        page touched this run" marking that polluted the reverse index. Creates a
        minimal source record if needed; mark_source_compiled fills in the hash."""
        rec = self.data["sources"].setdefault(source_path, {"first_compiled": _now()})
        fed = rec.setdefault("fed_pages", [])
        if page_rel not in fed:
            fed.append(page_rel)

    def sources_feeding(self, page_path: str) -> list[str]:
        """Reverse index: raw source paths that previously fed this page."""
        return [src for src, rec in self.data["sources"].items()
                if page_path in (rec.get("fed_pages") or [])]

    # -- pages ---------------------------------------------------------------
    def page(self, page_path: str) -> dict:
        return self.data["pages"].setdefault(page_path, {"flags": []})

    def mark_page_maintained(self, page_path: str) -> None:
        self.page(page_path)["last_maintained"] = _now()

    def page_input_fingerprint(self, page_path: str, key: str) -> str | None:
        """Return the last successful input fingerprint for a page pass."""
        fingerprints = self.page(page_path).get("input_fingerprints") or {}
        if not isinstance(fingerprints, dict):
            return None
        value = fingerprints.get(key)
        return str(value) if value else None

    def mark_page_input_fingerprint(self, page_path: str, key: str,
                                    fingerprint: str) -> None:
        """Remember that a page pass succeeded with this exact input shape."""
        fingerprints = self.page(page_path).setdefault("input_fingerprints", {})
        if isinstance(fingerprints, dict):
            fingerprints[key] = fingerprint

    def mark_page_attempted(self, page_path: str) -> None:
        """Record that this page went through gated_write today (any verdict).
        Used by corpus passes to checkpoint per-page so re-runs skip already-
        processed pages."""
        self.page(page_path)["last_attempted"] = _now()

    def page_attempted_today(self, page_path: str) -> bool:
        """True if this page was already processed today (any gated_write verdict)."""
        from datetime import date
        ts = self.page(page_path).get("last_attempted", "")
        return bool(ts and ts[:10] == date.today().isoformat())

    def add_flag(self, page_path: str, flag: str) -> None:
        flags = self.page(page_path).setdefault("flags", [])
        if flag not in flags:
            flags.append(flag)

    def clear_flags(self, page_path: str, prefix: str | None = None) -> None:
        rec = self.page(page_path)
        if prefix is None:
            rec["flags"] = []
        else:
            rec["flags"] = [f for f in rec.get("flags", []) if not f.startswith(prefix)]

    def staleness_days(self, page_path: str) -> float:
        ts = self.page(page_path).get("last_maintained")
        if not ts:
            return 365.0  # never maintained → very stale
        try:
            then = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S")
            return max(0.0, (datetime.now() - then).total_seconds() / 86400.0)
        except Exception:
            return 365.0

    # -- runs (spend telemetry) ------------------------------------------------
    def record_run(self, summary: dict) -> None:
        """Append one compile/walk run's spend summary (mode, usd, tokens, units
        of work). Powers the empirical $/doc and $/page projections. Keeps the
        last 60 runs."""
        runs = self.data.setdefault("runs", [])
        runs.append({**summary, "ts": _now()})
        del runs[:-60]

    def recent_runs(self, mode: str, n: int = 10) -> list[dict]:
        return [r for r in self.data.get("runs", []) if r.get("mode") == mode][-n:]

    # -- synthesis ------------------------------------------------------------
    def neighborhood_visited(self, slug: str) -> str | None:
        return self.data["synthesis"]["neighborhoods_visited"].get(slug)

    def mark_neighborhood(self, slug: str) -> None:
        self.data["synthesis"]["neighborhoods_visited"][slug] = _now()

    def claim_seen(self, claim_hash: str) -> bool:
        return claim_hash in self.data["synthesis"]["claim_hashes"]

    def add_claim(self, claim_hash: str) -> None:
        if claim_hash not in self.data["synthesis"]["claim_hashes"]:
            self.data["synthesis"]["claim_hashes"].append(claim_hash)


def claim_hash(slug: str, thesis: str) -> str:
    """Stable hash for a synthesis claim — slug + normalized thesis sentence."""
    norm = " ".join((thesis or "").lower().split())
    return sha256_text(f"{slug}|{norm}")[:16]


# ---------------------------------------------------------------------------
# Pending-escalation helpers
# ---------------------------------------------------------------------------

def pending_accept(page_rel: str, kb_root: "Path") -> bool:
    """Accept a pending escalation: swap state/pending/<rel> → wiki/<rel>.
    Clears the judge_escalated flag from the ledger.
    Returns True on success, False if no pending version exists."""
    from pathlib import Path
    pending = Path(kb_root) / "state" / "pending" / page_rel
    target  = Path(kb_root) / page_rel
    if not pending.exists():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    pending.rename(target)
    # Clear flag from ledger
    ledger = Ledger.load(Path(kb_root) / "state" / "compile-ledger.json")
    ledger.clear_flags(page_rel, prefix="judge_escalated")
    ledger.mark_page_maintained(page_rel)
    ledger.save()
    try:
        import wiki_warnings
    except ImportError:
        from scripts import wiki_warnings  # type: ignore
    wiki_warnings.resolve_judge_escalation(
        page_rel, resolution="accepted by review", kb_root=Path(kb_root))
    return True


def pending_reject(page_rel: str, kb_root: "Path") -> bool:
    """Reject a pending escalation: delete the pending version, clear flag.
    Returns True on success, False if no pending version exists."""
    from pathlib import Path
    pending = Path(kb_root) / "state" / "pending" / page_rel
    if not pending.exists():
        return False
    pending.unlink()
    ledger = Ledger.load(Path(kb_root) / "state" / "compile-ledger.json")
    ledger.clear_flags(page_rel, prefix="judge_escalated")
    ledger.save()
    try:
        import wiki_warnings
    except ImportError:
        from scripts import wiki_warnings  # type: ignore
    wiki_warnings.resolve_judge_escalation(
        page_rel, resolution="rejected by review", kb_root=Path(kb_root))
    return True


def list_pending(kb_root: "Path") -> list:
    """Return list of (page_rel, pending_path) for all pending escalations."""
    from pathlib import Path
    pending_dir = Path(kb_root) / "state" / "pending"
    if not pending_dir.exists():
        return []
    return [
        (str(p.relative_to(pending_dir)), p)
        for p in sorted(pending_dir.rglob("*.md"))
    ]
