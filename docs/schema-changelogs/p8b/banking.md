# banking (base classes) - P8b Task 1

The 12 base classes of `banking_schema.yaml` (CUSTOMER, ACCOUNT, TRANSACTION, CARD, KYC_VERIFICATION,
AML_SCREENING, SAR, FRAUD_ALERT, ACCOUNT_HOLDER, JOINT_ACCOUNT, STANDING_ORDER, DIRECT_DEBIT) are rewritten
once and copied into the 8 `banking.*` children. Identities are unchanged (TRANSACTION and SAR `occasion`,
the rest `name`). The root now has 0 contract issues. The children still carry issues on their own classes
(later tasks).

## Root

| change | before | after | why |
|---|---|---|---|
| TRANSACTION types | `type_examples` (8 names) | closed `types:`: `deposit`, `withdrawal`, `transfer`, `payment` (family `movement`), `fee_charge` (`charge`), `reversal` (`correction`) | an occasion class needs a closed `types:` with families |
| TRANSACTION flags | types `suspicious_transaction`, `high_value_transaction`, `disputed_transaction`, `monitored_transaction` | property `flag`, `values: [suspicious, high_value, disputed, monitored]` | these are states of a transaction, not kinds |
| TRANSACTION `transaction_type` | property, hint `deposit \| withdrawal \| transfer \| fee_charge \| suspicious \| disputed` | removed (replaced in place by `flag`) | it repeated `type` for the kinds and the flags for the rest; no `property_aliases` or `RIGHT:` text named it |
| SAR types | `type_examples`: `sar_obligation`, `sar_filing_deadline`, `internal_sar`, `external_sar`, `sar_confidentiality` | closed `types:`: `internal_sar`, `external_sar` (family `report`) | the other three are the properties `filing_obligation`, `filing_deadline`, `confidentiality_rule` |
| CUSTOMER - SAR | `filed_about`, `concerns` (no role) | `SUSPECTED_IN` (`who`) | the suspected party takes part in the report |
| CUSTOMER - TRANSACTION | none | `MAKES` (`who`) | the transaction needs a `who` |
| ACCOUNT - TRANSACTION | `records`, `generates`, `has_associated` | `ON_ACCOUNT` (`where`), ACCOUNT stays the source | one meaning; the account is where the transaction happens |
| AML_SCREENING - TRANSACTION | `monitors`, `screens_for_patterns_in` | `SCREENS` (`about`) | near-synonyms |
| AML_SCREENING - SAR | `triggers`, `leads_to_filing_of` | `TRIGGERS` (`why`) | near-synonyms; the screening is the cause |
| FRAUD_ALERT - TRANSACTION | `triggered_by`, `raised_on` | `RAISED_ON` (`about`) | near-synonyms |
| SAR - TRANSACTION | `triggered_by`, `based_on_evidence_from` | `REPORTS` (`about`) | near-synonyms |

Occasion check: TRANSACTION has `who` (MAKES) and `where` (ON_ACCOUNT); SAR has `who` (SUSPECTED_IN).
No other relationship pairs were merged (name-to-name lists keep their plain form). No class `guidance`
or `description` named a removed relationship or property, so no prose changed.

## Children (propagated)

Each `banking.*` file got the root's declaration for the 12 base classes. Kept per child:

| child | kept |
|---|---|
| policy | KYC_VERIFICATION to IDENTIFICATION_DOCUMENT; SAR to ROLE_RESPONSIBILITY (`FILED_BY`, `REVIEWED_BY`, now role `who`) |
| sop_guides | KYC_VERIFICATION to IDENTIFICATION_DOCUMENT and ADDRESS |
| products | CUSTOMER to ELIGIBILITY_RULE / PRODUCT; ACCOUNT to INTEREST_RATE_TIER / PRODUCT / TERMS_CLAUSE; TRANSACTION to FEE / TERMS_CLAUSE (names upper-cased, role `about`); CARD to FEE / PRODUCT / TERMS_CLAUSE; KYC_VERIFICATION to ELIGIBILITY_RULE / PRODUCT; ACCOUNT_HOLDER to TERMS_CLAUSE; JOINT_ACCOUNT to ELIGIBILITY_RULE / TERMS_CLAUSE |
| others | nothing extra |

No child had its own SAR `guidance`; every child now has the root's. The YAML was re-dumped, so long
strings are reflowed.

## Contract issues by code, before and after

| file | before | after |
|---|---|---|
| banking | roles 15, types 2, type_examples 2 | 0 |
| banking.cases | roles 45, types 5, type_examples 5 | roles 30, types 3, type_examples 3 |
| banking.communications | roles 26, types 2, type_examples 2 | roles 11 |
| banking.organization | roles 15, types 2, type_examples 2 | 0 |
| banking.policy | roles 27, types 2, type_examples 2 | roles 10 |
| banking.products | roles 20, types 2, type_examples 2 | 0 |
| banking.reference | roles 20, types 2, type_examples 2 | roles 5 |
| banking.risk_governance | roles 87, types 4, type_examples 4 | roles 72, types 2, type_examples 2 |
| banking.sop_guides | roles 20, types 2, type_examples 2 | roles 5 |

The remaining issues name child classes (for example `POLICY` to TRANSACTION, `TRAINING_MODULE` to SAR):
a child-class relationship with a base occasion needs a role. Later tasks give them one.
