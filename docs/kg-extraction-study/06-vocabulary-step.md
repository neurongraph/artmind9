# 06 — A vocabulary step between schema and extraction (idea, 2026-12-09)

Today: schema from a few example documents → extract → the graph's names are fed back as
hints (`retrieve_vocabulary`, `exact_name_hits`, name lookup) to later extractions. The
vocabulary therefore grows in ingestion order: the first documents choose the names, a name
coined early is copied forward, and a document extracted before its people were seen elsewhere
gets no help. With the closed task (note 05) this becomes binding: links can only go to
candidates that exist.

Proposal: after the schema, before extraction, build a **domain vocabulary** from the whole
corpus, review it once, and use it as the first candidate source for every document.

## What goes in it: split by kind

| Kind | Examples | Vocabulary holds | Used as |
|---|---|---|---|
| **Recurring things** (continuants) | people, places, organisations, products, named policies, defined terms | canonical name, class, variants/aliases, document frequency | link candidates (note 05 §1.2 source 0) |
| **Happenings** (occurrents) | tennis, dinner, visit, complaint raised, address change | **type labels** per occasion class, not instances | the closed type list for chunk tags (note 05 §2.2) |
| **Seen once** | a stranger named once, a one-off shop | nothing | NEW at extraction, as today |

So the answer to "recurrent or occurrent": the **recurrent things go in as names**, the
**occurrent things go in as types**, and **one-off instances stay out** (they are 86–88 % of
today's entities and are what makes the graph noisy; they remain reachable through chunks and
vector search).

## How it would be built

1. **Proposal pass** over every document: names + class only, no descriptions, no relations.
   Code-only first (capitalised phrases, possessives stripped, as `note_phrases`), then one
   cheap short-output LLM call per document if code recall is too low.
2. **Count document frequency**; keep names seen in ≥ 2 documents (or declared by the user,
   e.g. the narrator, family, employer).
3. **Group variants** (case/spacing, token subset, kin groups, nickname lists, name-embedding
   similarity) into one entry with aliases; ambiguous groups are flagged, not merged.
4. **Occasion types**: cluster the verbs/nouns the proposal pass tagged as happenings into a
   short label list per occasion class, seeded from the schema's `type_examples`.
5. **Review once** (admin console / Curate): accept, merge, split, rename. Stored in the run
   folder beside the schema (e.g. `domains/vocabulary/<domain>.yaml`), committed with the vault.
6. **Keep it current**: each new document runs the proposal pass; a name that reaches 2
   documents becomes a pending entry; the review queue shows it. Extraction links to accepted
   entries and to the graph; pending ones are offered as candidates marked provisional.

## Why it helps

- **Order independence**: every document sees the same list, so re-extraction and ingestion
  order stop changing keys (note 05 risk 6).
- **Cold start solved** for new vaults (note 05 risk 4), including the note 03 pilot vaults.
- **Stability**: the closed task's remaining choices are "which mention" and "which entry";
  a reviewed list makes the second one repeatable.
- **Cheaper canonicalisation**: most of `canonicalize_document` and same-as work moves to one
  review of a few hundred entries instead of curating thousands of singletons later.
- It is the prose counterpart of NVIDIA Auto Ontology's term layer (note 02): LLM proposes,
  corpus frequency confirms, a person certifies.

## Risks and open questions

