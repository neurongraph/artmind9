# Schema-led extraction P8b: the 17 packaged schemas — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** every packaged schema in `artmind/domains/schemas/` meets the schema-led contract
(`schema_validate.contract_issues(schema) == []`), family by family, each with a changelog table and a
pilot. Insights reads a person's relation to the narrator from the relationship as well as from the old
`relationship_to_*` property. Open mode still exists (P8c removes it), so nothing else changes.

**Architecture:** schema files only, plus one insights change. The rules are spec §11. P8a's
`contract_issues` gives the remaining work per schema. A new test, `test/test_p8b_contract.py`, lists
the schemas that are done. Each family task adds its schemas to `DONE`, and the test then requires zero
contract issues for them. Task 10 makes the list "all of them". The banking base classes (CUSTOMER,
ACCOUNT, … in `banking_schema.yaml` and repeated in each child) are rewritten once. A script in the task
copies them into the children and keeps each child's extra `relates_to` targets.

**Tech stack:** YAML, Python 3.14, pytest. No Neo4j and no LLM in tests. The pilots use real LLM calls
(`env -u ANTHROPIC_BASE_URL`) on the allowed pilot vaults.

**Decisions:** roadmap `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md`, "P8 schema
rework: decisions" items 1-5, plus the decisions taken for this plan (item 6, added in Task 0). Do not
reopen them.

---

## Decisions for P8b (user, 2026-12-13)

1. **Part classes only where documents number or title their sections:** contracts (TERM), banking.policy
   (POLICY_PROVISION), banking.sop_guides (PROCESS_STEP) and banking.products (TERMS_CLAUSE, FEE).
   project_governance, sales_collateral and technical_paper keep name classes (a part class is never
   offered to call 1, so a RISK or CAPABILITY mentioned in prose would be lost). For banking.risk_governance
   and banking.reference, pilot first and convert only if the pilot shows it pays. Each converted family's
   pilot reports its extra classification calls and their cost.
2. **`narrative_role` is not added to the packaged journal schema.** It stays on LOCATION and OBJECT, where
   it already is. On happenings, `emotional_significance`, `outcome`, `cause`, `motivation` and the
   `why`/`about` roles cover it. On name classes it changes per entry. brain01's ` voice` filename
   date pattern (`^(\d{4}-\d{2}-\d{2})(?: voice)?$`) is ported. The `preprocess:` binding stays vault-only.
3. **Pilot vaults:** kgx_bank_d (banking; public banking corpus notes may be copied in), kgx_brain_a
   (journal; private: counts only), kgx_story_sales (fiction, sales_collateral; general, project_governance
   and technical_paper with public `test/data/docs` files copied in). Contracts: the private contracts
   vault (shadow_audit_2026) through dry runs only (`review reextract --schema`, a scratch parts script
   kept outside the repo). **Nothing from it goes into the repo: counts only.**

## Rules every family task follows

