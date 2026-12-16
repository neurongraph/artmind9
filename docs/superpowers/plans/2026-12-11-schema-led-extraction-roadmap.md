# Schema-led extraction: implementation roadmap

Spec: `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` (all choices C1-C11 decided).
Evidence: `docs/kg-extraction-study/` (notes 06-17, register `00-status.md`).
Baseline to return to: tag `baseline/pre-schema-led-extraction` (master `2e41940e`).

The spec spans nine subsystems. Each gets its own plan, written just before it is built, so every plan
reads the code as the previous plans left it. Each plan ends in working, tested software and its own
commit series on its own branch, merged to master only when its plan is done.

## Plans and order

| # | Plan | Spec | Depends on | Ships |
|---|---|---|---|---|
| P1 | **Schema contract** (`2026-12-11-schema-led-extraction-p1-schema-contract.md`, written) | §7.1, §7.2, §7.5, §11.1, §11.2, §11.5 | — | `identity: part`; one identity-tools gate; `types:` with families; `relates_to` entries with roles; `identifier:`; property `unit:` / `values:`; `admit:`; `citations:`; validate checks. Existing schemas stay valid. |
| P2 | Structure tree, structure-aware passages, `query part` | §6.2, §9.3 | P1 | `artmind/structure.py`; `structure.json` in staging; `passages.split` on the tree (`SPLIT_VERSION` 2); `artmind query part` (text by path / number; part identity added in P5). |
| P3 | Domain vocabulary | §6.3, §10 | P1 | `domains/vocabulary/<domain>.yaml` store; `artmind vocabulary propose/list/show/accept/merge/rename/split/reject` (tier 1, `--dryRun`, `effect`); admission rules; promotion and rekey in staging; kin words split (C11); narrator and name corrections read from it. |
| P4a | **Linking pipeline** (`2026-12-11-schema-led-extraction-p4a-linking.md`, built) | §6.1, §6.3 (items 1, 2, 4), §6.4, §6.6, §6.8, §7.4, §7.6, §8.1 | P1, P3 | `extraction: linking` switch; per-chunk candidates; call 1 linking (mentions, labels, occasions with role edges; proposed and described names document-scoped) and call 2 relationships as the `entities` / `relationships` steps; code checks + drop log (`drops.json`, job row, `job-status`); `_derivation`; occasion dates by code first (C6), undated occasions precision `none`; `role` / `_derivation` merged on `RELATES_TO`; no canonicalisation call in linking mode; deletes `artmind/experiments/`. |
| P4b | **Document identity and vocabulary upkeep** (`2026-12-11-schema-led-extraction-p4b-document-identity.md`, built) | §6.3 (item 3), §6.7, §10.2 promotion, §10.3, §10.4 (ingest reporting) | P4a | document-scoped candidates across chunks; proposed-name variant folding by code + narrowed canonicalisation call (C3) with described-person same-as (B7); staged observations rekeyed after review decisions (`merged_ids`, `split_from`/`split_alias`) with dry-run effect; promotion (C1c); pending names in `ingest sync` / `job-status`; `retrieve_vocabulary` / `named_classes` retired for every caller; dotted-child vocabulary decided; alias-equals-other-name check; `vocabulary propose`'s except narrowed; occasion `:Entity` `_derivation` merge. |
| P5 | Parts (split: **P5a** (`2026-12-12-schema-led-extraction-p5a-parts.md`, built 2026-12-12) = identifier keys, candidates, classification, keys, members; **P5b** (`2026-12-12-schema-led-extraction-p5b-citations-and-part-lookup.md`, built 2026-12-12) = part links, citations, `query part` identity + trim, title-like clause openers in `structure.py`) | §6.5, §7.3, §8.2, §8.3 | P1, P2, P4a | part candidates from the tree; classification call; part keys (identifier, number + title, version-scoped); members (`HAS_MEMBER`); citations (`AMENDS` / `REFERS_TO`); identifier-property keys for every kind; `query part` gains identity, members, citations; **`artmind-query` skill**: when to use `query part` for clause text, history across versions and `AMENDS` ("what amended 12.3"), and listing questions ("all approval thresholds") answered from part entities by class / type / family rather than vector search. |
| P6 | **Readers** (`2026-12-12-schema-led-extraction-p6-readers.md`, built 2026-12-12; study bugs F1-F3 folded in as Tasks 9-11) | §9 | P1, P4 (P5 for parts) | mart by role, family, derivation; `query happenings` by role; insights (transition family, narrator anchor, schema classes); answerability; `entity-context` / patterns show role and derivation; `views validate` warnings; every hard-coded class / predicate in note 15 §9 removed; **`artmind-query` skill** (and its references) updated to match: stated vs inferred (reading the tag, "the documents state" vs "it appears", `--inferred`); presence and participation questions through the who / where / about / why roles and occasions, never named predicates (WENT_TO); occasions named by what happened, undated ones confined to their document, happenings by role; identity (narrator from the vocabulary, document-scoped names until promoted, described people linked only by same-as review, why `entity-resolve` can show a scoped twin); general phrasings ("obligations", "authority limits") mapped to type families. Lands before P9's benchmark runs, which measure it. |
| P7 | Extraction check | §6.8, §13 | P4 | `artmind extraction check` (sampled reconstruction) and drop-log summary in a new `extraction` group. **Built** (plan `2026-12-12-schema-led-extraction-p7-extraction-check.md`): `artmind/extraction_check/`, commands `extraction drops` and `extraction check`. **Smoke 2026-12-12** (public `cases/` notes, 16 calls): `extraction drops` on kgx_bank_d (linking) 143 items, 9 dropped (`undeclared_relationship` 4.2 %, `bad_class` 2.1 %), none over 5 %; kgx_bank_a (open) warned, no drop log. `extraction check --sample 4`: kgx_bank_d claims 0.72 / roles 1.0 / dates 0.96; kgx_bank_a on the same 4 chunks (`--sampleFrom`) 0.88 / 0.96 / 0.96, so linking recovers 0.16 fewer claims, mostly one chunk (0.38 vs 0.85, 16 vs 32 facts). One small sample, not a verdict; P9 runs 30 chunks per corpus. **Low chunk explained** (retention decision note): 3 RETENTION_DECISION labels dropped as `bad_class`, a `data_category_actions` map dropped unlogged, and the class says to fold rulings into one entity. Fixed eda06f10 (occasion-type labels become occasions; labels/occasions only in the prompt when declared) and 8c410fc6 (`unstorable_value` in the drop log). Re-extracted: 4 decision occasions (was 2), claims 0.38 -> 0.54. The rest (duplicate copies, records retention, subject access, the access request) waits on the P8 schema rework. |
| P7b | **Undated occasion twins** (`2026-12-12-schema-led-extraction-p7b-undated-twins.md`) | §7.4, §8.1, §9 | P6 | Decided with the user 2026-12-12 ("Undated occasion twins: decisions" below): an undated (or coarser-dated) occasion mention is **linked** to its dated twin with `SAME_AS` (member → canonical), never merged; a sweep (same-as detector) finds candidates on evidence; strong unique matches link automatically, the rest are proposals in the same-as review queue; readers take the date from the canonical and never copy it; readers that count happenings resolve members to their canonical. Built before P8 so P8's schema choices rest on measured evidence. **Built 2026-12-12** (Tasks 1-9, three review rounds): `artmind/twins.py`, `sameas twins` / `sameas unlink`, daily sweep in serve and admin-ui, readers fold `SAME_AS {mode:'link'}` members, Curate lists linked twins with Unlink. **Pilot on kgx_bank_d** (banking.cases, no LLM): 17 occasions scanned; first dry run gave 1 link / 1 proposal against 4 / 2 expected, because a dated twin's longer wording of a value (`basis`) counted as a contradiction; fixed (`values_compatible`, bf10ab3f), then 4 links and 1 proposal. The plan's second proposal (the failed-download removal) has no candidate: its `event_type` and `outcome` differ from the forensic-referral occasion, so it stays undated (correct: one is the count adjustment, the other the referral). Real run: `happenings --match count` 4 rows: the two dated canonicals with 2 and 1 members, plus the proposed and the unmatched undated mention (no before-count was taken), mart `fact_happening` keyed by canonicals (mention counts 3 and 2), `entity-resolve` rows show `same_as_role`, timeline / listing / pattern7 / catalogue / orient / `insights refresh --noNarrate` run clean. Two Cypher syntax errors the mocked tests could not see were found and fixed (358dbf03): the var-length link pattern in happenings, and `ON CREATE SET` after `SET` in the unlink tombstone (an unlink had saved `same_as.yaml` before failing; the tombstone is now written first). Unlink then re-sweep: the pair stays unlinked. `STRONG_NAME` / `PROPOSE_NAME` untuned. |
| P8 | Schema rework | §11 | P1, P4, P5, P7b | Design discussion held 2026-12-12: undated twins moved to P7b (before P8). P8 also takes the retention-decision fix found by the P7 check: a decision table's rulings become parts or flat repeatable properties (never one map: `data_category_actions`), and a class for the customer access request. Depends on P7b. all 17 packaged schemas rewritten; `extraction: linking` made the default and the switch removed; `artmind-create-schema` skill and references; vault-only schema ports documented. **P8a built 2026-12-13** (plan `2026-12-13-schema-led-extraction-p8a-contract-ahead.md`): `contract_issues` with codes (513 warnings on the 17 packaged schemas: roles 438, types 36, type_examples 35, rel_properties 4), `domains validate` `contract_warnings` / `contract_count`, `linking/run.py`, `update draft` and `review reextract` on the linking calls (one real `update draft` on kgx_bank_d: 2 entities, vocabulary link for the team, an `IMPACT_ASSESSMENT` occasion with 3 properties, 1 `who` edge, no drops), the create-schema skill and its two assets at zero contract issues. **P8b built 2026-12-13** (plan `2026-12-13-schema-led-extraction-p8b-schemas.md`, changelogs `docs/schema-changelogs/p8b/`): all 17 packaged schemas at zero contract issues (gate `test/test_p8b_contract.py`); `extraction_mode` defaults to `linking` (05b3a5d1); parts for contracts TERM, banking.policy POLICY_PROVISION, sop_guides PROCESS_STEP / ESCALATION_LEVEL, products TERMS_CLAUSE / FEE; journal one HAPPENING class; STATE_CHANGE folded into types (fiction EVENT, project_governance PROJECT_EVENT); insights reads the narrator relation from the relationship (`relationship_to_anchor`, DETECTORS_VERSION 6); `query part` ORDER BY fix (079fc00a) and the EXPLAIN check over patched `_run_read_query` (b3e35179); port guide `docs/schema-port-guide.md`. Pilots (public data unless marked): banking.cases claims 0.72 → 0.83, roles 0.96, 20/20 occasions typed, 18/20 with who/where; risk_governance kept name classes after a parts trial (+45 % prompt, 0 links); policy 105 provisions classified + 222 members, drops 3/952; products FEE 43 / TERMS_CLAUSE 35; communications drops 11/136 (`bad_class` 5.1 %, name classes offered as occasions); journal (private, counts) claims 0.95 → 0.98, dates 0.80 → 0.95, 30 HAPPENINGs all typed and dated, 26 with who/where, 15 of 69 same-as pairs use the narrator relation; fiction 30 EVENTs all with who/where, roles 0 → 112 of 386 edges, claims 0.64 → 0.60 on 4 chunks (noise-level, recheck in P8c); contracts (private, counts) dry run + parts trial 64 TERMs, all typed. For P8c: RISK_METRIC as a part needs occasion links first; the products TERMS_CLAUSE `general` type is large (16 of 35); a bigger fiction sample. **P8c built 2026-12-13** (plan `2026-12-13-schema-led-extraction-p8c-removal.md`): linking is the only ingest pipeline and `extraction_mode`/`EXTRACTION_MODES` are gone (c4fafcf1); the contract is an error: `domains validate` `ok` is false on any issue, `extraction: open` is an error, `extraction: linking` a warning, and `extract_kg` refuses a failing schema with the port guide in `kg_error` (5c0450ad); `artmind/canonicalize.py`, the open entity/relationship prompts and meta templates, `domains entities-prompt`/`relationships-prompt`, `ARTMIND_NAME_LOOKUP*` and `scripts/phase3_vertical_slice.py` are removed, `named_classes` moved to `artmind/identity_classes.py` (ed934a1b); readers read roles, families and the narrator only, so v1 graphs answer with less detail (a8019680); review follow-ups (8280f1d2, ff267b03). 89 files changed, 681 insertions, 2942 deletions in `artmind` and `test` since 3a1e51db. Suite 8589 passed, EXPLAIN 391 queries 0 rejected. Smoke (2026-12-13, branch code): on kgx_bank_d a public retention-decision note re-extracted ok (43 s), `insights refresh --noNarrate` written, `mart build` 8 tables (fact_happening 14), `orient` / `happenings` / `entity-listing` / `domains validate` answer (validate ok, a WARN to remove `extraction: linking`); on kgx_bank_a (pre-contract schemas) `domains validate banking.cases` is `ok: false` with 55 contract issues, and `ingest sync --reextract` of one note is refused (file failed, the port-guide message, no LLM call, staging unchanged). kgx_bank_a's read commands were not smoked: its Neo4j was not running. Full suite 8591 passed, EXPLAIN 391 queries, 0 rejected. `persona:` removed from the packaged schemas afterwards (nothing read it). |
| P9 | Rollout and verification | §12, §13 | all | data-model bump with v1 read-only gate (C9); v2 vault procedure and carry-over commands; verification runs on banking, journal, contracts, fiction, sales against §13's pass lines (C10). **Built** (plan `2026-12-13-schema-led-extraction-p9-rollout.md`; results `docs/schema-changelogs/p9/README.md`): data model 2, `vault carry-over`, `benchmark run/list`, `traces compare --baselineVault`, no-vocabulary signal, narrator (`vault new --narrator`, `vocabulary narrator`). Results (median correct answers per run, v1 vs v2): banking_corpus 7 vs 14, acceptance 75/75 Musts; kgx_story_sales fiction 7 vs 8 and sales 11 vs 12; brain01 old set 7 vs 9 on a narrator-patched graph, acceptance 53/66 Musts (fails: trips and plan outcome). Recall on 30 sampled chunks is lower in v2 for banking and kgx; for brain01 it is mixed (claims 0.88 vs 0.92, dates 0.92 vs 0.88). Contracts not run. Wrap-up and merge: `2026-12-16-schema-led-wrap-up.md`. |

