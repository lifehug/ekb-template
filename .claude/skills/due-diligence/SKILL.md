---
name: due-diligence
description: Answer an external partner/investor due-diligence questionnaire from the EKB. Drafts every answer biased toward the most recent, highest-trust sources, with a color-coded confidence chip and EKB citations; produces a plain-white internal analysis PDF + an editable client Word doc; on "done", renders a branded client PDF and saves the finalized answers back to the EKB as a reusable source of truth (self-healing loop). Use when the user says "due diligence", "fill out this DDQ", "answer this questionnaire", "DD for [partner]", or pastes/【drops a partner questionnaire.
---

# Run the `due-diligence` engine interactively

> Drives `teams/cfo/skills/due-diligence/run.py` (the `due-diligence` research
> engine, finance tier). The script does the deterministic mechanics
> (extract / evidence / render / deposit); **you** write the answer prose. Same
> engine, one implementation — see `config/research-contract.md`.

The recurring problem: every institutional partner (a bank, a custodian, a stablecoin
issuer, a clearing house…) asks substantially the same DD questions, and Etherfuse
re-answers them from scratch each deal. This engine answers from the EKB, keeps
an internal analysis the reviewer can trust, hands the customer an editable
draft, and — crucially — **saves each finalized answer set back into the EKB** so
the next questionnaire starts from vetted, recent answers.

**Templates to emulate** (read before drafting): `shared/partners/acme-bank-due-diligence-responses.md`
(the 10-section DDQ structure) and `teams/cfo/2026-06-30-tether-ddq-response.md`
(the confidence-rating layer). The master gap checklist is `shared/partners/acme-bank-dd-ekb-gaps.md`.

## Two documents, then a loop

| Document | Audience | Format | Contents |
|----------|----------|--------|----------|
| **1. Analysis** | Internal reviewer | **plain-white PDF** | every question answered + commentary + **EKB references** + a per-answer **confidence chip** |
| **2. Working draft** | Client (editable) | **Word `.docx`** | clean client-facing answers only — no confidence/citation apparatus |
| **3. Final (on "done")** | Client | **branded PDF** | rendered from the edited `.docx`; also **deposited to the EKB as the source of truth** |

**Structure rule — mirror the input, answer each question directly.** BOTH documents
follow the partner's questionnaire structure **1:1**: restate each question (keeping the
partner's numbering and order) and answer it directly beneath. Do **not** regroup the
partner's questions into your own thematic sections — if the questionnaire has 15 numbered
items, both documents have 15 correspondingly-numbered answers, so a reviewer can map every
answer back to the source questionnaire and nothing reads as missing. (Collapsing questions
into themes makes the client doc look incomplete even when every topic is covered.)

**Answer directly — never punt to "the data room."** Answer each question with the best
information actually available in the EKB. Do NOT write "available via the data room",
"provided separately", "available on request", or similar deferrals in the client draft —
just give the answer. Where a precise figure genuinely isn't known, state what *is* known
plainly (e.g. "Mexico is the primary market, followed by Brazil, across 32+ countries")
rather than deferring. The internal analysis may still carry a "to fill the gap → Finance/
Product" note for the reviewer; the client draft should read as a complete, direct answer.

## Confidence taxonomy (the only color on Document 1)

- 🟢 **HIGH** — recent authoritative source, or 2+ recent corroborated sources agree.
- 🟡 **MEDIUM** — one recent source of moderate trust; sanity-check.
- 🔴 **LOW** — only reported/opinion, stale, caveated, or superseded by newer info.
- ⚪ **POTENTIALLY WIDE** (uncolored) — uncertain / wide range / no clear KB source; must come from Finance, Product, or Legal.

Write the chip as a line `Confidence: HIGH` (or MEDIUM / LOW / POTENTIALLY WIDE)
directly under each question heading — the renderer turns it into the colored chip.

## Workflow

1. **Intake.** Take the questionnaire (a pasted list, or a file path). Convert it to text:
   ```
   python3 teams/cfo/skills/due-diligence/run.py extract <file|->
   ```
   Read the text and enumerate the actual questions (group by the partner's sections).

2. **Answer each question — recency- and trust-biased.** For each, pull ranked EKB evidence:
   ```
   python3 teams/cfo/skills/due-diligence/run.py evidence "<the question>" -n 6
   ```
   The JSON gives ranked evidence (newest-first, highest-trust-first), each item's
   `source_date` / `source_trust` / `stale` / `has_caveat`, a `newer_info_exists`
   flag, and a **suggested** confidence. Then:
   - Open the top source files (QMD first; `qmd get` / Read) and write the answer in your words.
   - **Always prefer the most recent source.** If `newer_info_exists` is true or sources
     conflict, state the current value and **flag the older/contradicted one** (e.g.
     "older notes say $30M; the newer dashboard shows ~$390M — using the latter").
     We don't prune the old data — we just make clear newer info supersedes it.
   - Cite the EKB paths inline as `` `path/to/source.md` `` and set the confidence chip.
   - Honor finance-tier sensitivity: keep restricted internals in the internal PDF; the
     client draft gets only shareable phrasing.

   **Persist research as you go (required).** Whenever you go OUT to answer a question — web
   search, a fetched page/PDF, Linear/Attio/Drive pulls, client/competitor scale lookups — deposit
   what you learned to the EKB so it's reusable and doesn't evaporate when the session ends. Use the
   blessed deposit path (lands in `teams/cfo/docs/research/due-diligence/`, finance tier, QMD-indexed):
   ```
   cat findings.md | python3 -m lib.deposit raw --engine due-diligence \
       --source external-research --source-ref "<what/where/when>" --slug <topic>
   cat brief.md   | python3 -m lib.deposit brief --engine due-diligence \
       --slug <topic> --title "<title>" --trust corroborated --source "label=url" [--source ...]
   ```
   Deposit the data as you gather it, not only at finalize — the next questionnaire's `evidence`
   step then surfaces it first (the self-healing loop). This is required on every run that does
   external research, per the knowledge-extraction rule.

3. **Render Document 1 (internal analysis).** Write the answers (with chips + references) to a
   markdown file (first line `# <Title>`, second line a subtitle), then:
   ```
   python3 teams/cfo/skills/due-diligence/run.py render-internal <answers.md> -o <analysis.pdf>
   ```

4. **Render Document 2 (working client draft).** Write the clean client answers to a separate
   markdown (no confidence/citations) — **one `##` heading per questionnaire item, restating the
   question in the partner's numbering/order, answer directly beneath** (same 1:1 structure as the
   internal analysis; see the Structure rule above). Then:
   ```
   python3 teams/cfo/skills/due-diligence/run.py render-working <client.md> -o <working.docx>
   ```
   Hand both file paths to the user. Put scratch markdown/docx in the session scratchpad, not the repo.
   Quick check before handing over: the number of `##` answers equals the number of questions asked.

