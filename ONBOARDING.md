# Set Up Your Etherfuse Knowledge Base — Maria

Welcome! This guide gets you reading and asking questions of the Etherfuse Knowledge Base (EKB) from your own laptop. You'll have access to all the shared company knowledge plus the **finance/compliance (CFO) node**, which is where your AML/PLD, KYB, and legal-coordination work lives.

You do **not** need to be technical. There are two parts:

- **Part 1 — You do these yourself** (account + installs). ~15 minutes.
- **Part 2 — Claude does the rest** (you paste one block and it handles everything).

---

## Part 1 — Do these yourself first

### 1. Create a GitHub account
- Go to **https://github.com/signup** and create a free account.
- Use your **maria.esther@etherfuse.com** email.
- After it's created, **send Dave your GitHub username** (e.g. by Slack or email).
- ⏳ **Wait for Dave to confirm** he's added you to two repositories:
  - `etherfuse/etherfuse-knowledge` (the main knowledge base)
  - `lifehug/etherfuse-knowledge-cfo` (the private finance/compliance content)

  You can't do the next steps until Dave says "you're added."

### 2. Install the tools you need
Install these two things (just click through the installers):

- **Claude Code** — the assistant you'll talk to. Get it at **https://claude.com/claude-code** and follow the install steps for your Mac. After installing, open the **Terminal** app and run `claude` once to sign in.
- **GitHub CLI** — lets your computer talk to GitHub. Easiest way on a Mac:
  1. Open the **Terminal** app.
  2. Paste this and press Enter (installs Homebrew if you don't have it):
     ```
     /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
     ```
  3. Then paste and Enter:
     ```
     brew install gh
     ```

### 3. Connect to GitHub
In the Terminal, run:
```
gh auth login
```
Choose **GitHub.com → HTTPS → Login with a web browser**, and follow the prompts. This proves you're you, so your computer can download the private repos.

### 4. Open Claude Code in an empty folder
In the Terminal:
```
mkdir -p ~/etherfuse && cd ~/etherfuse
claude
```
Claude Code is now open and pointed at the `~/etherfuse` folder. Move to Part 2.

---

## Part 2 — Paste this to Claude

Once Claude Code is open (you'll see a prompt waiting for you), **copy everything in the box below and paste it as your first message.** Claude will do the rest — download the knowledge base, set up search, and run a test.

> Please set me up to read and query the Etherfuse Knowledge Base. I have read-only access via the CFO (finance/compliance) node. Do all of the following, asking me to confirm before anything destructive:
>
> 1. Clone the main repo into this folder:
>    `gh repo clone etherfuse/etherfuse-knowledge .`
> 2. Clone the private CFO repo into the `teams/cfo` subfolder:
>    `gh repo clone lifehug/etherfuse-knowledge-cfo teams/cfo`
>    (If that fails, it means I'm not added yet — tell me to check with Dave.)
> 3. Install Bun, then install QMD (the search engine):
>    `curl -fsSL https://bun.sh/install | bash`, then `bun install -g https://github.com/tobi/qmd`
> 4. Register QMD collections for the content I'm allowed to read (shared knowledge, the compiled wiki, and CFO finance/compliance content only — do NOT add CEO, CMO, or Sales collections):
>    - `qmd collection add "$(pwd)/shared" --name kb-shared`
>    - `qmd collection add "$(pwd)/wiki" --name kb-wiki`
>    - `qmd collection add "$(pwd)/teams/cfo" --name kb-cfo`
> 5. Build the search index: `qmd update && qmd embed`
> 6. Connect QMD to Claude Code so you always search it before answering — install the plugin (`claude marketplace add tobi/qmd` then `claude plugin add qmd@qmd`) or add the qmd MCP server to my `~/.claude/settings.json`.
> 7. Run a test query to confirm it works: `qmd query "What is Etherfuse?" -n 3`
> 8. When done, tell me three example questions I can ask about compliance, products, or partners.

---

## After setup — how to use it day to day

- **Just ask Claude questions** in plain language: *"What's our PLD onboarding process?"*, *"What yield does CETES offer right now?"*, *"Summarize the Bloque KYB status."* Claude searches the knowledge base and answers with real data.
- **To get the latest updates** (the KB changes as the team adds knowledge), tell Claude: *"pull the latest and re-index"* — it runs `./kb pull` then `qmd update && qmd embed`.

## What you can and can't see
- ✅ All **shared** company knowledge, the compiled **wiki**, and the **CFO finance/compliance** node (your area).
- 🚫 You won't see CEO-only, Marketing, or Sales private content. That's by design — if you need something from another team, ask Dave.

## If something goes wrong
- **"Repository not found" when cloning** → You're not added yet, or `gh auth login` didn't finish. Re-run `gh auth login`, and confirm with Dave you've been added to both repos.
- **Anything else** → Paste the error to Claude and ask it to fix it, or message Dave.

*Questions? Ping Dave.*
