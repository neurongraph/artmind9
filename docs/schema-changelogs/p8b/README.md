# P8b schema changelogs

One file per packaged schema rewritten in P8b (plan
`docs/superpowers/plans/2026-12-13-schema-led-extraction-p8b-schemas.md`), with what changed and why,
plus the pilot result.

Table format:

| change | before | after | why |
|---|---|---|---|

Privacy: class, type and relationship names and counts only. Never document text. The journal and
contracts pilots run on private vaults, so they report counts.

| Schema | File | Status |
|---|---|---|
| research_papers | [research_papers.md](research_papers.md) | no change (chunks-only) |
| banking (base classes) | [banking.md](banking.md) | root done; children keep own-class issues |
