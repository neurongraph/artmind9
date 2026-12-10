# 03 — Pilot plan: lean extraction on small copies of two vaults (2026-12-09)

Goal: decide whether the lean graph (note 01 §4, stage v1) keeps answer quality while cutting
extraction time and graph size, on small new vaults, before touching a whole corpus. The source
vaults (banking_corpus, brain01) are only read: documents and their committed domain config are
copied out; nothing is written back.

Privacy: brain01 questions appear by number and counts only. The experiment vaults holding brain01
notes are created `--localOnly` and are never pushed.

## 1. What is compared

| Arm | Extraction | Query code |
|---|---|---|
| **A — current** | the source vault's own `domains/meta.yaml` and schemas, unchanged | master |
| **B — lean prompts** | same schemas; `meta.yaml` output formats without per-entity `description` and `context`, and without relationship `description`, `properties`, `context`, `bidirectional` | master |

B needs no code change: extraction requires only `id`, `name`, `entity_class`
(`REQUIRED_ENTITY_FIELDS`), and a vault carries its own `meta.yaml`. With no description,
`entity_embedding` becomes the name alone, which is also the query-time ablation.

Both arms are fresh vaults, so both are chunked by today's splitter (section packing up to
`ARTMIND_KG_CHUNK_SIZE` 7500). The stale-split effect (note 01 §2.4) is therefore not in the
comparison; it is measured once, from arm A against the source vault's numbers.

Not in this pilot: narrator and kinship rules, the evidence check, terms, events as chunk tags.
Each is a later arm, added only if B holds.

## 2. Questions and documents

### banking (8 questions, about 29 documents of 63)

| Q | Why | Expected docs |
|---|---|---|
| Q01 | multi-document operational answer | 3 |
| Q04 | product facts and rate tiers (properties) | 2 |
| Q07 | answer as of a date, before a revision | 1 |
| Q09 | how a policy changed (graph-first recovery, spec 2026-11-19) | 2 |
| Q14 | open miss, 3 of 6 | 2 |
| Q18 | an incident across policies (graph-first recovery) | 6 |
| Q25 | which version controls (supersession) | 3 |
| Q32 | open miss, 3 of 6 | 4 |

Union of expected documents: 19 (two are CSV tables, loaded as structured tables, not extracted).
Added: the predecessors the supersession questions need (`policies/policy_customer_identification.md`,
`sop_procedures/sop_account_opening.md`; `policies/policy_complaints.md` is already in) and about
8 same-folder siblings as distractors (e.g. `policy_aml`, `policy_fraud`, `sop_kyc_verification`,
`sop_account_closure`, `sop_standing_orders`). Today's splitter gives the whole corpus 122 chunks
(staged today: 1,530), so the subset is about 55–60 chunks.

### brain01 (7 questions, 129 notes of 1,738)

Q02, Q03, Q04, Q10, Q14, Q24, Q27: questions about named people and their history, where
extraction (identity, attribution, typing) decides the answer. Their must and optional items name
50 dated notes; the notes one day either side are added (79 more), so multi-day events and
nearby distractors are present. Breadth questions (Q05, Q06, Q08, Q12, Q15) and Q16 (no dated
notes in its items) are left out: a small vault changes their difficulty too much to compare.

Cheaper variant if time matters: the 50 core notes plus 30 random notes (80 notes).

### What a subset can and cannot show

A subset vault is easier than the full one (fewer distractors), so its scores are compared **only
between arms on the same subset**, never with full-vault runs. Must-items whose evidence sits in
notes left out are unanswerable in both arms; they lower both scores equally.

## 3. Time and cost

Measured: brain01 extracts a one-chunk note in about 72 s (last 27 logged notes; four to five
LLM calls each). Files are processed one at a time and only chunks run in parallel, so a corpus of
short notes gets no parallelism. Banking has no timing in its logs; packed chunks are larger, so
its per-document time is measured in step 2.

| Vault | Docs | Extraction per arm (estimate) |
|---|---|---|
| kgx-bank-a / -b | ~29 | 1–2 h |
| kgx-brain-a / -b | 129 | ~2.6 h (80-note variant ~1.6 h) |

Arms run in separate vaults, so A and B of one corpus can extract at the same time if the provider's
rate limit allows.

Benchmark: 3 runs per arm (the classic-vs-classic noise band was 0–6 must-items, note 19).
(8 + 7) questions × 3 runs × 2 arms = 90 agent turns, about $35 at the ~$0.39 per turn seen in
traces, plus the grader.

## 4. Steps

0. **Micro-check, no vault (optional, read-only on the source vaults).** `artmind review reextract
   --chunk <ids> --meta lean_meta.yaml --maxChunks 10` on 10 chunks the selected questions cite:
   compares lean vs current output (entities, relations, answerability) and shows LLM variance by
   running once without `--meta`. Writes nothing. Catches a broken lean prompt in minutes.
1. **Build the vaults.** `artmind vault new kgx-bank-a --localOnly` (and -b, kgx-brain-a, -b):
   each gets its own neo4j-manager instance and folder. Copy in the selected documents (same
   relative paths), `vault.yaml` mappings, and `.artmind/domains/{schemas,plan,metadata,meta.yaml}`
   from the source vault (plan holds the narrator). Not copied: staging, insights, mart, topic
   plans, views (built on the full corpus, they would mislead). Arm B replaces `meta.yaml` with the
   lean one.
2. **Extract.** `env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 artmind ingest sync <paths>` in each
   vault, then `ingest table2graph` for the two CSVs (banking). Record wall time, LLM calls and
   tokens (`llm_calls.log`), chunk failures.
3. **Shape.** The note-01 statistics per arm: entities, singletons, generated text ÷ source,
   relation types, person keys sharing a first token, plus the anchor people of the brain01
   questions (how many keys each one has).
4. **Benchmark.** A questions file per corpus with only the selected questions and their tiers
   (copied from the source vault's files) in each vault's `benchmarking/`; run from that vault's
   admin console (Evaluate), 3 runs per arm. Grade with `traces compare --baseline <A runs>
   --variant <B run> --grade` (`ARTMIND_COMPARE_JUDGE=1`).
5. **Decide.**
   - B within the noise band of A on missed must-items, no new must-not hits, and clearly
     faster / smaller → lean v1 is worth building properly (narrator rule, evidence check), then a
     whole-corpus run.
   - B worse → run A with descriptions hidden at query time (needs a small query flag) to tell
     whether the loss comes from retrieval reading descriptions or from extraction quality.

## 5. Two findings this planning turned up

- **No file-level concurrency.** brain01's 1,738 one-chunk notes run strictly one after another
  (~35 h for the corpus at 72 s each). Running several files at once would cut that several times
  over, independent of any design change.
- **Stale banking split confirmed at corpus scale:** 1,530 staged chunks against 122 from today's
  splitter (note 01 §2.4).
