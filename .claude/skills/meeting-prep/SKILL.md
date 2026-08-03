---
name: meeting-prep
description: Prepare for upcoming meetings by gathering context and creating tailored partnership proposals. Triggers on "meeting prep week" or "meeting prep weekly" (all external meetings for rest of this week + next week) or "meeting prep [company/contact name]" (specific company or person). Gathers context from Calendar, Linear, Gmail, Slack, Fireflies, Telegram, and web search. Generates a PDF meeting prep document and attaches it to the Linear lead comment.
---

# Meeting Prep

Prepare for external meetings by gathering context, creating tailored Etherfuse partnership proposals, generating a PDF prep document, and attaching it to the Linear lead.

## Trigger Patterns

- **"meeting prep"** or **"meeting prep team"** → Prep all BD team external meetings (next 3 weekdays, same as Status page)
- **"meeting prep week"** or **"meeting prep weekly"** → Prep all external meetings for the rest of this week and next week
- **"meeting prep tomorrow"** → Prep external meetings for tomorrow only
- **"meeting prep [company/contact]"** → Prep for a specific company or contact's meeting

## Stage Definitions & Context

Understand where each lead is in the pipeline to tailor prep appropriately:

| Stage | Definition | Meeting Focus |
|-------|------------|---------------|
| **Discovery** | Active conversation, understanding needs | Learn their use case, identify fit, aim for demo |
| **Proposal** | Presented solution, discussing terms | Address concerns, refine proposal, push for commitment |
| **Negotiation** | Contract/legal/commercials in progress | Resolve blockers, finalize terms, close the deal |
| **Nurture** | Qualified but not ready | Re-engage, check if timing has changed |

### Pre-Meeting Stage Validation

Before each meeting, validate the lead's current stage makes sense:

| Current Stage | Meeting Type | Potential Issue |
|---------------|--------------|-----------------|
| Discovery | "Contract review call" | Should be in Negotiation |
| Negotiation | "Intro call" | Why back to basics? Stakeholder change? |
| Nurture | Any scheduled meeting | Should move back to Discovery |
| Not in pipeline | Any meeting | Need to create lead |

**Flag these mismatches** in the prep doc and suggest stage corrections.

## Workflow

### Step 0: Check for Existing Prep (Per Meeting)

Before running prep for any meeting, check if prep has already been completed by another team member.

**How to check:**
1. Find the Linear lead for this meeting (by company name or attendee email)
2. Read the comments on the lead
3. Look for a comment containing `ref:` followed by a calendar event ID (e.g., `ref:abc123def456`)

**If prep already exists:**
```
📋 Meeting prep was already completed for this meeting.

Lead: [Lead Name]
Prep completed: [Date from comment]
Linear link: https://linear.app/etherfuse/issue/[identifier]

Would you like to:
1. View the existing prep (open the Linear lead)
2. Run prep again anyway (will create a new prep document)
3. Skip this meeting
```

**Wait for user response before proceeding.** If they choose to view existing prep or skip, move to the next meeting.

### Step 1: Identify Target Meetings

**For "week" or "weekly":**
1. Query Google Calendar for events from today through end of next week
2. Filter to external meetings only (attendees with non-Etherfuse email domains)
3. Exclude daily recurring meetings

**For "[company/contact]":**
1. Search Google Calendar for upcoming meetings with that company or person

### Step 2: Confirm Meeting List

Present the meetings found in a list:

```
Found [X] meetings to prep:

1. [Date/Time] - [Meeting Title] with [Attendees]
2. [Date/Time] - [Meeting Title] with [Attendees]
3. ...

Would you like to:
- Proceed with all
- Remove any (specify numbers)
- Add any other meetings
```

**Wait for user confirmation before proceeding.** Adjust the list based on user feedback.

### Step 3: Gather Context (per meeting)

For each meeting, gather context from all available sources:

1. **Calendar**: Meeting title, description, attendees, time
2. **Linear (Sales Pipeline)**: Search for the lead/company. Get current stage, labels, description, comment history
3. **Gmail**: Search for email threads with the attendee(s). Note recent topics, requests, commitments
4. **Slack**: Search for messages mentioning the person or company
5. **Fireflies**: Search for past meeting transcripts with them. Extract key discussion points and action items
6. **Telegram**: Search for relevant conversations
7. **Web search**: Company recent news, their products, relevant industry context

