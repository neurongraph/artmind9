# 14 — Is structure-unit classification stable run to run? (V4)

2026-12-10. Throwaway prototype only (scratchpad + `scripts/v4_*.py`); no artmind code changed, nothing
committed. Banking is public; nbs_audit_2026 contracts are private, so for them this note gives counts only.

## What was tested

The D1/D1a/D1c design: code cuts each chunk into units, and the LLM only picks a class or `none`, a type
from that class's declared list (`type_examples`), and the class's declared properties from that unit's
text. It names nothing.

- **Units** (`v4_units.py`): a heading with its section prose, or a bold-only line used as a heading
  (`bold_heading`); a numbered heading (named clause); a list item, or a bold-titled item (named clause);
  a bold-titled paragraph; a table row rendered as `header: cell; ...`; and a named list (a heading,
  bold line or line ending in `:` followed directly by items). The named list carries its lead-in and
  its members' text, and each item is also its own unit, marked "member of [n]".
- **Prompt**: one call per chunk. It sends the domain schema's candidate classes (description, types,
  properties with hints), the document name, and the numbered units (each capped at 700 chars). The
  answer is JSON, one entry per unit.
- **Classes**: banking uses the rule-like classes of the chunk's own domain schema (policy: POLICY_PROVISION,
  CONTROL_MEASURE; sop_guides: PROCESS_STEP, DECISION_POINT, ESCALATION_LEVEL; organization:
  METRIC_TARGET, BUSINESS_RULE; products: ELIGIBILITY_RULE; risk_governance: RISK_METRIC;
  communications: COMPLIANCE_OBLIGATION). Contracts use TERM, CHARGE, DELIVERABLE and MILESTONE from
  `contracts_schema.yaml`.
- **Sample**: 30 banking chunks (round-robin over the 6 domains, seed 7) from `kgx_bank_a` staging, and
  30 contract chunks (one per document, seed 7) from `contracts_vector`.
- **Model**: `claude-haiku-5-5` via ibm_ica, the extraction model of both vaults. It refuses
  temperature 0, so every call runs at temperature 1, as extraction does today.

**Caveat found on the way: the gateway caches answers.** The first pass of two runs returned the second
answer in 0.2 s, byte-identical to the first (54 of 60 banking pairs, 60 of 60 contract pairs). The
LiteLLM gateway serves a repeated identical prompt from its cache. The numbers below come from a second
pass that adds a random nonce to every prompt. For the design this cuts both ways:
- A re-extraction of an unchanged chunk with an unchanged prompt is "stable" for as long as the cache
  lives.
- Any prompt change (vocabulary, schema, context line) gets a fresh sample at temperature 1.

## Results

| | Banking | Contracts |
|---|---|---|
| Units (30 chunks) | 3,661 | 1,003 |
| Units per chunk: median / p90 / max | 142 / 183 / 202 | 27 / 64 / 81 |
| Whole corpus: chunks, units, median, max | 122; 13,707; 128; 205 | 1,472; 50,416; 32; 124 |
| Calls; errors; cut off; answer misses a unit | 60; 0; 0; 0 | 60; 0; 0; 0 |
| Classified (not `none`) | 23.8 % | 24.4 % |
| **Class agreement (incl. none) / Cohen's kappa** | **0.946 / 0.868** | **0.982 / 0.956** |
| Classified-vs-none agreement / kappa | 0.949 / 0.861 | 0.982 / 0.951 |
| Same class when both runs classify | 0.985 (12 of 778 differ: 10 CONTROL_MEASURE/POLICY_PROVISION, 2 DECISION_POINT/PROCESS_STEP) | 1.000 (236) |
| Type in the declared list | 100 % (1,741) | 100 % (490) |
| **Type agreement (same class)** | **0.826** | **0.754** |
| Property keys filled by both / one run only | 1,542 / 586 (0.725) | 1,228 / 384 (0.762) |
| Property values equal (normalised) / or token Jaccard ≥ 0.5 | 0.733 / 0.872 | 0.782 / 0.934 |
| Seconds per chunk: median / p90 (8 in parallel) | 27 / 84 | 11 / 87 |
| Est. tokens per chunk in / out (chars ÷ 4) | 3,400 / 1,900 | 3,300 / 850 |
| Est. cost per chunk at $1 / $5 per Mtok (assumed Haiku-class price) | $0.013 | $0.008 |

### Where the class disagrees

