# banking.reference - P8b Task 4

Base classes are unchanged (Task 1). Contract issues before: roles 5. After: 0. Name classes kept (decision from the
risk_governance pilot: parts lose their links to things named in prose), including RATE_ENTRY; INCIDENT_TYPE and
SEVERITY_LEVEL stay `type_examples` name classes (vocabulary; the contract needs `types:` only on occasion, category, part).

| change | before | after | why |
|---|---|---|---|
| INCIDENT_TYPE to TRANSACTION | `disrupts`, `may_involve_suspicious`, `triggers_investigation_of` (no role) | all three kept, `about` | roles; no merge, the meanings differ |
| CUSTOMER_GUIDE_ITEM to TRANSACTION | `explains_processing_of`, `describes_monitoring_of` (no role) | both kept, `about` | roles |
| RATE_ENTRY | no `admit` | `admit: always` | one published rate entry matters |

No merges. Schema guidance names no removed relationship.

## Pilot

Not run in this task (schema edits only); parts-vs-names for RATE_ENTRY left as names.
