---
name: kb-pin
description: Pin (or unpin) a wiki page so the compiler reads its FULL source documents instead of compact evidence capsules — full fidelity for high-care pages. Use when the user says "pin <page>", "unpin <page>", "read full source for <page>", or "this page should use full documents".
---

# Pin a wiki page to full-source fidelity

Thin wrapper around the `kb` script. By default the wiki compiler reads compact
**evidence capsules** of each source (cheap, ~50–85% fewer tokens). A **pinned**
page instead reads the **full source bodies** — use it for pages where you want
maximum fidelity (dense legal, high-stakes deals, key markets). Pinned pages also
float to the top of their section list in the Explorer and are never auto-archived.

## Steps

1. Pin (read full source on next compile):
```bash
./kb pin add <page>
```
2. Unpin (back to capsules):
```bash
./kb pin remove <page>
```

`<page>` may be a path (`wiki/markets/mexico-cetes` or `teams/cfo/wiki/legal/...`)
or a bare slug (`mexico-cetes`). The command edits the page's `pin:` frontmatter,
then commits and pushes the owning repo (main or the nested private team repo) so
the compile host picks it up. If a slug matches more than one page it lists the
matches — pass the full path to disambiguate.

3. Report back which page was pinned/unpinned and that it takes effect on the next
   compile.
