# Judge Rubric Additions

Citation-specific rules discovered by `scripts/distill_feedback.py` and applied in
addition to the base judge rubric in `scripts/compile_judge.py`. Loaded at runtime
by every page-write judgement.

**Starts empty in a fresh knowledge base** — the file fills itself as the distiller
observes real rejection patterns. Below are the *kinds* of rules it learns, kept as
illustration only:

---

## LLM-Distilled Citation Rules

- Reject citations to a transcript session ID rather than a document path — require
  `[source needed]` instead.
- Reject citations to descriptive labels or internal procedure names that aren't real
  paths; validate against the merge source paths supplied to the write.
- Reject self-citations (a page citing itself).
- Reject vague inline attributions ("internal consensus", "direct authority") with no
  source path.
- Reject any factual claim in a status/timeline section that carries no inline citation.
- Reject trust-level upgrades unsupported by the sources in that write.
- Reject scope expansions beyond the page's subject — escalate for human review instead.
