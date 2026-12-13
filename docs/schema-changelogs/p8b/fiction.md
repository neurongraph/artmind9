# fiction - P8b Task 6

Contract issues before: 17 (roles 12, types 2, type_examples 2, rel_properties 1). After: 0. Classes: PERSON,
LOCATION, OBJECT, ORGANIZATION, CONCEPT (name), EVENT (occasion). The classes and relationships come from the
`artmind-create-schema` fiction asset, which already met the contract; the packaged file took it whole.

| change | before | after | why |
|---|---|---|---|
| STATE_CHANGE | a second occasion class | removed; type `state_change` (family `change`) of EVENT | a state change is a happening, not a class |
| EVENT types | `type_examples` (14) | closed `types:` (15 with `state_change`), families encounter, crime, reveal, pursuit, resolution, change, other | an occasion needs closed types |
| PERSON to EVENT | `participates_in (properties: {role: ...})`, `emotions_felt`, `causes`, `solves` | INVESTIGATES_EVENT, VICTIM_OF, PERPETRATES, WITNESSES, HELPS_IN, SOLVES `who`; CAUSES `why` | role as a relationship name, not a link property |
| EVENT roles | `occurs_at` (no role) | OCCURS_AT `where`; INVOLVES_OBJECT, EXPRESSES, RESOLVES `about`; TRIGGERED_BY, RESULTED_FROM `why` | every occasion relationship needs a role |
| EVENT property | `who_was_involved` | dropped | the `who` relationships carry it |
| CONCEPT relationships | `other:` target with expressed_through, resolved_by, triggers, resolves | PERSON: involves, motivates; the event links sit on EVENT | wrong target key; roles on the occasion side |
| guidance | PERSON, EVENT, CONCEPT | rewritten to say what a mention is; names removed relationships no more | match the new shape |

Kept from the packaged file: all name-class properties and the schema `guidance.relationships`. No
packaged-only property or top-level key was lost (the diff to the asset was classes and relationships only).

## Pilot (kgx_story_sales, 2026-12-13)

One public story from `test/data/docs/fiction`, re-extracted under the new schema (linking mode).

Graph, before → after:

- EVENT 28 + STATE_CHANGE 11 → EVENT 30 (state changes are now EVENT types). All 30 typed; all 30 with a
  `who` or `where`; none dated (the story gives no calendar dates, as expected).
- Roles: 312 relationships, none with a role → who 53, where 22, why 20, about 17, none 106 (386 relationships).
- Drops: 11 (described_not_who 6, unlinked_endpoint 3, not_admitted 2), none adjusted.

Extraction check, the same 4 chunks (`--sampleFrom`):

| | before | after |
|---|---|---|
| claims | 0.644 | 0.605 |
| roles | 0.714 | 0.759 |
| dates | 0.281 | 0.211 |

The claims the judge extracts change between runs (155 before, 146 after), and the scores per chunk move in
both directions (one chunk 0.57 → 0.73, another 0.60 → 0.46). The date counts are small (23 and 27). On 4
chunks these differences are within run-to-run noise, so they are not a confirmed regression. Check again on
a larger sample in P8c.
