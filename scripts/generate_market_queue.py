#!/usr/bin/env python3
"""Generate research queue items for global market research.

Produces YAML queue items for every sovereign nation, sorted by GDP (descending).
Existing wiki pages get gap-fill questions; new countries get full profiles.

Usage:
    python3 scripts/generate_market_queue.py                    # Preview
    python3 scripts/generate_market_queue.py --write            # Write to shared/research/queue.yaml
    python3 scripts/generate_market_queue.py --write --append   # Append to existing queue
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import yaml

KB_ROOT = Path(__file__).resolve().parent.parent
WIKI_MARKETS = KB_ROOT / "wiki" / "markets"
QUEUE_FILE = KB_ROOT / "shared" / "research" / "queue.yaml"

# ---------------------------------------------------------------------------
# Countries sorted by GDP (nominal, approximate 2025 USD billions)
# Source: IMF World Economic Outlook estimates
# ---------------------------------------------------------------------------
COUNTRIES = [
    # (country_name, iso2, currency, gdp_billions_usd)
    ("United States", "US", "USD", 28800),
    ("China", "CN", "CNY", 19500),
    ("Germany", "DE", "EUR", 4700),
    ("Japan", "JP", "JPY", 4400),
    ("India", "IN", "INR", 4300),
    ("United Kingdom", "GB", "GBP", 3700),
    ("France", "FR", "EUR", 3200),
    ("Italy", "IT", "EUR", 2400),
    ("Brazil", "BR", "BRL", 2300),
    ("Canada", "CA", "CAD", 2200),
    ("Russia", "RU", "RUB", 2100),
    ("South Korea", "KR", "KRW", 1900),
    ("Mexico", "MX", "MXN", 1800),
    ("Australia", "AU", "AUD", 1800),
    ("Spain", "ES", "EUR", 1700),
    ("Indonesia", "ID", "IDR", 1500),
    ("Netherlands", "NL", "EUR", 1200),
    ("Turkey", "TR", "TRY", 1100),
    ("Saudi Arabia", "SA", "SAR", 1100),
    ("Switzerland", "CH", "CHF", 900),
    ("Poland", "PL", "PLN", 850),
    ("Taiwan", "TW", "TWD", 800),
    ("Argentina", "AR", "ARS", 750),
    ("Belgium", "BE", "EUR", 650),
    ("Sweden", "SE", "SEK", 620),
    ("Ireland", "IE", "EUR", 600),
    ("Norway", "NO", "NOK", 580),
    ("Israel", "IL", "ILS", 560),
    ("Austria", "AT", "EUR", 530),
    ("Thailand", "TH", "THB", 520),
    ("Singapore", "SG", "SGD", 510),
    ("UAE", "AE", "AED", 500),
    ("Philippines", "PH", "PHP", 480),
    ("Nigeria", "NG", "NGN", 470),
    ("Malaysia", "MY", "MYR", 450),
    ("Egypt", "EG", "EGP", 400),
    ("Vietnam", "VN", "VND", 400),
    ("Denmark", "DK", "DKK", 400),
    ("Bangladesh", "BD", "BDT", 380),
    ("South Africa", "ZA", "ZAR", 370),
    ("Hong Kong", "HK", "HKD", 370),
    ("Colombia", "CO", "COP", 350),
    ("Romania", "RO", "RON", 340),
    ("Czechia", "CZ", "CZK", 330),
    ("Chile", "CL", "CLP", 320),
    ("Finland", "FI", "EUR", 310),
    ("Portugal", "PT", "EUR", 300),
    ("Pakistan", "PK", "PKR", 300),
    ("Peru", "PE", "PEN", 280),
    ("Greece", "GR", "EUR", 250),
    ("Kazakhstan", "KZ", "KZT", 250),
    ("New Zealand", "NZ", "NZD", 240),
    ("Iraq", "IQ", "IQD", 220),
    ("Hungary", "HU", "HUF", 210),
    ("Qatar", "QA", "QAR", 200),
    ("Algeria", "DZ", "DZD", 190),
    ("Kuwait", "KW", "KWD", 180),
    ("Ethiopia", "ET", "ETB", 170),
    ("Ukraine", "UA", "UAH", 160),
    ("Morocco", "MA", "MAD", 150),
    ("Ecuador", "EC", "USD", 120),
    ("Dominican Republic", "DO", "DOP", 120),
    ("Kenya", "KE", "KES", 110),
    ("Guatemala", "GT", "GTQ", 100),
    ("Oman", "OM", "OMR", 100),
    ("Bulgaria", "BG", "BGN", 100),
    ("Uzbekistan", "UZ", "UZS", 90),
    ("Luxembourg", "LU", "EUR", 90),
    ("Croatia", "HR", "EUR", 85),
    ("Costa Rica", "CR", "CRC", 80),
    ("Tanzania", "TZ", "TZS", 80),
    ("Ghana", "GH", "GHS", 75),
    ("Panama", "PA", "USD", 75),
    ("Slovakia", "SK", "EUR", 75),
    ("Uruguay", "UY", "UYU", 72),
    ("Sri Lanka", "LK", "LKR", 70),
    ("Lithuania", "LT", "EUR", 70),
    ("Serbia", "RS", "RSD", 68),
    ("Bahrain", "BH", "BHD", 65),
    ("Slovenia", "SI", "EUR", 65),
    ("Azerbaijan", "AZ", "AZN", 60),
    ("Ivory Coast", "CI", "XOF", 60),
    ("Myanmar", "MM", "MMK", 58),
    ("Jordan", "JO", "JOD", 55),
    ("Cameroon", "CM", "XAF", 50),
    ("Bolivia", "BO", "BOB", 48),
    ("Tunisia", "TN", "TND", 48),
    ("Paraguay", "PY", "PYG", 45),
    ("Latvia", "LV", "EUR", 45),
    ("Uganda", "UG", "UGX", 45),
    ("Senegal", "SN", "XOF", 40),
    ("Estonia", "EE", "EUR", 40),
    ("Cambodia", "KH", "KHR", 38),
    ("El Salvador", "SV", "USD", 35),
    ("Honduras", "HN", "HNL", 34),
    ("Nepal", "NP", "NPR", 33),
    ("Zambia", "ZM", "ZMW", 32),
    ("Iceland", "IS", "ISK", 30),
    ("Trinidad and Tobago", "TT", "TTD", 30),
    ("Zimbabwe", "ZW", "ZWL", 28),
    ("Angola", "AO", "AOA", 28),
    ("Georgia", "GE", "GEL", 27),
    ("DRC", "CD", "CDF", 27),
    ("Jamaica", "JM", "JMD", 25),
    ("Mozambique", "MZ", "MZN", 23),
    ("Bosnia and Herzegovina", "BA", "BAM", 23),
    ("Botswana", "BW", "BWP", 22),
    ("Albania", "AL", "ALL", 22),
    ("Mongolia", "MN", "MNT", 20),
    ("Rwanda", "RW", "RWF", 18),
    ("Armenia", "AM", "AMD", 18),
    ("Brunei", "BN", "BND", 17),
    ("North Macedonia", "MK", "MKD", 17),
    ("Bahamas", "BS", "BSD", 16),
    ("Laos", "LA", "LAK", 16),
    ("Namibia", "NA", "NAD", 14),
    ("Moldova", "MD", "MDL", 14),
    ("Madagascar", "MG", "MGA", 14),
    ("Malta", "MT", "EUR", 14),
    ("Mauritius", "MU", "MUR", 13),
    ("Kosovo", "XK", "EUR", 12),
    ("Niger", "NE", "XOF", 12),
    ("Benin", "BJ", "XOF", 12),
    ("Mongolia", "MN", "MNT", 12),  # dedup below
    ("Tajikistan", "TJ", "TJS", 12),
    ("Kyrgyzstan", "KG", "KGS", 11),
    ("Maldives", "MV", "MVR", 7),
    ("Montenegro", "ME", "EUR", 7),
    ("Fiji", "FJ", "FJD", 6),
    ("Barbados", "BB", "BBD", 6),
    ("Papua New Guinea", "PG", "PGK", 6),
    ("Bhutan", "BT", "BTN", 3),
    ("Turkmenistan", "TM", "TMT", 60),
    ("Lebanon", "LB", "LBP", 20),
    ("Venezuela", "VE", "VES", 80),
    ("Iran", "IR", "IRR", 400),
    ("Syria", "SY", "SYP", 10),
    ("North Korea", "KP", "KPW", 18),
    ("Yemen", "YE", "YER", 20),
    ("Afghanistan", "AF", "AFN", 15),
    ("Belarus", "BY", "BYN", 65),
    ("Cuba", "CU", "CUP", 55),
    ("Macau", "MO", "MOP", 40),
]

# Deduplicate by country name (keep first occurrence)
_seen = set()
_deduped = []
for c in COUNTRIES:
    if c[0] not in _seen:
        _seen.add(c[0])
        _deduped.append(c)
COUNTRIES = sorted(_deduped, key=lambda x: x[3], reverse=True)


# ---------------------------------------------------------------------------
# Detect existing wiki pages
# ---------------------------------------------------------------------------
# Map from wiki market field values to country names used in COUNTRIES list
_MARKET_ALIASES = {
    "UK": "United Kingdom",
    "US": "United States",
    "European Union": "_EU_",  # handled separately below
    "Emerging Markets": "_SKIP_",
    "Latin America": "_SKIP_",
}

# Countries covered by the EU / EUROB page
_EU_COUNTRIES = {
    "Austria", "Belgium", "Finland", "France", "Germany",
    "Italy", "Spain", "Poland",  # Poland is in EUROB
}


def get_existing_markets() -> set[str]:
    """Return set of country names that have existing wiki market pages."""
    existing = set()
    if not WIKI_MARKETS.exists():
        return existing
    for f in WIKI_MARKETS.iterdir():
        if not f.suffix == ".md":
            continue
        text = f.read_text(errors="replace")
        for line in text.splitlines():
            if line.startswith("market:"):
                market = line.split(":", 1)[1].strip().strip('"').strip("'")
                alias = _MARKET_ALIASES.get(market, market)
                if alias == "_EU_":
                    existing.update(_EU_COUNTRIES)
                elif alias != "_SKIP_":
                    existing.add(alias)
                break
    return existing


# ---------------------------------------------------------------------------
# Research question templates
# ---------------------------------------------------------------------------

FULL_RESEARCH_QUESTION = """\
Comprehensive country market profile for {country} — go deep on every section:

