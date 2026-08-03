# `lib/` — Shared modules for EKB

Cross-team Python helpers that any team's scripts can import.

| Module | Purpose | Per-user setup |
|---|---|---|
| `gmail.py` | Search / read Gmail threads | `/setup-gmail` writes `~/.ekb_gmail_credentials.json` + runs first-auth. Token cached at `~/.ekb_gmail_token.json`. |

## Convention

- **Root `lib/`** — cross-team building blocks (Gmail, Linear, Slack, etc.). Any team's `fetch-*.py` can import from here.
- **`teams/<team>/lib/`** — team-specific modules (e.g. CMO's `voice_harvest.py`). Don't promote to root unless two+ teams use it.

## Importing from a team script

```python
import sys, os
sys.path.insert(0, os.path.join(os.environ.get("KB_ROOT", os.path.dirname(__file__) + "/../../.."), ""))
from lib import gmail

service = gmail.get_gmail_service()
messages = gmail.search_emails(service, "from:someone@partner.com", max_results=5)
```

Or shell out — every `lib/*.py` is also runnable as a CLI:

```bash
python3 lib/gmail.py --query "from:someone@partner.com" --max 5 --full
```

## Per-user credentials

Each teammate supplies their own OAuth credentials. Nothing in `lib/` is machine-specific; all secrets live under `$HOME` or env vars. The `/setup-<tool>` skills walk new users through getting those set up.