- **Roles (§7.4, §11.2).** Every `relates_to` entry touching an occasion becomes `{name: X, role: R}`.
  - `who`: a person, team, organisation or system that acts, takes part or decides.
  - `where`: a place, a system an event happens in, or a venue.
  - `about`: what the occasion concerns (an entity, or another occasion).
  - `why`: a cause, usually another occasion.
  - Every occasion class needs at least one `who` or `where`. Add one where the class has none (for
    example `TEAM -[OWNED_BY who]-> INCIDENT_EVENT`, as kgx_bank_d's P6 schema does).
  - Merge near-synonym pairs (`TRIGGERS`/`LEADS_TO_FILING_OF`, `PRECEDES`/`FOLLOWED_BY`). Keep one name per
    meaning and keep the direction.
  - Name-to-name relationships keep the plain list form.
- **Types (§7.5, §11.1).** `type_examples:` becomes a closed `types:` map on every occasion, category and
  part class. Each type names its `family` (`detection: {family: discovery}`). Overlapping types between
  neighbouring classes are merged. A type that is really a status or a priority (`resolved`, `high_priority`
  on AUDIT_FINDING) becomes a property with closed `values:`, not a type.
- **STATE_CHANGE is never a class.** It becomes the type `state_change` (family `change`) of the schema's
  happening class.
- **No relationship properties.** The `(properties: …)` lines become distinct names with the same role
  (contracts: `MANAGES` / `EXECUTES` / `SUPPORTS`, role `who`).
- **Part classes (§11.1, skill Step 8b3):** `identity: part`, `identifier:` where the documents state one,
  a closed `types:` map, properties limited to measures (`unit:`) and closed values (`values:`), and no
  naming guidance.
- **Guidance:** per-class `guidance` says what a mention of this class is. Naming rules for occasions say to
  name what happened. Remove extraction-era workarounds that the linking calls make moot ("extract each
  row as its own entity", "skip …").
- **Keep** names, descriptions, temporal tags, `required`/`keep_reason`, `property_aliases`, `document_entity`
  and everything else not named above. Every edit is checked by `domains validate` and the suite.
- **Changelog:** `docs/schema-changelogs/p8b/<schema>.md`, one table per schema with the columns
  `change | before | after | why`. Counts and class names only, never document text.
- **Privacy:** public text only (banking corpus, fiction, sales, `test/data/docs`). The journal and contracts
  pilots report counts only.

## Which tests to run (user, 2026-12-13)

Family tasks edit schema files only, so run only the tests that read them (about 80 s, not about 6 min):

```bash
git grep -lE "domains/schemas|_schema\.yaml|DOMAIN_SCHEMAS_DIR|load_schema\(|scaffold_run_folder|skills/artmind-create-schema" -- 'test/*.py' > /tmp/p8b_schema_tests.txt
uv run --group dev pytest $(cat /tmp/p8b_schema_tests.txt) -q -p no:randomly -p no:cacheprovider
```

Add any test file that reads a name you removed (git grep for it). The full suite runs twice: after Task 9
(code change) and in Task 10.

## Pilot method (every family)

1. Copy the rewritten schema into the pilot vault's `.artmind/domains/schemas/`. This is a vault file, not
   the repo. Back up the vault's copy first to `/tmp/p8b_<vault>_<schema>.yaml`.
2. `cd <vault> && env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 artmind domains validate --domain D`:
   `contract_count` is 0.
3. `env -u ANTHROPIC_BASE_URL artmind ingest sync "<folder>" --reextract --match '<glob>'` on 3-5 documents.
4. Report:
   - `artmind extraction drops --domain D`: drop shares, with no reason over 5 %;
   - entity counts per class and type (Cypher, counts only);
   - `query happenings --domain D` row count, and the share of happenings with a `who` or `where` edge;
   - parts (where converted): parts per class, classification calls, est. cost (`effect.llm` / `job-status`).
5. `artmind extraction check --domain D --sample 4` against the pre-rewrite run where one exists
   (`--sampleFrom`). Claims and roles must not drop by more than 0.1. If they do, fix the schema and re-run
   before moving on.
6. The results go in the changelog file and the roadmap P8 row.

---

## Task 0: tracking test, changelog folder, decisions

**Files:** Create `test/test_p8b_contract.py`, `docs/schema-changelogs/p8b/README.md`. Modify the roadmap
(P8 decisions item 6 = the decisions above).

- [ ] **Step 1: Write the test**

```python
"""P8b: packaged schemas meet the schema-led contract, family by family (plan 2026-12-13 P8b)."""
from pathlib import Path

import pytest
import yaml

from artmind import schema_validate as sv

SCHEMAS = Path(__file__).resolve().parent.parent / "artmind" / "domains" / "schemas"
ALL = sorted(p.name.removesuffix("_schema.yaml") for p in SCHEMAS.glob("*_schema.yaml"))
#: Grows with each family task; Task 10 asserts it is ALL.
DONE = {"research_papers"}


@pytest.mark.parametrize("name", sorted(DONE))
def test_done_schemas_meet_the_contract(name):
    schema = yaml.safe_load((SCHEMAS / f"{name}_schema.yaml").read_text(encoding="utf-8"))
    assert sv.contract_issues(schema, name) == []
    assert sv.validate_schema(schema, sv.load_meta(), name) == []


def test_done_names_exist():
    assert DONE <= set(ALL)
```

- [ ] **Step 2:** `uv run --group dev pytest test/test_p8b_contract.py -q`: PASS (research_papers is
  chunks-only, so it has no contract issues).
- [ ] **Step 3:** Write `docs/schema-changelogs/p8b/README.md`. It holds one line per schema, the table
  format, and the privacy rule. Add `research_papers.md`: "chunks-only (`graph_extraction: false`); no
  change".
- [ ] **Step 4:** Add roadmap item 6 (the decisions above), then commit
  `docs(p8b): plan decisions, tracking test, changelog folder`.

## Task 1: banking base classes (banking_schema.yaml → every child)

**Files:** `artmind/domains/schemas/banking_schema.yaml` and the 8 `banking.*_schema.yaml`. Changelog
`banking.md`.

The 12 base classes: CUSTOMER, ACCOUNT, TRANSACTION, CARD, KYC_VERIFICATION, AML_SCREENING, SAR, FRAUD_ALERT,
ACCOUNT_HOLDER, JOINT_ACCOUNT, STANDING_ORDER, DIRECT_DEBIT. Occasions: TRANSACTION and SAR.

- [ ] **Step 1:** Rewrite the base classes in `banking_schema.yaml` under the rules:
  - TRANSACTION and SAR `types:` with families (TRANSACTION: `deposit`, `withdrawal`, `transfer` →
    `movement`; `fee_charge` → `charge`; the "suspicious / high_value / disputed / monitored" kinds are
    flags, not types, so they become a closed `flag` property with `values:`);
  - roles on every relationship touching them (`ACCOUNT -[RECORDS about]`, merged with `GENERATES` /
    `HAS_ASSOCIATED`; `SAR -[BASED_ON about]-> TRANSACTION`; `CUSTOMER -[SUBJECT_OF about]-> SAR`;
    `AML_SCREENING -[TRIGGERS why]` …);
  - one `who` per occasion: `CUSTOMER -[MADE who]-> TRANSACTION`, and an `ORGANISATION`/team filer for SAR
    if the schema has one. If not, `AML_SCREENING`'s team is not a class, so use `CUSTOMER` `about` plus
    `FRAUD_ALERT`/`AML_SCREENING` `why` and add the bank's reporting team as `who` only if a class
    exists. Document the choice in the changelog.
- [ ] **Step 2: Propagate.** Write a scratch script (not committed) that loads the root and each child. For
  every base class it sets the child's declaration to the root's, then adds back the child's extra
  `relates_to` targets (products: ELIGIBILITY_RULE, PRODUCT, TERMS_CLAUSE, FEE, INTEREST_RATE_TIER; policy:
  IDENTIFICATION_DOCUMENT, ROLE_RESPONSIBILITY; sop_guides: IDENTIFICATION_DOCUMENT) with roles where they
  touch an occasion, and keeps a child's own SAR `guidance`. It writes with `yaml.safe_dump(sort_keys=False,
  allow_unicode=True, width=110)` and asserts the class set of each file is unchanged. The packaged banking
  schemas have no comments, so a dump loses nothing. Check that with `grep -c '#'` before writing.
- [ ] **Step 3:** Run `contract_issues` over the 9 banking files (`uv run python -c`; `domains
  validate` reads the run folder's copies, not the packaged ones). The base-class issues are gone and the
  children's own-class issues remain.
- [ ] **Step 4:** Add `banking` to `DONE`, fix the tests this breaks (`test_shipped_schema_identity.py`
  `BANKING_OCCASIONS` stays; others as found), run the suite subset (`-k "schema or banking or mart or
  insights"`), then commit `feat(schemas): banking base classes meet the contract`.

## Task 2: banking.cases and banking.risk_governance (the occasion-heavy children)

**Files:** the two schemas, changelogs.

- [ ] **Step 1: banking.cases.** Port the role and family choices from kgx_bank_d's P6 schema
  (`~/artmind_vaults/kgx_bank_d/.artmind/domains/schemas/banking.cases_schema.yaml`: ACTED_BY/OWNED_BY
  `who`, OCCURRED_IN `where`, PART_OF_CASE `about`; INCIDENT_EVENT types with families including
  `transition`). That file is public test data. Then:
  - finish IMPACT_ASSESSMENT and RETENTION_DECISION (types, `who` = the team that assessed or decided);
  - **retention-decision fix** (roadmap P8 row): a decision table's rulings become a flat repeatable
    property or separate RETENTION_DECISION occasions, never one map (`data_category_actions`);
  - add an occasion class `ACCESS_REQUEST` (the customer's subject access / erasure request: `who` CUSTOMER,
    types `subject_access`, `erasure`, `rectification`);
  - CASE `-[HAS_EVENT about]`… becomes one `PART_OF_CASE` (about) from each occasion to CASE, and the
    duplicate pairs are merged;
  - CUSTOMER_COMPLAINT stays a name class.
- [ ] **Step 2: banking.risk_governance.**
  - AUDIT_FINDING: its `type_examples` mix kind and priority, so `types:` are the kinds (`gap`, `strength`,
    `observation`, `control_failure`), and `priority` (critical/high/medium/low) and `status`
    (open/partial/resolved) become `values:` properties.
  - GOVERNANCE_DECISION `types:` with families (`approval`, `rejection`, `deferral` → `outcome`;
    `policy_approval`, `risk_appetite_approval`, `budget_decision`, `charter_amendment`,
    `audit_plan_approval` → `approval_of`; `escalation` → `transition`).
  - Roles: AUDIT_FINDING's 44 relationships drop to about a dozen (`about` its targets, `who` DEPARTMENT/
    EMPLOYEE `OWNED_BY` / `ACCOUNTABLE`), and GOVERNANCE_DECISION gets `who` the committee or department.
