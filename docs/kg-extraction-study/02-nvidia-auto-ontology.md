# 02 — NVIDIA Auto Ontology, and what it suggests for artmind (2026-12-09)

Read: the repo README and `docs/architecture.md` at HEAD, plus two secondary write-ups (aiwiki,
oflight). Benchmark figures below are NVIDIA's or third parties', not reproduced here.

## 1. What it is

An Apache-2.0 library (released 2026-10-21; v1.3.0 on 2026-11-24) that builds a governed semantic
layer over **relational databases** for agents that write SQL. It does not read documents; the
README lists unstructured data as future work. Its "graph" is relational (Postgres + pgvector),
not RDF/OWL or a graph database. Interchange is Apache Ossie YAML.

| Element | Meaning |
|---|---|
| Term (concept) | name, description, synonyms, display name; embedded |
| Column attribute (mapping) | a column tied to a term, one-sentence description |
| Semantic foreign key (relationship) | declared or inferred join, incl. bridge tables |
| SQL attribute (metric) | reviewed SQL under a term, e.g. one agreed "revenue" |
| Certification | a reviewed flag on a name, description or attribute |

Pipeline:

1. **Catalog ingest** (startup, daily, on new connection): schema, optional PII tagging (rules,
   then LLM for undecided columns), embeddings.
2. **Compilation** (admin-enabled; only tables with no term yet, so human edits survive):
   - deterministic profiling: up to 1,000 sampled rows, a column is unique at ≥ 95 % distinct;
   - LLM proposes terms, synonyms, descriptions, FK candidates, junction tables, metrics from up
     to 10 query-history expressions per term;
   - **every inferred join is checked against the data**: kept only if distinct values overlap
     and a join returns a row; declared keys win; embedding search + LLM pick otherwise;
   - rules group copies of one schema (`OLD_X` / `NEW_X`) into term families.
3. **Human loop**: draft → test with questions (`check_answerable`, `ask_question`) → edit →
   certify. Certification marks a term reviewed; it does not change retrieval.
4. **Query time**: MCP (9 read-only tools: `search_terms`, `get_term`, `check_answerable`, …) or a
   ReAct agent with `retrieve` / `run_sql` / `submit`, 24 tool calls and 10 SQL runs per question.
   `run_sql` rejects tables or columns the agent was not shown by `retrieve`.
   `check_answerable` extracts the question's entities and scores the share that match a term,
   attribute or sampled value.

Models: Nemotron reasoning, embed and rerank NIMs by default; any OpenAI-compatible endpoint per
role. Stated evaluation rule: judge the ontology by the lift of the same agent with and without it.
Reported: BEAVER #1 at 14.1 % execution accuracy (Opus 5.5), "+10 points" on BIRD-Interact dev,
"up to 20 % higher accuracy, 4× fewer tokens" in release notes. The README's "reconciles
definitions across systems" has no described algorithm beyond term families and one default join.

## 2. Where it sits against artmind

It is the counterpart of artmind's **structured-store** side, not of document extraction:

| Auto Ontology | artmind today |
|---|---|
| terms, synonyms, column mappings | `domains/metadata/<d>.meta.yaml` (descriptions, glossary, rules), `db mappings` |
| semantic FKs, bridges | `db bridge`, `grain`, mart dimension links |
| metrics as reviewed SQL | mart facts, metadata `rules` |
| certification | Curate → Tables (confirm, set class) |
| text-to-SQL agent | `text2sql` via sql-browser |

Replacing sql-browser with it is possible (DuckDB connector) but brings Docker, Postgres and a
second agent loop for a small share of artmind's questions (banking 178 `text2sql` spans of about
6,300). Not the interesting part.

## 3. The ideas that carry over to graph extraction

### 3.1 An ontology layer separate from extracted instances

Auto Ontology's unit is the **term**: a concept with synonyms and a definition, proposed by an LLM,
tested with questions, certified by a person, and kept stable. Instances are the data rows it
points at; they are never invented.

