# Porting a vault schema to the schema-led contract

Every packaged schema meets the schema-led contract (spec
`docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §11; P8b, changelogs in
`docs/schema-changelogs/p8b/`). A schema that lives only in a vault (`<vault>/.artmind/domains/schemas/`)
is the user's committed file. Nothing in this repo rewrites it. These are the steps to port one.

Linking is the only extraction pipeline. Ingest refuses a schema that does not meet the contract: the file
fails and `kg_error` names the issue count, the first issues and this guide. `extraction: open` is a
validation error. `extraction: linking` is a warning: remove the key.

## 1. List what is missing

Run this inside the vault, with the branch's code if the fix is not released yet:

```bash
ARTMIND_NO_PROXY=1 artmind domains validate --domain <domain> --compact
```

`contract_warnings` lists every issue, each with a code. `contract_count` gives the total. The same issues
are in `violations`, so `ok` is false while any remains. A port is done when the count is 0 and `ok` is
true.

## 2. Fix by code

| code | what to do |
|---|---|
| `identity` | Give each class `identity: name`, `category`, `occasion` or `part`. Something that happens on a date is an occasion. A closed label set is a category. A numbered or titled section of the document is a part (only where documents really number or title their sections). Everything else is a name. |
| `types` | Give each occasion, category and part class a closed `types:` map, `{type: {family: f}}`. Merge near-synonyms into one type. |
| `type_examples` | Remove `type_examples` from a class that now has `types:`. |
| `family` | Give every type a `family`. Types that are read together share a family. |
| `roles` | Give every relationship that touches an occasion a `role:` (`who`, `where`, `about`, `why`). Every occasion class needs at least one `who` or `where` relationship. |
| `rel_properties` | A relationship cannot carry properties. Turn each property into its own relationship, or into a property of a class. |
| `part_free_text` | A part class keeps only short, declared properties (an identifier, numbers, closed values). Free text stays in the document. |

Also check these:

- **Properties that name participants.** `participants`, `who_involved`, `made_by` and the like become `who`
  relationships. Remove the property.
- **A relation to the narrator as a property** (`relationship_to_diarist: spouse`) becomes a relationship
  to the narrator's entity (`SPOUSE_OF`). Insights reads both forms (`relationship_to_anchor`).
- **`admit: always`** on a class where one mention matters (the case, the contract, the policy, the project).
- **`property_aliases`** whose target you removed must go too (`domains validate` reports them).

## 3. Check what reads the schema

- **Mart declaration** (`<vault>/.artmind/domains/mart/<domain>.yaml`). When the schema has several `who`
  classes or several `where` classes, `mart build` refuses until the declaration names one:
  `dimensions: {place: {class: LOCATION}}` (or `person: {class: PERSON}`). The fact classes it names must
  still exist after the port.
- **Saved views, topic plans and insights config** that name a class, type or property you removed.
  `domains validate` lists mart and view references to undeclared keys (`property_references`) and
  checks the mart declaration (`mart`).

## 4. Pilot

1. Copy the old schema somewhere outside the vault, so you can compare and go back.
2. Before you re-extract, run `artmind extraction check --domain <domain> --sample 4` and keep the run file.
3. Re-extract a few notes: `env -u ANTHROPIC_BASE_URL artmind ingest sync <folder> --reextract`.
4. Run `artmind extraction check --domain <domain> --sample 4 --sampleFrom <the first run file>` on the same
   chunks, and `artmind extraction drops --domain <domain>`. A drop reason above 5 % needs a reason.
5. Look at the graph: are the occasions typed, do they have a `who` or `where`, and do the relationships
   carry roles?

On a private vault, record counts only, never names or text.
