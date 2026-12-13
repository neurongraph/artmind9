# banking.products - P8b Task 3

Base classes are unchanged except their extra links to TERMS_CLAUSE and FEE, which moved (below). Contract issues before: 0 (no roles
issues in this child); `part` classes add none. After: 0. Classes: PRODUCT, PRODUCT_FEATURE, INTEREST_RATE_TIER, ELIGIBILITY_RULE, FAQ_ITEM
(name), TERMS_CLAUSE (part, identifier `clause`), FEE (part, no identifier), the 12 base classes. PRODUCT has no `admit` (the plan
names POLICY and PROCESS only).

| change | before | after | why |
|---|---|---|---|
| TERMS_CLAUSE identity | `name` | `part`, `identifier: clause` | the terms number their clauses ("2.1 Eligibility", "3.1 Making Deposits") |
| TERMS_CLAUSE types | `type_examples` (10) | closed `types:` fees, interest (family `money`); withdrawal, closure (`operation`); eligibility (`access`); liability, dispute (`risk`); general (`general`) | closed list with families |
| TERMS_CLAUSE properties | `clause_summary`, `customer_rights`, `bank_obligations`, `customer_obligations`, `time_limits`, `applies_to_products`, `regulatory_basis`, `exception_or_caveat` | kept `clause` (identifier) and new `time_limit_days` (`unit: days`); the eight removed | free text; `time_limits` is now a measure; `applies_to_products` is the `APPLIES_TO` link |
| TERMS_CLAUSE to TERMS_CLAUSE | `supersedes`, `relates_to`, `modifies`, `exception_to` | removed | a part is not a link target; versions carry supersession |
| TERMS_CLAUSE guidance | "includes time_limits when stated" | classification guidance | code names parts |
| FEE identity | `name` | `part`, no identifier | fee table rows carry no number |
| FEE types | `type_examples` (7) | closed `types:` account_fee, transaction_fee, card_fee, service_fee, penalty_fee, overdraft_fee with families `account`, `payment`, `card`, `service`, `penalty`, `credit` | closed list; `maintenance_fee` and `closure_fee` fold into account_fee / service_fee |
| FEE properties | `fee_amount`, `trigger_event`, `frequency`, `applies_to_products`, `conditions`, `comparison_note` | `amount` (`unit: GBP`), `frequency` (`values: one_off, monthly, annual, per_transaction`); the rest removed | `fee_amount` becomes the measure; `trigger_event`, `conditions`, `comparison_note`, `applies_to_products` are free text |
| FEE frequency values | hint `one-time \| per_transaction \| monthly \| annual` | `one_off` | the plan's spelling |
| FEE guidance | named fee_amount, trigger_event | classification guidance: a row naming a service and its charge, including a no-charge row | free-text names removed |
| FEE to PRODUCT_FEATURE | `charged_for`, `waived_for`, `enables` | `charged_for` | one name per target |

Links moved onto the part classes (a name class cannot be a call-1 target of a part, and `classify.declared_relations` reads the part's side):

| from (name class) | removed | now declared on |
|---|---|---|
| PRODUCT | FEE (`charges_fee`, `waives_fee`, `applies_fee_for`), TERMS_CLAUSE (`governed_by`, `includes_term`, `subject_to`) | FEE `charged_on` PRODUCT; TERMS_CLAUSE `applies_to` PRODUCT |
| ACCOUNT | TERMS_CLAUSE (`subject_to`, `governed_by`) | TERMS_CLAUSE `applies_to` ACCOUNT |
| ACCOUNT_HOLDER | TERMS_CLAUSE (`governed_by`, `subject_to`) | TERMS_CLAUSE `applies_to` ACCOUNT_HOLDER |
| JOINT_ACCOUNT | TERMS_CLAUSE (`governed_by`, `subject_to`) | TERMS_CLAUSE `applies_to` JOINT_ACCOUNT |
| CARD | TERMS_CLAUSE (`governed_by`), FEE (`incurs_fee_for`) | TERMS_CLAUSE `applies_to` CARD; FEE `charged_on` CARD |
| TRANSACTION | FEE (`TRIGGERS`, `INCURS`, `SUBJECT_TO`), TERMS_CLAUSE (`GOVERNED_BY`, `SUBJECT_TO`) | not moved: TRANSACTION is an occasion, which a part cannot link to as a known name. The transaction keeps `who` (MAKES) and `where` (ON_ACCOUNT) from the base |
| INTEREST_RATE_TIER | TERMS_CLAUSE (`governed_by`, `calculated_per`) | TERMS_CLAUSE `governs` INTEREST_RATE_TIER |
| ELIGIBILITY_RULE | TERMS_CLAUSE (`enforced_by`, `referenced_in`) | TERMS_CLAUSE `sets` ELIGIBILITY_RULE |
| FAQ_ITEM | TERMS_CLAUSE (`clarifies`, `summarises`), FEE (`explains`, `references`) | TERMS_CLAUSE `clarified_by` FAQ_ITEM; FEE `explained_by` FAQ_ITEM |
| PRODUCT_FEATURE | none | FEE `charged_for` PRODUCT_FEATURE (already on FEE) |

Schema guidance: the "PRODUCT charges_fee FEE" and "PRODUCT → TERMS_CLAUSE" lines are replaced by a line saying fees and clauses link to
their product when the text says so. No `property_aliases` or `RIGHT:` text named a removed key. No code or test reads a removed name.
INTEREST_RATE_TIER stays a name class.

## Pilot

Not run in this task (schema edits only).

## Pilot (kgx_bank_d, 2026-12-13)

Two public notes (product pricing guide 2026, SmartSaver terms and conditions), linking mode, 512 s.

| measure | value |
|---|---|
| FEE parts | 43, all typed (pricing guide 34: transaction 17, service 6, account 5, card 5, penalty 1; T&C 9) |
| TERMS_CLAUSE parts | 35 classified (all in the T&C) + 6 members; types: general 16, liability 5, closure 4, interest 3, fees 3, dispute 2, eligibility 1, withdrawal 1 |
| name classes | PRODUCT 7, INTEREST_RATE_TIER 6, PRODUCT_FEATURE 4 |
| drop log | 1 of 167 dropped |
| `query part --path Eligibility` | TERMS_CLAUSE 2.1, type `eligibility`, family `access` |

`query part` failed on every part with an entity before 079fc00a (an `ORDER BY` on an unprojected variable
after `collect`); found here. `general` is the largest TERMS_CLAUSE type (16 of 35): the types may need a
`definitions` / `account_operation` split when more T&C documents are seen.
