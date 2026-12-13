# technical_paper - P8b Task 8

Contract issues before: 18 (roles 16, type_examples 1, types 1). After: 0. Name classes unchanged (decision 1);
FINDING is the one occasion class. The test conftest still seeds this schema with `extraction: open`
prepended; class names are unchanged, so seeding works.

| change | before | after | why |
|---|---|---|---|
| FINDING types | `type_examples` (7) | closed `types:`: result (experimental_result, benchmark_result, ablation_finding, negative_result), observation (empirical_observation, key_insight), theory (theoretical_claim) | closed types with families |
| FINDING to METHOD | produced_by, supports, challenges, validates | PRODUCED_BY, VALIDATES, CHALLENGES `about`; supports folded into VALIDATES | `challenges` is the opposite of `validates`, so it stays (review) |
| FINDING to MODEL | describes, characterises, reported_for | DESCRIBES, REPORTED_FOR `about` | characterises folded into describes |
| FINDING to CONCEPT | advances, clarifies, contradicts, confirms | ADVANCES, CONTRADICTS `about` | clarifies/confirms folded into advances |
| FINDING to METRIC | quantified_by, measured_with | QUANTIFIED_BY `about` | merged |
| APPLICATION to FINDING | motivated_by, benefits_from | same names, `about` | roles |
| PERSON/ORGANIZATION to FINDING | none | REPORTED `who` (the authors) | who reports it |
| guidance | none | FINDING class guidance | authors are a relationship |

Judgment calls: no `#` comments, so rewritten by load/dump. `property_aliases`: none. No `admit` change; no
`where` or `why` (no natural place or cause in a paper).

## Pilot (kgx_story_sales, 2026-12-13)

Two public files from `test/data/docs/technical_paper` (a Graph RAG how-to pdf and an LLM survey docx),
first ingest under the new schema (linking mode), 953 s.

- Classes: METHOD 16, FINDING 14, CONCEPT 10, ORGANIZATION 9, MODEL 8, DATASET 4, APPLICATION 3, OBJECT 3.
- FINDING: all 14 typed, 1 with a `who` (`REPORTED`), none dated. Papers state findings in the first
  person plural or without a subject, so the reporter is rarely named. FINDING has no `where` role.
- Roles: about 22, who 1, none 34 (57 relationships).
- Drops: 2 (not_admitted 1, undeclared_relationship 1), none adjusted. Only one of the two files logged
  drops.

## P8c follow-up

| change | before | after | why |
|---|---|---|---|
| FINDING `evidence_type` | property (experimental/theoretical/empirical/qualitative) | removed | repeats what the type families say |
