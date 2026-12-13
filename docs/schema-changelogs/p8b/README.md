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
| banking.cases | [banking.cases.md](banking.cases.md) | schema done; piloted |
| banking.risk_governance | [banking.risk_governance.md](banking.risk_governance.md) | schema done; piloted, parts trial run (kept name classes) |
| banking.policy | [banking.policy.md](banking.policy.md) | schema done (part: POLICY_PROVISION); piloted |
| banking.sop_guides | [banking.sop_guides.md](banking.sop_guides.md) | schema done (parts: PROCESS_STEP, ESCALATION_LEVEL); piloted |
| banking.products | [banking.products.md](banking.products.md) | schema done (parts: TERMS_CLAUSE, FEE); piloted |
| banking.communications | [banking.communications.md](banking.communications.md) | schema done (roles, admit); piloted |
| banking.organization | [banking.organization.md](banking.organization.md) | no contract issues; admit only; piloted |
| banking.reference | [banking.reference.md](banking.reference.md) | schema done (roles, admit); piloted |
| personal_journal | [personal_journal.md](personal_journal.md) | schema done (one HAPPENING class); 5-note pilot |
| fiction | [fiction.md](fiction.md) | schema done (STATE_CHANGE is a type); pilot pending |
| general | [general.md](general.md) | schema done (closed EVENT and CLAIM types, roles); pilot pending |
| contracts | [contracts.md](contracts.md) | schema done (part: TERM; rel_properties gone); dry run and parts trial (private vault, counts only) |
| project_governance | [project_governance.md](project_governance.md) | schema done (STATE_CHANGE becomes PROJECT_EVENT, closed DECISION types, roles); pilot pending |
| sales_collateral | [sales_collateral.md](sales_collateral.md) | schema done (closed EVENT types, roles, vendor-claims guidance); pilot pending |
| technical_paper | [technical_paper.md](technical_paper.md) | schema done (closed FINDING types, roles); pilot pending |
