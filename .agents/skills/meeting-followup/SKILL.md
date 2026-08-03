---
name: meeting-followup
description: After a meeting, extract the content and action items, update the Linear Sales Pipeline lead, hand back a follow-up message to send, and last save it into the EKB and reindex. Triggers on "meeting follow-up [company]", "follow up [company]", "followup [company] [timeframe]", or when the user pastes meeting notes and wants a follow-up. You normally give the company name and (optionally) when the meeting was; the skill finds the meeting in Calendar (by attendee name/email) then pulls the transcript from Fireflies, works the action items, updates Linear, drafts the follow-up, and ingests the knowledge last.
---

# Meeting Follow-up

Turn a meeting into (1) durable EKB knowledge, (2) a tracked Linear lead update, and (3) a ready-to-send follow-up message. **The two things that matter most are the content and the action items** — everything else supports those.

This is the post-meeting mirror of `/meeting-prep`. Where prep gathers context *before* a meeting and stores it on the Linear lead, follow-up captures what *happened*, saves it into the knowledge base (so it compiles into the wiki and is searchable in QMD), and drafts the outbound message.

## How you're invoked

You almost always get a **company name** and often a **timeframe**:

- **"meeting follow-up [company]"** → most recent meeting with that company
- **"meeting follow-up [company] [timeframe]"** → e.g. "follow up Acme Bank last Tuesday", "followup Northwind this morning"
- **"meeting follow-up"** + pasted notes → skip transcript lookup; parse the pasted notes directly
- If you **don't know which company / which meeting**, ASK. Don't guess.

## Workflow

### Step 1 — Resolve the meeting

If the user pasted notes, use them directly and skip to Step 2.

Otherwise, **find the meeting in Google Calendar first, then pull its transcript from Fireflies.** This is faster and more reliable than searching Fireflies by company: Fireflies auto-titles meetings generically ("30 min meeting between Dave Taylor and Ravi") and rarely carries the company name, whereas Calendar has the attendees (and their email domains) and the exact start time.

1. **Google Calendar** — search for the meeting **by the attendees' names or email addresses** (and the timeframe), e.g. `mcp__claude_ai_Google_Calendar__list_events` over the window, then match events whose attendees include that person/company. Read the attendees' email domains to confirm the company and split internal vs external participants, and note the exact start time. (Searching by attendee name/email is what makes this reliable — the calendar event, not the Fireflies title, is where the company actually lives.)
2. **Fireflies** — fetch that meeting's transcript: match by time window (and/or participant email) via `fireflies_get_transcripts` / `fireflies_search`, then `fireflies_get_transcript` for the full transcript + summary + sentences.
3. **Fallback** — if Calendar has no matching event (or is unavailable), search Fireflies directly by company keyword and confirm the company via the transcript's participant emails.
4. **Disambiguate before processing:**
   - Company name unknown or ambiguous → ask the user which company.
   - Multiple meetings match the timeframe → list them (date, title, attendees) and ask which one.
   - No transcript found → tell the user, and offer to proceed from pasted notes instead.

Capture: meeting title, date, attendees (internal vs external, by email domain), and the transcript body.

### Step 2 — Extract content + action items (the core)

From the transcript/notes, extract:

- **Summary** — 2-3 sentences on what was discussed and decided.
- **Key points** — discussion points, decisions, commitments, competitive/market intel worth keeping.
- **Action items** — both **explicit** ("Andy to send docs by Friday") and **inferred** ("they mentioned they'll loop in legal"). For each: task, owner, due date (if any), context.

**Owner rule (matches `/meeting-prep` and bd):**
- **External parties → use the company name** (e.g. "Acme Bank"), never an individual at another company.
- **Etherfuse → use the individual** (e.g. "Dave", "David Yao", "Andy").

**Work through the action items, the follow-up message, and the Linear update first (Steps 3–4); the EKB ingest + reindex is the LAST step (Step 5).**

### Step 3 — Draft the follow-up message

Draft the outbound follow-up (warm, conversational, short — like the user actually writes). This message is used **twice**: handed to the user to send, **and** embedded inside the Linear update in Step 4 — so write it here first. **Do not auto-send it.**

```
Subject: Great connecting on [topic]

Hey [First name],

[1-2 warm sentences on what was discussed]
[If an Etherfuse rep was in the meeting, introduce *them* as point of contact — never introduce yourself]

Next steps:
• [task] — [Company name OR Etherfuse person]
• ...

Talk soon,
[Sender]
```
(See "Sender / rep logic" below for who to introduce / CC.)

### Step 4 — Update Linear (lean ticket + rich update)

**The ticket stays lean; ALL the rich Meeting Follow-up context goes in an update (comment) — including the drafted message.** Same split whether the lead is new or existing. The ticket is the durable lead record; the comment is the meeting's full story.

Find the lead in **Sales Pipeline** (`mcp__claude_ai_Linear__list_issues`, by company). Manage the ticket with `save_issue`; post the update with `save_comment`.

