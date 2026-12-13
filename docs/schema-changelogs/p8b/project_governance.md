# project_governance - P8b Task 8

Contract issues before: 23 (roles 19, type_examples 2, types 2). After: 0. Classes: PROJECT, MILESTONE, PERSON,
ORGANIZATION, RISK, ISSUE, ACTION, TECHNOLOGY, OBJECT, LOCATION (name), DECISION, PROJECT_EVENT (occasion).
PROJECT is `admit: always`. RISK, ISSUE and ACTION stay name classes (decision 1).

| change | before | after | why |
|---|---|---|---|
| STATE_CHANGE | occasion class | gone; replaced by PROJECT_EVENT | decision 1 / plan rule: no STATE_CHANGE class |
| PROJECT_EVENT | none | occasion class, closed types: status_change, scope_change (change), milestone_reached, go_live (progress), escalation (transition), review_meeting (governance); properties from_state, to_state, date_or_time (`valid_from`) | takes what STATE_CHANGE described |
| STATE_CHANGE properties what_changed, due_date | free text, `due` date | dropped | the CONCERNS relationship carries what changed; a change has no deadline |
| PROJECT_EVENT roles | PERSON state_of/affects/involves, MILESTONE triggered_by/resulted_from | PERSON/ORGANIZATION PARTICIPATES_IN, ORGANIZATION OWNS `who`; PROJECT, MILESTONE, RISK, ISSUE CONCERNS `about`; OCCURS_AT `where`; CAUSED_BY `why` (PROJECT_EVENT and DECISION to PROJECT_EVENT; effect to cause) | roles |
| DECISION types | `type_examples` (8) | closed `types:`: scope (scope_decision, prioritisation), approval (go_no_go, design_approval), resource, commercial, governance (escalation_outcome, policy_change) | closed types with families |
| DECISION property `made_by` | free text | dropped | the MADE relationship carries it |
| PERSON to DECISION | made, approved, escalated_to, influenced | MADE, APPROVED, RECEIVED_ESCALATION_OF `who` (ESCALATED_TO read backwards from PERSON's side, review); influenced dropped | an influence is not a decision role the reader asks for; no `about` fit without a second person |
| ORGANIZATION to DECISION | none | MADE `who` | a body can decide |
| PROJECT to DECISION | governed_by, impacted_by | removed from PROJECT; DECISION declares DIRECTS, AFFECTS_SCOPE_OF `about` | merged; UNLOCKS dropped as a near-synonym of DIRECTS |
| DECISION to MILESTONE | enables, delays, confirms | ENABLES, DELAYS, CONFIRMS `about` | distinct verbs kept, one role |
| guidance | none | DECISION and PROJECT_EVENT class guidance | says who is a relationship |

Judgment calls: the file had no `#` comments, so it was rewritten by a load/dump script (key order kept; long
descriptions re-wrapped). `property_aliases`: none. `test_shipped_schema_temporal.py` pinned STATE_CHANGE; it
now pins PROJECT_EVENT's `date_or_time` and the STATE_CHANGE `due_date` row is gone. 

## Pilot (kgx_story_sales, 2026-12-13)

One public deck from `test/data/docs/project_governance` (an executive governance pack), first ingest under
the new schema (linking mode), 319 s.

- Classes: PERSON 11, ORGANIZATION 6, TECHNOLOGY 4, MILESTONE 4, DECISION 3, PROJECT_EVENT 3, OBJECT 3,
  PROJECT 3, ISSUE 2, LOCATION 1, RISK 1.
- DECISION: 3 of 3 typed, dated and with a `who`. PROJECT_EVENT: 3 of 3 typed and dated, 2 with a `who` or
  `where`.
- Roles: who 8, about 8, why 3, where 1, none 23 (43 relationships).
- Drops: 3 (described_not_who 3), adjusted 2 (unstorable_value).

## P8c follow-up

| change | before | after | why |
|---|---|---|---|
| PROJECT_EVENT / MILESTONE guidance | `milestone_reached`, `go_live` overlapped MILESTONE status `achieved` | a planned or reached milestone is a MILESTONE with its status; the event types are kept for a stated day and CONCERN the MILESTONE | one fact, one class |
