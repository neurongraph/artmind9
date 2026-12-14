# banking (document facts) - P9

Source: the recall check on banking_corpus-v2 (`docs/schema-changelogs/p9/README.md`, Findings, chunk-size
test). The claims gap is the schema: facts no declared class admits are never asked for. Three patterns, all
from public banking_corpus documents:

1. Every document opens with a metadata table (Document ID, Version, Effective and Review Date, Owner,
   Status, Supersedes, Approved by) and a version-history table.
2. Outcomes, milestones, commitments and exceptions ("the exception was logged on 2026-06-30", "migration
   completes by 2026-08-15", "37 inactive legacy mandates have no timestamp").
3. Competitor figures and ranks in training and pricing documents.

Added to the root `banking_schema.yaml` and copied into the 8 `banking.*` children (the YAML was edited as
text, not re-dumped, so the diff is only the new blocks). Existing classes are unchanged.

## Classes

| change | before | after | why |
|---|---|---|---|
| `DOCUMENT_VERSION` (all 9 files) | none | occasion, `admit: always`, closed `types:` `issued`, `revised` (family `revision`), `approved` (`approval`), `reviewed`, `scheduled_review` (`review`), `superseded`, `status_change` (`status`); properties `version`, `date` (`temporal: valid_from`), `change_summary`, `status`; `who` relationship to `DOCUMENT_OWNER` | version rows, approvals, status and review dates were dropped |
| `MILESTONE` (all 9 files) | none | occasion, `admit: always`, closed `types:` `deadline_met`, `deadline_due`, `delivered` (family `delivery`), `exception_logged`, `remediation_due` (`remediation`), `report_due` (`reporting`); properties `due_or_done_date` (`temporal: valid_from`), `state` (values met, missed, due, open, closed), `scope`; `who` relationship to `DOCUMENT_OWNER` | outcomes, deadlines, logged exceptions and reports due had no class |
| `DOCUMENT_OWNER` (all 9 files, deviation) | none | recurrent name class: the person, role or department named as author, owner or approver | the contract needs every occasion to have a `who` or `where`, and the children have no common person-like class. One shared class gives both new occasions their `who` everywhere |
| `MARKET_COMPARISON` (`banking.communications`, `banking.products`) | none | name class; properties `competitor`, `figure`, `metric`; plain `compared_with` relationship to PRODUCT | competitor rates and rank claims in the training manual and pricing guide |

## Per child: extra relationships

| child | DOCUMENT_VERSION `who` / `about` | MILESTONE `who` / `about` |
|---|---|---|
| banking | DOCUMENT_OWNER | DOCUMENT_OWNER |
| cases | PERSON, TEAM / CASE | PERSON, TEAM / CASE |
| communications | / TRAINING_MODULE, COMMUNICATION_TEMPLATE | / PRODUCT, TRAINING_MODULE |
| organization | ROLE_PERSON, ORGANIZATIONAL_UNIT / BUSINESS_RULE | same who / SYSTEM_APPLICATION |
| policy | ROLE_RESPONSIBILITY / POLICY | same who / POLICY, PRODUCT |
| products | / PRODUCT | / PRODUCT |
| reference | NOTIFICATION_CONTACT / PRODUCT | same who / PRODUCT |
| risk_governance | EMPLOYEE, DEPARTMENT / PRODUCT | same who / ACTION_ITEM, PRODUCT |
| sop_guides | ROLE_ACTOR / PROCESS | same who / PROCESS, PRODUCT |

Every file also keeps `DOCUMENT_OWNER` as a `who` target. The Document ID is a `version` property, never an
entity. `test_shipped_schema_identity.py` lists the two new classes as occasions.

## Contract issues

0 for all 9 banking schemas, before and after. Whether recall rises is measured by re-extracting the five
test documents and re-running `extraction check` (not done here).