### Step 4: Validate Stage & Suggest Changes

After gathering context, validate the lead's current stage:

**If lead exists in Sales Pipeline:**
```
Lead: [Company]
Current Stage: [Stage]
Meeting Purpose: [Inferred from calendar/context]

Stage Assessment:
✅ Stage is appropriate for this meeting
— OR —
⚠️ Stage mismatch: [Current] seems wrong for [meeting type]
   Suggested: Move to [New Stage] before/after meeting
```

**If lead NOT in Sales Pipeline:**
```
⚠️ [Company] not found in Sales Pipeline

Action:
- Create a new lead in **Negotiation** stage, assigned to the requesting user (see Step 7a)
- Or link to existing lead: [Similar names found]
```

**If lead is in Nurture:**
```
💡 [Company] is in Nurture (was waiting for: [reason if known])

Since meeting is scheduled, suggest:
- Move to Discovery before the meeting
- Update due date after meeting based on outcome
```

### Step 5: Create Meeting Prep Document

Create a markdown document with:

```markdown
# Meeting Prep: [Company/Person Name]
**Date:** [Meeting date/time]
**Attendees:** [List]

## Pipeline Status
**Current Stage:** [Stage]
**In Pipeline Since:** [Date]
**Labels:** [Category, Region, Network, Stablebond]

⚠️ **Stage Alert:** [If mismatch detected, explain here]

## Context Summary
[2-3 paragraph summary of relationship history, recent communications, and current status]

## Key Points from Past Interactions
- [Bullet points of important topics, commitments, or concerns from emails/calls/meetings]

## About [Company]
[Brief company overview, what they do, relevant recent news]

## Partnership Opportunity

### How Etherfuse Can Help
[Tailored proposal based on their business - consider:]
- Are they an exchange? → Stablebond listing, yield products for users
- Are they a bank/financial institution? → Tokenized sovereign debt infrastructure
- Are they a blockchain protocol? → Stablebond deployment on their chain
- Are they a fintech/payments company? → Stablebond integration for settlements
- Are they an investor/fund? → Investment opportunities, treasury management

### Proposed Collaboration
[Specific partnership structure recommendation]

### Talking Points
1. [Key point to make]
2. [Key point to make]
3. [Key point to make]

## Questions to Ask
- [Strategic questions to understand their needs]

## Meeting Goals & Exit Criteria
Based on current stage ([Stage]), aim to:

**If Discovery:**
- [ ] Confirm their use case and needs
- [ ] Complete demo if not done
- [ ] Identify decision makers
- **Exit goal:** Clear use case → Move to Proposal

**If Proposal:**
- [ ] Address any concerns about our solution
- [ ] Discuss specific terms/pricing
- [ ] Get verbal commitment
- **Exit goal:** Verbal yes → Move to Negotiation

**If Negotiation:**
- [ ] Resolve any contract/legal blockers
- [ ] Finalize commercial terms
- [ ] Set signing timeline
- **Exit goal:** Signed agreement → Move to Won

**If Nurture (re-engaging):**
- [ ] Confirm timing has improved
- [ ] Re-qualify the opportunity
- [ ] Schedule next concrete step
- **Exit goal:** Active again → Move to Discovery

## Suggested Post-Meeting Actions
- [ ] Update lead stage if exit criteria met
- [ ] Create follow-up tasks for action items
- [ ] Set circle-back date if moving to Nurture
- [ ] Send follow-up email within 24 hours
```

### Step 6: Generate PDF

Convert the markdown document to a professionally styled PDF:

1. Use markdown-to-HTML conversion with tables and code block support
2. Apply clean styling (Arial font, proper spacing, borders on tables)
3. Save as temporary PDF file for upload

The PDF contains the **complete** meeting prep document with all sections.

### Step 7: Update Linear Lead

Find the lead in Linear Sales Pipeline and update:

