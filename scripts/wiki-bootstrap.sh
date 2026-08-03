#!/bin/bash
# wiki-bootstrap.sh
# One-time script to seed the wiki from existing Linear pipeline and Fireflies history.
#
# Run this ONCE to create initial wiki pages for all existing leads.
# After this, the nightly cron/compile.sh handles incremental updates.
#
# Usage: ./wiki-bootstrap.sh

set -euo pipefail

KB_ROOT="${KB_ROOT:-$HOME/Workspace/etherfuse-knowledge}"
CLAUDE_CMD="${CLAUDE_CMD:-claude}"

echo "=== Etherfuse Knowledge Base Wiki Bootstrap ==="
echo "KB Root: $KB_ROOT"
echo ""
echo "This will create initial wiki pages for all existing Linear leads,"
echo "seeded with data from Fireflies transcripts, Gmail, and Slack."
echo ""
echo "This may use significant API tokens (50-100+ turns per batch)."
echo "It's recommended to run in batches by priority."
echo ""
read -p "Continue? (y/n) " -n 1 -r
echo
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
  echo "Aborted."
  exit 0
fi

cd "$KB_ROOT"

# Ensure directory structure
mkdir -p wiki/entities/companies wiki/entities/people wiki/concepts wiki/markets wiki/comparisons wiki/theses

BOOTSTRAP_PROMPT="You are bootstrapping the Etherfuse Knowledge Base wiki.

This is a ONE-TIME initial compilation. Create wiki pages for ALL existing leads and key concepts.

## Phase 1: Get All Leads

1. Query Linear Sales Pipeline for ALL active leads (exclude Won, Canceled)
2. Sort by priority: Urgent → High → Medium → Low

## Phase 2: For Each Lead, Create a Company Wiki Page

For each lead, gather context from ALL available sources IN PARALLEL:
- Linear issue: description, status, comments, labels
- Fireflies: search for company name, get recent transcripts
- Slack: check for dedicated channels
- Gmail: search for related emails

Then create wiki/entities/companies/{slug}.md using the company template.
Read skills/wiki-compile/references/wiki-schema.md for the template.
Read skills/wiki-compile/references/source-filters.md for what to include and exclude from each source.
Only compile definitive statements — decisions, facts, action items, requirements.
Skip personal data, arguments, speculation, and conversational filler.

IMPORTANT: Batch leads in groups of 5 to avoid overwhelming tool calls.
Process the highest-priority leads first.

## Phase 3: Seed Concept Pages

Based on what you learned from the leads, create initial concept pages for:
- Custody models (how each market's custody works)
- Regulatory landscape (jurisdictions, status, risks)
- Market-making framework (NAV pricing, structural separation)
- Corporate treasury (the pitch to companies like Meta)
- Stablecoin collateral (the use case for DeFi protocols)

Only create concept pages where you have enough source material.
Use the concept template from skills/wiki-compile/references/wiki-schema.md.

## Phase 4: Seed Market Pages

Create market pages for each active Stablebond market:
- Mexico (CETES)
- Brazil (TESOURO) 
- Korea (KTB)
- UK (GILTS)
- US (USTRY)

Use the market template from skills/wiki-compile/references/wiki-schema.md.

## Phase 5: Build Index and Log

- Generate wiki/index.md listing ALL created pages
- Write initial entry to wiki/log.md

## Phase 6: Summary

Print final summary:
- Total pages created by category
- Leads that couldn't be processed (and why)
- Suggested follow-up actions

Take your time. This is the foundation — quality matters more than speed."

echo "Starting bootstrap (this will take several minutes)..."
echo ""

${CLAUDE_CMD} -p "${BOOTSTRAP_PROMPT}" \
  --allowedTools "Bash,Read,Write,Edit,Grep,Glob,WebFetch,WebSearch,mcp__claude_ai_Linear__*,mcp__claude_ai_Fireflies__*,mcp__claude_ai_Slack__*,mcp__claude_ai_Gmail__*" \
  --max-turns 100 \
  2>&1

echo ""
echo "=== Bootstrap Complete ==="
echo ""

# Commit
cd "$KB_ROOT"
git add wiki/
CHANGES=$(git diff --cached --stat)
if [ -n "$CHANGES" ]; then
  git commit -m "wiki: initial bootstrap from Linear pipeline

${CHANGES}"
  echo "Changes committed to git."
else
  echo "No changes to commit."
fi

echo ""
echo "Next steps:"
echo "  1. Review the generated wiki pages in wiki/"
echo "  2. Open in Obsidian or browse with QMD to check quality"
echo "  3. Set up the nightly cron: crontab -e"
echo "     Wiki compile is integrated into the nightly cron (cron/daily.sh)"
echo ""
echo "The wiki will compound from here. Every night, new content gets compiled in."
