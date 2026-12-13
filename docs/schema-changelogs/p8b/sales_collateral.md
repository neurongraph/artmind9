# sales_collateral - P8b Task 8

Contract issues before: 10 (roles 8, type_examples 1, types 1). After: 0. Name classes unchanged (decision 1);
EVENT is the one occasion class.

| change | before | after | why |
|---|---|---|---|
| EVENT types | `type_examples` (8) | closed `types:`: launch (product_launch, announcement), engagement (conference, demo), evaluation (pilot, proof_of_concept), commercial (deal_event, deadline) | closed types with families |
| EVENT properties `event_type`, `key_participants` | free text | dropped | the type and the `who` relationships carry them |
| EVENT to OFFERING_SOLUTION | launched_at, demonstrated_at, evaluated_at, piloted_for | LAUNCHES, DEMONSTRATES, EVALUATES `about`; piloted_for folded into EVALUATES | a pilot is an evaluation; named from the event's side (review) |
| EVENT to CLIENT | involves, triggered, milestone_for | CONCERNS `about`, TRIGGERED_BY `why`; involves dropped; milestone_for dropped | a client taking part is the client's PARTICIPATES_IN (`who`), so `involves` would give one fact two roles; a cause is `why` (review) |
| CLIENT/ORGANIZATION/PERSON to EVENT | none | PARTICIPATES_IN `who` | who took part |
| EVENT to LOCATION | none | OCCURS_AT `where` | where it happened |
| guidance | none | schema `entities` guidance: claims are the vendor's own; EVENT class guidance | spec 11.4 (promotional text) |

Kept: PERSON `relationship_to_deal` and ORGANIZATION `relationship_to_offering` (entity properties).
Judgment calls: no `#` comments, so rewritten by load/dump (descriptions re-wrapped). `property_aliases`: none.
No `admit` change.

## Pilot (kgx_story_sales, 2026-12-13)

The 4 public decks in the vault's `sales_collateral/` folder, re-extracted under the new schema (linking
mode), 478 s. The pilot ran before the review renamed the EVENT relationships (LAUNCHED_AT to LAUNCHES and
the others; INVOLVES to CONCERNS; TRIGGERED_BY to `why`), so its edge names are the old ones.

Graph, before → after:

- EVENT 12 → 10: all typed before and after; with a `who` or `where` 0 → 10; dated 6 → 6.
- Roles: 624 relationships, none with a role → who 18, about 10, none 133 (161 relationships).
- Entities fell from 322 to 115 (CAPABILITY 69 → 16, BENEFIT 50 → 6, TECHNOLOGY 62 → 37). Linking keeps only
  what it can tie to the vocabulary and the text, and the open pipeline had kept many near-duplicate
  capability and benefit names. Whether a question now misses one is not measured yet (P9 runs the
  question sets).
- Drops: 5 (undeclared_relationship 3, not_admitted 2), none adjusted.

## P8c follow-up

| change | before | after | why |
|---|---|---|---|
| EVENT type `proof_of_concept` | separate type in family evaluation | folded into `pilot` (guidance: "pilot or proof of concept") | near-duplicate types |
