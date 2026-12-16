# 05 — Closed-task extraction: link mentions to supplied candidates (2026-12-09)

Question: can artmind's per-chunk graph extraction be replaced by a **closed task**, where the
LLM finds mentions of schema classes in a chunk and links each one to a candidate the code
supplies, proposing a new entity only when nothing fits? Today's task is open: "identify all
significant entities", "completeness over precision", free names, free descriptions, a
relation label chosen per pair.

Analysis only: no code change, no ingestion, no LLM call. It builds on notes 01–04 (in the
`kg-extraction-review` worktree). brain01 appears by counts only; banking_corpus is public.

## 0. Why a closed task should help

Note 04 measured the floor: two identical open runs share 61–63 % of entities and 26–35 % of
edges on short journal notes, and 22–31 % / 6–9 % on 7k-character banking chunks, on two
models. Note 01 found that spans are right (96–98 % of entity quotes are verbatim) and that
the failures are interpretive: who did it, which type, which existing thing a name means.

An open run makes four free choices per item: whether it counts, its name, its class, and
(for an edge) its label. Each varies by run, and an exact-key graph turns any variation into
a new node or edge. A closed task removes two of them, the name and the label: the name comes
from the candidate list and the label from the schema's enum. What is left to vary is which
mentions are found and which candidate is chosen. Both can be checked in code.

The prompts already ask for most of this and the code doesn't enforce it:

- the entities prompt says "Use ONLY these entity_classes", but `_filter_valid_items` checks
  only that `id`, `name` and `entity_class` are present;
- the relationships prompt says `rel_type` is "ONE of the values listed for this pair", but
  nothing checks it, and banking has 429 distinct relation types;
- the vocabulary block (`retrieve_vocabulary` + `exact_name_hits`) and the name lookup
  (`lookup_name_candidates`) already supply candidates, but only as hints before extraction
  and after it. The extractor may ignore them, and `canonicalize_document` makes a second
  free choice to repair what the first one got wrong.

So the closed task is mostly a matter of turning hints into constraints and checking them in
code, not of new machinery.

## 1. The design

### 1.1 Pipeline per document

```
document chunks
  │
  ├─ (A) candidate set, built once per document ......... code + 0–1 cheap LLM call
  │       graph names/aliases · exact hits · narrator · kin · document-own · local names
  │
  ├─ (B) per chunk: one closed call ...................... 1 LLM call per chunk
  │       mentions → candidate id | NEW ; facts → (mention, predicate∈enum, mention)
  │       occasion annotations (§2.2)
  │
  ├─ (C) validation in code .............................. no LLM
  │       verbatim span · id in list · class/predicate declared · coref guards
  │
  ├─ (D) properties per linked entity (existing step, scoped) ... 0–1 call per chunk
  │
  └─ (E) document-level NEW reconciliation ............... code; LLM only if NEWs collide
```

Per-chunk cost drops from three calls in a row (entities → properties → relationships) to one
or two. The document summary and chunk summaries are unchanged.

### 1.2 (A) Where candidates come from

Each candidate gets a short id (`C1`…`Cn`), a class, a canonical name, up to three short
aliases and a one-line `type` (no description: note 01 Q04 showed a description carrying an
error forward). Sources, in priority order:

