# banking.communications - P8b Task 4

Base classes are unchanged (Task 1). Contract issues before: roles 11. After: 0. Name classes kept (decision from the
risk_governance pilot: parts lose their links to things named in prose); no part or category classes, so no `types:` needed.

| change | before | after | why |
|---|---|---|---|
| COMMUNICATION_TEMPLATE to TRANSACTION | `triggered_by`, `notifies_about`, `confirms` (no role) | `TRIGGERED_BY` `why`, `NOTIFIES_ABOUT` `about` | roles; `confirms` merged into `NOTIFIES_ABOUT` (near-synonym) |
| TRAINING_MODULE to SAR | `teaches_filing_of`, `trains_obligation_to_report`, `covers_confidentiality_of` (no role) | `TEACHES_FILING_OF` `about`, `COVERS_CONFIDENTIALITY_OF` `about` | roles; `trains_obligation_to_report` merged into `TEACHES_FILING_OF` |
| WARNING_SIGN to TRANSACTION | `identified_in`, `pattern_observed_in`, `triggered_by` (no role) | `IDENTIFIED_IN` `about`, `TRIGGERED_BY` `why` | roles; `pattern_observed_in` merged into `IDENTIFIED_IN` |
| COMPLIANCE_OBLIGATION to SAR | `mandates_filing_of`, `defines_deadline_for` (no role) | both kept, `about` | roles |
| COMMUNICATION_TEMPLATE, TRAINING_MODULE | no `admit` | `admit: always` | a named template or module matters on one mention |

Merges: CONFIRMS into NOTIFIES_ABOUT, TRAINS_OBLIGATION_TO_REPORT into TEACHES_FILING_OF, PATTERN_OBSERVED_IN into IDENTIFIED_IN.
Schema guidance names no removed relationship. Base classes: only own-class links added to nothing; none changed.

## Pilot

kgx_bank_d, linking mode, the 2 public communications notes (call centre script and customer letters):

- 46 observations and 79 relationships kept.
- Classes: COMPLIANCE_OBLIGATION 21, WARNING_SIGN 7, COMMUNICATION_TEMPLATE 4, TEMPLATE_VARIABLE 3, AML_SCREENING 2,
  TRANSACTION 2, DIRECT_DEBIT 2, STANDING_ORDER 2, ACCOUNT 1, KYC_VERIFICATION 1, PRODUCT 1.
- Both TRANSACTION occasions are typed; neither has a `who` or `where` (the notes describe a process, not one
  customer's payment). Roles: about 1, none 32.
- Dropped 11 of 136 items: bad_class 7 (5.1 %: the model offered STANDING_ORDER, ACCOUNT and FRAUD_ALERT, name
  classes, as occasions or labels; the check dropped them as it should), undeclared_relationship 2,
  span_missing 1, unlinked_endpoint 1. The bad_class share is just above the 5 % line; it comes from one
  script, and the schema is right, so no change.
