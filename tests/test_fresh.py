import importlib.util
import json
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

spec = importlib.util.spec_from_file_location("fresh", SCRIPT_DIR / "fresh.py")
fresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fresh)


def dashboard_html(bonds, lookup):
    payload = {
        "props": {
            "pageProps": {
                "cachedBonds": bonds,
                "cachedStablebondsLookup": {"stablebonds": lookup},
            }
        }
    }
    return (
        '<script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(payload)
        + "</script>"
    )


class FreshTests(unittest.TestCase):
    def test_parse_dashboard_yields_skips_mex_and_extracts_tvl(self):
        html = dashboard_html(
            [
                {
                    "mint": {"symbol": "CETES", "address": "mint-1"},
                    "currency": "mxn",
                    "currentIssuance": {"interestRateBps": 558},
                },
                {
                    "mint": {"symbol": "MEX", "address": "mint-ignored"},
                    "currency": "mxn",
                    "currentIssuance": {"interestRateBps": 100},
                },
            ],
            {"mint-1": {"netValueDecimal": "12345.67"}},
        )

        parsed = fresh.parse_dashboard_yields(html)

        self.assertEqual(
            parsed,
            {"CETES": {"apy": "5.58%", "currency": "MXN", "tvl": 12345}},
        )

    def test_update_volatile_body_updates_apy_tvl_and_verified_date(self):
        body = """# Volatile Knowledge

| Product | Currency | APY | TVL | Last Verified |
|---------|----------|-----|-----|---------------|
| CETES | MXN | 5.60% | — | 2026-06-10 |
"""

        updated = fresh.update_volatile_body(
            body,
            {"CETES": {"apy": "5.58%", "currency": "MXN", "tvl": 271624871}},
            "2026-06-18",
        )

        self.assertIn("| CETES | MXN | 5.58% | 271,624,871 | 2026-06-18 |", updated)

    def test_dry_run_does_not_write_volatile_or_status_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            volatile = root / "shared" / "volatile.md"
            volatile.parent.mkdir(parents=True)
            volatile.write_text(
                "---\n"
                + yaml.dump(
                    {
                        "source": "authored",
                        "source_ref": "old",
                        "source_date": "2026-06-10",
                        "schema_version": 1,
                        "entries": {
                            "stablebond_yields": {
                                "last_updated": "2026-06-01T00:00:00Z",
                                "expires_after": "7d",
                                "refresh_method": "scraper",
                                "refresh_source": "https://app.etherfuse.com/dashboard",
                            },
                            "banxico_rate": {
                                "last_updated": "2026-02-24T00:00:00Z",
                                "expires_after": "45d",
                                "refresh_method": "manual",
                                "refresh_source": "https://www.banxico.org.mx",
                            },
                        },
                    },
                    sort_keys=False,
                )
                + "---\n"
                + "# Volatile Knowledge\n\n"
                + "| Product | Currency | APY | TVL | Last Verified |\n"
                + "|---------|----------|-----|-----|---------------|\n"
                + "| CETES | MXN | 5.60% | — | 2026-06-10 |\n",
                encoding="utf-8",
            )
            before = volatile.read_text(encoding="utf-8")

            old_root = fresh.KB_ROOT
            old_volatile = fresh.VOLATILE_FILE
            old_log = fresh.FRESH_LOG
            fresh.KB_ROOT = root
            fresh.VOLATILE_FILE = volatile
            fresh.FRESH_LOG = root / "shared" / "volatile-refresh.log"
            try:
                with (
                    mock.patch.object(
                        fresh,
                        "scrape_dashboard_yields",
                        return_value=(
                            {"CETES": {"apy": "5.58%", "currency": "MXN", "tvl": 10}},
                            "<html>snapshot</html>",
                        ),
                    ),
                    mock.patch.object(
                        fresh,
                        "deposit_raw",
                        side_effect=[
                            root / "shared" / "research" / "raw" / "2026-06-18-fresh-stablebond-yields.md",
                            root / "shared" / "research" / "raw" / "2026-06-18-fresh-dashboard-html.md",
                        ],
                    ),
                    mock.patch.object(
                        fresh,
                        "deposit_brief",
                        return_value=root / "shared" / "research" / "fresh-volatile-market-data.md",
                    ),
                    mock.patch.object(fresh, "_log_event"),
                ):
                    self.assertEqual(fresh.run(force=True, dry_run=True), 0)
            finally:
                fresh.KB_ROOT = old_root
                fresh.VOLATILE_FILE = old_volatile
                fresh.FRESH_LOG = old_log

            self.assertEqual(volatile.read_text(encoding="utf-8"), before)
            self.assertFalse((root / "shared" / "volatile-refresh.log").exists())


if __name__ == "__main__":
    unittest.main()