- [ ] **Step 3: Pilot banking.cases** on kgx_bank_d's 4 `cases/` notes (pilot method). Compare with the P7
  smoke (claims 0.72 / roles 1.0 / dates 0.96 on `--sample 4`), with `--sampleFrom` the earlier run.
- [ ] **Step 4: Pilot risk_governance.** Copy the public `governance/` and `risk_compliance/` notes from
  `~/artmind_vaults/kgx_bank_a/` into kgx_bank_d (a new mapping `governance/** → banking.risk_governance`),
  then ingest 4 of them. Run a parts trial as well: a copy of the schema with ACTION_ITEM and RISK_METRIC as
  `identity: part`, re-extracted on the same notes. Report parts found, classification calls and cost
  against the name-class run. Convert only if parts are found in most notes and the action items stay
  linked (`about` from a finding). Record the decision in the changelog.
- [ ] **Step 5:** Add both to `DONE`, fix tests, then commit
  `feat(schemas): banking.cases and risk_governance meet the contract`.

## Task 3: banking.policy, sop_guides, products (part classes)

- [ ] **Step 1: banking.policy.** POLICY_PROVISION becomes `identity: part` with `identifier: section`
  (the provision number as written), `types:` (`requirement`, `prohibition`, `threshold`, `exception`,
  `responsibility` with families `obligation` / `limit` / `authority`), and properties limited to measures
  (`threshold_amount` with `unit`) and closed values. Its free-text properties go (the text is read from the
  document). POLICY's relationships to provisions are `HAS_MEMBER`, which artmind writes, so the
  declarations are removed. The other classes keep their identity.
