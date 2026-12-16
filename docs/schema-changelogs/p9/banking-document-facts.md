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


## Recall re-test (2026-12-14)

The same five public documents (pricing guide, open-banking outcome note, product training manual,
interest-rate schedule, change-of-address SOP), re-extracted in a scratch copy at the current chunk
size (7500, 12 chunks) with these schemas; same vocabulary, writer and judge:

| Schemas | claims | roles | dates | observations |
|---|---|---|---|---|
| before (P8b) | 0.54 | 0.54 | 0.32 | 412 |
| after (this change) | 0.58 | 0.67 | 0.63 | 284 |

New-class observations: DOCUMENT_VERSION 20, MILESTONE 13, MARKET_COMPARISON 6, DOCUMENT_OWNER 10.
Dates nearly double and roles rise 13 points. Claims rise only 4 points, and total observations fall
from 412 to 284: what the new classes displaced is not yet examined. Not yet applied to
banking_corpus-v2 (a vault's schemas are its own files: `artmind init --force --schema NAME`).

## Applied to banking_corpus-v2 (2026-12-16)

The nine schemas copied into the vault (it held exactly the pre-change files), and the same five
documents re-extracted in the vault with `ingest sync --reextract` (12 chunks, 5 files ok, 0 failed),
then scored with the same check:

| Run | claims | roles | dates | observations |
|---|---|---|---|---|
| vault before (P8b schemas) | 0.54 | 0.54 | 0.32 | 422 |
| scratch copy, this change (2026-12-14) | 0.58 | 0.67 | 0.63 | 294 |
| vault, this change | 0.63 | 0.69 | 0.62 | 316 |

New-class observations: DOCUMENT_VERSION 24, DOCUMENT_OWNER 11, MILESTONE 10, MARKET_COMPARISON 6.

**What the drop in observations is.** Almost all of it is one document, the change-of-address
SOP (303 → 171 observations): PROCESS_STEP 174 → 31, ESCALATION_LEVEL unchanged at 17. The 174 counted every checklist line,
sub-heading and option ("Option 1: In-Person (Branch)", 69 lines starting `[ ]`). The re-extract
keeps the nine numbered steps, the joint-account steps and the closing checklist, and drops the
sub-headings and repeated checklists. Claims still rise, so the dropped observations were not
holding facts the check finds. Other classes moved by a few observations each. The benchmark was
not re-run (user, 2026-12-16: these five documents only).
