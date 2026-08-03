# CTO — Exclusion guidance

Two sections: `trust_downgrade` tells the ingest classifier when to lower `source_trust` (content still stored, but not promoted to wiki fact); `hard_skip` lists content that should not be stored at all.

API keys, private keys, passwords, and bearer tokens are redacted by `config/exclusions.md` regex rules — they don't appear here.

## trust_downgrade

- **Unpatched vulnerability speculation** (pre-patch) → tag `source_trust: opinion`. The post-patch incident report can be `authoritative`; pre-patch chatter should not flow into wiki.
- **Raw server logs / debug output** → tag `opinion` or skip at the content level. Only summarized incident reports carry facts.
- **Premature architectural opinions** (someone saying "we should rewrite X" with no decision attached) → tag `opinion`.
- **Vendor / tooling preferences without a decision** → tag `opinion`.

## hard_skip

- *(none currently — active credentials are handled by redaction, not skip)*
