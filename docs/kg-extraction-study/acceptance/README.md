# Acceptance questions (P2, P3)

Questions that only the graph answers well, not text retrieval alone. They set the bar a redesigned extraction must clear. Each question carries an expected answer verified against the source text, its evidence (document and chunk ids), its concept, and the graph path today's pipeline uses, if any. Files use the benchmark format (`**Question:**`, `**Evaluation comment:**` with `Must:` / `Optional:` / `Must-not:` / `Notes:` tiers), so `artmind traces compare --grade` can grade runs against them.

## Where the files live

| Corpus | Vault | File | Ids | In repo |
|---|---|---|---|---|
| Banking (public) | `kgx_bank_a` | `acceptance/banking.md` (this folder) | Q201-Q216 | yes |
| Journal (private) | `kgx_brain_a` | `<vault>/benchmarking/acceptance_questions.md` | Q301-Q315 | no, counts only |
| Contracts (private) | `shadow_audit_2026` | `<vault>/benchmarking/acceptance_questions.md` | Q401-Q415 | no, counts only |
| Fiction (public, P3) | `kgx_story_sales` | `acceptance/fiction.md` (this folder) | Q501-Q515 | yes |
| Sales collateral (public, P3) | `kgx_story_sales` | `acceptance/sales_collateral.md` (this folder) | Q601-Q615 | yes |

The contracts baseline is `shadow_audit_2026`, whose `contracts` domain (33 documents) was extracted by today's pipeline. Its Neo4j was down, so graph paths were read from the staged `observations.json` / `relationships.json`, and answers were checked against the staged chunk text. `nbs_audit_2026` holds the full contract set (343 documents) as chunks only (`contracts_vector`), with no graph.

The P3 corpora (narrative prose and promotional decks) share the vault `kgx_story_sales`: domain `fiction` holds one story ("The Adventure of the Copper Beeches", 8 chunks), domain `sales_collateral` four pptx case-study decks (Cloud1, Data1, Digital1, Payment1). Graph counts (Neo4j :7700): fiction 129 entities, 195 observations, 312 RELATES_TO; sales_collateral 322, 336, 624. The graph paths were written from the staged files while Neo4j was down and then spot-checked in the live graph. Both files are copied to `<vault>/benchmarking/`.

## Concept coverage

Each question is counted once, under its main concept.

| Concept | Banking | Journal | Contracts | Fiction | Sales | Total |
|---|---|---|---|---|---|---|
| Named-entity listing | 1 | 1 | 0 | 2 | 0 | 4 |
| Relations / ownership | 2 | 1 | 0 | 2 | 0 | 5 |
| Occasion what/when/who/where | 2 | 4 | 0 | 3 | 1 | 10 |
| Happenings by term / period | 1 | 3 | 0 | 1 | 1 | 6 |
| Presence (trips, visits) | 0 | 3 | 0 | 2 | 0 | 5 |
| Plans / open loops | 2 | 2 | 0 | 1 | 0 | 5 |
| Rule units and type families | 2 | 0 | 1 | 0 | 0 | 3 |
| Named clauses | 2 | 0 | 2 | 0 | 0 | 4 |
| Clause citations / amendments | 1 | 0 | 2 | 0 | 0 | 3 |
| Named lists / members | 1 | 0 | 4 | 0 | 5 | 10 |
| Versions / supersession | 1 | 0 | 6 | 0 | 0 | 7 |
| Mart counts per period | 1 | 1 | 0 | 0 | 0 | 2 |
| Stated vs claimed | 0 | 0 | 0 | 1 | 2 | 3 |
| Described person named later | 0 | 0 | 0 | 1 | 0 | 1 |
| Why (motive, cause) | 0 | 0 | 0 | 2 | 0 | 2 |
| Offerings, capabilities, benefits | 0 | 0 | 0 | 0 | 3 | 3 |
| Comparison across documents | 0 | 0 | 0 | 0 | 3 | 3 |
| **Total** | 16 | 15 | 15 | 15 | 15 | 76 |

Presence has no banking questions (the corpus has no trips or visits). Rule units, clauses, lists and versions have no journal questions (no such material). The story has no calendar dates, so its time questions use relative time ("two days later", "yesterday", "at seven o'clock").

Baseline on the P3 corpora (from the staged graph): fiction answers 0 of 15 fully, 11 partly, 4 not at all (Q507, Q508, Q512, Q513); sales answers 1 of 15 fully (Q603), 13 partly, 1 not at all (Q611).

## Gaps the questions expose today

Recorded per question in each `Notes:` "Graph path today" line. Common ones:
- occasions carry no time of day or due date;
- coined clause names with no clause number;
- the same person split into two entities by a name variant;
- views that read a single predicate;
- wrong participant attributions;
- a mart daily count off by one (banking Q216);
- contracts: each change note split into one amendment entity per chunk;
- contracts: one contract under many names;
- contracts: generic clause names merging clauses from unrelated contracts;
- contracts: each version of a list is its own node, so diffs need name matching;
- contracts: clause numbers and rates kept only in edge properties;
- fiction: a character's false claim stored as fact (Alice "resides_at Philadelphia", "visits America");
- fiction: a described person and the named person he turns out to be kept as three entities (small bearded man, the man in the road, Mr. Fowler);
- fiction: a first-person narrator misattributed in one chunk (chunk 006 gives Violet Hunter's actions to Miss Stoper);
- fiction: a character's mistaken guess stored as fact (Rucastle -uses-> Ladder);
- fiction: one occasion split into several events, a repeated occasion merged into one, no relative order;
- sales: vendor metrics tagged `evidence_type: measured`, and a deck's doubtful date ("Lehmann week", September 2018) stored as a dated event;
- sales: one client under two names across decks (Lloyds, Lloyds Banking Group), brands not linked to their group;
- sales: titled lists only partly kept (four of six factory stages, none of the seven scope areas, none of the seven business components);
- sales: a figure from one client's slide attached to another client (TSB -uses-> Digital IVR).
