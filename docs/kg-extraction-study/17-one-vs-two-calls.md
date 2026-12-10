# 17 — One linking call or two? (spec choice C2, V1)

2026-12-11. Throwaway prototype in the session scratchpad (scripts copied beside this note,
`c2_scripts/`); no artmind code, schema, spec or `00-status.md` changed; nothing committed. Banking is
public. The journal is private, so its rows give counts only.

**Question (spec §6.4, §14.1 C2).** Does one vocabulary-linking call per chunk recover relationships as
well as two calls? The one call returns mentions, occasions and relationships together, with an explicit
coverage instruction. The two-call variant runs linking first, then a separate relationships call that is
given the linked mentions and occasions. The spec's rule: split only if one-call recall is more than 10 %
below today's.

## Set-up

- **Sample.** 30 chunks per corpus, seed 7, taken only from chunks where arm A has relationships, and the
  same chunks for every variant. Banking: `kgx_bank_a` staging, round-robin over the 8 domains (3-4 each).
  It has 151 k chars and 1,541 arm-A relationships (51 per chunk). Journal: `kgx_brain_a` staging, with
  19 k chars and 714 arm-A relationships (24 per chunk).
- **Candidates.** The closed task's `_candidates` (cap 60, only the classes of the chunk's schema), over
  the vocabularies the closed arms used. Banking used `bank/banking_vocab.json` (639 entries). The
  journal used `pilot/vocab_c.json` (101 entries, 20 EMOTION labels).
- **Schemas.** Each vault's own schemas, read with `temporal.load_schema`. Relationship names came from
  `relationship_pairs`. Roles are not declared yet (G6), so an occasion's `who` / `where` / `about` /
  `why` refs may use any name declared for the pair.
- **Document context.** Document name, heading path, "chunk k of n", and the staged `document_context.json`
  summary where one exists (48 banking documents; the journal has none).
- **V1, one call** (the §6.4 contract):
  - Mentions: a span, linked to a candidate `C<n>` or `proposed` with a class and a name. A category
    mention takes a label from its class's list and can be a relationship endpoint.
  - Occasions: `what`, `type`, `when`, who/where/about/why refs (another occasion allowed for about/why),
    each ref with a declared name, plus `context` and `derivation`.
  - Relationships between mentions, under a coverage instruction worded like today's prompt: all
    meaningful relationships, go mention by mention, stated and clearly implied (tagged), multiple edges
    per pair, "does each mention have AT LEAST one relationship". Each carries a context sentence and a
    derivation. Domain relationship guidance is included.
- **V2, two calls.**
  - Call 1 is the same linking prompt without the relationships section.
  - Call 2 is shaped like today's relationships prompt (`meta.yaml` `relationships`). It keeps the same
    cues (explicit and implicit, multiple edges, direction, at-least-one checklist, pairs block,
    guidance) and adds the document context. Its entity list is the **validated** call-1 mentions and
    occasions (`m<n>`, `o<n>`). The output is compact: ids, `rel_type`, `derivation`, context. Today's
    description and properties fields are dropped, so the two variants differ in call structure and not
    in answer format.
  - V2's occasion role edges come from call 1, as in V1. Call 2 may relate any listed entity, occasions
    included.
- **A0, the ceiling.** Today's relationships call (the same call-2 prompt) re-run on **arm A's own
  entities** for each chunk, one run. Its endpoint-matched recall against A's staged relationships is
  how well today's pipeline reproduces itself. It gives "today's" figure for the spec's rule.
- **Validation** happens in code, as §6.8 specifies: span in chunk, candidate exists and matches, class
  allowed, admission (no pronoun or role-only PERSON), label in its list, name declared for the pair
  (reversed direction is fixed), endpoint resolves, and a `stated` claim is downgraded when under 60 % of
  the context's content words are in the chunk. Every drop is counted by reason.
- **Model and runs.** `claude-haiku-5-5` via ibm_ica, at temperature 1 (the only value it accepts), with
  8 calls in parallel and a per-call nonce (note 14). Each variant ran twice; A0 ran once. 420 calls in
  total: **0 errors, 0 cut off, 0 unparsed.**
- **Recall** uses note 13's endpoint-matched method. Take the arm-A relationships whose two endpoint names
  (normalised, aliases included) both occur among the variant's entities in that chunk. Recall is the
  share of those the variant relates with any name, and "same name" is the share it relates with the
  same name.

## Results

