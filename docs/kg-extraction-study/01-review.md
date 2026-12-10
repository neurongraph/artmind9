# 01 — Review of knowledge-graph extraction (2026-12-09)

Opening note for a critical review of how artmind builds its graph, prompted by three questions:
should extraction be more deterministic (GLiNER + a decision model, or NuExtract), should the graph
carry less LLM-written text, and would either make retrieval faster, simpler and better.

Privacy rule as in `docs/query-routing-study/`: brain01 appears by counts only; banking_corpus is public.
All numbers below come from staging (`<vault>/.artmind/data/kg/`), the trace registry
(`trace_spans`), miss records (`logs/misses/`), the run-I defect backlogs and the two brain01 review
dossiers. No LLM, no Neo4j.

## 1. What the pipeline is today

| Layer | Nodes | Written by | Vectors |
|---|---|---|---|
| Text | `Document` → `DocChunk` → `DocPassage` (~1200 chars) | splitter, no LLM | every passage |
| Summaries | `DocSummary` per chunk and per document | 1 LLM call per chunk + 1 reduce | each summary |
| Observations | one per (chunk, entity mention): name, aliases, class, type, **description** (2–4 sentences), **context** (verbatim quotes), declared properties | 3 LLM calls per chunk (entities, properties, relationships) | none |
| Relationships | `RELATES_TO` with rel_type, **description**, free **properties**, **context**, bidirectional | the relationships call | none |
| Entities | projection of observations by key `name|class|domain`; description = latest winner, or an explicit `projection synthesize` rewrite | deterministic rebuild; synthesize is LLM | `embedding` = `name: description`; `name_embedding` = name + aliases |

Per document: one document-context summary, one canonicalisation call, one document summary.
So a chunk costs about four LLM calls, three of them with large fixed prompts: the entities prompt is
9.6k characters for `personal_journal` and 15.8k for `banking.policy` before any chunk text, the
relationships prompt 5.9k and 8.1k.

## 2. What the data says

### 2.1 The graph is mostly singletons and generated text

| | brain01 | banking_corpus |
|---|---|---|
| documents / chunks | 1,738 / 2,092 | 63 / 1,530 |
| median chunk text | 236 chars | 337 chars |
| observations per chunk | 9.4 | 7.0 |
| relationships per chunk (excl. `EXTRACTED_FROM`) | 11.1 | 8.7 |
| entity keys | 10,294 | 7,493 |
| keys seen once (singletons) | **88 %** | **86 %** |
| LLM-written text (descriptions, contexts, relation descriptions) ÷ chunk text | **9.6×** | **7.3×** |
| distinct relation types | 156 | 429 |
| names of 4+ words | 20 % | 38 % |

Singletons by class: brain01 EVENT 99 %, ACTIVITY 98 %, PLAN 98 %, IDEA 95 %, OBJECT 83 %,
PERSON 60 %. banking PROCESS_STEP 96 %, COMPLIANCE_OBLIGATION 98 %, BUSINESS_RULE 95 %,
POLICY_PROVISION 84 %. Occasion classes are one-per-day by design, so for them a "node" is a
restatement of one chunk. The banking clause classes (step, provision, obligation, rule) are
clauses of text, not things that recur. The top banking relation types are `contains` and
`related_to`.

### 2.2 Spans are right; interpretations are where it goes wrong

Entity `context` quotes found verbatim in their chunk: brain01 98 %, banking 96 %. Relationship
`context`: brain01 96 %, banking **66 %** (the relationships step paraphrases its evidence).

The extraction failures on record are all interpretation, not span-finding:

- Review rv-2026-10-11-e9a14f (stage `extraction`): the narrator's first-person trip was attributed
  to another named person, so the edge a count needed was never made.
- Review rv-2026-10-17-a418e4 (stage `extraction`, open): sentence-like entity names (a query
  phrase, a trait sentence, "X person") and several near-duplicate "visit" entities.
- brain01 Q04: a person typed as a colleague in 4 of 7 observations though no note says so; after
  the same-as merge, **the entity description still said colleague** — the description field
  carried the error forward.
