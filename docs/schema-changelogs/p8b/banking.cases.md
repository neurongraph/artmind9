# banking.cases - P8b Task 2

Base classes come from Task 1 and are unchanged. Contract issues before: roles 30, types 3, type_examples 3.
After: 0. Classes: CASE (name), INCIDENT_EVENT (occasion), CUSTOMER_COMPLAINT (name), IMPACT_ASSESSMENT
(occasion), REMEDIATION_ACTION (name), RETENTION_DECISION (occasion), ACCESS_REQUEST (occasion, new), the 12 base
classes, and PERSON, TEAM, SYSTEM (name, `admit: always`, added for the `who`/`where` roles; copied from the
public pilot port). An `about` entry is declared on the occasion, pointing at its target; `role_slots` reads
either side.

| change | before | after | why |
|---|---|---|---|
| INCIDENT_EVENT types | `type_examples` | closed `types:` (detection, severity_classification, containment_action, forensic_referral, reconciliation_finding, escalation) with families, `escalation` is `transition` | an occasion needs closed types with families |
| INCIDENT_EVENT roles | none | ACTED_BY (PERSON) and OWNED_BY (TEAM) `who`, OCCURRED_IN (SYSTEM) `where`, PART_OF_CASE (CASE) `about` | every occasion needs a `who` or `where` |
| CASE to occasions | HAS_EVENT/TIMELINE_INCLUDES, HAS_ASSESSMENT/SCOPED_BY, SUBJECT_TO/HAS_HOLD_UNDER on CASE | removed; one PART_OF_CASE `about` from each occasion to CASE | duplicate pairs merged; direction is occasion to case |
| INCIDENT_EVENT order | FOLLOWED_BY, PRECEDES | dropped | order comes from valid time |
| INCIDENT_EVENT escalation | ESCALATES_TO (no role) | ESCALATED_FROM `why`, later event to earlier | the earlier event is the cause of the escalation |
| INCIDENT_EVENT to IMPACT_ASSESSMENT | PRODUCES, INFORMS | one CAUSED_BY `why`, declared on IMPACT_ASSESSMENT | the assessment happened because of the event |
| INCIDENT_EVENT to REMEDIATION_ACTION | LEADS_TO, PRECEDES | one LEADS_TO `about` | merged near-synonyms |
| IMPACT_ASSESSMENT types | `type_examples` (5) | `types:` initial_assessment, reconciled_assessment, scope_assessment, financial_impact_estimate (family `assessment`) | closed types |
| IMPACT_ASSESSMENT conflicting_count_assessment | type | dropped | a state; conflicts are detected by code |
| IMPACT_ASSESSMENT conflicts | CONFLICTS_WITH, PENDING_RECONCILIATION_WITH | dropped (RECONCILED_AGAINST kept as `about`) | conflicts are code's job; pending is a status |
| IMPACT_ASSESSMENT who | none | ACTED_BY, OWNED_BY `who`, OCCURRED_IN `where` | the team that assessed; the `reconciliation_status` property stays |
| IMPACT_ASSESSMENT to CUSTOMER/ACCOUNT | QUANTIFIES_IMPACT_ON | same name, `about` | roles |
| CUSTOMER_COMPLAINT to IMPACT_ASSESSMENT | REFERENCES, CITES | one REFERENCES `about` | merged |
| CUSTOMER_COMPLAINT types | type_examples include subject_access_request, erasure_request | those two removed, description and guidance point to ACCESS_REQUEST | data-right requests are now an occasion |
| RETENTION_DECISION types | `type_examples` (6) | `types:` legal_hold, regulatory_hold (`hold`); erasure_denial, partial_erasure, suppression_decision (`erasure`); hold_review (`review`) | closed types with families |
| RETENTION_DECISION map | property `data_category_actions` (map in one value), description "individual categories belong in its properties" | one RETENTION_DECISION per ruling: properties `data_category`, `action` (`retain`, `erase`, `suppress`, `restrict`), `basis`; description and guidance say so | a map folded into one value cannot be linked or dated |
| RETENTION_DECISION roles | RULES_ON_REQUEST_OF, CONCERNS (CUSTOMER); RETAINS_EVIDENCE_FOR/OF | CONCERNS `about` (CUSTOMER); RETAINS_EVIDENCE_FOR `about` (AML_SCREENING, SAR, TRANSACTION); ACTED_BY/OWNED_BY `who`; RULES_ON `why` to ACCESS_REQUEST | merged, roles |
| CUSTOMER_COMPLAINT to RETENTION_DECISION | INFORMS, TRIGGERS | one TRIGGERS `why` | merged |
| ACCESS_REQUEST | none | new occasion; types subject_access, erasure, rectification, restriction (`data_right`); `received_on` (valid_from), `deadline` (due); CUSTOMER MAKES_REQUEST `who`, PART_OF_CASE `about` | the customer's request to exercise a data right |
| CASE | no `admit` | `admit: always` | one mention matters |
| PERSON, TEAM, SYSTEM | none | name classes, `admit: always` | targets of the `who`/`where` roles |
| Schema guidance | relationships text named CASE to event/assessment/decision links | rewritten for PART_OF_CASE | removed relationships |

Judgment calls: ESCALATED_FROM is the declared name (reads later to earlier); `who` for IMPACT_ASSESSMENT and
RETENTION_DECISION uses the same PERSON/TEAM pair as INCIDENT_EVENT. Base-class relationships were not changed
except CUSTOMER gains MAKES_REQUEST to ACCESS_REQUEST.

## Pilot (kgx_bank_d, 2026-12-13)

The 4 public CASE-2026-041 notes, re-extracted with `ingest sync cases --reextract` (real LLM calls, 213 s).
The vault's copy carries `extraction: linking` (the packaged schema has no key, so it reads as open until
P8c). The vault's mart declaration needed `place: {class: SYSTEM}`: the schema now has two `where` classes
(SYSTEM, and ACCOUNT through TRANSACTION's ON_ACCOUNT), and the mart asks to name one.

| measure | P6 port (before) | P8b schema |
|---|---|---|
| contract issues | 47 | 0 |
| entities | 29 (7 classes) | 38 (9 classes) |
| ACCESS_REQUEST occasions | (no class) | 3, all with `who`, all dated |
| RETENTION_DECISION occasions | 4 | 6 (one per ruling), all with `who`, all dated |
| occasions typed | — | 20 of 20 |
| occasions with `who` or `where` | — | 18 of 20 (INCIDENT_EVENT 3 of 5) |
| relationship roles | who 13, about 17, none 34 | who 18, about 29, why 4, none 32 |
| drop log | 9 of 143 dropped | 6 of 164 dropped (`undeclared_relationship` 3.7 %) |
| `extraction check` (same 4 chunks as the P7 smoke) | claims 0.72, roles 1.0, dates 0.96 | claims 0.83, roles 0.96, dates 0.96 |

A first run without `extraction: linking` (open mode) wrote no roles at all (76 relationships, none with a
role): the contract only takes effect in linking mode, as P8c will make it.