| # | Source | Code today | Notes |
|---|---|---|---|
| 1 | **Narrator** | `domain_config.narrator(domain)` → `{entity_class, name, aliases}` | Always `C1` in a narrator domain. First-person tokens outside quotation marks are linked to it **in code** (§1.5), not by the model. Today the narrator exists only as prose in `personal_journal_schema.yaml` guidance ("Diarist") and in `identity.py` at query time. |
| 2 | **Document-own entity** | `document_entity` (references from filename/title) | Where the schema opts in (`document_entity: {classes}`), one candidate per opted-in class, named from the reference. The fold then becomes a candidate instead of a repair. |
| 3 | **Exact hits** | `canonicalize.exact_name_hits` (1–3 word phrases, possessive-stripped, capitalised single words) | Deterministic. Today capped at 15 per document. For the closed task, filter **per chunk** (the phrase occurs in this chunk) instead of capping per document. |
| 4 | **Kinship** | `insights/aliases.yaml` groups (dad/father/papa…) | In a narrator domain, a kin word maps to the entity whose aliases hold a member of the same group (and, when the schema has it, `relationship_to_diarist`). If several entities match, all are offered and the model must choose. If none matches, no candidate is offered (NEW). |
| 5 | **Nearest graph names** | `retrieve_vocabulary` (ANN over `entity_embedding`, 25, `named_classes` only) | Catches names the text paraphrases. Re-rank per chunk (embed the chunk, top 10) rather than once from the first 1,500 characters of the first three chunks, as today. |
| 6 | **Name lookup on local names** | `lookup_name_candidates` (alias equality, then top 3 on `entity_name_embedding` ≥ 0.80) | Today it runs after extraction on extracted names. Here it runs before, on the local names of source 7, so every local name arrives with its closest existing names attached. |
| 7 | **Local names** (the proposal pass) | the document-context summary's `identifiers` (≤ 15, already one call per multi-chunk document) + `note_phrases` capitalised phrases with no graph match | The only open step, and its output is short: names plus a class guess. Options in increasing cost: (a) code only (capitalised phrases that are not sentence-initial and not a stop list); (b) reuse the context summary's `identifiers`, adding no call; (c) one cheap "list the people, places, organisations… this document names" call per document, output only `[{name, class}]`. Start with (b)+(a) and measure the NEW rate before adding (c). |

Sources 1–4 are rules and exact matches. 5–7 are proposals, and a proposal is only a
candidate: the per-chunk call must still find a verbatim mention of it.

### 1.3 (B) The per-chunk prompt

Shape (instructions kept short; the class list is compact: name, one line, `type_examples`):

```
CLASSES (use only these): PERSON, LOCATION, ORGANIZATION, OBJECT, EMOTION, ...
CANDIDATES:
  C1 PERSON  <narrator name>        [narrator]
  C2 PERSON  <name>  also: <alias> | <alias>   type: parent
  C3 LOCATION <name>
  ...
PREDICATES (source class → target class: allowed):
  PERSON → LOCATION: lives_at, works_at, visits, went_to, ...
  ...
TEXT (sentences numbered):
  [1] ...
  [2] ...

Return JSON:
{"mentions": [{"m": 1, "text": "<verbatim>", "s": 2, "link": "C3"},
              {"m": 2, "text": "<verbatim>", "s": 2, "link": "NEW", "class": "PERSON"}],
 "facts":    [{"subj": 1, "pred": "went_to", "obj": 2, "s": [2]}],
 "occasions":[{"class": "ACTIVITY", "type": "<from type list>", "s": [3],
               "date": "<verbatim or omitted>", "who": [1, 2], "where": 3}]}
```

Choices made on purpose:

- **No character offsets from the model.** Models count characters badly. The model returns
  the verbatim surface text and a sentence number, and code finds the offset (the chunker
  already locates text this way: `_locate_chunk`). If the text appears twice in a sentence,
  code takes the first unused match.
- **Links are ids, not names.** The model never writes a canonical name, so it can't coin a
  near-variant.
- **NEW needs a verbatim name.** A NEW entity's name is its mention text, or the longest
  mention of it in the document after reconciliation (E). This removes sentence-like names
  ("X person", a query phrase: review rv-2026-10-17-a418e4) by construction, because a name
  must be words the document wrote.
- **The class of a linked mention comes from the candidate.** The model picks a class only
  for NEW, from the enum.
