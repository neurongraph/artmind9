# general - P8b Task 6

Contract issues before: 61 (roles 57, types 2, type_examples 2). After: 0. Classes: THING, CONCEPT, METRIC,
SOURCE, PERSON, OBJECT, ORGANIZATION, LOCATION (name), EVENT, CLAIM (occasion). `PERSON`, `ORGANIZATION`,
`LOCATION`, `SOURCE` are `admit: always` (a single mention matters; they are targets of `who`/`where`/`about`).
The test conftest still seeds this schema with `extraction: open` prepended; unchanged.

| change | before | after | why |
|---|---|---|---|
| EVENT types | `type_examples` (12) | closed `types:` (10): communication (announcement, publication, launch), gathering (meeting), outcome (decision, milestone), disruption (incident), change, discovery, exchange (transaction) | closed types with families |
| EVENT merges | crisis, policy_change | into incident and change | overlapping types |
| CLAIM types | `type_examples` (10) | closed `types:`: evidence (finding, conclusion), advice (recommendation, commitment, warning), forecast (prediction, hypothesis), position (argument, opinion, assertion) | closed types with families |
| CLAIM property `claim_type` | free text | dropped | the type carries it |
| CLAIM property `who_makes_it`, EVENT property `participants` | free text | dropped | the `who` relationships carry them |
| THING/PERSON/ORGANIZATION to EVENT | participates_in, participated_in, attended, organised, announced, responded_to, caused, triggered, was_affected_by | PARTICIPATES_IN, ORGANISED, ANNOUNCED, RESPONDED_TO `who`; CAUSED `why` | merged; roles |
| WAS_AFFECTED_BY | THING to EVENT | AFFECTS declared on EVENT to THING, `about` | `role_slots` reads either side, and EVENT is the subject of the sentence |
| EVENT to LOCATION | none | OCCURS_AT `where` | where a happening took place |
| CONCEPT to EVENT | exemplified_by, relevant_to, triggered_by, changed_by | RELEVANT_TO, EXEMPLIFIED_BY `about` | merged to two |
| EVENT to EVENT | preceded_by, caused, led_to, concurrent_with, part_of, contradicts | CAUSED_BY `why` (effect to cause), PART_OF, CONTRADICTS `about` | order comes from valid time |
| THING/PERSON/ORGANIZATION to CLAIM | makes, is_author_of, authored, refutes, supports, challenges | MAKES, AUTHORED `who`; SUPPORTS, CHALLENGES, IS_SUBJECT_OF `about` (THING); refutes folded into challenges | merged |
| CONCEPT to CLAIM | central_to, supports, is_about, challenged_by, instantiates | IS_ABOUT, SUPPORTS, CHALLENGES `about` | merged |
| CLAIM to CLAIM | supports, contradicts, qualifies, strengthens, weakens, implies | SUPPORTS, CONTRADICTS, QUALIFIES `about` | strengthens and weakens merged, implies dropped |
| CLAIM to METRIC | supported_by, quantified_by, evidence_for, inconsistent_with | SUPPORTED_BY, INCONSISTENT_WITH `about` | merged |
| CLAIM to SOURCE | sourced_from, cited_in, derived_from, challenged_by | SOURCED_FROM, CHALLENGED_BY `about` | merged |
| CLAIM to EVENT | triggered_by, about, motivated_by, illustrated_by | ABOUT, TRIGGERED_BY `about` | merged |
| guidance | schema `relationships`; EVENT and CLAIM class guidance | rewritten for the new names; says who makes a claim is a relationship | removed relationships |

Judgment calls: the file had no `#` comments, so it was rewritten by a load/dump script (key order kept).
`property_aliases`: the schema has none.

## Pilot (kgx_story_sales, 2026-12-13)

The 2 public files from `test/data/docs/general` (a nursery rhyme and an investment deck), first ingest
under the new schema (linking mode). The deck's images got no description, because no local image model
was running. This does not affect the schema.

- Classes: CONCEPT 34, EVENT 10, CLAIM 6, PERSON 3, METRIC 2, ORGANIZATION 1, THING 1.
- EVENT: all 10 typed, 3 with a `who` or `where`, 3 dated. CLAIM: all 6 typed, none with a claimant (the
  deck states its claims without naming who makes them).
- Roles: about 25, who 3, why 3, none 35 (66 relationships).
- Drops: 1 (undeclared_relationship), none adjusted.