artmind has no such layer on the document side. A concept lives either in the schema (a class) or
as an extracted entity per chunk: banking's BANKING_CONCEPT, POLICY_PROVISION and
COMPLIANCE_OBLIGATION entities are 81–98 % singletons (note 01 §2.1). The same concept is
re-proposed by every chunk that mentions it, and its "definition" is whichever chunk's description
won.

The miss records point here: **vocabulary** misses are the second-largest kind (banking 174,
brain01 96), larger than identity misses. Note 19 §4 already named "catalogue `terms` / aliases"
as worth building. A certified term layer — concept, synonyms, definition, the documents that
define it — is the document-side version of Auto Ontology's terms.

### 3.2 LLM proposes, data confirms

An inferred join is stored only if the data agrees. Note 01's lean-graph proposal has the same
rule for facts: kept only if the evidence is a verbatim span and both ends are resolved mentions.
Further confirmations in the same spirit:

- a proposed alias is kept only if both names co-occur with the same neighbours in some chunk;
- a proposed class for a span is kept only if a profile of that class's other members agrees
  (the `property-audit` style of counting, applied to classes);
- a canonical-name merge is kept only if the two names never appear as different people in one
  chunk.

### 3.3 Compile once, keep edits

Compilation touches only what has no term yet, so a certified term is never regenerated.
artmind re-extracts per chunk and then reconciles (vocabulary, name lookup, canonicalisation,
same-as curation). With a certified term and entity layer, extraction becomes a lookup against
it plus proposals for what is new, and curation work is not undone by the next re-extraction.

### 3.4 Answerability before retrieval

`check_answerable` maps the question's entities to terms and reports coverage before any query
runs. artmind's `orient` describes the corpus but does not map a question's words to the corpus's
words. A `query terms <question>` (or an orient option) that returns which question words match
certified terms and synonyms, and which match nothing, would attack vocabulary misses directly
and keep the agent in charge of the plan (note 19's lesson: give the agent data, not routing).

### 3.5 Evaluation stance

"Same agent, with and without the layer" is the ablation note 01 §5 proposes for descriptions.

## 4. Where it does not help

- No prose: nothing on mention finding, coreference, first-person attribution or relation
  extraction from text — the errors note 01 found.
- Its reconciliation is thin; artmind's identity machinery (aliases, name lookup, same-as,
  occasions) is more developed.
- Its certification flag does not affect retrieval; artmind would want certified terms to be
  preferred by extraction and search.

## 5. How this changes note 01's candidate design

Add a fourth layer between the schema and the mentions:

1. Schema — classes, properties, predicates (as now).
2. **Terms** — per domain: concept, synonyms, short definition, defining documents; drafted by an
   LLM from the corpus (one pass over summaries or frequent noun phrases, LazyGraphRAG-style), tested with
   benchmark questions, certified in the Curate tab; stored as committed YAML like views.
3. Entities — identity-bearing things (people, places, organisations, products, systems).
4. Mentions and typed facts — per chunk, linked to terms and entities, evidence-checked.

Concept-like classes (BANKING_CONCEPT, IDEA, and most clause classes) move from per-chunk entities
to terms plus chunk mentions. Experiment to add: measure how many of the 174 + 96 vocabulary misses
a term layer with synonyms would have matched (no LLM: the miss records carry the phrase and the
added terms).

## Sources

- README — https://github.com/NVIDIA/auto-ontology
- Architecture — https://github.com/NVIDIA/auto-ontology/blob/main/docs/architecture.md
- NGC container — https://catalog.ngc.nvidia.com/orgs/nvidia/-/containers/auto-ontology/
- aiwiki — https://aiwiki.ai/wiki/nvidia_auto_ontology
- oflight — https://www.oflight.co.jp/en/columns/nvidia-auto-ontology-semantic-layer-ai-agents-2026
