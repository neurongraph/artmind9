# contracts - P8b Task 7

Contract issues before: 2 (the two `responsible_for` relationship properties). After: 0. Classes: CONTRACT, AMENDMENT (name, `admit: always`),
ORGANIZATION, PERSON, CHARGE, DELIVERABLE, MILESTONE, SYSTEM (name), TERM (part, identifier `clause_number`). `document_entity.classes` is
[AMENDMENT, CONTRACT]: TERM was not listed, so no change.

| change | before | after | why |
|---|---|---|---|
| TERM identity | `name` | `part`, `identifier: clause_number` | contracts number their clauses |
| TERM types | `type_examples` (14) | closed `types:` payment, invoicing (family `money`); termination (`exit`); liability, indemnity (`risk`); confidentiality, data_protection (`info`); intellectual_property (`ip`); service_level (`service`); definitions, governing_law, general (`general`); change_control (`change`) | closed list with families; indexation, volume_discount, exit, governance, insurance, warranty, force_majeure fold into general or the nearest type |
| TERM properties | `reference_as_written`, `clause_reference`, `category`, `summary`, `trigger_condition`, `notice_period`, `cap_amount`, `cap_percentage`, `currency`, `applies_from`, `applies_until` | `clause_number` (identifier), `notice_days` (`unit: days`), `payment_days` (`unit: days`), `cap_amount` (`unit: contract currency`); the other nine removed | free text and dates are not measures; `clause_reference` is the identifier; `category` is the type |
| TERM to TERM | `overrides`, `depends_on`, `cross_references`, `defined_in` | removed | a part is not a link target; citations are written by code |
| TERM guidance | naming rules (what to name, when to skip boilerplate) | classification guidance | code names parts |
| CONTRACT, AMENDMENT admit | none | `admit: always` | one mention matters |
| `responsible_for (properties: {task})` | ORGANIZATION to DELIVERABLE and MILESTONE | `manages`, `executes`, `supports` | no relationship properties |
| PERSON `responsible_for` to MILESTONE | `responsible_for` | `manages`, `executes`, `supports` (also toward DELIVERABLE) | same three names for who acts |
| relationships guidance | RESPONSIBILITY MATRIX asked for `properties.task`; CHANGES line named `replaces_term`, `deletes_term` | names `manages`, `executes`, `supports`; clause changes are not extracted | the roles are names now; code writes `AMENDS` from citations |

Links moved onto TERM (a name class cannot be a call-1 target of a part; `classify.declared_relations` reads the part's side):

| from (name class) | removed | now declared on |
|---|---|---|
| CONTRACT | `contains_term` | TERM `part_of` CONTRACT |
| ORGANIZATION | `bound_by`, `benefits_from`, `obligated_under`, `waives` | TERM `binds` ORGANIZATION |
| AMENDMENT | `adds_term`, `replaces_term`, `deletes_term` | TERM `introduced_by` AMENDMENT; no `AMENDS` on TERM (code writes it from citations) |
| CHARGE | none (the TERM side already held them) | TERM `triggers_charge`, `caps_charge`, `governs_charge` kept |

Properties removed from TERM are not named by `property_aliases` or a `RIGHT:` example. No code or test reads a removed name or `responsible_for`.

## Pilot

Pilot: pending (dry run on a private vault, counts only).