P2 and P3 can be built in parallel after P1 (different files). P6's role and family readers can start
after P1 + P4; its part-specific bits wait for P5.

## P8 schema rework: decisions (user, 2026-12-13)

1. **Open mode is removed in P8.** `linking` is the only pipeline; the `extraction:` switch goes. A schema
   that does not meet the contract fails `domains validate` and ingest refuses it with a message to port it.
   v1 vaults keep querying; their re-extraction waits for the v2 vault (P9).
2. **Journal happenings: one `HAPPENING` occasion class** with a closed `types:` list, each type in a
   family; `PLAN` stays its own occasion class; `STATE_CHANGE` becomes a type; EVENT / ACTIVITY merge
   (note 08 overlap). **`IDEA` stays a name class** (a specific, recurring idea; a happening can be `about`
   it).
3. **No relationship properties.** Where the difference matters, the schema declares distinct relationship
   names with the same role (`ORGANISED` / `ATTENDED` as `who`; contracts `MANAGES` / `EXECUTES`). Call 2
   already returns no properties; the 4 `(properties: ...)` lines in journal, fiction and contracts go.
4. **Split into three, so every step leaves `init`, `vault new` and the suite working** (the survey found a
   hard gate before the schemas are rewritten breaks `init` and the default `general` seed):
   - **P8a, code ahead of the schemas:** the new §11.5 checks (as warnings), relationship names only
     (the `(properties: ...)` form warned), `artmind update` and `review reextract` moved to the linking
     calls (vocabulary, checks, drop log, like ingest), the `artmind-create-schema` skill and references.
   - **P8b, the 17 packaged schemas** rewritten family by family, each with a changelog table and a pilot.
   - **P8c, removal:** `extraction:` switch and open mode removed (ingest refuses a schema that fails the
     contract), the contract checks become errors (`test_shipped_schemas_validate` is the gate), the 16
     legacy fallbacks deleted (v1 vaults answer with less detail until replaced; user, 2026-12-13), dead
     code removed (`canonicalize.py` except `named_classes`, the open entity/relationship prompts,
     `domains entities-prompt|relationships-prompt`, `ARTMIND_NAME_LOOKUP`).
   The properties prompt stays (shared by linking, backfill and retime).