| | Journal V1 | Journal V2 | Journal A0 | Banking V1 | Banking V2 | Banking A0 |
|---|---:|---:|---:|---:|---:|---:|
| calls per chunk | 1 | 2 | 1 | 1 | 2 | 1 |
| entities per chunk (excl. occasions) | 9.0 | 8.3 | 16.5 (A's) | 18.8 | 18.8 | 33.2 (A's) |
| occasions per chunk | 3.8 | 4.0 | – | 1.0 | 1.0 | – |
| **relationships per chunk** (A: 23.8 / 51.4) | 17.0 | 19.1 | 24.3 | 18.1 | 22.7 | 51.6 |
| of which occasion role edges | 7.9 | 8.4 | – | 1.0 | 0.8 | – |
| inferred share | 0.28 | 0.30 | 0.43 | 0.32 | 0.43 | 0.44 |
| A rels with both endpoints present | 0.43 | 0.38 | 1.00 | 0.22 | 0.21 | 1.00 |
| **endpoint-matched recall** | **0.847** (516/609) | **0.906** (489/540) | **0.861** | **0.721** (486/674) | **0.773** (504/652) | **0.849** |
| recall, same name | 0.632 | 0.646 | 0.725 | 0.478 | 0.581 | 0.684 |
| A rels recovered overall | 0.361 | 0.342 | 0.861 | 0.158 | 0.164 | 0.849 |
| recall per run (run 1 / run 2) | 0.834 / 0.860 | 0.895 / 0.917 | – | 0.725 / 0.718 | 0.765 / 0.781 | – |
| run-to-run agreement, relationships (Jaccard) | 0.30 | 0.25 | – | 0.32 | 0.37 | – |
| run-to-run agreement, related pairs / entities | 0.40 / 0.60 | 0.33 / 0.56 | – | 0.45 / 0.66 | 0.48 / 0.80 | – |
| seconds per chunk, median / p90 (8 parallel; V2 = both calls) | 23 / 86 | 26 / 35 | 14 / 22 | 47 / 115 | 38 / 65 | 27 / 52 |
| prompt chars per chunk | 8.8 k | 11.6 k | 4.7 k | 20.4 k | 30.8 k | 12.4 k |
| answer chars per chunk / largest answer | 3.6 k / 9.4 k | 5.1 k / 9.5 k | 4.5 k / 14 k | 4.2 k / 13 k | 5.7 k / 17 k | 9.2 k / 30 k |
| est. cost per chunk ($1 / $5 per Mtok, chars ÷ 4, as note 14) | $0.0066 | $0.0093 | – | $0.0103 | $0.0149 | – |

**V2 − V1 endpoint-matched recall**, paired bootstrap over chunks (2,000 resamples, both runs pooled):

| | difference | 95 % CI |
|---|---:|---|
| journal, any name | +0.058 | 0.013 – 0.116 |
| journal, same name | +0.014 | −0.039 – 0.079 |
| banking, any name | +0.052 | 0.002 – 0.122 |
| banking, same name | +0.104 | 0.030 – 0.192 |

**By chunk length** (each corpus split at its median chunk length), endpoint-matched recall:

| | V1 | V2 | A0 | rels per chunk V1 / V2 |
|---|---:|---:|---:|---|
| journal, short (< 506 chars) | 0.805 | 0.947 | 0.872 | 10.8 / 11.8 |
| journal, long | 0.864 | 0.889 | 0.857 | 23.2 / 26.3 |
| banking, short (< 6,590 chars) | 0.594 | 0.690 | 0.837 | 9.2 / 12.0 |
| banking, long | 0.754 | 0.790 | 0.856 | 27.0 / 33.4 |

**Cross-check, each variant against the other** (same chunk and run): the share of one variant's
relationships, between two entities the other also has, that the other also relates.

| | journal | banking |
|---|---:|---:|
| V2's relationships that V1 also relates | 528/633 = 0.83 | 692/978 = 0.71 |
| V1's relationships that V2 also relates | 540/604 = 0.89 | 673/742 = 0.91 |

On banking, V2 is close to a superset of V1: V1 misses about 3 in 10 of what V2 relates between the same
entities.

**Drops by reason** (summed over both runs; A0 over one run):

| reason | journal V1 | journal V2 | journal A0 | banking V1 | banking V2 | banking A0 |
|---|---:|---:|---:|---:|---:|---:|
| unlinked_endpoint | 54 | 14 | 3 | 15 | 1 | 1 |
| undeclared_relationship | 7 | 34 | 17 | 15 | 10 | 9 |
| bad_label (not in the class's list) | 8 | 2 | – | – | – | – |
| weak_link (falls back to proposed) | 4 | 3 | – | 4 | 3 | – |
| not_admitted / bad_class / bad occasion class | 3 / – / – | 2 / – / – | – | – / 6 / – | – / – / 2 | – |
| span_missing | 1 | – | – | – | – | – |
| stated downgraded to inferred (kept) | – | – | – | – | 8 | 13 |
| reversed direction fixed (kept) | – | – | 1 | 1 | 2 | 1 |

- V1's unlinked endpoints are relationships whose mention number was dropped by validation (a bad label,
  an unadmitted name) or whose two ends resolved to the same entity. None pointed at an occasion.
- V2's call 2 sees only validated ids, so it has almost no unlinked endpoints. It names more undeclared
  pairs in the journal (34 of 1,145 relationships written, 3 %).