#### 7a. Create or Find Lead

**Search for lead:**
```
Linear:list_issues(team: "Sales Pipeline", query: "[Company name]")
```

**If not found, create the lead (don't just offer — create it):**
```
Linear:create_issue(
  team: "Sales Pipeline",
  title: "[Company Name]",
  state: "Negotiation",
  dueDate: "[meeting_date]",
  description: "[Prep summary from calendar/web/context gathering]",
  assignee: "[the person who requested the prep]"
)
```

**Default for a brand-new lead: state `Negotiation`, assigned to the requesting user.** A meeting on the calendar means the relationship is active, so new leads land in Negotiation rather than Discovery. Add a short "Stage note" in the prep doc/description acknowledging that the paper trail alone might read as Discovery — but leave the lead in Negotiation unless the user says otherwise.

#### 7b. Update Due Date to Meeting Date

This ensures the lead shows as "due" for the meeting:
```
Linear:update_issue(
  id: "[lead_id]",
  dueDate: "[meeting_date]"
)
```

#### 7c. Fix Stage Mismatch (if user approves)

If stage mismatch detected and user approves:
```
Linear:update_issue(
  id: "[lead_id]",
  state: "[corrected_stage]"
)
```

#### 7d. Upload PDF and Add Comment

Upload the PDF to Linear and create a comment with a summary. **Important:** Include the calendar event ID at the end to prevent duplicate prep runs.

1. **Upload PDF:**
```
Linear:upload_file(file_path: "[pdf_path]", content_type: "application/pdf")
→ Returns: asset_url
```

2. **Create comment with PDF link:**
```
Linear:create_comment(
  issueId: "[lead_id]",
  body: "## Meeting Prep Complete - [Today's Date]

**Meeting scheduled:** [Meeting Date] [Time]
**Context gathered from:** Calendar, Gmail, Slack, Fireflies, Telegram

[📄 Full Meeting Prep Document](asset_url)

[2-3 sentence summary of relationship context and key points]

---
`ref:[first 12 characters of calendar event ID]`"
)
```

## Etherfuse Partnership Context

Etherfuse offers tokenized sovereign debt products called "Stablebonds" - government bonds on blockchain rails. Partnership models include:

- **Exchanges/Trading platforms**: List Stablebonds, offer yield products to users
- **Banks/Financial institutions**: Infrastructure for tokenized securities, sovereign debt access
- **Blockchain protocols**: Deploy Stablebonds on their chain, expand ecosystem
- **Fintechs/Payment companies**: Stablebond integration for yield, settlements, treasury
- **Asset managers/Funds**: Access to tokenized sovereign debt, yield strategies

Tailor proposals based on the prospect's business model and needs discovered through context gathering.

## Linear References

**Team:** Sales Pipeline

**Statuses:**
| Status | Type | Meeting Focus |
|--------|------|---------------|
| Discovery | started | Learn needs, demo |
| Proposal | started | Terms, commitment |
| Negotiation | started | Close the deal |
| Nurture | backlog | Re-engage |
| Won → Compliance | completed | Handoff |

**Labels:** Category, Region, Network, Stablebond

**Key Fields:**
- title: Company/lead name
- state: Pipeline stage
- assignee: BD owner
- dueDate: Next touchpoint / meeting date
- description: Company info, notes
- labels: Category, Region, Network, Stablebond

## Error Handling

- If Linear search fails: Continue with other sources, note in prep doc
- If lead not found: Offer to create new lead or search with alternative names
- If stage update fails: Note in prep doc, suggest manual update
- Always produce prep doc even if some sources unavailable
- If PDF generation fails: Post comment without PDF attachment, note the failure
- If PDF upload fails: Post comment without PDF link, note the failure
- If existing prep found (`ref:` marker in comments): Ask user before re-running to avoid duplicate work
- Always include `ref:[calendar_event_id]` marker in the comment to enable duplicate detection

## Output

For each meeting prepped:
1. **PDF document** - Complete meeting prep with all context and recommendations
2. **Linear comment** - Summary with PDF attachment and calendar event reference
3. **Due date update** - Lead's due date set to meeting date