5. **Found while building P8a (2026-12-13), for P8b/P8c:**
   - The journal rework moves a person's relation to the narrator from the `relationship_to_diarist` property to a
     relationship (`SPOUSE_OF`, `PARENT_OF`, ...). Insights reads `relationship_to_*` properties
     (`detectors/same_as.py:207` same-as agreement, `narrate.py:120` circle names, `runner.py:132`): P8b must
     teach it the relationship form, or keep the property until it does.
   - `artmind/skills/artmind-curate/references/tables.md:22,25` tells readers to run `domains entities-prompt`; fixed in P8c;
     fix with P8c, which deletes the command.
6. **P8b decisions (user, 2026-12-13; plan `2026-12-13-schema-led-extraction-p8b-schemas.md`):**
   - Part classes only where documents number or title their sections: contracts (TERM), banking.policy
     (POLICY_PROVISION), banking.sop_guides (PROCESS_STEP), banking.products (TERMS_CLAUSE, FEE).
     project_governance, sales_collateral and technical_paper keep name classes (a part class is never in
     call 1, so prose mentions would be lost). risk_governance and reference: pilot first, convert only if
     it pays.
   - The packaged journal schema does not take brain01's `narrative_role` on happenings or name classes
     (happenings' `emotional_significance` / `outcome` / `cause` and the `why` / `about` roles cover it; on
     a name class it changes per entry). brain01's ` voice` filename date pattern is ported; its
     `preprocess:` binding stays vault-only.
   - Pilots: kgx_bank_d, kgx_brain_a, kgx_story_sales (public `test/data/docs` files may be copied in);
     contracts on the private contracts vault by dry run only, counts only.

