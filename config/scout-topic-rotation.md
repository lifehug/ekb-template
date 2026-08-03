# Scout Topic Rotation System

## Overview

The scout pipelines (X/Twitter and LinkedIn) use a shared topic rotation system to systematically cover all engagement opportunities while maintaining fast, reliable execution. Instead of running 10+ queries per scout (causing timeouts), we rotate through topics ensuring comprehensive coverage over time.

**Architecture:** 
- **2 Core topics** (always included): Brand + Products  
- **21 Rotating topics** (3 selected per run): RWA, Non-USD, Competitors, Partners, AI Finance, ESG, Regulatory, CBDCs, etc.
- **5 total queries per run** = fast execution
- **Full topic coverage** over ~7 runs (1.5-2 weeks)

## Implementation

**Files:**
- `/path/to/marketing/scout-topics.yaml` — Topic definitions and rotation config
- `/path/to/marketing/lib/topic_rotation.py` — Rotation logic
- `/path/to/marketing/scout-rotation-state.json` — Runtime state tracking

**Integration:**
- X Scout: `scout/run_scout.py` uses `TopicRotator("x")`
- LinkedIn Scout: `linkedin-scout/run_scout.py` uses `TopicRotator("linkedin")`

## Topic Categories

### Core Topics (Always Included)
- **brand**: Direct mentions of the company, its products, its handle, and its founders
- **products**: CETES, TESOROU, USTRY, GILTS, EUROB, KTB, MXNe

### Rotating Topics (3 per run)
- **rwa_ecosystem**: Tokenized treasuries, yield-bearing assets, tokenized bonds
- **non_usd**: Local currency crypto alternatives, non-USD stablecoins
- **competitors**: Ondo, Backed, OpenEden, similar RWA companies  
- **partners**: <named partners>, custodians, competitors' partners
- **chains**: Solana RWA, Monad DeFi, Base, Polygon, blockchain infrastructure
- **amplification**: Posts from @etherfuse needing engagement
- **stablecoins**: Stablecoin infrastructure, regulation, frameworks
- **institutional**: TradFi entering crypto, bank tokenization, compliance  
- **sovereign_debt**: Government bond markets, central bank initiatives
- **latam_fintech**: Latin America fintech, emerging markets, Mexico/Brazil focus
- **payments**: Cross-border payments, remittances, payment rails
- **defi_institutional**: Institutional DeFi adoption, regulated yield protocols
- **ai_finance**: AI in finance, fintech innovation, robo-advisors, machine learning
- **esg_impact**: ESG, impact investing, sustainable finance, SDGs
- **regulatory_developments**: Crypto regulation, digital asset frameworks, MiCA, SEC
- **cbdc**: Central Bank Digital Currencies, digital dollar, digital euro, sovereign digital currencies
- **macro_fx**: FX and currency markets, MXN/USD, BRL/USD, emerging market currencies
- **inflation_hedging**: Inflation data, CPI releases, real yields, TIPS, inflation protection
- **carbon_tokenization**: Carbon credits tokenization, climate finance, green bonds
- **supply_chain_finance**: Supply chain finance, trade finance tokenization, working capital

## Platform-Specific Queries

### X/Twitter Queries
- Shorter, Twitter-optimized syntax
- Uses @mentions, hashtags naturally
- Example: `"tokenized treasuries" OR "RWA yield" OR "tokenized bonds"`

### LinkedIn Queries  
- Professional language, company focus
- Appends "LinkedIn" to help focus search
- Example: `tokenized treasuries OR RWA institutional adoption OR digital bonds LinkedIn`

## Rotation Logic

**Selection Algorithm:**
1. Always include 2 core topics (brand, products)
2. Select 3 rotating topics, avoiding recently used ones
3. Apply platform-specific tweaks (append terms, length limits)
4. Track usage in state file for future rotation decisions

**Avoidance Rules:**
- Won't reuse rotating topics for 2+ runs
- Prefers topics not used recently
- Falls back to any topic if pool exhausted

**State Tracking:**
```json
{
  "last_used": {"rwa_ecosystem": "2026-02-25T17:01:00"},
  "run_history": [
    {
      "platform": "x",
      "timestamp": "2026-02-25T17:01:00", 
      "topics": ["core:brand", "core:products", "rotating:rwa_ecosystem"]
    }
  ]
}
```

## Performance Impact

**Before Rotation:**
- X Scout: 10 queries (worked but slow)
- LinkedIn Scout: 11 queries (timeouts, failed)

**After Rotation:**  
- Both scouts: 5 queries (fast, reliable)
- LinkedIn timeouts eliminated
- Systematic topic coverage maintained

## Management

**Monitor Status:**
```bash
cd /path/to/marketing
python3 scripts/scout-topics-status.py
```

**Add New Topics:**
1. Edit `scout-topics.yaml`
2. Add topic to `rotating_topics` section
3. Define queries for both `x_queries` and `linkedin_queries`
4. Both scouts automatically use new topics

**Remove Topics:**
1. Delete from `scout-topics.yaml`
2. Clean up any references in state file if needed

## Example Rotation Sequence

**X Scout over 3 days:**
1. Brand + Products + Stablecoins + Institutional + Payments
2. Brand + Products + RWA + Partners + LatAm Fintech
3. Brand + Products + Amplification + Sovereign Debt + Non-USD

**Coverage achieved:** All core areas + 9 rotating topics over 3 days (with 20 total rotating topics providing much broader coverage over time)

## Scheduling Integration

**Current Cron Jobs:**
- X Scout: Daily 7:45 AM (`scout/run_scout.py`)
- LinkedIn Scout: MWF 8:00 AM (`linkedin-scout/run_scout.py`)

Each run automatically rotates topics, ensuring systematic coverage while maintaining performance.

## Topic Expansion

**Recently Added (2026-02-25):**
- AI Finance (fintech innovation, robo-advisors, ML in banking)
- ESG Impact (sustainable finance, impact investing, SDGs)
- Regulatory Developments (MiCA, SEC frameworks, compliance)
- CBDCs (central bank digital currencies, digital dollar/euro)
- Macro/FX (currency markets, MXN/USD, emerging market currencies)
- Inflation Hedging (real yields, TIPS, inflation expectations)
- Carbon Tokenization (green bonds, climate finance, carbon credits)
- Supply Chain Finance (trade finance tokenization, working capital)

**Addition Process:**
1. Define clear search angles relevant to Etherfuse
2. Create platform-specific queries (X vs LinkedIn)
3. Test with `--topic` flag first to validate results
4. Add to `scout-topics.yaml` rotating pool
5. Monitor usage and effectiveness via status script

## Monitoring & Analytics

**Key Metrics:**
- Topic coverage frequency (all topics hit regularly)
- Query performance (execution time, results quality)
- Engagement opportunity discovery rate
- Platform-specific success rates

**Status Command Output:**
- Available topic pools (core vs rotating)  
- Recent run history by platform
- Topic usage frequency analysis
- Rotation health check

This system ensures both scouts maintain broad market coverage while executing efficiently enough for reliable automated operation.