# banking.sop_guides - P8b Task 3

Base classes are unchanged. Contract issues before: roles 5. After: 0. Classes: PROCESS (name, `admit: always`), PROCESS_STEP (part,
identifier `step`), ESCALATION_LEVEL (part, identifier `level`), DECISION_POINT, COMPLIANCE_CHECKPOINT, ROLE_ACTOR, PRODUCT,
IDENTIFICATION_DOCUMENT, ADDRESS (name), the 12 base classes.

| change | before | after | why |
|---|---|---|---|
| PROCESS_STEP identity | `name` | `part`, `identifier: step` | the guides number their steps ("Step 1: Acknowledgment", "PART 1 ...") |
| PROCESS_STEP types | `type_examples` (13) | closed `types:` check, approval (family `control`); action, handoff (`execution`); record (`documentation`); escalation (`escalation`) | closed list with families; data_collection, verification, risk_assessment etc. fold into check or action |
| PROCESS_STEP properties kept | none as such | `step` (identifier), `duration_hours` (`unit: hours`), `necessity` (`values: mandatory, optional`), `channel` (`values: branch, online, system, manual`) | measures and closed values only |
| PROCESS_STEP properties removed | `step_number`, `actor`, `input`, `output`, `estimated_duration`, `channel`, `mandatory`, `tools_or_systems`, `failure_path` | free text removed: `step_number` (now `step`), `actor`, `input`, `output`, `tools_or_systems`, `failure_path`; `estimated_duration`, `mandatory`, `channel` replaced by the measure and closed values above | part text is read from the document |
| PROCESS_STEP relationships | 61 names over 17 targets | 4 names over 4 targets: ROLE_ACTOR `performed_by`, COMPLIANCE_CHECKPOINT `satisfies`, DECISION_POINT `leads_to`, PROCESS `part_of` | what a part needs; step order is read from the document, not stored as links; links to base classes (CUSTOMER, ACCOUNT, CARD, SAR, ...) and to PROCESS_STEP itself dropped |
| PROCESS_STEP guidance | "Name each step descriptively" | classification guidance | code names parts |
| ESCALATION_LEVEL identity | `name` | `part`, `identifier: level` | the matrix has numbered "Level 1" to "Level 5" sections |
| ESCALATION_LEVEL types | `type_examples` (8) | closed `types:` frontline, supervisor, department_head, executive, board (family `internal`); regulator, financial_ombudsman, law_enforcement (`external`) | closed list with families |
| ESCALATION_LEVEL properties | `level_number`, `authority`, `approval_limit`, `response_time`, `examples`, `escalation_trigger`, `escalates_to` | kept: `level` (identifier), `tier` (`unit: level`), `approval_limit` (`unit: GBP`), `response_hours` (`unit: hours`); removed: `level_number` (now `tier`), `authority`, `examples`, `escalation_trigger`, `escalates_to`, `response_time` (now `response_hours`) | measures only |
| ESCALATION_LEVEL relationships | ROLE_ACTOR (3), ESCALATION_LEVEL (2) | ROLE_ACTOR `handled_by`, PROCESS `part_of` | the chain is read from the order of the levels |
| ESCALATION_LEVEL guidance | "Naming: include the level number..." | classification guidance | code names parts |
| DECISION_POINT | links to PROCESS_STEP, ESCALATION_LEVEL | those two removed | a name class cannot be the target of a part's link in call 1; the link lives on PROCESS_STEP (`leads_to`) |
| PROCESS | links to PROCESS_STEP (5 names) and ESCALATION_LEVEL (2) | removed; `part_of` declared on the parts | same reason; PROCESS `admit: always` |
| PROCESS to SAR | `may_result_in_filing_of`, `includes_step_for` (no role) | `MAY_RESULT_IN_FILING_OF` `about` | roles (the 5 issues: PROCESS 2 + PROCESS_STEP 3; PROCESS_STEP to SAR removed with the step's trim) |
| Schema guidance | "full process step sequence ... followed_by" | step links to role, checkpoint and decision; order read from the document | `followed_by` no longer declared |

Base classes: nothing in the 12 pointed at a sop part. No `property_aliases`, document_entity or `RIGHT:` example named a removed key
except the ESCALATION_LEVEL naming example (removed). No code or test reads a removed name. Judgment: ROLE_ACTOR guidance still
says "All STEP → ROLE_ACTOR assignments captured" and keeps its own naming guidance, which is a name class and outside this task.

## Pilot

Not run in this task (schema edits only).

## Pilot (kgx_bank_d, 2026-12-13)

Three public guides (complaint resolution, escalation matrix, fraud investigation), linking mode, 705 s.

| measure | value |
|---|---|
| PROCESS_STEP / ESCALATION_LEVEL parts | 25 classified (complaint 4, escalation matrix 16, fraud 5) + 14 members |
| classified parts with a type | 25 of 25 (escalation levels: frontline, supervisor, department_head, executive, board, law_enforcement) |
| name classes | ROLE_ACTOR 40, PROCESS 5, DECISION_POINT 3, COMPLIANCE_CHECKPOINT 1 |
| drop log | 6 of 229 dropped (`not_admitted` 2.2 %) |

The complaint guide yields only 4 classified steps: its steps are prose paragraphs under headings, not a
numbered or titled list, so few candidates reach classification.
