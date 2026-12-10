# 04 — Step 0: lean prompts on single chunks (2026-12-09)

Plan: note 03 §4 step 0. Each chunk extracted three times with `reviews.reextract.extract_chunk`
(entities → properties → relationships, no name vocabulary, no document context): **A1** and
**A2** with the vault's own `meta.yaml`, **B** with the lean copy (no entity `description` /
`context`; no relationship `description` / `properties` / `context` / `bidirectional`). Today's
splitter at 7500. Model `claude-haiku-5-5` through `ibm_ica`; the provider refuses a fixed
temperature, so runs are not pinned. Run under a scratch `ARTMIND_HOME`: nothing written to the
source vaults. Scripts and raw results stay in the session scratchpad (brain01 is private).

Overlap = Jaccard of exact (name, class) for entities and (source, rel_type, target) for edges;
A~B is the mean of A1~B and A2~B.

## brain01 — 10 notes from Q03/Q04/Q10/Q14 (median 452 chars)

| | A1 | A2 | B |
|---|---|---|---|
| entities | 152 | 153 | 163 |
| relationships | 232 | 222 | 253 |
| output chars | 181k | 177k | **88k** |
| median s per chunk | 46 | 35 | 32 |

Overlap: entities A1~A2 0.63, A~B 0.59; edges A1~A2 0.35, A~B 0.29. Class mix unchanged.

## banking — 8 chunks from 4 expected documents (median 7,081 chars)

| | A1 | A2 | B |
|---|---|---|---|
| entities | 316 | 338 | 402 |
| relationships | 704 | 719 | 1,006 |
| output chars | 531k | 557k | **344k** |
| median s per chunk | 139 | 151 | 117 |

Overlap: entities A1~A2 **0.22**, A~B 0.20; edges A1~A2 **0.06**, A~B 0.04. No failed or cut-off
step.

## Reading

1. **Lean is no worse than the current prompt's own run-to-run difference.** A~B sits just
   below A1~A2 in both corpora; class mixes match. Lean extracts more, not less (banking +22 %
   entities, +42 % relationships): the output budget no longer spent on descriptions goes into
   items.
2. **Output shrinks 36–51 %, wall time only 15–30 %.** Each chunk still makes three calls in a
   row with a 6–16k-character prompt; time per call is not proportional to output.
3. **Extraction is unstable, and on large chunks badly so.** Two identical runs share 63 % of
   entities and 35 % of edges on short notes, but **22 % and 6 %** on 7k-character banking
   chunks. A graph rebuilt from the same text differs mostly by chance; edge-level identity is
   close to noise. This matters more than lean vs current:
   - any comparison of versions needs repeated runs and must be judged against this floor;
   - large chunks (the packing fix) make extraction more variable per run, so the stale-split
     fix should be judged on answers, not only on call counts;
   - the graph's value cannot rest on any one extracted edge; it rests on what recurs.
4. Exact-match overlap counts naming variants ("Dad" / "Father") as differences, so it measures
   stability, not correctness.

## Second model: `gpt-6-luna` (same chunks, same arms)

Also refuses a fixed temperature.

| | brain01 A1 / A2 / B | banking A1 / A2 / B |
|---|---|---|
| entities | 168 / 168 / 169 | 378 / 404 / 534 |
| relationships | 228 / 236 / 251 | 795 / 839 / 1,368 |
| output chars | 181k / 182k / 89k | 625k / 666k / 449k |
| median s per chunk | 44 / 48 / 33 | 131 / 135 / 100 |
| entity overlap A1~A2 / A~B | 0.61 / 0.58 | 0.31 / 0.24 |
| edge overlap A1~A2 / A~B | 0.26 / 0.21 | 0.09 / 0.06 |

- **The model is not the cause of the instability.** Luna is a little steadier on banking
  (0.31 / 0.09 against Haiku's 0.22 / 0.06) and a little less on brain01 edges; both are far
  from a stable graph. The variance comes from the task as posed: open naming, open choice of
  what counts as significant ("completeness over precision"), relation labels picked per pair.
- **Lean behaves the same on both models**: output −34 to −51 %, time −23 to −31 %, more items
  extracted (luna banking +36 % entities, +68 % relationships). On luna banking, lean moves
  further from current (0.24) than current moves from itself (0.31), so the extra items are
  new items, not the same ones.
- Luna extracts about 10–20 % more than Haiku on the same text; per-chunk time is the same.

## Third model: `rits/zai-org/glm-5-3` (services essentials endpoint) — not completed

It accepts a fixed temperature (the only one of the three). Run with 6 parallel requests: brain01
finished 17 of ~90 calls in 6 minutes, then none for 11; banking finished none in 17 minutes. Both
stopped. A one-line prompt still answered at once, so large or parallel extraction requests hang
on this endpoint. No comparison possible from these runs.

Retried on brain01 alone, one request at a time, 240 s per-call timeout: 17 calls in the first
minute, then about one call every 2–3 minutes, then none for 19 minutes; a relationships call timed
out (the SDK's own retries made it ~12 minutes) and was being retried. About 20 of ~90 calls in
28 minutes; stopped. glm-5-3 on this endpoint is not usable for extraction at this time.

## Next

- Variance is the first problem, before lean vs current. Candidates, each testable with this
  same script: smaller extraction windows inside a packed chunk; a closed task (find mentions
  of schema classes, link to given candidates) instead of "all significant entities"; a
  second-run agreement filter (keep what two runs both extract).
- The vault pilot (note 03) must use repeated runs, judged against this floor.