(1) SOVEREIGN DEBT MARKET: Total government bond market size (USD + local currency), \
government debt-to-GDP ratio, key bond instruments with LOCAL NAMES (T-bills, notes, bonds — \
what are they actually called in {country}?), typical tenors, auction mechanism and frequency, \
primary dealer system, retail investor access (what % of population holds government bonds?), \
foreign investor participation rules, historical yield range (5-year), current central bank \
policy rate, credit rating (Moody's/S&P/Fitch).

(2) INSTITUTIONAL LANDSCAPE — THE KEY PLAYERS: \
Top 5 commercial banks by assets (names, approximate assets, any crypto/blockchain initiatives). \
Top brokerages and securities firms. Central securities depository (CSD) — name and structure. \
Banks with digital asset or blockchain divisions. International banks with significant local \
presence (Standard Chartered, HSBC, Citi, JPMorgan, etc.). Name specific people where findable \
(CEO, head of digital/innovation).

(3) TREASURY & GOVERNMENT: Ministry of Finance / Treasury — who issues bonds? Name the minister. \
Central bank — full name, current governor, monetary policy stance. Bond auction mechanism — \
who are the primary dealers? Can foreign entities participate? Sovereign wealth fund (if any — \
name, AUM, mandate).

(4) REGULATORY BODIES: Securities/capital markets regulator (equivalent of SEC/CNBV/FSC) — \
name, chair/commissioner. Central bank regulatory role for digital assets. Financial intelligence \
unit (AML/KYC authority). Fintech sandbox or innovation office (does one exist? who runs it?). \
Key regulatory figures by name and role. Any recent digital asset / tokenization legislation?

(5) POLITICAL LANDSCAPE: Head of state + finance minister (names). Key political figures \
championing fintech, digital assets, or financial innovation. Political stability assessment \
(brief). Bilateral relationships with Mexico, Brazil, Korea, Kazakhstan (Etherfuse's existing markets).

(6) DISTRIBUTION PARTNERS: Top fintechs and neobanks (local equivalents of Revolut/Nubank — \
names, user bases). Top crypto exchanges operating in the country. Major payment processors / PSPs. \
Remittance operators (for corridor markets). Mobile money operators (especially Africa/SE Asia).

(7) CRYPTO & DIGITAL ASSET CULTURE: Crypto adoption rate (Chainalysis Global Crypto Adoption \
Index ranking if available). Top local crypto exchanges. P2P trading volume estimates. DeFi TVL \
attributed to the country. Stablecoin usage patterns (mostly USD? any local currency stablecoins?). \
Government stance on crypto (banned/restricted/regulated/embraced). CBDC status \
(not exploring/research/pilot/live — name the project if it exists).

(8) INDEPENDENCE & SOVEREIGNTY FIGURES: Key historical independence or sovereignty figures \
(founding fathers, liberation leaders, national heroes). Figures associated with financial \
sovereignty or economic independence. Cultural significance of financial self-determination in \
the country. How these figures connect to a narrative of financial freedom and accessible \
government yield for citizens.

(9) TOKEN NAMING: What is the local name for government T-bills/short-term bonds? Following \
Etherfuse's naming convention (CETES=Mexico T-bills, KTB=Korea Treasury Bonds, GILTS=UK, \
MEKKAM=Kazakhstan T-bills, TESOURO=Brazil), propose 2-3 token name candidates based on the \
local instrument name or abbreviation. Note any cultural/linguistic considerations.

(10) MARKET POTENTIAL: Population + median age. GDP + GDP per capita (USD). Financial inclusion \
rate (% of adults with bank account). Top remittance corridors (inbound + outbound volumes). \
National savings rate. Current bank deposit interest rates vs. sovereign bond yields — what's \
the spread? Conservative TAM estimate for tokenized sovereign debt access.

(11) COMPETITIVE INTELLIGENCE: Who else is tokenizing bonds or RWAs in this market? Any local \
stablecoin projects (local currency denomination)? International competitors with local presence \
(Ondo, Backed, OpenEden, etc.)? CBDC builders and their approach.
"""

GAP_FILL_QUESTION = """\
Gap-fill research for {country}'s existing Etherfuse market page — add these MISSING sections \
with deep detail:

(1) INDEPENDENCE & SOVEREIGNTY FIGURES: Key historical independence or sovereignty figures. \
National heroes associated with financial sovereignty or economic self-determination. Cultural \
significance of financial freedom in {country}. Recommended figurehead for token \
branding/storytelling — someone whose legacy aligns with "making government yield accessible \
to every citizen."

(2) CRYPTO & DIGITAL ASSET CULTURE: Crypto adoption rate (Chainalysis ranking if available). \
Top local exchanges. P2P volume. DeFi activity. Government stance. CBDC status. Stablecoin \
usage patterns. Notable crypto communities or events in {country}.

(3) INSTITUTIONAL LANDSCAPE (verify + expand): Top 5 banks by assets with any crypto/blockchain \
initiatives noted. Securities firms / brokerages. CSD name and structure. International banks \
with local presence. Fintech sandbox status. Key regulatory figures by name and role. Top \
fintechs/neobanks for potential distribution partnerships.

(4) TOKEN NAMING: If not already named, propose 2-3 token name candidates based on the local \
government bond instrument name, following Etherfuse convention (CETES, KTB, GILTS, MEKKAM, \
TESOURO). Note cultural/linguistic considerations.

(5) POLITICAL LANDSCAPE: Current head of state, finance minister. Political figures championing \
fintech/digital assets. Political stability assessment. Key bilateral relationships with \
Etherfuse's markets (Mexico, Brazil, Korea, Kazakhstan).
"""


def make_slug(country: str) -> str:
    return "market-research-" + country.lower().replace(" ", "-").replace(".", "")


def generate_queue() -> list[dict]:
    existing = get_existing_markets()
    items = []

    for country, iso2, currency, gdp in COUNTRIES:
        slug = make_slug(country)
        is_existing = country in existing

        if is_existing:
            question = GAP_FILL_QUESTION.format(country=country)
        else:
            question = FULL_RESEARCH_QUESTION.format(country=country)

        items.append({
            "question": question.strip(),
            "slug": slug,
            "sources": ["web", "ekb"],
            "for": "internal",
            "tier": "general",
            "requested_by": "ceo",
            "country": country,
            "iso2": iso2,
            "currency": currency,
            "gdp_billions_usd": gdp,
            "type": "gap-fill" if is_existing else "new-market",
        })

    return items


def main():
    parser = argparse.ArgumentParser(description="Generate market research queue")
    parser.add_argument("--write", action="store_true",
                        help="Write to shared/research/queue.yaml")
    parser.add_argument("--append", action="store_true",
                        help="Append to existing queue (vs. replace)")
    parser.add_argument("--preview", type=int, default=0, metavar="N",
                        help="Show first N items only")
    args = parser.parse_args()

    items = generate_queue()
    existing_count = sum(1 for i in items if i["type"] == "gap-fill")
    new_count = sum(1 for i in items if i["type"] == "new-market")

    print(f"Generated {len(items)} research tasks:")
    print(f"  Gap-fill existing: {existing_count}")
    print(f"  New markets: {new_count}")
    print(f"  At 1/night: ~{len(items)} nights (~{len(items) // 30} months)")
    print()

    if args.preview:
        for item in items[:args.preview]:
            print(f"  [{item['type']}] {item['country']} (GDP ${item['gdp_billions_usd']}B) → {item['slug']}")
        if len(items) > args.preview:
            print(f"  ... and {len(items) - args.preview} more")
        return

    if not args.write:
        print("Preview (first 20):")
        for item in items[:20]:
            print(f"  [{item['type']}] {item['country']} (GDP ${item['gdp_billions_usd']}B) → {item['slug']}")
        if len(items) > 20:
            print(f"  ... and {len(items) - 20} more")
        print(f"\nRun with --write to load into queue, or --preview N to see more.")
        return

    # Strip extra metadata fields that research.py doesn't need
    clean_items = []
    for item in items:
        clean_items.append({
            "question": item["question"],
            "slug": item["slug"],
            "sources": item["sources"],
            "for": item["for"],
            "tier": item["tier"],
            "requested_by": item["requested_by"],
        })

    if args.append and QUEUE_FILE.exists():
        data = yaml.safe_load(QUEUE_FILE.read_text()) or {}
        existing_queue = data.get("queue") or []
        existing_slugs = {i.get("slug") for i in existing_queue}
        new_items = [i for i in clean_items if i["slug"] not in existing_slugs]
        data["queue"] = existing_queue + new_items
        print(f"Appending {len(new_items)} new items ({len(existing_queue)} already queued)")
    else:
        data = {
            "queue": clean_items,
            "completed": [],
        }
        print(f"Writing {len(clean_items)} items (replacing any existing queue)")

    QUEUE_FILE.write_text(yaml.dump(data, default_flow_style=False,
                                      allow_unicode=True, width=120))
    print(f"Written to {QUEUE_FILE}")


if __name__ == "__main__":
    main()
