# Study scripts (temporary)

Experiment scripts for the KG extraction study, kept so the numbers in the notes can be re-run.
**Delete each script once what it does has moved into artmind code or `test/`** (user, 2026-12-09);
delete the folder when the study ends.

They were written in a session scratchpad: several still hard-code that scratchpad and private vault
paths, and must take them as arguments before they are run anywhere else. They print counts only;
no journal text is in them. Run them with the installed tool's Python from the worktree root
(`PYTHONPATH=<worktree>` for the experiment code), and `env -u ANTHROPIC_BASE_URL` for LLM calls.

| Script | Stage | What it does |
|---|---|---|
| `step0_run.py` | step 0 (note 04) | Extracts the same chunks three times (today's prompts twice, lean once) |
| `step0_compare.py` | step 0 | Run-to-run agreement between the step-0 arms |
| `make_lean_meta.py` | step 0 | Writes the lean prompt variant (no generated descriptions or context) |
| `dump_candidates.py` | closed task (note 07) | Exports a vault's entities and their documents as linking candidates |
| `closed_run.py` | closed task | Closed-task harness: graph, vocab and vocab2 arms |
| `closed_compare.py` | closed task | Agreement, closed vs open |
| `recall.py` | closed task | Recall of recurring entities per arm |
| `link_kinds.py` | closed task | How each link was justified (exact, alias, partial), for false merges |
| `pilot_prep.py` | pilot | Builds the arm-B vocabulary and picks the pilot notes |
| `pilot_copy.py` | pilot | Copies the notes and domain config into a pilot vault |
| `shape_pilot.py` | pilot | Graph shape per vault from staging |
| `occ_types.py` | pilot | Happening classes and types per vault |
| `pilot_bench.py` | pilot | Starts the admin-uis, runs, grades and reports the benchmark |
| `vocab_propose.py` | vocabulary (note 06) | Proposal pass: vocabulary from the documents alone |
| `vocab_recover.py` | vocabulary | Scores a proposed vocabulary against the reviewed one |
| `vocab_misses.py` | vocabulary | Why reviewed entries were missed; recall by source |
| `prompt_fix_check.py` | pilot | Re-runs the current closed task on the N most plan-heavy pilot notes; occasion classes vs B's staging |
| `occ_same_notes.py` | pilot | Occasion class counts in another vault's staging for the same notes |
| `initial_forms_check.py` | vocabulary | Counts first-name + surname-initial forms the loader adds, and their uses in the pilot notes |
| `first_names.py` | pilot | Classifies PERSON keys sharing a first word (split, unlinked vocab form, distinct, kin); counts only |
| `vocab_propose_banking.py` | vocabulary (note 09) | Proposal pass with paths and settings as arguments; batches per domain with that domain's named classes; `--split` writes per-domain files |
| `vocab_vs_staging.py` | vocabulary (note 09) | Scores a proposed vocabulary against a vault's graph staging: recall (all and text-grounded recurring keys), precision, splits, merges, cross-class, acronym and generic suspects |
| `vocab_cross_class.py` | vocabulary (note 09) | Cross-class duplicates split into within-one-schema vs across-schemas; `--trace FORM` finds the raw proposals behind a merge |
| `bank_copy.py` | banking pilot (note 10) | Copies banking_corpus's documents, tables, domain config and questions into a pilot vault; `--chunksOnly` sets `graph_extraction: false` |
| `bank_ingest_arm.sh` | banking pilot | Ingests one arm (b: worktree code + closed vocabulary; a, c: master); writes start/end stamps and a log |
| `bank_run_vocab.sh` | banking pilot | Re-runs `vocab_propose_banking.py` from staging with the cached raw answers (`--guards`, `--institution`) |
| `bank_vocab_diff.py` | banking pilot | Two vocabularies compared: class counts, entries only in one, where named forms land |
| `bank_chunk_cmp.py` | banking pilot | Chunk counts and sizes per document, banking_corpus vs a pilot vault |
| `bank_turn_status.sh` | banking pilot | Benchmark turn status counts per arm (check before trusting a score) |
| `bank_graph_probe.py`, `bank_probe_all.sh` | banking pilot | Label, relationship-type and supersession counts in each vault's graph (`probe_all.sh` calls the probe by its scratchpad path) |
| `bank_shape.py` | banking pilot | Graph shape from staging over all `banking.*` domains, per vault |
| `bank_supersede.sh` | banking refine | `detect-supersession` on every `banking.*` domain per arm (`--dryRun` unless `DRY=`) |
| `bank_conflicts_arm.sh` | banking refine | `detect-conflicts` per domain then cross-domain, dry run to file then `--fromFile` |
| `bank_unsupersede_ids.py` | banking refine | Undoes a supersession by document ids (the CLI cannot undo a cross-domain one) |
| `bank_doc_names.py` | banking refine | Names, domains and dates of documents by id prefix |
| `bank_subset_questions.py` | banking refine | Writes `pilot_questions_bc.md` (sections B and C) into each banking vault |
| `bank_run_in_arms.sh` | regressions (note 11) | Runs a probe inside each arm's vault (`ARMS`, default `a b`) |
| `bank_entity_probe.py` | regressions | 40 names: entity-resolve hits, exact-name entities, entity-context connections, documents, properties |
| `bank_owner_probe.py` | regressions | Each document's metadata Owner vs the graph (as a neighbour or a property value) |
| `bank_prop_audit.py` | regressions | property-audit totals over every `banking.*` domain |
| `bank_class_counts.py` | regressions | Current entities per class |
| `bank_list_probe.py` | regressions | PRODUCT/SYSTEM_APPLICATION/POLICY lists and happenings for 5 terms |
| `bank_occ_names.py` | regressions | Occasion-class entities: count, dated, sample names |
| `bank_p10_cmp.py` | regressions | `pattern10` output per arm for one document (parts, phrase counts) |
| `bank_structure_probe.py` | regressions (note 11) | Which structural unit (heading, list item, table row, prose) holds each of A's rule-like entities; unit counts |
| `contract_units.py`, `contract_versions.py`, `contract_refs.py` | D1a/D1b (nbs_audit_2026, private: counts only) | Clause and list shapes; version families and clause stability; clause and schedule citations |
| `bank_named_units.py` | D1a | Numbered headings, bold-titled items and named lists (lead-in + items) in banking chunks |
| `bank_clause_ids.py` | regressions (note 11), D2a | How many headings, list items and table rows carry an explicit identifier code |
| `bank_mention_rows.py` | regressions (note 11) | Assembles the mart in memory (no write) and summarises `fact_mention`: rows, types, families, sentences; argv = mart domain (samples print for banking only) |
| `bank_trace_q.py` | regressions | Per question, before vs after: grade, commands run, grader reason |
| `brain_probe.py`, `brain_probe_cmp.py` | journal regressions (note 12) | Views (wide range, per year), mart dry run, happenings for generic terms, class counts, occasions named by type, PERSON connections; side-by-side print. Counts only |
| `brain_occ_types.py` | journal regressions | EVENT/ACTIVITY type labels and how many names carry the meetings view's words |
| `brain_dump_places.py`, `brain_trips_run.py` | journal regressions | `trips_by_year` for the 5 most-mentioned places shared by all arms (names stay in scratch) |
| `brain_rel_types.py` | journal regressions | Relation types; WENT_TO and VISITED counts |
| `brain_replay_resolve.py` | journal regressions | Replays arm A's traced entity-resolve references in an arm, entity-context counts on the top hit |
| `brain_trip_pairs.py`, `brain_trip_cover.py` | journal regressions | (note, place) pairs placing the narrator at a LOCATION by path (WENT_TO, VISITS, occasion AT, mention); coverage of A's pairs |
| `brain_insights_run.sh`, `brain_insights_kinds.py` | journal regressions | `insights refresh --noNarrate` per arm; findings per detector |
| `v4_units.py` | unit classification (note 14) | Splits a chunk into structural units (headings with section, items, named lists, table rows, bold titles) |
| `v4_classify.py` | unit classification | Samples chunks, classifies their units RUNS times (one call per chunk, nonce per call against the gateway cache) |
| `v4_analyse.py`, `v4_deeper.py`, `v4_family.py`, `v4_flips.py` | unit classification | Agreement, kappa, type/property agreement, flips by shape and by list family, A comparison (banking); `v4_flips.py show` prints unit text: banking only |
| `v4_stress.py`, `v4_count.py` | unit classification | 100-800 units per call (banking); units per chunk over a whole corpus |

`pilot_bench.py` takes `PILOT=bank` for the banking vaults (ports 8394-8396, no domain hint),
`QFILE=` for another question file in the vault and `RUNSFILE=` to keep its run ids apart.