- [ ] **Step 2: banking.sop_guides.** PROCESS_STEP becomes a part with `identifier: step` and types
  (`check`, `action`, `approval`, `handoff`, `record`). ESCALATION_LEVEL becomes a part with a `tier`
  measure. DECISION_POINT stays a name class. PROCESS_STEP's 61 relationships drop to the ones a part needs
  (to ROLE_ACTOR, COMPLIANCE_CHECKPOINT, DECISION_POINT).
- [ ] **Step 3: banking.products.** TERMS_CLAUSE becomes a part (`identifier: clause`; types `fees`,
  `interest`, `withdrawal`, `closure`, `eligibility`, `liability`). FEE becomes a part (`amount` with
  `unit`, `frequency` `values:`), from fee table rows. INTEREST_RATE_TIER stays a name class with measures.
- [ ] **Step 4: Pilot.** Copy the public `policies/` (policy_aml, policy_customer_identification and its
  v2), `guides/` and `products/` notes into kgx_bank_d with mappings, then ingest them. Report:
  - parts per class;
  - `query part` on one provision across the two policy versions (same key, history);
  - classification calls and cost against the name-class run (drops, extraction check).
- [ ] **Step 5:** Add the three schemas to `DONE`, fix tests (`test_banking_identities` learns the part
  classes), then commit.