## Undated occasion twins: decisions (user, 2026-12-12)

Case: kgx_bank_d's four public CASE-2026-041 notes. The timeline dates each row; the overview and complaint
record mention the same happenings undated (§8.1, keyed `#d-…` by document). Two assessments show as six
entities; "service disabled" as two; each document carries its own copy of the 120/118 conflict.

1. **Link, not merge.** The undated mention gets `SAME_AS` → its dated twin (member → canonical, as alias
   identity). Each document keeps its own node, wording and edges; unlinking removes one edge.
2. **Evidence, and who decides: (ii) with a sweep.** Required: same class, same domain family, and no differing
   declared value; a unique candidate to link automatically. Strong (links automatically): a shared
   `who`/`where` target plus equal declared values, or a near-identical name. Otherwise a proposal in the same-as
   review queue. A shared `about` alone is weak. **Time (refined 2026-12-12):** a twin dated after the mentioning
   document's own date is never linked automatically, only proposed (a header date can be older than the
   content: kgx_bank_d's overview, 07-02, reports 07-04 and 07-05 steps). An undated mention never takes its
   document's date. The check is a sweep (same-as detector), not an ingest-time
   check, because the twin may be ingested later.
3. **Dates come from the canonical, never copied.** The member keeps precision `none`; readers that resolve
   through `SAME_AS` use the canonical's date. Unlinking removes the borrowed date with the edge.
4. **A coarser date links to a finer twin it contains** (month `2026-07` → day `2026-07-02`); two different
   dates of the same precision stay refused.
5. **The undated document's validity is unchanged**: its `_doc_valid_from` stays its own date; supersession
   closes its observation as for any document-dated fact; readers count only the live canonical.
6. **Until linked** (no twin yet, or a proposal pending) a mention stays in the undated bucket as today.
7. **Readers follow `SAME_AS`**: `happenings`, `graph timeline`, `survey --by` periods, mart happening and mention
   facts, insights counts, catalogue `dated` share / orient, and pattern listings resolve members to canonicals.