5. **Iterate.** The user edits the `.docx` (and/or asks you to revise answers — re-run steps 2–4).
   This continues until they are satisfied.

6. **On "done" — diff-review BEFORE finalizing (required).** When the user says they're done,
   do NOT immediately finalize. First compare their edited `.docx` against the draft you handed
   them and walk the differences with them:
   - Convert the edited doc back to text: `python3 teams/cfo/skills/due-diligence/run.py extract <edited.docx>`,
     and diff it against your draft client markdown (content diff, not formatting).
   **Governing principle:** a submission updates the EKB source of truth **only when data was
   *incorrect*** — never because something was hidden, omitted, or removed as inappropriate. An
   omission is an audience decision, not a truth signal.

   - For each **material** change — a removed fact/figure, a softened claim, a changed number —
     **ask the user which it is:**
     - **Incorrect** — the data was wrong. → Correct it in the EKB source of truth (it must not
       carry the wrong fact forward), and flag any cited EKB source that was wrong. This is the
       ONLY kind of edit that changes the source of truth.
     - **Hidden / omitted / removed as inappropriate** — the data is true but not appropriate to
       show this client (too sensitive, too much detail, audience-inappropriate). → Leave the EKB
       source of truth UNCHANGED: keep the fact in the EKB exactly as it was, just keep it out of
       the client PDF. The omission carries no truth signal — do not delete, alter, or flag the
       underlying fact because of it.
   - Ask, don't assume: the same deletion can mean either, and they lead to opposite EKB actions
     (correct the fact vs. leave it untouched). A quick "for each of these N changes — incorrect,
     or just not appropriate to share?" is enough.
   - **Never deposit the trimmed client version as the source of truth** — that would silently
     delete true facts the client simply shouldn't see. Deposit the full, corrected source of
     truth: corrections applied, omitted-but-true facts retained.

   Then reconcile two clean markdown files from the diff outcome:
   - **`<reconciled-client.md>`** — the clean client answers updated to match the user's edits
     (corrections applied, trims removed). The branded PDF renders from THIS, not the Word file.
   - **`<source-of-truth.md>`** — the corrected, FULLER answer set: client content plus every
     trimmed-but-true fact retained (the internal analysis content, minus confidence chips, is
     usually the right basis).

   Render the client PDF from the **clean reconciled markdown** via `--client-md` — never straight
   from the round-tripped `.docx`, because Word edits leak (a paragraph that inherited a heading
   style renders as a heading; pandoc adds `\$`/`\~` escapes; tables degrade). Deposit the fuller
   source of truth via `--deposit-md`:
   ```
   python3 teams/cfo/skills/due-diligence/run.py finalize <edited.docx> \
       --slug <partner-YYYY-MM> --title "Due Diligence Response — <Partner>" \
       --questionnaire <original questionnaire file> \
       --client-md <reconciled-client.md> \
       --deposit-md <source-of-truth.md>
   ```
   This writes the branded client PDF (from the clean client markdown) + the finalized brief (the
   fuller, corrected source of truth; trust `authoritative`, today's date) + the archived
   questionnaire under `teams/cfo/docs/research/due-diligence/` (finance tier). Then reindex and
   remind the user to commit:
   ```
   qmd update && qmd embed
   ./kb commit
   ```

## Why this self-heals

Each finalized run deposits the vetted Q&A with a fresh `source_date` and
`authoritative` trust into the finance tier. Next time step 2 runs, those answers
are the most recent, highest-trust evidence in QMD — so the engine quotes the last
human-approved answer first, and you only re-verify what changed. The DD "book" is
simply this accumulating set of deposits; QMD is the lookup.

## Notes

- Finance tier: outputs live in the CFO private nested repo. `finalize`'s deposit is
  path-guarded and refuses if `teams/cfo/` isn't cloned (run it on a machine that has it).
- The engine reuses the Etherfuse brand toolchain in `~/Workspace/bd` (branded PDF creator,
  Word reference-doc) and the bd venv interpreter for rendering — paths live in
  `teams/cfo/skills/due-diligence/config.yaml`, not hard-coded.
- Certify after changes: `python3 scripts/research.py --lint due-diligence` (until `COMPLIANT`).
- This engine answers questionnaires; it does not write the missing policy artifacts the gap
  list calls for (whistleblowing, InfoSec, DR, backup, ISO/SOC 2 roadmap) — surface those as a
  gap list for a separate effort.