- In every variant, code drops at most 3 % of what the model writes (note 13 found the same).

## Reading

1. **Against the spec's rule.** "Today's" recall is A0: today's relationships call reproducing its own
   staged relationships, 0.861 journal and 0.849 banking.
   - **Journal: V1 0.847, 1.6 % below today's. Within the rule; no split.**
   - **Banking: V1 0.721, 15 % below today's. Outside the rule.** V2 reaches 0.773, 9 % below, which is
     inside the rule.
   - On same-name recall the banking gap is wider: V1 is 30 % below A0 and V2 15 % below.
2. **The second call helps, by a small, measurable margin.** Recall gains are +0.05 to +0.06 in both
   corpora. Both CIs exclude 0, barely. Banking gains 25 % more relationships per chunk (18.1 → 22.7) and
   +0.10 on same-name recall. The gain is largest on short chunks (journal +0.14, banking +0.10). There,
   the one-call answer spends itself on mentions and occasions and writes few relationships. V1 also left
   2-3 chunk runs with no relationship between mentions at all, where V2 left none.
3. **It does not close the gap to today in banking.** Most of the remaining gap comes from the entity
   list. A0 sees today's 33 entities per chunk and the variants about 19. Only 21-22 % of A's banking
   relationships have both endpoints among the variants' entities, and 38-43 % in the journal. Overall
   both variants recover the same small share of A's relationships: banking 16 %, journal 34-36 %. That
   loss is endpoints (the rule-like hubs, now parts §6.5, and descriptive names not admitted), not the
   call structure.
4. **Relationships are unstable run to run in every variant.** Relationship Jaccard is 0.25-0.37 and
   related-pair Jaccard 0.33-0.48, with no clear winner. The second call is no less stable than the one
   call. A gateway cache would hide this: these runs carried a nonce. Recall per run moves by only
   0.01-0.03, so the totals are stable even though the individual edges are not.
5. **Cost and time.**
   - Two calls cost about 40-45 % more per chunk: banking $0.0103 → $0.0149, journal $0.0066 → $0.0093.
     The second prompt repeats the chunk, the context and the pairs block. That is about +$0.6 for all
     122 banking chunks and +$7 for the 1,472 contract chunks.
   - Wall time is no worse. With 8 calls in parallel, the median is banking 47 s → 38 s and journal
     23 s → 26 s. The p90 falls in both corpora (115 → 65 s, 86 → 35 s), because the single call's long
     combined answer is the slow tail.
   - Neither variant came near the answer limit (largest 17 k chars; note 14's cut-off is about 40 k).
6. **Derivation.** Two calls tag more as inferred in banking (0.43 vs 0.32, the same as A0's 0.44).
   Most of V2's extra relationships are the implied ones that the coverage instruction asks for but the
   one call writes less often.

## Recommendation

**Two calls: linking, then a separate relationships call over the validated mentions and occasions.**
- The spec's rule decides it on banking. One-call recall is 15 % below today's; two calls bring it
  within 10 % (9 %).
- The journal would pass with one call, but the second call costs no wall time and about +$0.003 per
  chunk, and it helps the journal too (+0.06 recall).
- One call with a stronger instruction is not recommended: it was not tested. The coverage instruction
  tested here already copies today's cues, so a further gain is not evident.
- A per-domain switch is not worth the extra surface.

Spec consequences, for §6.4:
- Call 2 takes the document context and the validated entity ids, so endpoint drops nearly vanish (1-14
  vs 15-54).
- Its answer stays compact (ids, name, derivation, context).
- Occasion role edges stay in call 1.
- Call 2 may also relate occasions to each other (about/why).
- Cost row: +40-45 % on the linking stage.
- §14.1 C2 becomes "two calls".

The larger lever for banking recall is endpoints, not calls: parts (§6.5) and the admission of
descriptive names. Measure recall again once parts exist.

## Reproduce

Scripts are in `scripts/c2_*` (the `closed_task_copy.py` copy is not kept; use `artmind/experiments/closed_task.py`) (also in the session scratchpad
`/private/tmp/claude-501/s/958116721063/scratchpad/c2/`): `lib.py` (prompts and validation),
`closed_task_copy.py` (a copy of `artmind/experiments/closed_task.py` for `_candidates`), `prep.py`
(sample + A reference), `run.py`, `run_all.sh`, `analyse.py`, `noise.py`.
- Run `prep.py bank|brain jobs.json` first.
- Then run `run.py` from the vault folder with
  `env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 C2_VOCAB=<vocabulary json>` and the project venv python
  (`run.py corpus jobs.json out.json v1,v2,a0`; env `RUNS` 2, `WORKERS` 8).
- Then run `analyse.py` and `noise.py` with the same arguments.

Results JSON (including journal text) stays in the scratchpad, never in the repo.