- A wrong merge in the vocabulary is copied into every document → review must be quick and
  conservative (flag, don't merge, when unsure).
- Two people with one first name: the entry needs a disambiguator (surname, role, kin).
- Large corpora: brain01 is 1,738 notes; the proposal pass must be code-first or very cheap.
- Banking: names are few; the useful vocabulary there is **defined terms and products**, i.e.
  the term layer, not people.

## What already exists: the my_life identity seed (counts only; private vault)

The my_life migration (plan `docs/superpowers/plans/2026-11-28-my-life-vault-migration.md`
§2.1e–2.1g) built the recurring-things half of this by hand, before the daily notes were
extracted:

- `identity_seed.csv`: 810 rows, 673 included (PERSON, LOCATION, ORGANIZATION, OBJECT), with
  canonical name, aliases, `relation_to_narrator`, type, description, `source`
  (user / rule / staging / llm), `notes_count` (document frequency) and review columns.
- Loaded as entities by `ingest table2graph` (mapping gained `aliases:` in `db088b5a`); fed to
  extraction through the existing hint path, made effective by `f560631e` / `64b89f0c`
  (alias hits, types and descriptions in the name prompts; exact-name hits).
- Pilot B3 against pilot A: father 4 entities → 1, twins 0, alias reuse 38 of 39, smoke Must
  30/31 with 0 Must-not. Kept for the full rebuild.

How it maps onto this framing, and what is left:

| Framing step | Seed today | Gap |
|---|---|---|
| Recurring things as names + aliases + kin | Yes, reviewed (`include`, `review_notes`) | — |
| Document frequency decides membership | `notes_count` recorded; 263 of 673 included rows were seen in 1 note | Fine where the user declares them; otherwise a 1-note name could stay NEW |
| Proposal pass before extraction | Built from brain01's earlier extraction (`source: staging`) plus rules, the user and an LLM | A new vault has no staging: needs the code-first pass of step 1 |
| Happenings as **type lists** | Not covered | The occurrent half (closed type list per occasion class) is missing |
| Binding at extraction | Hints only (vocabulary + exact hits); the extractor may still coin variants | The closed task (note 05) makes it binding |
| Lives beside the schema | Lives in the graph as table rows: passages, `valid_from` = load time | Side effects seen: undated `vector-text` crowding (34 of 150 top-10 slots in B3), 21 of 25 same-as candidates seed-vs-seed. A vocabulary artifact would not be a document |
| Kept current | Edit the CSV outside the vault, re-sync, re-run `table2graph` | A pending queue from document frequency (step 6) |

Its `identity_seed.meta.json` shows the other cost of shipping it as a table: the structured
store profiled it like business data. Eight column→class mappings and two bridge roles were
guessed, all unconfirmed (`confirmed: 0`), some wrong for a vocabulary (`relation_to_narrator`
→ PERSON 0.9, `type` → LOCATION 0.8, `canonical_name` → PERSON 0.5), and the table sits in
DuckDB where `text2sql` can see it. Two guesses are right in spirit: `relation_to_narrator`
(37 values) and `type` (64 values) were given the `term` role. Those are closed lists, the same
kind of thing as the occasion type lists above, and a vocabulary artifact would declare them as
such instead of leaving them to profiling.

So the seed is the reviewed artifact this note describes, for continuants, delivered through
the graph rather than as a first-class vocabulary. The framing adds three things: the
occurrent type lists, a repeatable proposal pass for vaults without a prior extraction, and
binding use through the closed task.

## If it proves out: a vocabulary stage in ingestion (sketch, not designed)

The harness in this study is an experiment only. If the closed task plus a vocabulary proves
out, the vocabulary becomes a stage of ingestion: **any set of documents that builds a graph
first gets a vocabulary pass, with human approval.** That changes today's flow (convert →
chunk → extract → commit), so the user experience matters as much as the algorithm.

Principle that keeps it from blocking ingestion: **approval should not be a gate on
extraction.** If every proposed entry gets a stable id when it is proposed (status `pending`),
extraction can link mentions to pending entries straight away. Approving flips the status;
merging, renaming or rejecting rewrites keys in staging deterministically (as same-as does
today), with no re-extraction, because links are stored as entry ids. The human review is then
asynchronous curation of a short list, not a stop in the pipeline.

Sketch of the stage:

1. **Propose** (fast): for the batch about to be ingested, one short LLM call per document
   (names + class + variants, happening words), code-first where possible. Output is a diff
   against the approved vocabulary: new names, new variants of known entries, new type labels.
2. **Auto-accept the obvious**: exact matches to approved entries and their aliases; names
   recurring across many documents with no near-variant. Only the ambiguous go to review:
   variant groups, kin words, two people sharing a first name, near-duplicates of approved
   entries, new type labels.
3. **Extract** with the vocabulary (approved + pending) as binding candidates (note 05).
4. **Review** (human): approve / merge / rename / split / reject; each a tier-1 write with
   `--dryRun` and an `effect` block naming the staged observations it rekeys.
5. **Keep current**: each later batch repeats 1–2; the queue shows only what is new.

A new vault runs a **bootstrap** first: propose over the whole corpus before any extraction,
review once (the my_life seed is that, done by hand), then ingest.

User-experience surfaces to design:

- CLI: `artmind vocab propose | list | approve | merge | reject` (names indicative);
  `ingest sync` reports "N names awaiting review" and `job-status` carries the count.
- Admin console: a Vocabulary pane in Curate beside the same-as queue, batch actions, evidence
  (the sentences each name came from), and the documents a decision rekeys.
- Obsidian plugin: a notice after a sync with pending names, a review view (or deep link into
  the console's pane, as the Curate row does today), and a bootstrap wizard for a new vault.
- Storage: one committed file per domain beside the schema (e.g. `domains/vocabulary/`),
  replacing the identity-seed table path and its side effects; narrator config, kin groups and
  preprocess `name_corrections` either fold into it or read from it.

Why it is worth the disruption: it is the one place where the graph's identities are decided
once, by a person, for the whole corpus, instead of chunk by chunk by a sampling model and
repaired afterwards by same-as curation.

## How to test

Fits the note 05 harness as a candidate source: arm **C-graph** (leave-one-document-out graph
candidates) vs arm **C-vocab** (a vocabulary built from the step-0 corpus slice by steps 1–3,
unreviewed). Compare run-to-run agreement and false links. A reviewed vocabulary is a later
test in the pilot vaults.
