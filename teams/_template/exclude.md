# <Role> — Exclusion guidance

Two sections, and the difference between them matters.

`trust_downgrade` is narrative judgement: content matching these rules is **still
stored**, but written with a lower `source_trust` so the wiki compiler can never promote
it to stated fact. `hard_skip` is content that must **not be stored at all**.

Credentials, private keys, wire instructions, phone numbers, and meeting links are
stripped mechanically by the regex rules in `config/exclusions.md` — they do not belong
in this file.

## trust_downgrade

- **<Kind of content>** → tag `source_trust: opinion`. Say why, so the rule survives
  review: e.g. speculation before a decision exists, raw logs versus a written incident
  report, vendor preferences with nothing decided.

## hard_skip

- **<Kind of content>** → never store. Reserve this for legally-forbidden material
  (e.g. privileged communications), not for things you merely find noisy.