Almost all disagreements are **class vs none**. Banking has 185 of these against 12 class-vs-class;
contracts have 18 and none.

| Shape | Banking units | Banking flip rate | Contracts units | Contracts flip rate |
|---|---|---|---|---|
| item | 1,868 | **0.082** | 324 | 0.025 |
| table_row | 333 | 0.072 | 344 | 0.003 |
| named_list | 475 | 0.023 | 102 | **0.078** |
| heading | 339 | 0.003 | 115 | 0 |
| bold_heading | 181 | 0.022 | 52 | 0.019 |
| bold_para | 207 | 0.014 | 7 | 0 |
| bold_item | 195 | 0.005 | 17 | 0 |
| numbered_heading | 63 | 0 | 42 | 0 |

- **Named clauses (numbered headings, bold-titled items and paragraphs) are stable**: 0-1.4 % flips.
- **Plain list items carry the instability.** Banking's item flips are PROCESS_STEP 66,
  COMPLIANCE_OBLIGATION 30, DECISION_POINT 23, POLICY_PROVISION 18 and BUSINESS_RULE 12. Table-row flips
  are mostly METRIC_TARGET (12).
- **The flips cluster in a few chunks.** 12 of 30 banking chunks have none; the worst has 54 and the next
  ones 25, 20, 15 and 15. Contracts: 24 of 30 chunks have none, and the worst has 7.
- **The main cause is granularity, not meaning.** In the 54-flip SOP chunk, one run tags the named list
  "Step 1: Document Collection" as PROCESS_STEP and its items `none`. The other run tags the items
  ("Request primary identity document", "Record document number", ...) as PROCESS_STEP and the list
  `none`. The same happens with sub-bullets under a step ("Verify information with customer", "Check
  spelling"): one run treats them as steps, the other as detail.
- Counted per family (a named list together with its members), agreement on the set of classes used is
  0.957 in banking (0.920 for multi-unit families) and 0.979 in contracts (0.922). So granularity
  explains part of the gap; the rest is whether a sub-bullet is a rule at all.
- The model rarely classifies a whole list. Banking classifies 12 of 475 named lists, contracts 15 of 102.
  When it does, it leaves all the members `none`, so per run it never double-counts. Members of
  unclassified lists are classified in banking (716 of 1,964), almost never in contracts (2 of 182).

### Where type and properties disagree

- **Type.** Banking's type disagreements fall mostly on POLICY_PROVISION (50) and COMPLIANCE_OBLIGATION
  (34), whose type lists overlap (`mandatory_requirement` / `obligation`, `data_handling_rule` /
  `documentation_requirement`). Contracts' type disagreements are almost all CHARGE (57 of 58): the
  values are private and were not inspected; CHARGE has 9 overlapping types.
- **Closed-vocabulary keys agree.** Contracts: `amount`, `currency`, `unit`, `vat_basis`,
  `schedule_reference`, `applies_from` and `reference_code` are equal whenever both runs fill them
  (1.00). Banking: `obligation_type` 0.96, `provision_type` 0.93, `timeframe` 0.89, `unit` 1.00,
  `step_number` 1.00.
- **Free-text keys are paraphrases.** Banking: `rule_statement` 0.37, `what_it_measures` 0.40,
  `output` 0.47, `applies_to` 0.65. Contracts: `description_summary` 0.00, `applies_to` 0.10. With
  token overlap ≥ 0.5 counted as equal, values agree at 0.87 / 0.93.
- **Whether an optional key is filled varies.** Examples: `step_number` (40 both / 61 one run),
  `applies_from` (39 / 53), `reference_code` (42 / 47), `notes` (14 / 47).

### Comparison with A (banking staging, today's pipeline)

- A has 403 rule-like entities in the 30 sampled chunks. Run 1 classifies 876 units, about 2.2 times as
  many.
- Only 73 of A's names occur verbatim in the chunk text. The rest are LLM-made names, which is the drift
  D1 removes.
- Of those 73, 72 fall inside a unit. 44 of those units carry A's class in both runs, and 47 in either
  run.
- The 25 misses: 21 units are `none` in both runs (A extracted something this prompt calls background or
  detail), and 4 got another class.

### Prompt size

- **Every sampled chunk fits in one call.** The largest banking chunk is about 200 units (20 k prompt
  chars, at most 21 k answer chars), and no chunk in either corpus has more than 205 units. No call was
  cut off or skipped a unit.
- **Stress test** (`v4_stress.py`, banking.organization units merged into one call, 2 runs each):

| Units per call | Prompt chars | Answer chars | Seconds | Answered | Agreement with per-chunk run 1 |
|---|---|---|---|---|---|
| 100 | 9 k | 4-6 k | 92-94 | 100 | 0.90 / 0.99 |
| 200 | 17 k | 9-11 k | 102-108 | 200 | 0.945 / 0.99 |
| 400 | 31 k | 18-20 k | 125-133 | 400 | 0.955 / 0.98 |
| 800 | 63 k | 40-43 k | 175-179 | 788 / 792 | 0.945 / 0.961 (**cut off**) |

- **The limit is the answer, not the prompt.** At about 50 answer chars per unit, the gateway cuts the
  answer off near 40 k chars (≈ 10 k tokens), so between 400 and 800 units.
- **Quality does not drop with size up to 400 units.** Agreement with the per-chunk answers stays within
  the run-to-run noise.
- Latency floors at about 90 s under 8 parallel calls, so small chunks gain from being batched.

## What this implies for the design

1. **Classification is usable as decided.** Kappa is 0.87 (banking) and 0.96 (contracts); class-vs-class
   confusion is near zero (12 of 778, between neighbouring classes); type is always in the declared list.
   No fallback is needed for the class itself.
2. **Fix granularity in code, not in the prompt.** Most flips are list-vs-member and step-vs-sub-bullet.
   Options for the spec (pick one; none tested yet):
   - (a) A list whose lead-in names a step or clause (`Step N`, a numbered or bold title) is the unit,
     and its items are not offered separately.
   - (b) The LLM answers for the family, choosing either the list or its members, and code rejects an
     answer that classifies both.
   - (c) Offer only top-level items (no sub-bullets) as units, and attach sub-bullets to their parent
     unit's text.

   Each should cut the 8 % item flip rate in banking. Re-measure V4 after choosing.
3. **Type needs tie-breaks where lists overlap.** POLICY_PROVISION vs COMPLIANCE_OBLIGATION types and
   CHARGE types disagree 17-25 %. Either merge the overlapping types in the schemas (a schema task) or
   accept type as a soft facet: it is not part of the key (names come from the unit), so a flip changes a
   facet, not identity.
4. **Property agreement depends on the key's kind.** Closed-vocabulary keys (amount, currency, unit, a
   hinted enum) are reliable. Free-text keys (`rule_statement`, `description_summary`, `applies_to`)
   are paraphrases that change each run, and with version-scoped keys (D2a) that churn would show up as
   property changes in entity-history. Options:
   - Fill free-text keys from code (the unit text is the statement).
   - Restrict properties to hinted / closed keys.
   - Do not compare free-text values across re-extractions.

   Optional keys being filled in one run and not the other (`step_number`, `applies_from`,
   `reference_code`) is a second source of churn. Several of these can be read by code from the unit
   (a step number, a reference code).
