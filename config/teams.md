# Team Definitions

Each team has an owner and read access to other teams. Every team can always read
its own tree plus `shared/`. This matrix is the human-readable companion to
`config/access.json` — keep the two in sync via `/team` (`scripts/team.py`).

## CEO
- **Owner:** _name_
- **Focus:** Strategy, vision, cross-functional synthesis
- **Reads:** CFO, CTO, CMO, Sales

## CFO
- **Owner:** _name_
- **Focus:** Finance, treasury, compliance, regulatory
- **Reads:** CEO, Sales

## CTO
- **Owner:** _name_
- **Focus:** Engineering, architecture, technical roadmap
- **Reads:** CEO, Sales

## CMO
- **Owner:** _name_
- **Focus:** Marketing, brand, content, competitive positioning
- **Reads:** CEO, Sales

## Sales
- **Owner:** _name_
- **Focus:** Pipeline, partnerships, outreach, deals
- **Reads:** CEO, CMO
