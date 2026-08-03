#!/usr/bin/env python3
"""routing_learner.py — Generate proposed edits to folder guidance files.

Reads state/routing-recommendations.json, filters by lifetime_seen >= 3,
calls LLM to suggest one-sentence additions to information.md or exclude.md,
and writes proposals to state/routing-proposals.md for human review.

Usage:
  python3 scripts/routing_learner.py [options]
    --dry-run           show what would change without writing (default)
    --apply             actually write proposals file
    --json              output structured JSON summary
    --budget-usd N      LLM budget cap (default: 0.25)
"""

from __future__ import annotations

import argparse
import json
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compile_llm  # noqa: E402

KB_ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = KB_ROOT / "state"
RECS_FILE = STATE_DIR / "routing-recommendations.json"
PROPOSALS_FILE = STATE_DIR / "routing-proposals.md"

PROPOSE_THRESHOLD = 3      # lifetime_seen >= N → generate proposal
AUTO_APPLY_THRESHOLD = 8   # lifetime_seen >= N → mark ready_for_auto_apply


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def read_file_safe(path: Path) -> str:
    """Return file content or empty string if missing."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def determine_failure_type(rec: dict) -> str:
    """Return 'inclusion' or 'exclusion' based on the pair field.

    pair format examples:
      "teams/ceo -> (review)"           — source dir sent to review → inclusion failure
      "teams/cfo/legal/ -> teams/cfo/"  — content moved away from legal → inclusion failure
                                          (cfo might incorrectly receive it → exclusion failure for dest)

    Heuristic:
    - If destination is "(review)": content in source_dir lacks confidence → fix source_dir/information.md
    - If destination is a real path: content was routed AWAY from source → source is too broad/wrong.
      The destination dir may be getting content it shouldn't → exclusion failure for dest.

    We return:
      'inclusion' → suggested fix is source_dir/information.md
      'exclusion' → suggested fix is dest_dir/exclude.md
    """
    pair = rec.get("pair", "")
    if " -> " not in pair:
        return "inclusion"
    source, dest = [p.strip() for p in pair.split(" -> ", 1)]
    if dest in ("(review)", "(skip)", "(none)") or dest.startswith("("):
        # Content from source_dir isn't routing confidently → broaden information.md
        return "inclusion"
    # Content was routed AWAY from source to dest → dest may be incorrectly accepting it
    return "exclusion"


def target_folder_for_rec(rec: dict) -> str:
    """Return the primary folder path to update."""
    pair = rec.get("pair", "")
    if " -> " not in pair:
        return pair
    source, dest = [p.strip() for p in pair.split(" -> ", 1)]
    failure = determine_failure_type(rec)
    if failure == "inclusion":
        # Fix the source folder's information.md
        return source.rstrip("/")
    else:
        # Fix the destination folder's exclude.md
        return dest.rstrip("/")


def target_guidance_file(rec: dict) -> str:
    """Return 'information.md' or 'exclude.md' for the primary fix."""
    failure = determine_failure_type(rec)
    return "information.md" if failure == "inclusion" else "exclude.md"


def build_system_prompt() -> str:
    return textwrap.dedent("""\
        You are an expert knowledge-base routing architect.
        You review routing failures in a document classification system and
        propose minimal, precise additions to folder guidance files.

        You always respond in valid JSON. No prose outside the JSON object.
    """).strip()


def build_user_prompt(rec: dict, info_content: str, excl_content: str) -> str:
    failure = determine_failure_type(rec)
    folder = target_folder_for_rec(rec)
    target_file = target_guidance_file(rec)
    pair = rec.get("pair", "")
    examples = rec.get("examples", [])
    suggested_keywords = rec.get("suggested_keywords", [])
    recommendation = rec.get("recommendation", "")
    lifetime_seen = rec.get("lifetime_seen", 0)
    confidence = rec.get("confidence", "unknown")
    decision = rec.get("decision", "unknown")

    examples_str = "\n".join(f"  - {e}" for e in examples) if examples else "  (none)"
    keywords_str = ", ".join(suggested_keywords) if suggested_keywords else "(none provided)"

    info_preview = info_content[:2000] if info_content else "(file does not exist)"
    excl_preview = excl_content[:1000] if excl_content else "(file does not exist)"

    if failure == "inclusion":
        task = (
            f"Content in `{folder}` is routing with LOW CONFIDENCE or being sent to REVIEW. "
            f"The folder's `information.md` may be missing language that would confidently capture "
            f"this content. Write one concise sentence (≤25 words) to ADD to `information.md` that "
            f"would help the router correctly include this type of content."
        )
    else:
        task = (
            f"Content is being routed INTO `{folder}` that probably belongs elsewhere "
            f"(from {pair}). The folder's `exclude.md` may need a new rule to reject this "
            f"content type. Write one concise sentence (≤25 words) to ADD to `exclude.md` that "
            f"would prevent this mis-routing."
        )

    return textwrap.dedent(f"""\
        ## Routing failure analysis

        **Pair:** {pair}
        **Failure type:** {failure} failure
        **Folder to fix:** {folder}/
        **File to update:** {target_file}
        **Confidence:** {confidence}
        **Decision:** {decision}
        **Occurrences:** {lifetime_seen}
        **Existing recommendation:** {recommendation}

        **Example files that triggered this:**
        {examples_str}

        **Suggested keywords from prior analysis:** {keywords_str}

        ## Current guidance files

        ### {folder}/information.md (current content)
        {info_preview}

        ### {folder}/exclude.md (current content)
        {excl_preview}

        ## Your task

        {task}

        Respond with ONLY a JSON object:
        {{
          "target_file": "{target_file}",
          "addition": "One sentence to add to the guidance file.",
          "reasoning": "Brief explanation (≤15 words) of why this addition helps."
        }}
    """).strip()


# ---------------------------------------------------------------------------
# Core processing
# ---------------------------------------------------------------------------

def process_recommendations(
    recs: list[dict],
    meter: compile_llm.CostMeter,
    dry_run: bool,
    verbose: bool = True,
) -> list[dict]:
    """Process eligible recommendations, call LLM, return list of proposals."""
    proposals = []

    eligible = [
        r for r in recs
        if r.get("lifetime_seen", 0) >= PROPOSE_THRESHOLD
        and r.get("status") == "proposed"
    ]

    if verbose:
        print(f"[routing_learner] {len(recs)} total recommendations, "
              f"{len(eligible)} eligible (lifetime_seen >= {PROPOSE_THRESHOLD}, status=proposed)")

    system = build_system_prompt()

    for rec in eligible:
        pair = rec.get("pair", "(unknown)")
        lifetime = rec.get("lifetime_seen", 0)
        folder = target_folder_for_rec(rec)
        folder_path = KB_ROOT / folder

        info_path = folder_path / "information.md"
        excl_path = folder_path / "exclude.md"
        info_content = read_file_safe(info_path)
        excl_content = read_file_safe(excl_path)

        target_file = target_guidance_file(rec)
        auto_apply = lifetime >= AUTO_APPLY_THRESHOLD

        if verbose:
            print(f"[routing_learner]   processing: {pair} "
                  f"(lifetime_seen={lifetime}, target={folder}/{target_file})")

        # Call LLM
        llm_result = None
        if not dry_run:
            try:
                user = build_user_prompt(rec, info_content, excl_content)
                llm_result = compile_llm.chat_json(
                    "judge", system, user, meter=meter, max_tokens=512
                )
            except compile_llm.BudgetExceeded as exc:
                print(f"[routing_learner] budget exceeded: {exc}", file=sys.stderr)
                break
            except Exception as exc:
                print(f"[routing_learner] LLM error for {pair}: {exc}", file=sys.stderr)
                llm_result = None

        addition = None
        reasoning = None
        if llm_result:
            addition = llm_result.get("addition", "").strip()
            reasoning = llm_result.get("reasoning", "").strip()
            # Sanity: reject empty or suspiciously long additions
            if not addition or len(addition) > 400:
                addition = None

        proposal = {
            "pair": pair,
            "folder": folder,
            "target_file": target_file,
            "failure_type": determine_failure_type(rec),
            "lifetime_seen": lifetime,
            "examples": rec.get("examples", []),
            "suggested_keywords": rec.get("suggested_keywords", []),
            "recommendation": rec.get("recommendation", ""),
            "addition": addition,
            "reasoning": reasoning,
            "auto_apply": auto_apply,
            "llm_called": not dry_run,
        }
        proposals.append(proposal)

    return proposals


def render_proposals_md(proposals: list[dict], generated_at: str) -> str:
    """Render the proposals as a human-readable Markdown file."""
    lines = [
        "# Routing Proposals — Generated by routing_learner.py",
        f"_Generated: {generated_at}_",
        "_Review these proposals. Apply with `./kb routing-apply` or edit manually._",
        "",
    ]

    if not proposals:
        lines.append("_No proposals meet the threshold at this time. "
                     f"Minimum `lifetime_seen` required: {PROPOSE_THRESHOLD}._")
        lines.append("")
        return "\n".join(lines)

    for p in proposals:
        pair = p["pair"]
        folder = p["folder"]
        target_file = p["target_file"]
        lifetime = p["lifetime_seen"]
        examples = p.get("examples", [])
        suggested_kw = p.get("suggested_keywords", [])
        addition = p.get("addition")
        reasoning = p.get("reasoning")
        auto_apply = p.get("auto_apply", False)
        failure_type = p.get("failure_type", "inclusion")

        status_label = "ready_for_auto_apply" if auto_apply else "pending_review"

        lines.append(f"## Proposal: {folder}/{target_file}")
        lines.append("")

        # Pattern description
        if failure_type == "inclusion":
            pattern_desc = (
                f"Content routed with low confidence from `{folder}` "
                f"({lifetime} occurrence{'s' if lifetime != 1 else ''})"
            )
        else:
            src = pair.split(" -> ")[0].strip() if " -> " in pair else folder
            pattern_desc = (
                f"Content from `{src}` mis-routed into `{folder}` "
                f"({lifetime} occurrence{'s' if lifetime != 1 else ''})"
            )

        lines.append(f"**Pattern:** {pattern_desc}")

        if examples:
            lines.append(f"**Examples:** {', '.join(examples)}")

        if suggested_kw:
            lines.append(f"**Suggested keywords:** {', '.join(suggested_kw)}")

        if addition:
            lines.append("**Suggested addition:**")
            lines.append(f"> {addition}")
            if reasoning:
                lines.append(f"**Reasoning:** _{reasoning}_")
        else:
            if p.get("llm_called"):
                lines.append("**Suggested addition:** _(LLM returned no usable result)_")
            else:
                lines.append("**Suggested addition:** _(dry-run — LLM not called)_")

        lines.append(f"**Status:** {status_label} (lifetime_seen: {lifetime})")
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)


def write_atomic(path: Path, content: str) -> None:
    """Write content atomically via a temp file."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate routing proposals from routing-recommendations.json"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Show what would change without writing (default)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually write proposals file",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Output structured JSON summary",
    )
    parser.add_argument(
        "--budget-usd",
        type=float,
        default=0.25,
        metavar="N",
        help="LLM budget cap in USD (default: 0.25)",
    )
    args = parser.parse_args(argv)

    # --apply overrides default --dry-run
    dry_run = not args.apply

    # Load recommendations
    if not RECS_FILE.exists():
        msg = f"[routing_learner] recommendations file not found: {RECS_FILE}"
        if args.json_output:
            print(json.dumps({"error": msg, "proposals": 0}))
        else:
            print(msg, file=sys.stderr)
        return 1

    try:
        recs_data = json.loads(RECS_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        msg = f"[routing_learner] failed to parse {RECS_FILE}: {exc}"
        if args.json_output:
            print(json.dumps({"error": msg, "proposals": 0}))
        else:
            print(msg, file=sys.stderr)
        return 1

    recs = recs_data.get("recommendations", [])
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    meter = compile_llm.CostMeter(budget_usd=args.budget_usd, label="routing_learner")

    verbose = not args.json_output
    if verbose and dry_run:
        print("[routing_learner] dry-run mode — LLM will NOT be called, proposals NOT written")

    proposals = process_recommendations(recs, meter, dry_run=dry_run, verbose=verbose)

    # Mark auto-apply in recommendations data (in-memory, not written back — just for proposals doc)
    auto_apply_count = sum(1 for p in proposals if p.get("auto_apply"))

    md_content = render_proposals_md(proposals, generated_at)

    if args.json_output:
        summary = {
            "generated": generated_at,
            "dry_run": dry_run,
            "total_recommendations": len(recs),
            "eligible": len(proposals),
            "auto_apply_ready": auto_apply_count,
            "proposals_written": False,
            "budget_usd": args.budget_usd,
            "cost_usd": round(meter.usd, 6),
            "proposals": [
                {
                    "pair": p["pair"],
                    "folder": p["folder"],
                    "target_file": p["target_file"],
                    "lifetime_seen": p["lifetime_seen"],
                    "addition": p.get("addition"),
                    "auto_apply": p.get("auto_apply", False),
                }
                for p in proposals
            ],
        }

        if not dry_run:
            write_atomic(PROPOSALS_FILE, md_content)
            summary["proposals_written"] = True
            summary["output_file"] = str(PROPOSALS_FILE)

        print(json.dumps(summary, indent=2))
    else:
        # Human-readable output
        if dry_run:
            print("\n[routing_learner] ── DRY RUN OUTPUT ──")
            print(md_content)
            print(f"\n[routing_learner] {len(proposals)} proposal(s) would be written to:")
            print(f"  {PROPOSALS_FILE}")
            print(f"[routing_learner] budget cap: ${args.budget_usd:.2f} "
                  f"(LLM not called in dry-run)")
        else:
            write_atomic(PROPOSALS_FILE, md_content)
            print(f"\n[routing_learner] wrote {len(proposals)} proposal(s) to:")
            print(f"  {PROPOSALS_FILE}")
            print(f"[routing_learner] LLM cost: ${meter.usd:.4f} / ${args.budget_usd:.2f} budget")
            if auto_apply_count:
                print(f"[routing_learner] {auto_apply_count} proposal(s) marked "
                      f"ready_for_auto_apply (lifetime_seen >= {AUTO_APPLY_THRESHOLD})")

    return 0


if __name__ == "__main__":
    sys.exit(main())