8. **Order:** P7b before P8 (it needs only P6's role readers; P8's schema choices use what it measures).

## Carried forward from P1 (final review, 2026-12-11)

- **P3:** the vocabulary reads `class_admit` (default `recurring`) and selects classes through
  `identity_tools_apply`, replacing `canonicalize.named_classes`' name/category allow-list.
- **P4:** roles never reach the prompt (`RelEntry.text` is the name only); call-2 output is matched to
  declared roles after the same sanitising as `_rel_type_name`. `unit:` / `values:` are not rendered in
  the properties prompt yet, and `hint` options overlap `values:`: pick one source for closed values.
- **P4 / P8:** a `relates_to` map entry has no slot for a relationship-property hint
  (`REL_ENTRY_KEYS = ("name", "role")`), while personal_journal, fiction and contracts declare
  `'participates_in (properties: {role: ...})'`. Decide a `properties:` key (and rename the relationship
  property `role`, which collides with the schema-level `role:`) before P8 converts them.
- **P5:** `class_identifier` returns only the property name; §7.2's normalisation of identifier values
  is still to build. Until P5, a `part` class is keyed by name (`contract_warnings` says so).
  *Resolved in P5a: identifier values are normalised (`observations.normalize_identifier`) and parts are keyed
  by `artmind/parts/`.*
- **P6:** readers import `type_family` / `class_types`; none re-reads `types:`.
- **P8:** `contract_warnings` is WARN-only; P8 moves its rules into `validate_schema`, and
  `test_shipped_schemas_validate` becomes the gate. Uncovered §11.5 / §7.5 checks to add there:
  closed `types:` on category classes, families named where a mart or view reads them, `type_examples`
  on classes with a mart role. Consider a separate JSON key or summary count for contract warnings
  (~470 on the packaged schemas today), so older actionable warnings are not buried.
- **Any plan adding callers:** reader signatures are mixed (`class_types(decl)`, `type_family(decl, v)`
  vs `class_identifier(schema, cls)` …); settle one shape before many callers exist. Validation gaps
  left open: a non-list `relates_to` target value, undeclared `relates_to` targets, and empty or
  non-string `types:` map keys are not reported.

## Carried forward from P2 (final review, 2026-12-11)

- **P9 rollout, passages.** The first `ingest embed-passages` / `vault sync` after upgrade re-cuts every live
  chunk's passages on every machine (`SPLIT_VERSION` 2, key `2.1:<size>`); every passage loses its vector and is
  re-embedded. The embedding cache helps only where text is unchanged (unstructured chunks yes, structured mostly
  no): estimate embedding time per vault. Restart `serve`, chat-ui and admin-ui after upgrading.
- **P9, passage ids.** `{chunk}_pNN` now names different text: stored trace evidence and old `result_store`
  handles point at re-cut or history passages (call historical traces approximate). Chunk ids, offsets and
  retrieval labels (chunk-based) stay valid.
- **P9, history.** Re-cut leaves `resplit` passages in `DocPassageHistory`; `query find` excludes them (fixed in
  P2). Passages of retired/superseded documents keep the v1 cut with no section fields; nothing re-cuts them.
- **P9, measurement.** Run `retrieval eval --compare` (vector-text and survey, plus `--compareShapes`) and the
  benchmark before and after on banking; boundaries and sizes change. The plan deferred "stop packing at
  higher-level headings" to this eval.
- **P3/P5, `structure.json`.** It exists only for documents extracted after P2; `--reextract`, or a reader that
  rebuilds from the body, is needed before P3/P5 rely on it. Add it to `sync_state.OPTIONAL_FINGERPRINTED_FILES`
  when the graph first reads it. Changing `STRUCTURE_VERSION` changes the split key, so it triggers the same full
  re-cut and re-embed.
- **P5, `query part`.** `--number` sees only passages carrying the number; a clause continuing into a later chunk
  is fully found only once parts carry spans. `result_store.cut` replaces `rows_total` with the kept count and
  replaces a successor `next` with its page command (warnings still name the successor).
- **P5, clause trim (contracts check, 2026-12-11).** On the private contract vaults (shadow_audit 33 contracts,
  nbs_audit 40 sampled) every clause and heading section was found, but `query part --number` returns about twice
  the clause's own text (extra 614k chars over 485k clause chars in shadow_audit): short clauses are packed into
  one passage, so 12.1 brings 12.2 and 12.3 with it. Once parts carry their span, `query part` trims each row's
  text to the part's span (and its sub-clauses). Contracts also write top-level clauses as plain list lines
  (`1. DEFINITIONS`, 162 in shadow_audit): `structure` reads them as items, so `--number 1` returns 1.1, 1.2 … but
  can miss the heading line; P5 recognises this layout.
- **Own item (any plan, before P9), wide tables.** 3 of shadow_audit's 33 contracts have tables whose header row is
  ~1,500 characters. Every plain cut inside such a table re-attaches that header and adds only a sliver of rows:
  474 tiny passages (< 200 chars of own text), each ~1.6k chars of embedded text that is mostly header. The v1 cut
  did the same (472), so it is not a P2 regression. Fix in `passages` / `md_tables.reattach_table_headers`: when the
  header is longer than a fraction of the target (e.g. > 1/3), do not re-attach it (or attach a shortened header
  of column names), and size table windows by text including the header. Measure with the contracts check scripts
  before and after; bump `SPLIT_VERSION`.