- brain01 Q14: a parent split across kinship and role names until curation merged them.
- brain01 PERSON keys: 639 of 1,200 share a first token with another key (an upper bound on
  fragmentation; some are different people).

### 2.3 What retrieval actually reads

Traced command counts: banking 1,604 `survey`, 1,001 `vector-text`, 544 `chunks`, 515
`pattern10` (open a document) against 19 `entity-resolve` and 12 `entity-context`. brain01 598
`entity-resolve` and 341 `entity-context` beside 958 `survey` and 452 `vector-text`.

The graph-first design (spec 2026-11-19) recovered missed items through `entity-resolve` →
`entity-context --includeChunks` and `pattern8 --via mentions`: who is named in which chunks,
then the chunk text. Neither path needs an entity description or a relationship description.

Miss records (latest run per vault): banking 249 answer, 174 vocabulary, 115 scope, 2 identity;
brain01 188 answer, 96 vocabulary, **75 identity**. Most misses are reading depth and vocabulary,
which extraction does not cause. Identity misses (brain01, 21 %) are the part extraction owns.

### 2.4 Banking is extracted from a stale split

Section packing (commit `1095d2a8`, 2026-10-25) packs consecutive sections up to
`ARTMIND_KG_CHUNK_SIZE`. `_chunk_cache_matches` judges a stamped chunk cache by the body hash
alone, so a note whose body has not changed keeps its old per-heading split through every
`--reextract`. Example: `call_centre_script` is staged as 17 chunks (78–1,021 chars); today's
splitter makes 2 (about 5,000 each). Banking extraction therefore runs roughly 8× the calls it
would on today's code, each with ~16k characters of prompt around a few hundred of text, and
each chunk sees too little of its document to name and attribute well. brain01 is not affected
in the same way: its notes are short, so most notes are one chunk.

## 3. The hypotheses against this evidence

### H2.1 A more deterministic extractor (GLiNER + decision model, or NuExtract)

What the options are (sources at the end):

- **GLiNER / GLiNER2** — encoder span models (205M–340M, CPU), labels given at inference;
  GLiNER2 adds classification, structured fields and relations behind one schema API. Good at
  named spans (person, place, organisation, product, system). Not built for clause-level
  "entities" (provision, step, obligation, idea, plan) and does no coreference ("I", "Dad",
  "she").
- **GLiREL / GLiNER-Relex** — zero-shot relation classification over given entity pairs; a
  pipeline suffers error propagation from the NER stage.
- **Jev (TypeSafe)** — a hosted decision model: text state + typed questions (yes/no, choice of
  up to 255 options, score) → calibrated probabilities, ~100–500 ms, no text generation, no
  spans. Weak at dates, counting, multi-hop and long irrelevant state; a choice always returns
  one of the options. Hosted only: chunk text would go to a new provider. Open stand-ins:
  GLiNER2.5-Decide (local, claims are self-reported), Cloudflare Clef (open weights, datacenter
  GPU).
- **NuExtract 2.0** — 2B–8B extraction LLMs driven by a JSON template; local; vendor-reported
  accuracy only. Generative, so it can still misattribute, but a template has no free-text
  fields.

Assessment:

1. Determinism buys stability and speed, not correctness. The observed errors (who did it, what
   type, which relation) are the semantic decisions encoders do worst. GLiNER would not have
   fixed the first-person attribution; a narrator rule would.