**A) The ticket (lead description) — keep it lean.** Only the Contact Information + Details blocks. **Never dump the meeting follow-up into the description.**
```
## Contact Information
* **Contact:** [Name] — [email] ([role])
* **Also:** [other attendees]

## Details
* **Category:** [e.g. Blockchain Network, Payments, Stablecoins]
* **Region:** [if known]
* **What it is:** [1-2 lines on the company]
```
- **New lead** → create with this lean description, stage **Proposal** (override per the mapping if the outcome says otherwise), and **assign to the person running the skill** (`assignee: "me"`).
- **Existing lead** → do **not** overwrite its description (optionally refresh the Contact block if new people appeared). Suggest a stage change per the mapping; apply only on approval. Don't reassign an existing owner unless asked (Linear has no co-assignee — "add me" = the runner becomes a participant by authoring the update comment).
- If a similarly-named lead is a *different* company (contact changed employers), create a new lead rather than repurpose.

**B) The update (comment) — put EVERYTHING here**, via `save_comment` on the lead: summary, key points, ALL action items, the stage change, AND the full drafted follow-up message. This comment is the rich record and the dedup point. Scan recent comments for a `followup:[meeting-date]` marker first; if present, ask before adding another.

Only Etherfuse-owned action items become Linear tasks (Tasks team) if the user wants; external tasks stay in the comment for visibility.

**Stage-change mapping (existing leads):**

| Meeting outcome | Suggested change |
|---|---|
| First/learning call | stay in / → **Discovery** |
| Demo done, or pricing/proposal discussed | Discovery → **Proposal** |
| Verbal yes / discussing contract terms | Proposal → **Negotiation** |
| Agreement signed | Negotiation → **Won → Compliance** |
| "Not ready, circle back in X" | any → **Nurture** (set due date) |
| "Not a fit / passing" | any → **Marketing (Closed Lost)** |

**Follow-up update template (the comment — this is the full record):**
```
📋 **Meeting Follow-up** — [meeting date]

**Attendees:** [internal + external]

**Summary:**
[2-3 sentences]

**Key points:**
- [discussion points, decisions, competitive/market intel worth keeping]

**Action items:**
- [task] — [Company name OR Etherfuse person] [(due date)]
- ...

**Stage:** [Previous] → [New]  *(omit if unchanged)*

**✉️ Draft follow-up message:**
> To: … · Cc: …
> Subject: …
>
> [the full message from Step 3]

**EKB:** [file path(s) once ingested]

---
`followup:[YYYY-MM-DD]`
```

Then present a compact recap to the user:
- ✅ **Action items** table (task / owner / due)
- ✅ **Linear:** lead created/updated `[SALES-xxx]` (stage, assignee); full follow-up posted as a comment
- ✉️ **Draft follow-up message** (same as in the comment), ready to send

### Step 5 (LAST) — Save to EKB + ingest + reindex

Only after the action items, Linear update, and follow-up message are done, persist the knowledge. Use the **standard ingest path** (same machinery as `/kb-add`) — do not hand-write files into the repo.

1. Write the follow-up note to a markdown file in the scratchpad (title, date, attendees, summary, key points, action items — faithful, not over-summarized).
2. Route + persist it through ingest:
   ```bash
   python3 -m lib.ingest --add <file.md> \
     --add-source authored \
     --add-title "<Company> — Meeting Follow-up (MM-DD)" \
     --add-trust <reported|authoritative>
   ```
   - The classifier picks the destination (typically `shared/partners/<company>.md` or `teams/sales/`), applies redaction, writes provenance frontmatter, splits cross-domain content, and is idempotent.
   - **Trust (per the trust-by-attendee rule):** internal-Etherfuse-only meeting → `--add-trust reported`; an **external subject-matter expert** was present and speaking to their domain → `--add-trust authoritative`. When unsure, use `reported`. (The classifier makes the final call and may adjust.)
   - If the meeting touches jurisdictional legal/compliance for an issuer country, let the classifier split it (partner file + finance file) — review the printed routing.
3. **Fix the date + source_ref.** `--add` stamps `source_date` as today (whichever UTC day the run lands on) — overwrite it with the **meeting date** in each written file's frontmatter. Also set a faithful `source_ref` (Fireflies id + title). **Use single quotes for any quoted text inside `source_ref`** — the frontmatter value is wrapped in double quotes, so nested double-quotes break the YAML (validate with a quick `yaml.safe_load` if unsure).
4. **Reindex QMD** so it's immediately searchable:
   ```bash
   qmd update && qmd embed
   ```
   (Or run `/kb-reindex`.) The nightly compile delta will fold it into the wiki.

If you also want the **raw transcript** preserved verbatim (full fidelity), pull it through `/kb-ingest` (source: `fireflies`) — the follow-up note above is the synthesized layer; the transcript is the raw layer.

## Sender / rep logic (for the draft message)

- Identify who's running this (Dave, David Yao, Andy). Introduce the *other* Etherfuse person who was in the meeting as point of contact; never introduce yourself.
- CC the other internal attendee (rep ↔ Dave) when relevant.

## Error handling

- Fireflies/Calendar unavailable → fall back to pasted notes; note the gap.
- Lead not found → ask to create or link; never create silently.
- Ingest classifier unreachable → it falls back to the team inbox with `route_confidence: low`; tell the user it needs a lint review.
- Always produce the content + action items even if Linear or QMD steps fail — those are the deliverable; storage/CRM are best-effort around them.

## Output

1. **EKB knowledge** — follow-up note ingested (routed, provenance-stamped) + QMD reindexed; compiles into the wiki.
2. **Linear lead update** — follow-up comment (+ optional stage change / tasks), with a `followup:` dedup marker.
3. **Follow-up message** — drafted for the user to review and send.