## Carried forward from P3 (plan, 2026-12-11)

- **P4:** staged observations get the vocabulary entry id they link to; review decisions then rekey staging
  (`merged_ids` → the kept id, `split_from` / `split_alias` → re-link the moved alias's mentions), with a dry-run
  effect naming the observations. Promotion (C1c): a document-scoped name seen in a second document becomes a
  pending entry and both documents' entities are rekeyed. Decide whether a dotted child domain reads its own
  vocabulary file or its family's. `ingest sync` / `job-status` report pending names. `canonicalize.named_classes`
  and `retrieve_vocabulary` are replaced by the candidate list (§6.3), which reads the vocabulary. `check` does not
  refuse an alias equal to another same-class entry's name: decide in linking. The `propose` error handler catches
  any `Exception`; narrow it if that hides bugs.
  **Done in P4b** (rekey, promotion, the family file, `review` refusing an alias equal to another entry's name,
  `propose` re-raising bugs). **Still open:** `named_classes` and `retrieve_vocabulary` remain for open mode (see P4b below).
- **P6:** preprocess `name_corrections`, `insights/aliases.yaml` readers and the mart's kinship lookup read the
  vocabulary (C11); `aliases.yaml` stays as the shipped kin word list for proposals.
- **P9 (or its own plan):** Curate → Vocabulary pane and the Obsidian plugin notice (§10.4); `vocabulary propose`
  over the whole corpus is the first step of a v2 vault (§12).
- **Minor:** an entry whose every answer spelled it lowercase is named lowercase (`rename` fixes it); a cached
  re-run reports `updated` counts though nothing changed; the cost estimate reuses the topic-map flat prices.

## Carried forward from P4a (built, 2026-12-11)

- **P6:** `catalogue/parts.py`' dated share and `date_audit.py` count only `_valid_time_source == 'property'`
  as dated, so occasion dates resolved from a `phrase` or a `model` value show as undated.
- **P4b / P5:** `_label_of` (the label call 1 writes on the chunk-JSON entity, never staged on an observation)
  has no reader yet.
- **P4b (dotted children):** an empty vocabulary only warns (log line, no `file_result` warning channel exists).

## Carried forward from P4b (built, 2026-12-12)

Resolved (moved from the P3 and P4a lists above): undated occasions key by document (`#d-` token, decided
2026-12-11); a dotted child reads its family's vocabulary file; open mode removes a stale `drops.json`; occasion
entities carry a merged `_derivation`.

Deferred by P4b's plan: `_label_of` reader (P5); readers of roles and families (P6); Curate → Vocabulary pane and
plugin notice (P9); `named_classes` / `retrieve_vocabulary` stay for open mode and go with it (P8/P9).

- **Document call not cached.** The one conditional call per document (described people, ambiguous variants) is
  re-made on every re-extraction. Cache it like the chunk answers if re-extraction cost matters.
- **Rekey history stamp.** Stale rekeyed observation ids go to `:ObservationHistory` stamped `version:<n>`, not
  `rekey`; a reader that expects `rekey` will not find them.
- **One-word names.** A one-word name whose only match is another name's first word neither folds nor is flagged
  ambiguous.
- **Promotion counts per domain.** `promote.find` counts documents within one domain, so a name seen once in each
  of two sibling children of a family is never promoted. (A retired document no longer counts: fixed 2026-12-12.)
- **Not run yet.** Nothing was run against a real vault or an LLM; the behaviour is covered by hermetic tests only.
  Try `artmind vocabulary rekey --dryRun` and one ingest on a private vault before relying on it.

## Carried forward from P5a (built, 2026-12-12)

P5a built identifier keys, part candidates from the structure tree, the classification call, part keys, titled-list
members (`HAS_MEMBER`), and their projection and validation. P5b takes the rest of P5.

- **P5b, nesting.** A part and a nested list or table can classify overlapping text (`structure.parse` nests lists
  and tables under the preceding clause). P5b's trim-by-span must handle that nesting, not only sibling spans.
- **P5b, chunk placement.** A candidate in a later chunk than its list matches entities only in the list's chunk. A candidate with no chunk offsets falls back to
  chunk 1 and is counted `unplaced` in `file_result["parts"]`.
- **P6, part place from another document.** An identifier-keyed part shared by several documents takes its
  `_part_*` / `_span_*` from the winning observation (latest document), and the Entity carries no `doc_id`; a
  reader fetching text by span must read it from an observation, not the Entity.
- **P6, HAS_MEMBER and part entities in readers.** `HAS_MEMBER` projects as `RELATES_TO {rel_type: HAS_MEMBER}`,
  so insights (communities, brokers, relation triples), catalogue relation shapes, mart links and review shape
  bundles treat list membership and part entities like domain relationships. Decide per reader and filter.
- **Nothing run yet.** P5a was not run against a real vault or model: the classification, keys and members are covered
  by hermetic tests only. Run one contracts or journal document in linking mode on a private vault before P5b relies on it.

## Carried forward from P5b (built, 2026-12-12)

P5b built part links (the parts call sees known vocabulary names and may link a part with a declared relationship),
citations by code (`AMENDS` / `REFERS_TO`, resolved by the plan's order, stored as `_cites` and projected as
`RELATES_TO` to the cited part's entity), `query part` identity (`part` block: measures, members, `cites`,
`cited_by`, `versions`; rows trimmed to the part's span), linking labels that become relationships when one name is
declared between the classes, and `STRUCTURE_VERSION` 2 (a title-like `N.` line followed by `N.<k>` clauses opens a
numbered section; passages re-cut once on upgrade). The `artmind-query` skill has a "Clauses and rules" section.

- **P5b, title-line rule had no effect on the private contract vaults.** Counts only: of 162 plain `N. TITLE` lines
  on the contract vaults, 124 have no `N.k` clause after them and 38 have another numbered line first, so the new
  opener changed no section there. Its effect on other corpora is untested.
- **Citations to documents by key.** A citation that names a document (`MSA7 12.3`) becomes the key `MSA7#12.3`. The
  projection matches it by key prefix, so a document whose identity differs from the name written in the citation
  does not reach its clause and is counted in `citations_unresolved`. An unqualified citation resolves to the one
  other document in the opening only; with two or more it stays unresolved.
- **Citations outside classified parts.** A citation in text no part covers (a preamble, a schedule the classifier
  skipped) is not found: `_cites` lives on a part observation only.
- **`structure.json` fingerprinting.** It is still not in `sync_state.OPTIONAL_FINGERPRINTED_FILES`, so a changed
  structure file does not by itself mark a folder for sync.
- **Re-cut on upgrade.** `STRUCTURE_VERSION` 2 re-cuts passages once, on the next passage sweep (`ingest embed-passages`).
  Every `structure.json` (open mode too) gains `structure_version: 2` on its next extraction; a document whose
  `1. TITLE` lines now nest their `1.x` clauses gets a different tree, so path-keyed parts there get new keys once.
- **One-time re-asks.** `PARTS_PROMPT_VERSION` 2 makes the next `--reextract` ask every parts classification again;
  a linking chunk whose `entities` step was cached before P5b gains label edges only after a `--reextract`
  (linking prompts were not version-bumped).
- **Nothing run yet.** P5b was not run against a real vault or model: links, citations, the projection edges and the
  `part` block are covered by hermetic tests only. Run one contracts document in linking mode on a private vault
  before P6 relies on citation edges.

## Carried forward from P6 (built, 2026-12-12)

- **Undated occasions and their dated twins (discussed 2026-12-12; now P7b, see the decisions below).** Prompt the user for this discussion
  before planning P8 (user, 2026-12-12); do not design or build it alone. Facts from `kgx_bank_d`: a summary
  document mentions a happening without its date ("the service was disabled", "Security counted 120"); spec §8.1
  rightly leaves it undated, keyed by its document (`#d-…`). Its dated twin sits in another document (a timeline
  row). Nothing joins them: the insights same-as detector pairs only within one date token, and
  `sameas.identity_refusal` refuses a fold whose tokens differ, undated against a day included. Result: 2 counts show
  as 7 assessments. Questions to settle: may an undated mention join a dated occasion at all, and on what evidence
  (class, name similarity, shared case or `about` target, same participants); proposal for review or automatic;
  does the joined fact take the twin's date, and what does the undated document's own validity mean then; how
  counts per period and `happenings` treat the undated mentions meanwhile.

P6 built the schema readers (`declares_roles`, `role_classes`, `family_classes_types`, `stated_predicate`), happenings
by role and stated by default (`--inferred`), `role` / `derivation` / `part` on entity and pattern rows, the mart by role
with a `derivation` column and schema families, insights (narrator anchor, transition family, role classes, parts and
`HAS_MEMBER` skipped), the content-dated share and role-carrying shapes in the catalogue, `families` in orient peel 2,
role steps in answerability, view lint warnings, the query and create-view skill text, and F1-F3 (supersession
proposals, cross-domain `unsupersede` / `supersede` and `--id`, measure-shaped values).

- **P8, legacy fallbacks (16 sites, `git grep -n 'legacy: removed in P8'`).** Each keeps the pre-contract reading for a
  schema that declares no roles or no `transition` family:
  - `graph_query.py`: `HAPPENING_PEOPLE_CLASSES` / `HAPPENING_PLACE_CLASSES` and the per-edge role-or-class predicates in
    `happenings` (4 lines: the two params and the two `*_where` clauses). They also cover role-less edges on a roles schema whose
    data is still open-mode.
  - `mart/declaration.py`: the default `PERSON` / `LOCATION` dimension classes, the role-less early return and the
    no-role-class warning (4); `mart/links.py`: role-less edges linked by class (1).
  - `insights/profile.py`: the `type == self` anchor; `detectors/communities.py`: `PERSON`; `detectors/same_as.py`:
    `PERSON` kinship; `detectors/transitions.py`: `TRANSITION_VERBS` + `extra_verbs`; `narrate.py`:
    `ORGANIZATION` / `LOCATION` shared context (5).
- **Visible on the next refresh.** `DETECTORS_VERSION` 4 makes every vault's next `insights refresh` a full run (with
  narration calls). Part-class findings show as resolved, and transitions change where the schema declares the family.
  `CATALOGUE_FORMAT` 6 discards cached catalogues once.
- **Adjudicator supersessions applied before F2.** They stay applied. Each vault's owner reviews them with
  `ingest supersession-proposals list --applied` and undoes wrong ones (`unsupersede --id`). A Curate pane for
  proposals is left to P9's Curate work.
- **Lint is textual.** View warnings read the masked Cypher. They cannot tie a `name CONTAINS` to the variable bound to
  an occasion class, and they warn on any `entity_class = $param` when the schema has an occasion class.
- **Real-vault smoke (2026-12-12, no LLM).** On `kgx_bank_a` and `kgx_brain_a` (both pre-contract schemas, so the
  legacy paths): `orient`, `happenings` (incl. `--with`, `--by`), entity-context, pattern3/4/8, hierarchy, catalogue,
  date-audit, `supersession-proposals list [--applied]`, `mart status/build/enrich --dryRun`, `insights profile` and a
  real `insights refresh --noNarrate` on scratch copies all ran against real Neo4j and matched master (same rows, same
  findings and scores, keys only added). It found one bug: insights and the mart dropped every `HAS_MEMBER`, including
  a schema's own (an org unit's members); only a part list's `HAS_MEMBER` is structural, so the filters now go by part
  class. On `kgx_brain_a` the narrator anchor picks the entity the legacy `type=self` rule picked. Roles, derivation and
  families were not exercised: neither vault has them.