## Task 4: banking.communications, organization, reference

- [ ] **Step 1:** Roles and types on the occasions these children declare: the base TRANSACTION and SAR,
  plus any of the child's own. organization and communications have no own occasions, so the only change
  is closed `types:` on any category class. reference: INCIDENT_TYPE and SEVERITY_LEVEL are vocabulary
  (name classes), and RATE_ENTRY rows are a parts candidate. Pilot reference with the public `reference/`
  notes (the interest rate schedules are versioned tables) and decide parts vs names as in Task 2 Step 4.
- [ ] **Step 2:** Pilot organization and communications on 2 notes each. Commit with all 8 children and
  the root in `DONE`.

## Task 5: personal_journal (port the asset form)

**Files:** `personal_journal_schema.yaml`, changelog. Tests: `test_journal_schema_guidance.py`,
`test_shipped_schema_identity.py` (`JOURNAL` map), `test_object_types.py`, and any test reading EVENT /
ACTIVITY / STATE_CHANGE from the packaged schema.

- [ ] **Step 1:** Replace the packaged schema's classes with the asset form
  (`artmind/skills/artmind-create-schema/assets/personal_journal_schema.yaml`): HAPPENING (occasion, 21
  types with families), PLAN, IDEA, EMOTION (category, closed types), PERSON with kin relationships, no
  `relationship_to_diarist`. Keep the packaged schema's `temporal`, `persona`, `guidance` and
  `property_aliases`, and update aliases that pointed at removed keys
  (`relationship_to_writer: relationship_to_diarist` goes). Port the ` voice` filename pattern (decision 2).
- [ ] **Step 2:** `diff` the class sets with the asset. Every difference is either deliberate and listed in
  the changelog, or removed.
- [ ] **Step 3: Pilot on kgx_brain_a** (private: counts only). Re-extract 5 notes. Report:
  - class and type counts;
  - the share of HAPPENING with `who`;
  - narrator kin edges count;
  - drops and the extraction check against the previous run.
  - Two runs over the same 3 notes: share of mentions with the same class and type (V1, §11.3).
- [ ] **Step 4:** Add to `DONE`, fix tests, commit.

## Task 6: fiction and general

- [ ] **Step 1: fiction.** Port the asset (EVENT with types and families, STATE_CHANGE removed, `who` /
  `why` roles), keeping the packaged extras. Changelog.
- [ ] **Step 2: general.**
  - EVENT and CLAIM keep `identity: occasion` with closed families: EVENT (`announcement`, `publication`,
    `launch`, `meeting`, `decision`, `milestone`, `incident`, `change` …), CLAIM (`finding`,
    `recommendation`, `prediction`, `argument`, `opinion`, `commitment`). The "transaction" and "crisis"
    overlaps are merged.
  - THING / PERSON / ORGANIZATION → EVENT: `who` (`PARTICIPATES_IN`, `ORGANISED`, `ANNOUNCED`).
  - LOCATION → `where` (`OCCURS_AT`, added).
  - CONCEPT → `about`.
  - EVENT → EVENT: `CAUSED` becomes `why`, `PART_OF` becomes `about`, and the `PRECEDED_BY` /
    `CONCURRENT_WITH` names go (time comes from valid time).
  - CLAIM: `who` (`MAKES`, `AUTHORED`), `about`, and `why` from METRIC/SOURCE via `SUPPORTED_BY`
    (`about`). CLAIM ↔ CLAIM relationships are kept with role `about`.