- **Facts are between mentions,** with a predicate from the declared pair list
  (`prompt_builder.relationship_pairs`, already flattened from each class's `relates_to`). No
  description, no free properties, no `bidirectional`.
- **No entity description and no `context` quotes.** Context sentences are derived in code
  from the spans, so they are 100 % verbatim, against 66 % for banking relationship context
  today.

### 1.4 (C) Validation in code: "LLM proposes, data confirms"

| Check | Rule | On failure |
|---|---|---|
| Span | `text` found in sentence `s` (NFKC, whitespace-folded) | drop mention; count |
| Link id | in this chunk's candidate list | drop mention; count |
| Class | NEW `class` ∈ schema classes; a link inherits its candidate's class | drop |
| Lexical support | a link to `Ck` needs the mention to equal, contain or be contained in Ck's name or an alias, **or** be a pronoun / kin word / role word (§1.5) | turn it into NEW and record a same-as suggestion (`weak_link`). Merges are never silent. |
| Predicate | `pred` declared for (class(subj), class(obj)), either direction | drop fact |
| Fact evidence | both mentions in the cited sentences, which must be at most 2 sentences apart | drop fact |
| Occasion | `class` has `identity: occasion`; `type` ∈ the class's type list (§2.2); participant ids are valid mentions | drop the field; keep the occasion if `type` is valid |

The drop counts are themselves a metric: they show how well the model keeps to the closed
task (§5).

### 1.5 Coreference

- **First person** ("I", "me", "my", "we" counts as narrator + others): code links every
  first-person token outside quotation marks to the narrator candidate before the call. The
  model sees them as pre-filled mentions and can't relink them. Inside quotes (reported speech)
  the model chooses. This is the narrator rule note 01 called for (review e9a14f: a
  first-person trip attributed to someone else).
- **Kin words** ("Dad", "my mother"): source 4 offers the entity or entities. If none
  exists, NEW is named by the kin word and recorded as unresolved kin, not as a person called
  "Dad". It still keys as a name today. A later same-as or `relationship_to_diarist` match
  resolves it. (brain01 Q14: a parent split across kinship and role names.)
- **Pronouns** ("she", "they"): allowed as mentions only when linked to a candidate that has a
  non-pronoun mention in the same chunk or the previous one. Otherwise dropped, never NEW.
- **Definite descriptions** ("the manager", "the bank"): a link needs lexical support or a
  `type` match with exactly one candidate of that type in the chunk. Otherwise NEW is not
  allowed for a bare description; it's dropped.

### 1.6 (E) Document-level reconciliation of NEW

Chunks still run in parallel. Their NEWs are folded in code: same class, and either the same
`normalize_name` or one name a token-subset of the other (as `document_entity` does for
references). Only NEWs that remain ambiguous (two distinct people sharing a first name in one
document) go to a reduced `canonicalize_document` call over those names. In the common case
that call is not needed.

## 2. How each class identity fits

### 2.1 `name` and `category` classes: linking fits

People, places, organisations, objects and products recur. Linking is exactly the decision
the current pipeline makes three times over: the vocabulary hint, the canonicalisation call
and same-as curation. `category` (EMOTION, `RISK_CATEGORY`-like labels) is the easiest case:
the candidate list is the label set, and the task is classification.

Coverage: note 01 estimated these GLiNER-style classes at about 56 % of brain01
observations, and a minority of banking's.

### 2.2 `occasion` classes (EVENT, ACTIVITY, PLAN, STATE_CHANGE, SAR, TRANSACTION): annotations, not links

98–99 % of occasion entities are singletons by design: the key is `name~date`
(`observations.aggregate_key(occurs_on=…)`), and `named_classes` already keeps them out of the
vocabulary. There is nothing to link across documents. The instability is in the free name
("visit", "trip to X", "went to X with Y": several near-duplicates on one day, review a418e4).

Proposal: occasions become **chunk annotations emitted by the same call**: class, `type`,
date as written, participants and place as mention ids. They are still staged as
Observations of the occasion class, so `happenings`, mart `fact_happening` and the occasion
key keep working, but the **name is the `type` label**, chosen from a closed list (the class's
`type_examples`, plus labels already in use in the domain, which `catalogue.parts.types`
counts). The key becomes `type~date`: "tennis~2024-03-30" instead of a sentence.

- Gain: same-day duplicates fold by construction, and run-to-run agreement on occasions
  becomes agreement on (type, date), a far easier target.
- Loss: two different happenings of one type on one day fold into one. Mitigation: if the
  annotations of one chunk carry disjoint participants or places, append the place to the name
  (`visit~date` vs `visit at <place>~date`). Measure how often this happens before building it.
- Participants: `who`/`where` become `PARTICIPATES_IN`-style facts to linked entities (the
  declared `participates_in`, `went_to` and similar predicates) and fill the mart's
  `participants` with keys instead of names.
- Occasions must **not** use the stored-key link path (`identity=`): `aggregate_key` ignores
  `occurs_on` when `identity` is given.

### 2.3 Clause-like classes (banking POLICY_PROVISION, PROCESS_STEP, COMPLIANCE_OBLIGATION, BUSINESS_RULE, BANKING_CONCEPT): three different answers

They are declared `identity: name` but are 84–98 % singletons (note 01 §2.1). They are not
one kind of thing:

| Kind | Classes | What to do |
|---|---|---|
| **Concepts that recur** | BANKING_CONCEPT, defined terms, named policies, products | Link, against a **term layer** (note 02 §3.1): concept, synonyms and definition, drafted once per domain and certified. Until it exists, the graph's own names act as terms. |
| **Structural units** | POLICY_PROVISION, PROCESS_STEP | Derive from document structure: numbered section / step / clause references and headings from `chunks_meta` outline, **no LLM**, with a declared identity (`identity=` `<doc>§<ref>`, the way `table2graph` declares one). The LLM only links mentions *to* them ("under section 4.2", "as in step 3"). |
| **Clause content** | COMPLIANCE_OBLIGATION, BUSINESS_RULE, CONTROL_MEASURE | Keep **open extraction for these classes only**, scoped by a per-class flag, until a better form is tested. Candidate later form: a typed fact on the structural unit (`provision 4.2 —obliges→ ROLE`) instead of an entity whose name is the clause. |

So the schema needs a per-class extraction mode, so that a domain can migrate class by class:

```yaml
entity_types:
  PERSON:            {identity: name,     extraction: link}        # §2.1
  EMOTION:           {identity: category, extraction: link}
  ACTIVITY:          {identity: occasion, extraction: annotate}    # §2.2
  POLICY_PROVISION:  {identity: name,     extraction: structure}   # §2.3
  BUSINESS_RULE:     {identity: name,     extraction: open}        # today's prompt, these classes only
```

The default `open` keeps every existing schema as it is today. `domains validate` checks the
combinations: `annotate` requires `occasion`; `structure` requires a heading or reference
pattern.

## 3. What it reuses, replaces and changes

### 3.1 Code

| Today | Closed task |
|---|---|
| `retrieve_vocabulary`, `exact_name_hits`, `render_vocabulary` | **Reused** as candidate sources 3 and 5; rendering gains ids. The once-per-document seed embedding becomes per-chunk re-ranking. |
| `lookup_name_candidates` | **Reused**, moved from after extraction to before it, run on local names (source 7). |
| `canonicalize_document` | **Shrinks** to the ambiguous-NEW case (§1.6). Its prompt's `[listed alias]` logic becomes the lexical-support check in code. |
| `document_entity.fold` / `own_entities` / `stamp_own_dates` | Fold becomes candidate source 2. `stamp_own_dates` is unchanged. |
| `domain_config.narrator`, `identity.FIRST_PERSON` | **Reused at ingest** (today only at query time). The schema's NARRATOR prose becomes unnecessary in `link` mode. |
| `insights/aliases.yaml` kin groups | **Reused** at ingest (source 4). |
| `same_as.yaml`, `sameas` | Unchanged. Candidates are rendered as their canonical (follow `SAME_AS` member → canonical), so links land on the canonical key. `weak_link` feeds the same-as queue. |
| entities / properties / relationships prompts, `_merge_*_pieces`, `_extract_splitting` | Replaced by one closed prompt for `link`/`annotate` classes. The properties step stays, scoped per linked entity instead of per mention. `open` classes keep today's three steps, restricted to their classes. |
| `_filter_valid_items` | Extended into §1.4's validation. The predicate and class checks are worth shipping for open mode **now** (§6, stage 0). |
| `update confirm` link path (`build_observation(identity=existing key)`) | **Reused**: a linked mention records against the candidate's stored key exactly as `update confirm` already does. |
| `reviews/reextract.extract_chunk` | Gains a closed variant, the harness for §5. |

### 3.2 Observations and keys

- `name` stays "verbatim what the chunk said" (the mention text). `canonical_name` is the
  candidate's name. `key` is the candidate's stored key via `identity=` for a link, or
  `aggregate_key(name, …)` for NEW and occasions. `observation_id` is unchanged in formula. It
  is now stable across runs as long as the link is stable, which is the property step 0 found
  missing.
- New fields: `_spans` (`[[start, end], …]` within the chunk), `_link` (`narrator | document |
  exact | kin | graph | lookup | local | new | weak`), `_mentions` (count in the chunk). These
  travel through staging `observations.json` and the vault-sync fingerprint like the other
  fields.
- `context` is **derived** from spans (the sentence around each), not generated. `description`
  is absent in `link`/`annotate` modes (arm B of note 04 already showed nothing is lost in
  agreement).
- `aliases` are derived: the surface forms linked to an entity that differ from its name. To
  stop a wrong link becoming a recorded alias that strengthens itself through future exact
  hits, an alias from links counts towards `exact_name_hits` only once it is seen in ≥ 2
  documents or confirmed in curation (mark `alias_source`).
- Relation observations: `rel_type` ∈ enum. `description`, `properties` and `context` are
  replaced by the evidence sentence ids → derived sentence. `relation_observation_id` is
  unchanged.
- Projection: no key-rule change. Entities key on the same tuple, and the deterministic
  rebuild from staging is unaffected (links are stored in staging, not recomputed).

### 3.3 Downstream consumers

| Consumer | Effect |
|---|---|
| `entity-resolve` | Name and alias legs: better (fewer twins, more aliases backed by data). `entity_embedding` leg: `name: description` becomes name + type + first mention sentence (built in code), so descriptive references ("the detective") must be re-measured (note 01 §3 caveat). `twins` shrinks. |
| `entity-context` | Reads AGGREGATES → Observation → chunk: unchanged. No per-observation description; evidence sentences are exact. `projection synthesize` becomes on-demand. |
| `pattern8 --via mentions` | Better: co-mention is the closed task's main output, and the most stable part of it. |
| `pattern1/2/5/6/7`, `RELATES_TO` readers | Far fewer relation types (enum only). Edges that today use undeclared labels disappear. Any saved view or skill text that names an undeclared label must be checked (`domains validate` already checks views against declared keys; extend it to rel types). |
| `query happenings`, `graph timeline` | Occasion names become type labels (§2.2): `--match` on `type`/name still works, and same-day duplicates fold. Rows read differently ("tennis" rather than a sentence). |
| mart (`mart/graph.py`) | `happenings` gains reliable `participants` as keys. `bridges` uses `rel_type` as role, so roles become the enum. `mentions` reads `head(o.context)`, which is now a derived sentence (better). `same_chunk_members` is unchanged. Rebuild after migration. |
| insights | `same_as_candidates` gets fewer, harder pairs. Type trends and dormancy read cleaner `type`/occasion names. Communities and brokers run on a sparser, typed edge set. Expect a one-time snapshot diff spike; tune thresholds after. |
| temporal | `occurs_on` tokens unchanged. Occasions must stay off the `identity=` path (§2.2). Fact-level dates from properties are unchanged. `retime` re-derives from staged observations, so the new fields must survive `retime_observations`. |
| `property-audit` | The `in_description` share means nothing without descriptions; report it as n/a. |
| reviews (`shape`, `answerability`, `reextract`) | Read `context` / `description`: adjust to derived context. |
| `conflicts`, supersession, `catalogue` | Unchanged mechanisms. Catalogue `names`/`types` get smaller and cleaner. |
| `table2graph` | Unaffected; it is already closed. |

## 4. Risks

1. **Recall of new entities, and over-linking.** A closed list biases the model towards
   linking (a choice always returns an option). Fragmentation is cheap: same-as repairs it.
   A **false merge** is expensive: silent, propagated into aliases, and undone only by
   curation. Mitigations: NEW is always offered; the lexical-support check (§1.4) turns
   unsupported links into NEW plus a same-as suggestion; a link to a candidate of another class
   is impossible. A false merge must be measured, not assumed away (§5).
2. **Mention recall.** "Find mentions of these classes" may still skip things. That is fine
   for a graph whose value "rests on what recurs" (note 04), but abstract classes (IDEA,
   concepts without a term layer) will lose recall to `open`. Keep them `open` or leave them to
   vector search.
3. **Candidate list vs prompt size.** Per document: narrator + document-own + up to ~15
   exact + 25 nearest + local names ≈ 50–80 candidates × ~70 characters ≈ 3.5–5.5k. Filtered
   per chunk (exact hits in this chunk, kin, narrator, top-10 nearest, local names found in the
   chunk) it is typically 10–25 candidates, ≈ 1–2k characters. That is less than the fixed
   prompts it replaces (entities 9.6k / 15.8k, relationships 5.9k / 8.1k before chunk text).
   A long banking chunk with many products may need 40+, still under 3k. Cap at 60 per chunk
   and log when the cap cuts.
4. **Cold start.** In an empty vault there are no graph candidates: only narrator,
   document-own and local names. The first documents decide the names, as they do today with
   the vocabulary, and order effects remain. Options: (a) accept it and rely on §1.6 + same-as;
   (b) a bootstrap pass that runs the proposal step (source 7) over the first N documents and
   seeds a provisional lexicon before any linking; (c) a curated term/people list per domain
   (narrator config already is one). Ship (a) and measure. Note that the pilot vaults of note
   03 are cold-start vaults by construction, which makes them a good test of this risk.
5. **Coreference.** Covered by §1.5. Residual risks: first person inside unmarked reported
   speech; "we" with an unnamed group; kin words in someone else's voice ("her dad"). The rule
   applies kin → narrator's kin only for an unqualified or "my" kin word; "her/his X" → NEW
   unless the model links it with lexical support.
6. **Order dependence and re-extraction.** A link depends on the graph at ingest time, so
   re-extracting document X after Y may link differently. This is also true today (vocabulary,
   lookup), but now it decides the key directly. The rebuild stays deterministic (links are
   staged). Store a hash of each chunk's candidate list in staging so that a changed link can be
   explained.
7. **Linking to stale keys.** A stored key that later merges or is renamed leaves links
   pointing at a member key. That is handled by `same_as` as for `update confirm`, but a
   renamed canonical needs a re-key path (exists for `update`; check `refine-graph`).
8. **Cost per chunk.** Today: about four calls per chunk (three extraction + summary) plus
   three per document. Closed: one closed call (+ properties only where a linked class declares
   properties) + summary, and per document the context summary (already there) and rarely a
   reduced canonicalisation call. Expect roughly half the calls per chunk. Output shrinks more
   than arm B's −36 to −51 %, since ids replace names and nothing is free text. Wall time
   follows the number of calls in a row more than output size (note 04 reading 2), so expect
   about −40 to −50 %. An estimate, to be measured.
9. **Model behaviour on enums.** Some models answer with near-ids ("C3a", the name instead of
   the id). Validation drops these. Accept them only through an exact name → id fallback; never
   fuzzy-match.

## 5. A cheap test with the step-0 harness

Same chunks as note 04 (10 brain01 notes, 8 banking chunks from 4 expected documents), same
models (`claude-haiku-5-5`, `gpt-6-luna`), scratch `ARTMIND_HOME`, nothing written to the
vaults, scripts and raw results in the session scratchpad.

**Arms.** A1/A2 are the existing open runs (reuse step 0's results). **C1/C2** are the closed
task run twice. Optionally **C1'** uses candidates from code only (sources 1–4 + 7a) to show
what the graph-derived sources add.

**Candidates without leakage.** The live graph already holds entities extracted *from these
very chunks*. Build each test document's candidate list read-only from the graph, **excluding
entities whose observations all come from that document** (leave-one-document-out). Otherwise
the closed arm is handed the answers.

**Harness.** One scratch script beside step 0's. It builds candidates with
`retrieve_vocabulary` / `exact_name_hits` / `lookup_name_candidates` in a read session
(filtered as above), uses `domain_config.narrator` and the kin groups, renders the §1.3
prompt, calls `extraction.extract_with_retry`, and applies the §1.4 checks. No repo change.

**Measures.**

1. **Run-to-run agreement**, C1~C2 against A1~A2. Entities as Jaccard on (linked key or
   normalised NEW name, class), and also on (span, key), which is stricter. Edges as Jaccard
   on (subject key, predicate, object key). Report per identity kind (name / category /
   occasion annotation).
2. **Linking accuracy** on a labelled sample (~150 mentions per corpus; brain01 labels stay
   in the scratchpad and are reported as counts): correct link, correct NEW, **false merge**
   (linked to the wrong existing entity), missed link (NEW where a candidate fitted). A silver
   standard can be had for free: the curated graph (after same-as) says which key each A-run
   name landed on, so check whether C linked the same mention to that key.
3. **Recall against A** of recurring things: of A's named-class entities whose key has ≥ 2
   observations in the graph, the share C also finds. Inspect a sample of C-only and A-only
   items.
4. **Attribution:** on the chunks behind reviews e9a14f and a418e4, are first-person actions
   on the narrator, and are same-day duplicates folded?
5. **Constraint compliance:** drop rates per §1.4 check (non-verbatim span, unknown id,
   undeclared predicate, weak link).
6. **Cost:** calls, input/output characters, seconds per chunk.

Budget: 18 chunks × 2 runs × 2 models × 1–2 calls, about 150 calls. Comparable to step 0's
single arm, and under an hour of wall time.

**What would justify building it** (all on both corpora unless stated):

| Measure | Go | No-go |
|---|---|---|
| Entity agreement, name/category classes | ≥ 0.85 brain01, ≥ 0.60 banking (floor: 0.61–0.63 / 0.22–0.31) | < 0.75 brain01: span selection, not naming, drives variance, and closing names won't fix it |
| Edge agreement | ≥ 0.50 brain01, ≥ 0.30 banking (floor: 0.26–0.35 / 0.06–0.09) | no gain over A |
| False merges | ≤ 2 % of links | > 5 %: linking corrupts identity faster than same-as can repair it |
| Recall of recurring entities | ≥ 95 % | < 90 % |
| Attribution cases | narrator correct on the e9a14f chunk(s); duplicates folded on a418e4 | — |
| Cost | calls and wall time ≤ A | more than A |

If agreement rises but false merges are high, tighten lexical support and re-test before
deciding. If only brain01 passes, adopt `link` for name classes in narrator domains first and
leave banking for the term-layer work.

## 6. Verdict and staged path

**Feasible**, for `name` and `category` classes. The machinery exists: candidate retrieval,
the name lookup, narrator config, kin groups, the document-own entity, the stored-key
observation path and declared relation pairs. What is missing is making them binding and
checking the output in code. It is **not** a replacement for the whole extractor: occasions
need a different form (annotations named by type), and banking's clause classes need
structure or a term layer, not linking. Hence a per-class `extraction:` mode with `open` as
the default.

Rough size (excluding tests):

- a new module (e.g. `artmind/linking.py`): candidate assembly, per-chunk filtering, prompt
  rendering, validation, coreference rules, NEW reconciliation, about 700–900 lines;
- one `meta.yaml` template (`closed`);
- `extract_kg` / `_process_chunk`: a branch by class mode, and properties scoped per entity,
  about 200 lines;
- observations: `_spans`, `_link`, derived context and aliases, about 100 lines;
- schema validation for `extraction:`, about 80 lines;
- consumer updates (reviews, `property-audit`, entity embedding text, mart participants),
  about 150 lines;
- tests, about 1,000 lines, in the `test_update.py` recorder style: assert on the keys and ids
  sent, not counts.

In all: a medium change, roughly 2–3 focused sessions after the experiment, plus a
re-extraction per migrated domain.

**Stages.**

0. **Quick wins, open mode, no design change:** reject relationships whose `rel_type` is not
   declared for the pair, and entities whose class is not in the schema (`_filter_valid_items`,
   with counts in the log). Link first-person tokens to the configured narrator in code after
   extraction. Each stands alone, and each is measurable with step 0.
1. **Experiment (§5).** No repo change. Go/no-go on the table above.
2. **`extraction: link` for name/category classes** behind the per-class flag; other classes
   stay `open` in a reduced prompt. Pilot in note 03's kgx vaults (a cold start, which tests
   risk 4), judged on the graph-dependent questions with repeated runs.
3. **`extraction: annotate` for occasions** (type-named, participants as facts); update
   `happenings` and mart, then re-measure same-day duplicates.
4. **Banking clause classes:** `structure` for provisions and steps; a term layer (note 02)
   for concepts; `open` only for clause content.
5. **Retire what the closed task makes redundant:** descriptions in linked classes,
   `canonicalize_document` outside the ambiguous-NEW case, the NARRATOR prose in schemas, and
   the entity embedding text that relies on descriptions (after the `entity-resolve`
   re-measure).