- **First end-to-end linking run with roles (2026-12-12, `kgx_bank_d`, :7701).** A pilot vault made for P6:
  `banking.cases` with `extraction: linking`, three occasion classes given `who` (PERSON, TEAM), `where` (SYSTEM) and
  `about` (CASE) roles and type families, the four public CASE-2026-041 documents, 11 vocabulary names accepted. One
  `vocabulary propose` call, 16 ingest calls; 4/4 files ok, 27 entities. Read back against real Neo4j:
  - **Works:** edges carry `role` and `_derivation` with `stated_count` / `inferred_count`; `happenings` lists `who`
    participants by role, hides inferred occasions and edges by default and shows them with `--inferred` (one
    containment action stated, a duplicate inferred one only with the flag); entity-context, pattern4 and pattern8
    rows show `role` / `derivation`; orient peel 2 shows role-carrying shapes and each class's `families`; `mart build`
    refuses with two `who` classes until `person: {class: PERSON}` is set, then fills `type_family` from the schema,
    `derivation` on facts and bridges, and `who` bridges; the date audit counts property and phrase dates.
  - **Fixed after the run:** the mart gave undated occasions (precision `none`) their default ingestion date, and left
    `participants` empty when the people came from `who` edges rather than a `participants` property.
  - **Undated occasions are correct; joining them is the gap.** 7 of 15 occasions are undated. All 7 come from the
    overview and the complaint record, which mention the events without dating them (only the documents' own
    `Opened` / `Received` dates appear, and spec §8.1 forbids giving an occasion its document's date). Every
    timeline row was dated by code from its property, time of day kept. But 5 of the 7 undated mentions are the same
    happening as a dated timeline row in another document ("service disabled and logs preserved", the 120 and 118
    counts), and nothing can join them: an undated occasion keys by its document (`#d-…`), the insights same-as
    detector pairs candidates only within one date token, and `sameas.identity_refusal` refuses any fold whose
    tokens differ, `None` against a day included. So the 120 / 118 counts show as 7 assessments.
  - **Seen, not fixed:** `where` (SYSTEM) was never filled; `CASE → HAS_ASSESSMENT` is always inferred. Insights had
    too little data to run its detectors (4 documents).
- **Hierarchy rows.** The hierarchy Cypher returns `role` on `via` rows, but the `parents` / `back_edges` payload dicts
  do not show it yet.
- **Single part rows.** No `next` pointing at `query part` was added for a single part row. The row's `part` block
  names its place.
- **Nothing run yet.** P6 was not run against a real vault, Neo4j or model. Every reader's Cypher is checked by text
  and params on a mocked session only. Before P9 measures P6, run `query happenings`, `mart build` and
  `insights refresh --noNarrate` on one linking-mode private vault.

## Cross-plan rules

- Every write command a plan adds goes in `cli_conventions.WRITE_COMMANDS` with a tier-1 `--dryRun`
  and `test/test_dry_run_<command>.py`.
- Every graph write path that changes what the catalogue reads calls `catalogue.state.bump`.
- No class, predicate or word list for one corpus in code; defaults that encode English stay overridable
  per schema.
- Private corpora (journal, contracts) never enter tests or docs; tests use synthetic text and the public
  banking / fiction / sales documents.
- After a plan that changes CLI JSON: regenerate the Obsidian fixtures
  (`ARTMIND_REGEN_PLUGIN_FIXTURES=1`) and run `just obsidian-plugin-test`.
- Each plan's last task updates `CLAUDE.md`'s repo-layout rows it touched.