- [ ] **Step 3: Pilot on kgx_story_sales.**
  - fiction: the Copper Beeches pdf already there.
  - general: copy `test/data/docs/general/*` in, with mapping `general/** → general`.
  - Report as in the pilot method.
- [ ] **Step 4:** Add both to `DONE`, commit.

## Task 7: contracts (part classes, relationship names)

- [ ] **Step 1:**
  - TERM becomes `identity: part` with `identifier: clause_number`, `types:` (`payment`, `termination`,
    `liability`, `confidentiality`, `ip`, `service_level`, `definitions`, `governing_law`, `change_control`
    with families `money` / `exit` / `risk` / `info` / `service` / `general`), and measures (`notice_days`,
    `cap_amount` with `unit`).
  - CHARGE stays a name class (charges are named in prose and tables alike).
  - AMENDMENT stays a name class (`test_contracts_amendment_is_a_name`).
  - `responsible_for (properties: {task: manage|execute|support})` becomes `MANAGES` / `EXECUTES` /
    `SUPPORTS`. MILESTONE and DELIVERABLE are name classes, so these are plain list entries with no role.
  - `document_entity`, `property_aliases` and the comments are kept: this file has 6 comment lines, so edit
    it by hand with Edit, not a dump.
- [ ] **Step 2: Pilot, dry runs only, on shadow_audit_2026** (private: counts only).
  - `review reextract --domain contracts --chunk <5 chunk ids> --schema <new file>`, run inside that vault.
    It writes nothing. Report counts of entities per class, drops, and the shape diff counts.
  - Parts: a scratch script under `/tmp/p8b_parts_trial.py` (never committed) runs `structure.parse` →
    `parts.candidates.candidates` → `parts.classify.prompt` / `check` with `extraction.extract_with_retry`
    over one stored contract markdown. It prints parts per class and type, calls and characters sent.
- [ ] **Step 3:** Add to `DONE`, fix tests, commit.

## Task 8: project_governance, sales_collateral, technical_paper

Name classes stay (decision 1). Only occasions, roles and types change.

- [ ] **Step 1: project_governance.**
  - DECISION gets closed types with families.
  - STATE_CHANGE goes. A new occasion class `PROJECT_EVENT` (types `status_change` family `change`,
    `milestone_reached`, `escalation` family `transition`, `review_meeting`) takes what it described.
  - DECISION stays apart: a decision is a happening, but its `who` (MADE / APPROVED) and its `about`
    (PROJECT, MILESTONE) are what a reader asks for.
  - Roles on every relationship touching both occasion classes.
- [ ] **Step 2: sales_collateral.** EVENT types with families and roles (`about` OFFERING_SOLUTION and
  CLIENT, `who` ORGANIZATION / PERSON, `where` LOCATION). The PERSON `relationship_to_deal` and
  `relationship_to_offering` are properties, not relationship properties: keep them. The guidance says
  claims are the vendor's.
- [ ] **Step 3: technical_paper.** FINDING types with families, roles (`about` METHOD / MODEL / CONCEPT,
  `who` PERSON / ORGANIZATION as reporters, `why` none). METRIC links are `about`.
- [ ] **Step 4: Pilot on kgx_story_sales.**
  - sales: the 4 decks already there.
  - project_governance and technical_paper: copy `test/data/docs/project_governance/*` and 2 of
    `technical_paper/*` in, with mappings.
- [ ] **Step 5:** Add all three to `DONE`, commit.

