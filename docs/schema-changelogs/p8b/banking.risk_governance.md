# banking.risk_governance - P8b Task 2

Base classes come from Task 1 and are unchanged. Contract issues before: roles 72, types 2, type_examples 2.
After: 0. Class set and identities are unchanged: AUDIT_FINDING and GOVERNANCE_DECISION (occasion), RISK, ACTION_ITEM,
RISK_METRIC, REGULATORY_UPDATE, PRODUCT, EMPLOYEE, DEPARTMENT (name), plus the base classes. No class was added.

| change | before | after | why |
|---|---|---|---|
| AUDIT_FINDING types | `type_examples` mixing kind, priority and status (9) | `types:` control_gap, control_failure, repeat_finding (`gap`); observation (`observation`); strength (`strength`) | kinds only; the rest are properties |
| AUDIT_FINDING priority | property `severity` | property `priority`, `values: critical, high, medium, low` | the priority types were folded into it; `severity` is not named by aliases, guidance or code |
| AUDIT_FINDING status | property `resolution_status` (hint) | property `status`, `values: open, partially_resolved, resolved` | closed values |
| AUDIT_FINDING to RISK | IDENTIFIES_RISK_IN, ASSOCIATED_WITH, ESCALATED_DUE_TO, EVIDENCE_OF, REVEALS_GAP_IN | CONCERNS `about` | merged synonyms |
| AUDIT_FINDING to ACCOUNT, CUSTOMER, PRODUCT, TRANSACTION, KYC_VERIFICATION, AML_SCREENING, SAR, FRAUD_ALERT, STANDING_ORDER | 2-3 target-specific names each | CONCERNS `about` | merged synonyms |
| AUDIT_FINDING to RISK_METRIC | MEASURED_AGAINST, VIOLATES, SUPPORTS, DEMONSTRATES | MEASURED_AGAINST `about` | merged |
| AUDIT_FINDING to DEPARTMENT | IMPLICATES, ASSIGNS_REMEDIATION_TO, OWNED_BY | OWNED_BY `who` | merged |
| AUDIT_FINDING to EMPLOYEE | IDENTIFIES_TRAINING_GAP_FOR, ASSIGNS_ACCOUNTABILITY_TO | ACCOUNTABLE `who` | merged |
| AUDIT_FINDING to ACTION_ITEM | GENERATES, RESOLVED_BY, TRACKED_BY, REQUIRES | removed; ACTION_ITEM to AUDIT_FINDING RESOLVES `about` | one link, declared on the action item |
| AUDIT_FINDING to AUDIT_FINDING | RELATED_TO, REOCCURRENCE_OF, RESOLVED_BY, ESCALATED_FROM | REOCCURRENCE_OF `why` | the others are vague or duplicate RESOLVES |
| GOVERNANCE_DECISION types | `type_examples` (10) | `types:` approval, rejection, deferral (`outcome`); policy_approval, risk_appetite_approval, budget_decision, charter_amendment, audit_plan_approval (`approval_of`); escalation (`transition`); regulatory_response (`response`) | closed types with families |
| GOVERNANCE_DECISION to ACTION_ITEM, RISK, RISK_METRIC, REGULATORY_UPDATE, AUDIT_FINDING | 3-4 names each | CONCERNS `about` | merged |
| GOVERNANCE_DECISION to DEPARTMENT | ASSIGNS_OWNERSHIP_TO, HOLDS_ACCOUNTABLE | DECIDED_BY `who` | merged |
| GOVERNANCE_DECISION to EMPLOYEE | ASSIGNS_ACCOUNTABILITY_TO | ACCOUNTABLE `who` | role |
| RISK to TRANSACTION | PERTAINS_TO_TRANSACTIONS, MONITORS_FOR, GOVERNS | PERTAINS_TO_TRANSACTIONS `about` | role; merged |
| ACTION_ITEM to SAR, RISK_METRIC to SAR | AIMS_TO_IMPROVE_COMPLIANCE_OF; MEASURES_TIMELINESS_OF, TRACKS_VOLUME_OF | `about` (RISK_METRIC: TRACKS) | roles |
| Guidance | AUDIT_FINDING severity/resolution_status; "AUDIT_FINDING to ACTION_ITEM" link line | priority/status; ACTION_ITEM RESOLVES line | removed names |

Judgment calls: no committee class exists, so GOVERNANCE_DECISION `who` is DEPARTMENT (deciding body) and
EMPLOYEE. Every governance occasion has a `who`; AUDIT_FINDING has DEPARTMENT/EMPLOYEE.

## Pilot (kgx_bank_d, 2026-12-13)

Four public notes from the banking corpus (audit report Q4 2025, board risk committee minutes Q1 2026,
compliance bulletins 2026, risk appetite statement 2026), copied into kgx_bank_d under `governance/`, linking
mode, real LLM calls.

| measure | name classes (this schema) | parts trial (ACTION_ITEM, RISK_METRIC as `identity: part`) |
|---|---|---|
| entities | 101 (16 classes) | 162 |
| ACTION_ITEM / RISK_METRIC | 6 / 20 | 26 / 78 parts (in all 4 notes) |
| AUDIT_FINDING / GOVERNANCE_DECISION | 13 / 12, all typed; `who` or `where` on 10 / 5 | 12 / 12 |
| relationship roles | who 23, about 58, why 1, none 33 | who 18, about 32, none 49 |
| ACTION_ITEM RESOLVES an AUDIT_FINDING | (counted with the roles above) | 0 |
| drop log | 21 of 358 dropped, none over 5 % (bad_class 2.5 %) | 3 of 330 dropped |
| extraction prompt characters | 175 k | 255 k (+45 %; 4 classification calls) |
| ingest time | 785 s | 478 s |

**Decision: keep name classes.** The parts trial finds many more rows (the appetite tables' metrics, the minutes'
actions), but an action item lost its link to the finding it resolves: a part is classified from its own
text, and the finding is named elsewhere. The plan's rule (convert only when the action items stay linked)
is not met. RISK_METRIC as a part (threshold rows with units) is a candidate for later, once a part can be
linked to an occasion named in prose.

The vault's copy carries `extraction: linking` (before the default flipped). Its graph still holds the parts
trial's extraction; the next re-extraction of `governance/` restores the name-class shape.
