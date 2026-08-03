#!/usr/bin/env python3
"""Fresh — volatile market-data research engine.

Fresh is a standing research task: fetch current volatile market facts, deposit
raw source snapshots + a current-state brief, and render shared/volatile.md as a
compatibility view for existing wiki citations.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

KB_ROOT = Path(__file__).resolve().parent.parent
VOLATILE_FILE = KB_ROOT / "shared" / "volatile.md"
FRESH_LOG = KB_ROOT / "shared" / "volatile-refresh.log"
ENGINE = "fresh"
CURRENT_BRIEF = "shared/research/fresh-volatile-market-data.md"

sys.path.insert(0, str(KB_ROOT))
from lib.deposit import DepositError, deposit_brief, deposit_raw  # noqa: E402
from lib.research_log import append_event  # noqa: E402


def parse_duration(value: str) -> dt.timedelta:
    match = re.match(r"(\d+)([dhm])", value or "")
    if not match:
        return dt.timedelta(days=7)
    amount, unit = int(match.group(1)), match.group(2)
    if unit == "h":
        return dt.timedelta(hours=amount)
    if unit == "m":
        return dt.timedelta(minutes=amount)
    return dt.timedelta(days=amount)


def load_volatile() -> tuple[dict, str]:
    if not VOLATILE_FILE.exists():
        return {}, ""
    content = VOLATILE_FILE.read_text(encoding="utf-8")
    if not content.startswith("---"):
        return {}, content
    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}, content
    import yaml

    return yaml.safe_load(parts[1]) or {}, parts[2]


def save_volatile(frontmatter: dict, body: str, dry_run: bool) -> None:
    if dry_run:
        return
    import yaml

    fm_text = yaml.dump(
        frontmatter,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    )
    VOLATILE_FILE.write_text(f"---\n{fm_text}---{body}", encoding="utf-8")


def is_stale(entry: dict, now: dt.datetime | None = None) -> bool:
    last = entry.get("last_updated", "")
    if not last:
        return True
    try:
        updated = dt.datetime.fromisoformat(str(last).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return True
    now = now or dt.datetime.now(dt.timezone.utc)
    return now - updated > parse_duration(entry.get("expires_after", "7d"))


def parse_dashboard_yields(html: str) -> dict[str, dict]:
    match = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        html,
        flags=re.DOTALL,
    )
    if not match:
        raise ValueError("Could not find __NEXT_DATA__ in dashboard HTML")

    data = json.loads(match.group(1))
    bonds = data["props"]["pageProps"]["cachedBonds"]
    lookup = data["props"]["pageProps"]["cachedStablebondsLookup"]["stablebonds"]

    yields: dict[str, dict] = {}
    for bond in bonds:
        symbol = bond["mint"]["symbol"]
        if symbol == "MEX":
            continue
        issuance = bond.get("currentIssuance", {})
        interest_bps = issuance.get("interestRateBps", 0)
        currency = bond.get("currency", "").upper()
        mint_addr = bond["mint"]["address"]
        tvl = float(lookup.get(mint_addr, {}).get("netValueDecimal", 0))
        yields[symbol] = {
            "apy": f"{interest_bps / 100:.2f}%",
            "currency": currency,
            "tvl": int(tvl),
        }
    return yields


def scrape_dashboard_yields() -> tuple[dict[str, dict], str]:
    import requests

    url = "https://app.etherfuse.com/dashboard"
    resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    resp.raise_for_status()
    return parse_dashboard_yields(resp.text), resp.text


def _extract_table_values(body: str) -> dict[str, dict]:
    values: dict[str, dict] = {}
    row_re = re.compile(
        r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|$",
        flags=re.MULTILINE,
    )
    for product, currency, apy, tvl, verified in row_re.findall(body):
        product = product.strip()
        if product in {"Product", "---------"}:
            continue
        values[product] = {
            "currency": currency.strip(),
            "apy": apy.strip(),
            "tvl": tvl.strip(),
            "verified": verified.strip(),
        }
    return values


def update_volatile_body(body: str, yields: dict[str, dict], verified_on: str) -> str:
    for symbol, data in yields.items():
        pattern = re.compile(
            rf"^\|\s*{re.escape(symbol)}\s*\|\s*{re.escape(data['currency'])}\s*\|[^|]*\|[^|]*\|[^|]*\|$",
            flags=re.MULTILINE,
        )
        replacement = (
            f"| {symbol} | {data['currency']} | {data['apy']} | "
            f"{data['tvl']:,} | {verified_on} |"
        )
        body = pattern.sub(replacement, body)
    return body


def _stablebond_snapshot_markdown(yields: dict[str, dict], source_ref: str) -> str:
    lines = [
        "# Fresh raw snapshot — Stablebond yields",
        "",
        f"Source: {source_ref}",
        f"Fetched at: {dt.datetime.now(dt.timezone.utc).isoformat()}",
        "",
        "| Product | Currency | APY | TVL |",
        "|---|---:|---:|---:|",
    ]
    for symbol in sorted(yields):
        item = yields[symbol]
        lines.append(
            f"| {symbol} | {item['currency']} | {item['apy']} | {item['tvl']:,} |"
        )
    return "\n".join(lines) + "\n"


def _stablebond_table(yields: dict[str, dict]) -> list[str]:
    lines = ["| Product | Currency | APY | TVL |", "|---|---:|---:|---:|"]
    for symbol in sorted(yields):
        item = yields[symbol]
        lines.append(
            f"| {symbol} | {item['currency']} | {item['apy']} | {item['tvl']:,} |"
        )
    return lines


def _format_changes(before: dict[str, dict], yields: dict[str, dict]) -> list[str]:
    changes = []
    for symbol in sorted(yields):
        old = before.get(symbol, {})
        item = yields[symbol]
        old_apy, old_tvl = old.get("apy", "?"), old.get("tvl", "?")
        if old_apy != item["apy"] or old_tvl != f"{item['tvl']:,}":
            changes.append(
                f"| {symbol} | {old_apy} / {old_tvl} | "
                f"{item['apy']} / {item['tvl']:,} |"
            )
    return changes


def _build_brief(
    yields: dict[str, dict],
    changes: list[str],
    stale_manual: list[dict],
    today: str,
) -> str:
    lines = [
        "# Fresh volatile market data",
        "",
        "## Current Stablebond Values",
        "",
        *_stablebond_table(yields),
        "",
        "## Changes This Run",
        "",
    ]
    if changes:
        lines += ["| Product | Previous APY / TVL | Current APY / TVL |", "|---|---:|---:|", *changes]
    else:
        lines.append("No Stablebond APY or TVL changes were detected.")

    lines += ["", "## Stale Or Manual Items", ""]
    if stale_manual:
        lines += ["| Entry | Last updated | Source |", "|---|---:|---|"]
        for item in stale_manual:
            lines.append(
                f"| {item['key']} | {item.get('last_updated', '?')} | "
                f"{item.get('refresh_source', '?')} |"
            )
    else:
        lines.append("No stale manual items were detected.")

    lines += [
        "",
        "## Compatibility Output",
        "",
        f"`shared/volatile.md` was rendered from this fresh run on {today}.",
    ]
    return "\n".join(lines) + "\n"


def _log_event(event: str, **fields) -> None:
    try:
        append_event(ENGINE, event, fields)
    except Exception as exc:
        print(f"research log failed: {exc}", file=sys.stderr)


def run(force: bool = False, dry_run: bool = False) -> int:
    now_utc = dt.datetime.now(dt.timezone.utc)
    today = dt.date.today().isoformat()
    frontmatter, body = load_volatile()
    entries = frontmatter.get("entries", {})
    log_lines = [f"kb fresh — {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"]
    sources = []
    related = []
    stale_manual = []
    stablebond_yields: dict[str, dict] = {}
    changes: list[str] = []
    fetched_any = False

    if not dry_run:
        _log_event("run_start", force=force, dry_run=dry_run)

    for key, entry in entries.items():
        method = entry.get("refresh_method", "manual")
        stale = is_stale(entry, now_utc)
        if not stale and not force:
            log_lines.append(f"  {key}: fresh (expires {entry.get('expires_after', '?')})")
            continue

        if method == "manual":
            if stale:
                stale_manual.append({"key": key, **entry})
                log_lines.append(
                    f"  {key}: STALE (manual refresh needed — {entry.get('refresh_source', '?')})"
                )
            continue

        if method == "scraper" and key == "stablebond_yields":
            try:
                log_lines.append("  stablebond_yields: refreshing from dashboard...")
                before = _extract_table_values(body)
                stablebond_yields, dashboard_html = scrape_dashboard_yields()
                fetched_any = True
                raw_path = deposit_raw(
                    _stablebond_snapshot_markdown(
                        stablebond_yields,
                        "https://app.etherfuse.com/dashboard",
                    ),
                    engine=ENGINE,
                    source="web",
                    source_ref="https://app.etherfuse.com/dashboard",
                    slug="fresh-stablebond-yields",
                    trust="authoritative",
                    title="Fresh Stablebond yield snapshot",
                    date=today,
                    dry_run=dry_run,
                )
                related.append(str(raw_path.relative_to(KB_ROOT)))
                sources.append({
                    "label": "Etherfuse dashboard",
                    "ref": str(raw_path.relative_to(KB_ROOT)),
                })
                dashboard_raw = deposit_raw(
                    dashboard_html[:200000],
                    engine=ENGINE,
                    source="web",
                    source_ref="https://app.etherfuse.com/dashboard#__NEXT_DATA__",
                    slug="fresh-dashboard-html",
                    trust="reported",
                    title="Fresh dashboard HTML snapshot",
                    date=today,
                    dry_run=dry_run,
                )
                related.append(str(dashboard_raw.relative_to(KB_ROOT)))

                entry["last_updated"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                body = update_volatile_body(body, stablebond_yields, today)
                changes = _format_changes(before, stablebond_yields)
                if changes:
                    for change in changes:
                        product, previous, current = [
                            part.strip() for part in change.strip("|").split("|")
                        ]
                        log_lines.append(f"    {product}: {previous} -> {current}")
                else:
                    log_lines.append("    No yield changes detected")
            except Exception as exc:
                log_lines.append(f"    ERROR: {exc}")
                if not dry_run:
                    _log_event("source_error", source=key, error=str(exc))
                continue

    if stale_manual:
        for item in stale_manual:
            sources.append({
                "label": f"Manual source pending: {item['key']}",
                "ref": item.get("refresh_source", "manual-refresh-needed"),
            })

    brief_path = None
    if fetched_any:
        try:
            brief_path = deposit_brief(
                _build_brief(stablebond_yields, changes, stale_manual, today),
                engine=ENGINE,
                slug="fresh-volatile-market-data",
                title="Fresh volatile market data",
                sources=sources,
                related=related,
                trust="authoritative",
                audience="internal",
                triggered_by="kb fresh",
                date=today,
                dry_run=dry_run,
            )
            log_lines.append(f"  brief: {brief_path.relative_to(KB_ROOT)}")
        except DepositError as exc:
            print(str(exc), file=sys.stderr)
            if not dry_run:
                _log_event("deposit_error", error=str(exc))
            return 1

        frontmatter["source"] = "authored"
        frontmatter["source_ref"] = f"Fresh research engine — {CURRENT_BRIEF}"
        frontmatter["source_date"] = today
        frontmatter["source_trust"] = "authoritative"
        frontmatter["produced_by"] = ENGINE
        frontmatter["generated_from"] = CURRENT_BRIEF
        frontmatter["schema_version"] = frontmatter.get("schema_version", 1)
        save_volatile(frontmatter, body, dry_run)

    log_text = "\n".join(log_lines) + "\n"
    if not dry_run:
        FRESH_LOG.write_text(
            "\n".join([
                log_lines[0],
                f"  fetched_external_sources: {int(fetched_any)}",
                f"  stale_manual_items: {len(stale_manual)}",
                f"  brief: {brief_path.relative_to(KB_ROOT) if brief_path else 'not-written'}",
                "  details: see deposited fresh research artifact",
                "",
            ]),
            encoding="utf-8",
        )

    print(log_text)
    if not dry_run:
        _log_event(
            "run_complete",
            dry_run=dry_run,
            fetched_external_sources=int(fetched_any),
            stale_manual_items=len(stale_manual),
            changes=len(changes),
            brief=str(brief_path.relative_to(KB_ROOT)) if brief_path else None,
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Fresh volatile-data research engine")
    parser.add_argument("--auto", action="store_true", help="Cron mode; no prompts")
    parser.add_argument("--force", action="store_true", help="Refresh even when sources are not stale")
    parser.add_argument("--dry-run", action="store_true", help="Do not write deposits or rendered files")
    args = parser.parse_args()
    return run(force=args.force, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