5. **Prompt size: one call per chunk is safe at today's chunk size** (≤ 205 units). For batching or
   bigger chunks, cap a call at about 400 units / 20 k answer chars and split by family. The answer size,
   not the prompt, is the limit, so keep the answer compact (omit `none` units, or answer only the
   classified ones by number).
6. **Cost and latency**: about $0.013 (banking) and $0.008 (contracts) per chunk under the assumed price,
   one call per chunk. That is about $1.6 for all of banking (122 chunks) and $12 for contracts (1,472
   chunks), before batching small chunks.
7. **Gateway caching hides instability.** Measure any future V-check with a per-call nonce. A spec that
   relies on re-extraction being stable should not count on the cache.
8. **Against A**: the units recover A's class for about 60 % (44 of 72) of A's names that appear in the
   text, and they find more rule-like units than A. What A had and the units drop is mostly detail that
   this prompt calls `none`. Whether those are wanted is a benchmark question (V2), not a stability one.

## Reproduce

Copy `scripts/v4_units.py` and `scripts/v4_classify.py` into one folder, run `v4_classify.py` from the
vault with `env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1` using the project venv python
(`v4_classify.py banking|contracts out.json`, env `N RUNS WORKERS SEED`), then `v4_analyse.py out.json
[1]` (the `1` adds the A comparison for banking), `v4_deeper.py out.json banking|contracts`,
`v4_family.py`, and `v4_stress.py banking.json stress.json`. Result JSON (including contract unit text)
stays in the scratchpad, never in the repo.
