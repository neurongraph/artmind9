# banking.policy - P8b Task 3

Base classes are unchanged (Task 1). Contract issues before: roles 10. After: 0. Classes: POLICY (name, `admit: always`),
POLICY_PROVISION (part, identifier `section`), REGULATORY_REFERENCE, RISK_CATEGORY, CONTROL_MEASURE, ROLE_RESPONSIBILITY,
PRODUCT, IDENTIFICATION_DOCUMENT (name), the 12 base classes (TRANSACTION and SAR occasion, the rest name).

| change | before | after | why |
|---|---|---|---|
| POLICY_PROVISION identity | `name` | `part`, `identifier: section`, `kind: occurrent` | provisions are numbered sections of the document, read from its structure; the policy notes number them (a "Core Requirements" list, numbered exception lists) |
| POLICY_PROVISION types | `type_examples` (10: mandatory_requirement, prohibition, obligation, reporting_obligation, record_retention_rule, training_requirement, review_schedule, notification_rule, response_timeframe, approval_requirement) | closed `types:` requirement, prohibition, procedure (family `obligation`); threshold, exception, retention (`limit`); responsibility (`authority`); definition (`general`) | closed list with families. `retention` added: the notes carry record-retention periods as their own rules. Reporting, training, review, notification and approval rules fold into requirement or procedure |
| POLICY_PROVISION properties kept | none declared as such | `section` (identifier), `threshold_amount` (`unit: GBP`), `deadline_days` (`unit: days`), `retention_years` (`unit: years`) | the figures a provision states; `threshold_amount` per the plan, the other two from the notes' deadlines and retention periods |
| POLICY_PROVISION properties removed | `provision_type`, `applies_to`, `timeframe`, `consequence_of_breach`, `verification_method`, `regulatory_source`, `exceptions`, `linked_control` | removed (8) | free text; the text is read from the document. `provision_type` is the type; `timeframe` became the two measures; `applies_to`, `regulatory_source`, `linked_control` are relationships |
| POLICY_PROVISION guidance | "Naming: name it by what it requires ... RIGHT/WRONG" | classification guidance: what makes a section a provision, what does not | code names parts |
| POLICY_PROVISION relationships | 13 targets, 40 names, none to itself | 13 targets, 1 name each, only to name classes (see below) | classification links one name per target |
| POLICY to POLICY_PROVISION | `contains`, `establishes`, `mandates`, `prohibits`, `reviews` on POLICY | removed; `PART_OF` declared on POLICY_PROVISION toward POLICY | artmind writes HAS_MEMBER only for titled lists; a numbered section needs the plain link, declared on the part because `classify.declared_relations` reads the part's side |
| POLICY_PROVISION to POLICY_PROVISION | `exception_to`, `overrides`, `related_to`, `strengthened_by` | removed | a part is not a link target of the classification call; cross-references are read from the text |
| POLICY_PROVISION to TRANSACTION, SAR | `governs`, `requires_monitoring_of`, `triggers_reporting_for`, `mandates_filing_of`, `defines_deadline_for` (no role) | removed | TRANSACTION and SAR are occasions, which a part cannot link to as a known name; POLICY keeps its links to them |
| POLICY to TRANSACTION | `mandates_monitoring_of`, `requires_reporting_of`, `governs` (no role) | `GOVERNS` `about` | roles; near-synonyms merged |
| POLICY to SAR | `mandates_filing_of`, `defines_obligations_for` (no role) | `MANDATES_FILING_OF` `about` | roles; near-synonyms merged |
| POLICY | no `admit` | `admit: always` | one mention matters |
| POLICY guidance | named provisions | says a mention is the instrument, not its provisions | provisions are parts now |
| Schema guidance | "All POLICY_PROVISION → CONTROL_MEASURE implementation links captured." | removed line | the link is `IMPLEMENTED_BY` on the part, no longer an extraction target of call 1 |

POLICY_PROVISION links kept (one name each): REGULATORY_REFERENCE `implements`, RISK_CATEGORY `addresses`, CONTROL_MEASURE
`implemented_by`, ROLE_RESPONSIBILITY `applies_to` and `enforced_by` (two meanings: who it binds, who polices it), CUSTOMER, ACCOUNT,
ACCOUNT_HOLDER `applies_to`, JOINT_ACCOUNT `governs`, KYC_VERIFICATION and AML_SCREENING `mandates`, FRAUD_ALERT
`mandates_response_to`, IDENTIFICATION_DOCUMENT `specifies_acceptable`, POLICY `part_of`.

Base classes: nothing in the 12 pointed at a policy part, so none changed. No `property_aliases` or `RIGHT:` text named a removed key
(the only one was the POLICY_PROVISION naming example, removed). No code or test reads a removed name.

## Pilot

Not run in this task (schema edits only).
