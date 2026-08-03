# Exclusion Rules

Content matching any rule below is **redacted at ingest time** — the matched span (or, for `paragraph` scope, the surrounding blank-line-delimited paragraph) is replaced with `[REDACTED: <category>]`. The rest of the document is kept.

Every rule is a redact rule — there is no "skip" behavior. The goal is to strip sensitive spans (credentials, PII, ephemeral links) without losing the surrounding value (regulatory correspondence, meeting notes, strategy context).

## Schema

Each row: `| category | regex | scope | reason |`

- `category` — short slug used in the `[REDACTED: <slug>]` placeholder. One word, lowercase, hyphenated.
- `regex` — Python regex (inside backticks). Matches are replaced verbatim (for `line` scope) or used to locate the paragraph to replace (for `paragraph` scope). Escape pipes inside regex as `\|`.
- `scope` — `line` replaces just the regex match; `paragraph` replaces the entire paragraph (blank-line-delimited block) containing the match. Use `paragraph` when the sensitive item is a narrative region (e.g. "wire instructions" followed by account numbers on several lines) rather than a single token.
- `reason` — freeform, for humans.

The lint script (`scripts/lint_placement.py`) fails if any data row is missing a regex.

## Global Exclusions

| category | regex | scope | reason |
|---|---|---|---|
| api-key | `\b(sk-[A-Za-z0-9]{20,}\|ghp_[A-Za-z0-9]{36}\|AKIA[0-9A-Z]{16}\|AIza[0-9A-Za-z\-_]{35})\b` | line | Active API credentials (Stripe, GitHub, AWS, Google) |
| private-key | `-----BEGIN (?:RSA \|EC \|OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA \|EC \|OPENSSH )?PRIVATE KEY-----` | line | Private key blocks |
| password-assignment | `(?i)\bpassword[:=]\s*\S+` | line | Literal password assignments |
| bearer-token | `(?i)\b(?:bearer\|authorization:?)\s+[A-Za-z0-9\-._~+/=]{20,}` | line | Authorization headers with live tokens |
| ssn | `\b\d{3}-\d{2}-\d{4}\b` | line | US Social Security Number |
| iban | `\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b` | line | IBAN (international bank account) |

| meeting-link | `https?://(?:zoom\.us\|meet\.google\.com\|teams\.microsoft\.com)/\S+` | line | Ephemeral meeting URL |
| salary | `(?i)\b(?:salary\|compensation\|base pay)[:\s]+\$?[\d,]+(?:k\|K)?` | paragraph | Individual compensation figure |
| passport | `\bpassport\s*(?:#\|no\.?\|number)?\s*:?\s*[A-Z0-9]{7,10}\b` | line | Passport number (context-anchored) |
| draft-financials | `(?i)\b(?:draft financials\|unaudited statements)\b` | paragraph | Pre-audit financial data |
| embargo | `(?i)\bembargo(?:ed)?\b.{0,60}(?:until\|through\|date)` | paragraph | Pre-release / embargoed content |

## Notes on specific rules

- **`passport`** requires the word "passport" near the ID to avoid over-matching (any 8-char alphanumeric could trigger otherwise).

- **`salary`** uses `paragraph` scope because the sensitive material typically runs several lines — removing just the trigger line would leak the surrounding figures.
- **`api-key`** and **`private-key`** redact the literal credential. Once replaced with `[REDACTED: api-key]`, the document is safe to store even if a key was active when the document was written.

## Team-specific exclusions

Teams can add freeform narrative rules in `teams/<team>/exclude.md`. Those rules still use the older hard-skip semantics (whole artifact discarded) because narrative categories are hard to regex cleanly. Prefer adding a regex rule here when possible.
