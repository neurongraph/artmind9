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
Pilot pending.
