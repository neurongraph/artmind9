# sales_collateral - P8b Task 8

Contract issues before: 10 (roles 8, type_examples 1, types 1). After: 0. Name classes unchanged (decision 1);
EVENT is the one occasion class.

| change | before | after | why |
|---|---|---|---|
| EVENT types | `type_examples` (8) | closed `types:`: launch (product_launch, announcement), engagement (conference, demo), evaluation (pilot, proof_of_concept), commercial (deal_event, deadline) | closed types with families |
| EVENT properties `event_type`, `key_participants` | free text | dropped | the type and the `who` relationships carry them |
| EVENT to OFFERING_SOLUTION | launched_at, demonstrated_at, evaluated_at, piloted_for | LAUNCHED_AT, DEMONSTRATED_AT, EVALUATED_AT `about`; piloted_for folded into EVALUATED_AT | a pilot is an evaluation |
| EVENT to CLIENT | involves, triggered, milestone_for | INVOLVES, TRIGGERED_BY `about`; milestone_for dropped | merged; direction of TRIGGERED fixed to the event's cause |
| CLIENT/ORGANIZATION/PERSON to EVENT | none | PARTICIPATES_IN `who` | who took part |
| EVENT to LOCATION | none | OCCURS_AT `where` | where it happened |
| guidance | none | schema `entities` guidance: claims are the vendor's own; EVENT class guidance | spec 11.4 (promotional text) |

Kept: PERSON `relationship_to_deal` and ORGANIZATION `relationship_to_offering` (entity properties).
Judgment calls: no `#` comments, so rewritten by load/dump (descriptions re-wrapped). `property_aliases`: none.
No `admit` change. Pilot: pending.
