# <Company> — Company Mission & Goals

**TEMPLATE — fill this in with your own strategy.** The real file is intentionally
not published in this template because it is business content, not code.

This is the north-star for the *company*. Every agent, compile pass, and synthesis
probe reads it to judge what matters and how to prioritize — findings are ranked by
how much they move these goals. It is distinct from `config/MISSION.md`, which is
the north-star for the *knowledge system itself*.

## Mission

One or two sentences. What the company is building, and for whom.

## How We Win

- The structural advantages you intend to press.
- Where you compete and where you deliberately don't.

## What We Optimize For

- The two or three outcomes that break ties when priorities conflict.
- Ordered — the first one wins arguments.

## How synthesis should use this

Tell the synthesis stage what a *useful* finding looks like for you: which
connections to chase, which to ignore, and how to rank what it surfaces
(e.g. "rank by impact × speed × ease"). `scripts/synthesize.py` injects this
section verbatim into every probe, so be concrete.