## Task 9: insights reads the relation to the narrator from the relationship

**Files:** `artmind/insights/runner.py`, `artmind/insights/detectors/same_as.py`,
`artmind/insights/narrate.py`. Tests in `test/test_insights_*.py`.

The journal schema now holds `PERSON -[SPOUSE_OF]-> PERSON(narrator)` instead of
`relationship_to_diarist: spouse`.

- [ ] **Step 1: Failing tests.**
  - Same-as agreement: two PERSON candidates whose stated relation to the anchor is the same
    (`SPOUSE_OF`) agree; different relations (`SPOUSE_OF` vs `COLLEAGUE_OF`) disagree. This holds with no
    `relationship_to_*` property in the profile.
  - Circle input: a member with a relation to the anchor gets `relationship: "spouse_of"`.
  - Assert on the `pairs_to_compare` values and on `_circle_input` output, not on scores alone.
- [ ] **Step 2: Implement.**
  - In `runner._refresh`, after `load_anchor_relations`, add
    `entity_props[(cls, "relationship_to_anchor")] = {target_id: rel.lower()}` for every
    anchor relation whose `cls` is a `who` role class or PERSON. Several relations are joined sorted with
    `", "`.
  - In `same_as._run`, `props` includes `relationship_to_anchor` when present in `ctx.entity_props`.
  - In `narrate._circle_input`, `rel_props` includes it.
  - The old `relationship_to_*` property reading stays (v1 graphs); P8c decides its removal.
- [ ] **Step 3:** Bump `DETECTORS_VERSION`, run the insights tests and the suite subset, then commit
  `feat(insights): a relation to the narrator read from the relationship`.
- [ ] **Step 4: Pilot.** `artmind insights refresh --domain personal_journal --noNarrate` on kgx_brain_a
  after Task 5's re-extraction. Report the same-as candidates count and whether any agreement uses
  `relationship_to_anchor` (counts only).

## Task 10: gate, docs, suite, push

- [ ] **Step 1:** In `test/test_p8b_contract.py`, `DONE` becomes `set(ALL)` and a test asserts
  `DONE == set(ALL)`. Add the packaged schemas to `test_skill_assets_meet_the_contract`'s parametrisation,
  or merge the two tests.
- [ ] **Step 2:** `artmind domains validate` over the packaged folder (`uv run python` over
  `contract_issues`): 0 on all 17.
- [ ] **Step 3: Docs.**
  - CLAUDE.md: the schemas row says every packaged schema meets the contract, and points at the changelogs.
  - Roadmap P8 row: "**P8b built**" with the per-family pilot numbers.
  - `docs/schema-port-guide.md`: how to port a vault-only schema (generic steps: run `domains validate`,
    fix by code, pilot; no vault content).
  - `artmind-curate/references/tables.md` waits for P8c.
- [ ] **Step 4:** Full suite (`uv run --group dev pytest test/ -q -p no:randomly -p no:cacheprovider`), then
  `just dev-test-cypher ~/artmind_vaults/kgx_bank_d` (0 rejected). Regenerate the plugin fixtures if any CLI
  JSON changed (`ARTMIND_REGEN_PLUGIN_FIXTURES=1`, then `just obsidian-plugin-test`).
- [ ] **Step 5:** Commit, then push to `worktree-kg-extraction-review`. Do not merge.

## Self-review

- Spec §11.1 (identity, identifier, types and families, part properties, `admit`, prompts): Tasks 1-8;
  `admit: always` is set where one mention matters (CASE, CONTRACT, POLICY, PROJECT).
- §11.2 roles: every family task. §11.3 happenings: Task 5 (V1 test in its pilot). §11.4 parts: decision 1,
  Tasks 2-4 and 7. §11.5: P8a; the gate is Task 10.
- Roadmap item 5 (insights `relationship_to_*`): Task 9. The retention-decision fix and the access request
  class: Task 2.
- Not here, by decision: open mode removal, errors, legacy fallbacks, the `tables.md` fix (P8c).