2. The useful split is **find in code, decide with a model**: candidates from the schema
   lexicon (existing names and aliases), GLiNER for new named spans, and rules for the narrator
   and kinship terms; then a constrained choice (link to which entity, which class, which
   relation from the schema's list, who is the agent). That choice can be an LLM call with an
   enum, Jev, or a local decision model, and can be swapped and measured.
3. Coverage is the limit. GLiNER-style classes are about 56 % of brain01 observations (PERSON,
   LOCATION, ORGANIZATION, OBJECT) and a minority of banking's. The rest are clauses, occasions
   and ideas, which are better as annotations on the chunk than as entities (H2.2).

### H2.2 Less synthesised text, a sharper graph

The evidence supports it:

- 86–88 % of entities are singletons and 7–10× the source text is generated around them.
- Retrieval reads chunks; the recovered misses went through mention links, not descriptions.
- Descriptions propagate errors (Q04) and feed `entity_embedding`, the vocabulary retrieval and
  same-as candidates, so a wrong description also skews identity.

Caveats to test, not assume: the `entity_embedding` leg of `entity-resolve` finds descriptive
references ("the detective"); the description is the "wiki" a person may read; IDEA / EMOTION /
BANKING_CONCEPT recall would fall if the extractor becomes stricter, and only vector search
would then cover them.

## 4. A candidate design to discuss: a lean graph

1. **Text layer unchanged** — documents, chunks, passages, summaries remain what the agent reads.
2. **Mentions** — `(DocChunk)-[:MENTIONS {span}]->(Entity)` for identity-bearing classes only
   (people, places, organisations, products, systems, roles, named policies). Found by lexicon
   match, GLiNER for new spans, and rules (narrator, kinship); linked by a constrained choice
   among code-made candidates. Entities carry name, aliases, class, type, declared properties —
   no per-observation description.
3. **Typed facts** — one constrained call per chunk given the chunk and its resolved mentions:
   `{subject, predicate ∈ schema enum, object | value, evidence offsets}`. Rejected unless the
   evidence is verbatim, both ends are mentions, and the predicate is declared. No relation
   description, no free relation properties.
4. **Occasions and clauses as chunk annotations** — date, kind, participants (mentions), place;
   `happenings` reads these instead of per-day EVENT/ACTIVITY nodes. Banking steps and provisions
   come from document structure (numbered steps, defined terms, section headers).
5. **The entity page at query time** — `entity-context` already assembles mentions, facts and
   chunks; `synthesize` becomes on demand, not part of the graph's identity path.

Expected effect, each to be measured: fewer calls and far fewer output tokens per chunk (speed);
roughly the occasion and clause singletons leave the entity layer (complexity); attribution by
rule, closed predicates, and no description to carry an error forward (quality). Risk: graph
recall of implicit relations and abstract concepts.

## 5. Cheapest experiments, in order

1. **Re-split banking** under today's packing (fix or work around the body-hash-only cache
   check) and compare calls, time and benchmark answers before anything else. It changes speed
   and context per call without touching the design.
2. **Query-time ablation** — hide entity descriptions from `entity-resolve` (vector leg on
   `name_embedding`) and `entity-context`, run the benchmark subsets with `traces compare`. No
   drop means descriptions are not earning their cost.
3. **Extraction bake-off on a gold set** — ~40 brain01 and ~40 banking chunks hand-labelled for
   mentions, attribution and typed facts; current pipeline vs GLiNER2 + constrained choice vs
   NuExtract vs one constrained LLM call. Measure precision, recall, attribution accuracy,
   seconds and tokens per chunk.
4. Only then a pilot domain on the lean graph, judged on the graph-dependent questions
   (brain01 Q03, Q04, Q10, Q14, Q16; banking Q09, Q18) and the full benchmark.

## Sources

- GLiREL, NAACL 2025 — https://arxiv.org/abs/2501.03172
- GLiNER-Relex — https://arxiv.org/abs/2605.10108
- GLiNER2, EMNLP 2025 demos — https://arxiv.org/abs/2507.18546
- NuExtract 2.0 — https://numind.ai/blog/outclassing-frontier-llms----nuextract-2-0-takes-the-lead-in-information-extraction
- Jev — https://flaviocopes.com/jev.md ; https://hackernoon.com/inside-jev-how-decision-models-trade-text-generation-for-typed-calibrated-answers ; GLiNER2.5-Decide vs Jev — https://soniqo.audio/blog/gliner-decide-vs-jev
- LazyGraphRAG — https://www.microsoft.com/en-us/research/blog/lazygraphrag/
- HippoRAG 2 — https://arxiv.org/abs/2502.14802
- RAG vs GraphRAG — https://arxiv.org/abs/2502.11371 ; When to use graphs in RAG — https://arxiv.org/abs/2506.05690
- When is graph structure worth its cost — https://arxiv.org/abs/2609.18099
- Are LLMs effective KG constructors — https://arxiv.org/abs/2510.11297
