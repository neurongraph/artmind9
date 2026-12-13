# personal_journal (P8b)

Ported from the skill asset (`artmind/skills/artmind-create-schema/assets/personal_journal_schema.yaml`),
which already met the contract. Before: 10 classes, 61 contract issues. After: 8 classes, 0 issues.
Pilot on a private vault: pending (counts only).

| change | before | after | why |
|---|---|---|---|
| EVENT removed | occasion class, 12 `type_examples` | merged into HAPPENING | one occasion class (roadmap P8 decision 2) |
| ACTIVITY removed | occasion class, 10 `type_examples` | merged into HAPPENING | same |
| STATE_CHANGE removed | occasion class, 5 `type_examples` | HAPPENING type `state_change` (family `change`) | a change is a kind of happening |
| HAPPENING added | - | `identity: occasion`, 21 closed `types`, each with a family (social, leisure, home, work, health, milestone, change) | typed occasion |
| EVENT types to HAPPENING | celebration, conflict, achievement, appointment, visit, outing, work_event, social_gathering, routine_disruption, health_incident, conversation, milestone | same names | kept |
| ACTIVITY types to HAPPENING | domestic, exercise, work, study, creative, social, care, leisure, commute, errand | domestic, exercise, work_task, study, care, leisure, commute, errand; `creative` and `social` fold into leisure / social_gathering | the asset's list |
| STATE_CHANGE types to HAPPENING | mood_shift, relationship_change, plan_started, plan_ended, status_change | `state_change` | one type |
| PLAN | 8 `type_examples`, `who_involved`, `urgency` empty | 8 closed `types` with families; `urgency` has a hint; `who_involved` dropped (a `who` relationship) | asset |
| PLAN `timeframe` | `temporal: valid_from` | unchanged | kept |
| EMOTION | `type_examples` | closed `types` (12) | asset: category identity |
| OBJECT | `types` | unchanged; text says a trip or meal is a HAPPENING | asset |
| `relationship_to_diarist` (PERSON, ORGANIZATION) | property | removed; relation to the diarist is a relationship to the narrator's PERSON | decision 2 |
| PERSON kin relationships | `married_to`, `related_to`, `spends_time_with`, ... | `spouse_of`, `parent_of`, `child_of`, `sibling_of`, ... plus role relationships to HAPPENING and PLAN | asset |
| Relationships with roles | plain names | `who`, `where`, `why`, `about` on HAPPENING, PLAN | roles |
| Kept from packaged: HAPPENING | EVENT/ACTIVITY/STATE_CHANGE properties | `date_or_time` (`temporal: valid_from`), `outcome`, `emotional_significance`, `cause`, `is_recurring` from the asset, plus `from_state` and `to_state` (state_change only) | meaningful on a happening |
| Kept from packaged: IDEA | `trigger`, `significance`, `conviction` | kept next to the asset's `status` | still meaningful |
| Kept from packaged: ORGANIZATION | `frequency_of_mention` | kept next to `org_type`, `sentiment` | still meaningful |
| Kept from packaged: PERSON relations | `visits`, `went_to` to LOCATION | kept | `went_to` is named by the schema guidance (companions, independent travel) |
| Dropped properties | PERSON/ORGANIZATION `relationship_to_diarist`; LOCATION `place_type`, `who_associated_with`; EVENT `participants`; ACTIVITY `who_involved`, `purpose`, `frequency`, `emotional_valence`; STATE_CHANGE `what_changed`; PLAN `who_involved` | removed | the asset drops them (relationships or duplicates) |
| `property_aliases` | 5 entries | `relationship_to_writer: relationship_to_diarist` removed (target gone); the other 4 kept (targets exist) | alias targets must be declared |
| `temporal.document_patterns.valid_from` filename | `^(\d{4}-\d{2}-\d{2})$` | `^(\d{4}-\d{2}-\d{2})(?: voice)?$` | a voice-note transcript `<date> voice.md` is dated too (decision 2) |
| first_line pattern, `persona`, `subject`, `description`, `temporal` rest, guidance | - | unchanged | guidance named no removed class |

## Pilot (private journal pilot vault, 2026-12-13)

Counts only; no names or text from the vault are recorded here.

Extraction check on the same 5 chunks, the old schema against the new one:

| | old | new |
|---|---|---|
| claims | 0.954 | 0.984 |
| roles | 0.986 | 1.0 |
| dates | 0.80 | 0.95 |

5 sampled notes re-extracted under the new schema (linking mode):

- 30 HAPPENING occasions: all 30 typed, all 30 dated, 26 with a `who` or `where`.
- Roles on the new relationships: who 33, where 23, why 14, about 11. The rest of the graph (124 notes not
  re-extracted) still holds the old ACTIVITY, EVENT and STATE_CHANGE classes, with no roles.
- Drop log over the 4 notes that logged one: 26 dropped (unlinked_endpoint 20, not_admitted 3,
  undeclared_relationship 2, described_not_who 1), none adjusted.

Insights (`insights refresh --noNarrate`, after the 5-note re-extraction, with DETECTORS_VERSION 6):

- The narrator holds stated relations to 107 PERSON and 44 ORGANIZATION entities. These are read as
  `relationship_to_anchor`, beside the v1 `relationship_to_diarist` property that the older notes still carry.
- 69 same-as pairs scored. 15 of them have a relation to the narrator on both sides, so the new key
  takes part in their agreement. 37 same-as findings were reported.

Not yet run: a full re-extraction of the vault, and the two-run class and type agreement check.
