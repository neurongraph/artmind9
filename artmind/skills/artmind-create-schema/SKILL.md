---
name: artmind-create-schema
description: Creates a new domain schema YAML for the artmind knowledge graph system. Given a domain name and example documents, produces a fully-specified schema declaring entity classes, their properties, and their relationships — the structured data every extraction prompt is assembled from at runtime. Also authors table mappings (domains/table_mappings/*.yaml) that turn a structured table's rows into entities and relationships under a schema via `artmind ingest table2graph`, and updates the schema with what the table's data shows.
---

# artmind Schema Creator

Use this skill to author a new `domains/schemas/{name}_schema.yaml` for the
artmind system. A domain schema declares entity classes, their properties,
and their relationships as **structured data** — `artmind/prompt_builder.py`
assembles all three extraction prompts (entities, properties, relationships)
from this declaration plus the shared boilerplate in `domains/meta.yaml` at
runtime. You never write prompt text; you declare what the domain contains.

## Required Inputs

- `domain`: The domain name (lowercase, underscored — e.g. `fiction`, `personal_journal`). Ask if not provided.
- `description`: A one-sentence summary of the kinds of documents this domain covers. Ask if not provided.
- `sample documents`: One or more representative documents from the domain. Read them carefully before designing anything.

If sample documents have not been provided, ask the user to supply at least one before proceeding. Schema quality depends entirely on grounding entity classes in real content.

**Is the source a structured table (csv/xlsx) rather than documents?** Then the job is a
schema *plus* a table mapping — see [Table mappings](#table-mappings-structured-data) below.
The table (`artmind db schema TABLE`) is the sample content.

## The meta-schema contract

Every schema must satisfy `domains/meta.yaml`'s contract, enforced by
`artmind domains validate` (run automatically by `artmind init`, and you
should run it yourself before considering a schema done):

- **`entity_types` is a map**, `CLASS_NAME: {kind, identity, description, types,
  properties, relates_to, guidance}` — never a list. A list is the
  pre-redesign format and is rejected outright.
- **`kind` is mandatory on every class**, and must be `recurrent` or
  `occurrent` (see below). A class missing it fails validation loudly rather
  than defaulting silently.
- **No class name, property name, or `relates_to` target may start with
  `_`** — that prefix is reserved for artmind's own computed fields
  (`_id`, `_domain`, `_valid_from`, ...). A schema that declares one is
  rejected.
- **Do not name a `relates_to` relationship after one of artmind's own edges:
  `supersedes`, `relates_to`, `extracted_from`, `prior_state`,
  `asserts_relation`, `aggregates`.** Extraction drops every relationship of
  those types at write time (`supersedes` is created only by the audited
  temporal helpers, which stamp provenance), so the edge is asked for and
  never created. `artmind domains validate` prints a `WARN` for each, and the
  extraction logs it once at start. Say what the relationship is instead:
  `replaces_agreement` (for a contract that supersedes another), `amends`,
  `associated_with`. `part_of` is fine.

- **The extraction contract.** Documents are extracted by vocabulary linking, the
  only pipeline. A schema follows its contract: an explicit `identity:` on every
  class; a `role` on every occasion relationship; a closed `types:` list on every
  occasion, category and part class; no `type_examples` on an occasion or part
  class; no relationship properties; no `extraction:` key. Ingest refuses a
  schema that breaks it. `artmind domains validate` reports every break in
  `violations` (`ok` is false) and in `contract_warnings`, one `{code, text}`
  each (codes: `identity`, `roles`, `types`, `family`, `type_examples`,
  `part_free_text`, `rel_properties`). **A new schema must have zero.**

## Reference Assets

This skill ships with two worked examples in `assets/`. Both follow the contract
(no contract issues; a test holds them to it), and their text is invented:

| File | Purpose |
|---|---|
| `assets/fiction_schema.yaml` | Template for a narrative domain — study how `kind`, `identity`, closed `types` with families, `properties`, and role-bearing `relates_to` are declared per class |
| `assets/fiction_extract.md` | The kind of document that produced the fiction schema |
| `assets/personal_journal_schema.yaml` | Second example — a journal: one `EVENT` occasion class (a plan is a type), `IDEA` and `PROJECT` name classes, a `narrator:` key, a `temporal:` block |
| `assets/personal_journal_extract.md` | The kind of journal entry that produced the personal_journal schema |
| `references/table_mapping.md` | The table-mapping format for `ingest table2graph`: every key, transform and rule, with a worked example |

Read at least `fiction_schema.yaml` and one extract before writing. The two
schemas together show how the same structure adapts across very different
content. `artmind domains properties-prompt <domain>` prints the properties
prompt a schema assembles into.

## Process

### Step 1 — Read a real schema's structure

Read `assets/fiction_schema.yaml` end to end. Internalise:

- `entity_types` is a map: each key is a class name, each value declares
  `kind`, `identity`, `description`, `types` (or `type_examples` on a name
  class), `properties`, `relates_to`, and a `guidance`.
- A property is `name: {hint: "...", temporal: valid_from}` — `hint` is
  optional free text guiding the extractor, `temporal` is present only on
  the one or two properties that carry the entity's own date (see Step 7).
- `relates_to` is `OtherClass: [rel_type, rel_type, ...]`, declared from one
  side of the pair only (fiction's `PERSON.relates_to.LOCATION` covers
  `PERSON ↔ LOCATION`; `LOCATION` doesn't repeat it back). An entry that
  touches an occasion class is a map, `{name: REL, role: who|where|about|why}`
  (see fiction's `PERSON.relates_to.EVENT`).
- A relationship carries **no properties**. Where two ways of taking part differ,
  declare two relationship names with the same role (`ORGANISED` and `ATTENDED`,
  both `role: who`). A `(properties: ...)` hint is a `rel_properties` warning.
- Top-level `guidance: {entities: "...", properties: "...", relationships:
  "..."}` (see fiction's bottom section) is for a judgment call that applies
  across the whole domain, not to one class — used sparingly.

There is no prompt field anywhere, and no `{text}`/`{entities_list}`
placeholder for you to manage — those are runtime concerns artmind owns
entirely.

Also read `assets/personal_journal_schema.yaml` to see the same structure
applied to a personal/narrative domain, plus a worked `temporal:` block.

### Step 2 — Read the sample documents

Read all provided sample documents. As you read, note:
- **What kinds of things appear?** People, places, events, systems, ideas, objects, organisations, emotions?
- **What makes kinds distinct?** A PERSON is different from a LOCATION is different from an EVENT — each participates in different relationships and warrants different properties.
- **What relationships are most common?** Who acts on what? What contains what? What causes what?
- **What questions would a domain expert ask?** ("Who is connected to X?" "What happened at Y?" "What does Z achieve?") — these drive property design.
- **What vocabulary is specific to this domain?** Use domain-native verb phrases in rel_type values.

### Step 3 — Design entity classes, and assign `kind` to each

**Start from the POOLE+ base types.** `PERSON`, `LOCATION`, `ORGANIZATION`, `OBJECT`, and
`EVENT` are universal — every built-in schema maps its domain's people, places, groups,
things, and happenings onto these five before adding anything domain-specific (a fiction
character is a `PERSON`, a fictional setting is a `LOCATION`, not a bespoke `CHARACTER`/
`PLACE`). Only introduce a new class for a kind of thing that doesn't fit any of the five.

A good schema has **5–8 entity classes total**, POOLE+ base types included. More than 8
creates noise; fewer than 5 loses resolution.

For each candidate *domain-specific* class (beyond the POOLE+ base types), ask:
1. Is this a fundamentally different *kind of thing* from the other classes?
2. Does it participate in meaningfully different relationships?
3. Would a domain expert want to query it separately?

If yes to all three, it earns its own class.

**Every class needs a `kind` — this is not optional and the validator fails
without it.** Ask, for each class: does an instance persist and change over
time, or is it a completed point event?

- **`recurrent`** — persists and can change (a rate, a policy, a role, most
  people/places/organizations). Two documents disagreeing about a recurrent
  property may be temporal variation, not conflict.
- **`occurrent`** — a completed point event (an incident, a filed report, a
  decision made once). Two documents disagreeing about an occurrent
  property is always a conflict — a finished event's attributes don't drift.

**Declare `identity` on every class too** (on the line after `kind:`; `meta.yaml`'s
`identities:` describes the values). It is explicit on every class, even where it
matches the default (`identity` warning otherwise). It decides what makes two
same-name mentions one entity, and how the class is found:

- **`name`** — same name is one entity (people, places, products, policies). The
  default for `kind: recurrent`.
- **`occasion`** — one entity per name and date (events, activities,
  transactions): "tennis" on two days is two entities. The date is kept at the
  precision the text gives it, so "tennis in March 2024" (`~2024-03`) is not the
  tennis on 1 March (`~2024-03-01`); an undated mention keys on its name alone.
  The default for `kind: occurrent`. Give such a class a `temporal: valid_from`
  property.
- **`category`** — one shared label many occasions carry (an emotion). The label
  is a `type` from a closed `types:` list.
- **`part`** — a section of the document itself (Step 8b3).

Closed `types:` lists: an `occasion`, `category` or `part` class declares
`types:` (a `types` warning otherwise), a list or a map `type: {family: F}`. Give
each type its `family` when a mart or a saved view groups by it (a `family`
warning otherwise). Never put `type_examples` on an occasion or part class: it
is an illustrative list and those classes need a closed one. A `name` class may
keep `type_examples` (a closed `types:` on a name class refuses any other value; `type_examples:` only warns).

**What a class guidance says.** Write each class's `guidance` as *what a mention
of this class is* (and what it is not, naming the neighbouring class). The model
links mentions to the domain vocabulary and reads this to decide whether a phrase
is one. A part class gets no naming guidance: the model never names a part.

`domains validate` errors on any other value and warns on `occasion` with
`kind: recurrent`, or on a dated `kind: occurrent` class declared `identity: name`
(its days fold into one entity) unless it is a `document_entity` class.

**The name-is-identity rule — the single biggest lever on extraction
quality**: a `recurrent` class's name must never embed a measurement, an
amount, a percentage, or a date. `"SmartSaver Account Tier 2 Rate"` is
right; `"SmartSaver Account Tier 2 Rate — 4.60% AER, effective 2026-02-01"`
is wrong — that value belongs in a property, and a name carrying it can
never be recognised as the same thing again in the next document. An
`occurrent` class declared `identity: name` is the opposite: the date or a
distinguishing identifier belongs IN the name, because that's what tells one
occurrence apart from another. An `identity: occasion` class (the default for
`occurrent`) is named WITHOUT its date ("Tennis", not "Tennis on 2024-03-30"):
its date is already part of its key, and ingest strips a date the model adds
anyway.
The rule carries no example of its own. Give a recurrent class one from your
own domain when the model needs to see it:

```yaml
  AGREEMENT:
    kind: recurrent
    naming_example:
      right: Master Services Agreement
      wrong: Master Services Agreement, amended 2026-03-01
```

Both halves are required; a class without `naming_example` gets the rule alone.

**Document context (on by default; nothing to write).** Every chunk's extraction
sees the document's metadata, its heading outline and a summary made from this
schema's own `subject` and class descriptions, so a good `subject` and sharp class
`description`s are what make the summary useful. To change it:

```yaml
document_context:
  focus: "Emphasise effective dates and the parties to each amendment."
```

`focus` adds your emphasis to the summary prompt. `document_context: false` removes
the block and its one summary call; `document_context: {summary: false}` keeps the
metadata and outline with no call. (The older `document_header:` key still works,
but is deprecated in favour of `document_context:`: `false` turns the block off, and
`document_header: {chars: N}` now caps the WHOLE context block -- metadata, outline,
summary and identifiers -- not an opening excerpt of the document.)

**The document's own entity.** When a document of the domain is itself an instance of
one of its classes -- a change note is an amendment, a statement of work is an
agreement -- every chunk names it its own way. Opt those classes in and artmind folds
those names into one, in code, after extraction:

```yaml
document_entity:
  classes: [AGREEMENT]
```

A name is folded when it carries the document's own reference, taken from its
filename or title (letters then digits: `CN12`, `SR4410`; `CN12`, `CN012` and `CN 12`
are one reference), and every other word in it is a word of the title, a
document-type word (agreement, amendment, change note, ...), an ordinal or a date.
So "CN012 Appendix 2 Deliverables Change" (a part) and "CN005 Amendment" (another
document) stay separate. A deictic name ("This Amendment": "this" plus document-type
words) is folded in as well, so guidance that tells the model to use one where a passage
omits the reference is safe -- left alone, every document's "This Amendment" would be
one entity. The folded name is the variant most chunks used. A document
whose filename and title carry no reference is left alone, and so is every domain
without the key. `domains validate` reports a class the schema does not declare. Add `date_labels` to have that entity dated once, from the document, instead of
each chunk guessing its date from its own passage:

```yaml
document_entity:
  classes: [AMENDMENT, CONTRACT]
  date_labels: [Amendment Date, Effective Date]
```

The class's `temporal: valid_from` property (an AMENDMENT's `effective_date`) is then set,
on every chunk's observation of the document's own entity, to the first label's defined
date ("'Amendment Date' means 1 August 2025") or, when the definition holds none ("means
the date of this Amendment"), to the document's own header date.

**Journal-style domains** (diaries, daily notes, logs). Do not make one class per
kind of happening, and do not split the same thing across `EVENT` and `ACTIVITY`:
the two overlap and the model files the same text under either. Declare:

- **one `EVENT` occasion class** with a closed `types:` list, each type naming
  its `family` (`conversation: {family: social}`); a change in someone's state is
  the type `state_change`, and something not yet done (an intention, a booking) the
  type `planned_event`, dated by the day it is planned for — never a class of its own;
- **`IDEA` as a name class** (the writer's own idea, not a topic or subject area; an
  event is `about` it);
- **`PROJECT` as a name class** (a named undertaking over time; what happened on it on
  a day is an `EVENT` `about` it);
- **a `narrator:` key** (`entity_class: PERSON` and a one-line `guidance`); the name
  itself lives in the vault's vocabulary (`artmind vocabulary narrator`, or
  `vault new --narrator`);
- **a person's relation to the narrator as a relationship** (`spouse_of`,
  `parent_of`) to the narrator's PERSON entity, not a `relationship_to_diarist`
  property.

`assets/personal_journal_schema.yaml` is this shape. Two runs over the same text
should put it in the same class and type; if two types overlap, merge them.

**Common mistakes:**
- Classes that are too abstract (`THING`) — each class must be specific enough to have distinct relationship patterns
- Classes that are really subtypes of another class (`VILLAIN` when `PERSON` with type `antagonist` would do)
- Missing the "implicit" important class — e.g. in fiction, CONCEPT (themes, mysteries) is easy to forget but valuable; in governance docs, DECISION is easy to overlook
- An occasion class with no `who` or `where` relationship (nothing reads who or where of it; a `roles` warning)
- Getting `kind` backwards — a class whose instances are individually dated events (`AUDIT_FINDING`, `TRANSACTION`) is occurrent even if the *class* sounds ongoing; a class that sounds like an event but actually persists and gets updated (`RISK_METRIC`, tracked over time) is recurrent

### Step 4 — Declare each class

One map entry per class in `entity_types`:

```yaml
entity_types:
  CLASS_NAME:
    kind: recurrent | occurrent
    identity: name | category | occasion | part
    description: One or two sentences — who/what is included, important edge cases.
    guidance: A mention is ... (what a mention of this class is; not for a part)
    types:                      # closed; required on occasion, category, part
      subtype_a: {family: group_one}
      subtype_b: {family: group_two}
```

`types:` is the closed list of values the class's `type` takes; the extractor
picks exactly one. A `name` class that wants only illustrative subcategories uses
`type_examples:` (a plain list; illustrative, never enforced). An occasion, category
or part class never uses `type_examples`.

How a `name` class (PERSON, LOCATION, ...) gets its `type`: from its vocabulary entry. A
mention linked to an entry carries the entry's type into the graph, and the entry's
type is set by `artmind vocabulary accept --type T`, `retype` or the Curate type column,
checked against the class's declared list (a closed `types:` refuses any other value; `type_examples:` only warns).
A name the vocabulary does not know yet has no type until it is accepted. So give a name
class a `types:` or `type_examples:` list only when a question would filter by it
("colleague", "venue"); pick values a person would say, and `family` them when views or
the mart group by kind. The agent spells these values as `artmind query orient` lists
them and filters with `--type`; a type nobody assigns never appears there.

### Step 5 — Declare properties per class

Properties are a closed schema: a class carries only the keys it declares,
plus `entity_common_properties` (`name`, `aliases`, `entity_class`, `type`,
`description`, `context`, always present). The properties prompt lists only
the declared keys of the classes in the chunk, a class that declares none gets
no properties call, and any other key the model returns is dropped when the
observation is built (also in `artmind update`). So a property must be
declared **on the class that carries it**. For each class:

```yaml
    properties:
      property_name:
        hint: what this should contain, and its expected FORMAT
      another_property: {}   # no hint needed — the name is self-explanatory
      defining_key:
        hint: the value every entity of this class has
        required: true          # a defining key: brief rows show it first
      rare_key:
        hint: ...
        keep_reason: "asked by the quarterly report"   # evidence the audit can't measure
```

`required:` must be `true` or `false`; `keep_reason:` a non-empty string.
`properties:` must be a map, and a key named like an observation field
(`name`, `source_kind`, ...) is a `domains validate` warning.

6–10 properties per class is typical. Frame each one by asking: *"If a
domain expert asked a question about this entity, what structured fact
would help answer it?"*

**A hint that pins a format extracts identically across chunks; one that
doesn't, doesn't.** This is the single most consequential thing to get
right, found the hard way on a live corpus: `rate_value: {hint: "numeric,
e.g., 4.50"}` came back identical from four separate chunks: `balance_max:
{hint: "upper bound of balance range"}` — no format named — came back as
`£50,000`, `50000`, and `£50k` from the *same* document, because nothing
told the extractor which representation to use. Before finalizing a hint on
any property whose value could be written more than one way (currency,
percentages, dates, ranges), name the exact format with a worked example.

**Key rules:**
1. Use clear, readable key names (`fee_amount`, not `amt`).
2. Use a list-typed property for multiple values, not repeated keys.
3. Nest only when genuinely needed — most properties are flat scalars.
4. If a property feels forced or uncertain, leave it out; the extractor is
   told to omit a property rather than write `null`/`"unknown"`.
5. If a hint is really a qualifier attached to a specific case rather than
   an atomic property (e.g. "the example from the document verbatim, but
   only if it's for THIS tier"), write that qualifier into the property's
   own `hint` rather than folding it into the property name.
6. Guidance (a class's own and the top-level `guidance:`) and `RIGHT:`
   examples name only keys the class declares: `domains validate` warns on
   any other, since the model would be told to write a key that is dropped.

### Step 6 — Declare relates_to per class

```yaml
    relates_to:
      OtherClass:                # a name or category class: plain names
      - rel_type_one
      - rel_type_two
      EVENT:                     # an occasion on either side: name + role
      - {name: PARTICIPATES_IN, role: who}
      - {name: OCCURS_AT, role: where}
```

Every relationship that touches an occasion class carries a `role`, so readers
can find who, where, about and why without knowing the relationship's name:
`who` (took part, was there), `where` (a place), `about` (what it concerned: an
entity or another occasion), `why` (what prompted it, usually another occasion).
The narrator is the `who` of a first-person occasion without a relationship in
the text. Declare each meaningful cross-class pairing from **one side only** — don't
repeat `OtherClass.relates_to.CLASS_NAME` back the other way (`prompt_builder.
relationship_pairs` already treats the pair as undirected for the prompt's
COMMON rel_type VALUES listing; direction in the actual extracted edge comes
from the text, not from which side declared it).

- Use domain-native verb phrases: `resides_at` not `is_at`; `trained_on` not `uses`.
- Offer 6–12 rel_types per class-pair — specific enough to be meaningful, not so many they overlap.
- **No relationship properties.** Where the difference matters, declare distinct
  names with the same role: `ORGANISED` and `ATTENDED` (both `who`), fiction's
  `VICTIM_OF` / `PERPETRATES` / `WITNESSES`, contracts `MANAGES` / `EXECUTES`.
  Do not write `(properties: ...)` in an entry.
- A same-class self-relation (`RATE_ENTRY.relates_to.RATE_ENTRY`) is
  legitimate — banking.reference uses it for `higher_tier_than` between
  adjacent rate tiers.

### Step 7 — The temporal block, and per-property temporal tagging

Two independent things, both optional:

**1. A property carrying the entity's own date**, tagged inline where you
already declared it:

```yaml
    properties:
      effective_date:
        hint: when this rate applies from
        temporal: valid_from
```

`temporal` accepts exactly four values. `valid_from` and `valid_to` are the
fact's own valid time: they let one document's dated properties override the
document's own date for that specific fact (`docs/projection-pipeline.md`'s
"two valid-time axes"). `due` (a deadline: "due by", "deadline", "target
date") and `review` (a next review or check date) are stored as the fact's
`_due` / `_review` and never date it — tag a deadline `due`, never
`valid_from`, or the action is dated when it is due rather than when it was
raised. Tag `valid_from` on **any** class regardless of `kind`; an
`occurrent` class (a happening) should always declare one, or its facts are
dated by their document only (`domains validate` WARNs). There is no separate
`event_at` axis. Any other value is an ERROR in `domains validate`.

A date property stays on the classes that declare it: a journal's
`date_or_time` on a PERSON would only mean "mentioned in this entry", and the
declared-key filter drops it there (extraction, and `ingest retime` for
staged data). To let another class carry the same date
(`effective_date` on a contract OBLIGATION is a fact), declare it there too.

To decide which keys a class should keep once a domain has data, run
`artmind domains property-audit --domain <domain>` (read-only, no LLM; add
`--graph` for open conflicts per key). Each (class, key) row gives its fill,
how much of its values the description, only the chunk text, or neither
holds, what depends on it (mart, insights, a view or a skill's backticked
`key`), and a proposal: `required`, `keep`, `drop` or `review`. A declared
`required: true` reports `required`; `keep_reason: "<why>"`, a `temporal:`
tag or a dependency keep the key whatever its fill. The audit lists names and
shares, never values. `drop` covers an undeclared key, a key that is mostly
the model's interpretation, and a rarely stated one. After trimming the
schema, `artmind ingest retime --domain <domain> --dryRun` shows what it would
drop from staging.

To fill a key you just declared on data that is already ingested, run
`artmind ingest backfill-properties --domain <domain> --entityClass <CLASS>
--property <key>[,<key>] --dryRun` first (no LLM; counts documents, chunks and
calls). The real run sends each selected chunk's text to the configured
provider once (cached), changes only those keys, commits and rebuilds once;
`--undo <run_id>` restores it. Entities and names are not re-extracted.

**2. A `temporal:` block at the schema's top level**, for the *document's*
own date (not an entity's):

```yaml
temporal:
  document:
    valid_from: [Effective Date, effective_date]
  relative_anchor: document.valid_from
```

Include this only when documents in this domain carry their own date
(a "Version"/"Effective Date" header) or express dates relative to
themselves (a journal entry's "today"). Both keys are optional — omit the
whole block for a domain with no natural document date.

`document` takes `valid_from`, `valid_to`, `revised` and `version` (any other
key is an ERROR). Put a "Last Updated" / "Revised" label under `revised`,
never `valid_from`: a revision date is stored as the document's
`_revised_at` and does not say when the document took effect.

`document.valid_from` lists **labels**: a frontmatter key, a `Label: value`
line, or a `| Label | value |` table row. A label alone never reads a
filename or a bare date line. When the date is written only there (a daily
note named `2026-01-07.md` whose first line is `2026-01-07`), add
`document_patterns` too:

```yaml
temporal:
  document:
    valid_from: [Date, date]
  document_patterns:
    valid_from:
    - filename: '^(\d{4}-\d{2}-\d{2})$'      # the filename without its extension
    - first_line: '^(\d{4}-\d{2}-\d{2})$'    # the first non-blank body line, stripped
  relative_anchor: document.valid_from
```

Patterns are tried after the labels, in list order. The first capture group
is the date (or the whole match when there is no group), and it must parse
as a date (`2026-01-07`, `7 January 2026`, `January 7, 2026`). A match that
does not parse is skipped. Single-quote each regex in YAML. The document then
records `_valid_time_source: filename` or `first_line`. Check the
patterns against your real filenames: when nothing matches, every document
silently gets its ingestion date instead.

`relative_anchor: document.valid_from` puts the document's date into the
properties prompt, so each `temporal:`-tagged property is extracted as an ISO
date resolved against it ("today" in the 2026-01-07 entry → `2026-01-07`).
This happens only when a label or pattern found the date. An ingestion-date
default anchors nothing.

To re-date documents that are already ingested after you change any of this,
run `artmind ingest retime --domain <domain>` (no LLM; add `--dryRun` to
preview). It also drops keys a class no longer declares (their values are
kept under `logs/retime-dropped/`). `--redoProperties` also re-asks the date
properties against the anchor from the staged chunk text (no chunk cache
needed); that costs one LLM call per chunk with a dated entity.

**Inheritance, if this is a child schema** (e.g. `banking.risk_governance`
under `banking`): the child's `temporal:` block is deep-merged underneath
its parent's automatically at load time — you only need to declare what the
child adds or overrides. This happens whether or not you ever run
`domains harmonize`; harmonize only copies missing `entity_types` classes,
never `temporal:`.

### Step 7b — One concept, one property key (`property_aliases`)

The extractor may give one concept several key names: singular and plural, or
near-synonyms. Each spelling becomes a separate property to anything that
reads the graph, so a fact stored under one key is invisible to a query for
the other. Two rules keep keys stable:

- **Declare property names in the singular** (`notable_characteristic`,
  not `notable_characteristics`). Singular and plural variants of a declared
  key are folded onto it automatically, so a stray plural needs no alias.
- **Use the same name across classes for the same idea.** If LOCATION
  declares `narrative_function` and OBJECT declares `narrative_role`, the
  model will put both on every class. For names that are already in use,
  add a top-level map:

```yaml
property_aliases:                # variant: canonical_key -- applies to every class
  narrative_function: narrative_role
  relationship_to_writer: relationship_to_diarist
```

Aliases are applied deterministically at extraction, and `artmind ingest
retime --domain <domain>` applies them to data that is already ingested,
with no LLM. When two keys land on one name, their values are merged.
`artmind domains validate` rejects an alias whose variant is a declared
property, a chain (`a: b`, `b: c`), and a structural key such as `name`; an
alias whose target no class declares is reported too, since every value it
renames would be dropped.
Merge only real synonyms: `frequency` on an ACTIVITY and `frequency_of_visit`
on a LOCATION are different questions.

### Step 8 — Domain-wide guidance (optional)

For a judgment call that applies across the whole domain rather than to one
class, use the top-level `guidance:` map instead of repeating it in every
class's own `guidance`:

```yaml
guidance:
  entities: Capture every rate tier for each product, even ones the document only tabulates.
  relationships: Character arcs (how a relationship between two PERSON entities evolves) are captured with multiple edges across the story, not collapsed into one.
```

Each of the three keys (`entities`, `properties`, `relationships`) is
rendered into its matching prompt, after the universal rules and after every
class's own guidance — reach for it only when the instruction doesn't
belong to a single class.

### Dense, narrative and promotional text

There is no prose mode: the same contract serves every kind of text, and what
changes is how you write identity, roles and guidance.

- **Dense text** (policies, contracts, specifications, tables): the units a
  reader looks up by number are *parts* (Step 8b3) with a closed `types:`; the
  things they mention are name classes. Declare an `identifier:` on any class
  the documents number (a control code, a contract reference). Put measures in
  `unit:` properties and closed choices in `values:`.
- **Narrative text** (fiction, journals, case notes): people, places and things
  recur, so they are name classes; what happens is one occasion class with
  closed `types:` and roles. Described people matter as much as named ones:
  say so in the PERSON guidance. Dates are relative ("the next morning"): tag
  the occasion's date property `temporal: valid_from` and set the
  `relative_anchor`.
- **Promotional text** (sales collateral, brochures): a claim is the vendor's,
  not a fact. Say so in the guidance of the classes that carry claims ("a
  mention is what the vendor says the offering does; do not state it as
  established"), keep claims as properties or parts, and give offerings and
  clients their own name classes.

In all three, per-class `guidance` says what a mention of the class is and where
it stops, never how to phrase a name.

### Step 8b — A search-only domain (`graph_extraction: false`)

When the user wants a domain's documents searchable but no graph built from
them (no entities, properties or relationships), the schema needs only:

```yaml
name: research_papers
description: Papers kept for semantic search only.
graph_extraction: false
```

Ingestion then stops at DocChunks + embeddings and makes no LLM call;
`artmind query vector-text` answers questions over it. Skip Steps 3-8 for such
a schema; `domains validate` warns about `entity_types`, `document_entity` or
`property_aliases` declared beside it (they are ignored). The flag is not
inherited: a dotted child (`papers.archive`) must set it in its own file.

### Step 8b2 — Linking is the only pipeline (no `extraction:`)

Every domain's documents are extracted by vocabulary linking: each chunk's
mentions are linked to the domain vocabulary (`artmind vocabulary propose
--domain D` fills it) instead of free-named. **A new schema does not write
`extraction:`.** `extraction: open` is a validation error (the open pipeline
was removed; `docs/schema-port-guide.md` ports a schema). `extraction: linking`
is a warning: delete the key. What linking
needs from a schema is the contract above: an `identity:` on every class, a
`role` on occasion relationships, closed `types:` on occasion, category and part
classes.

Two optional keys tune the variant fold within one document (no LLM):
- `name_titles: [mr, dr, ...]` replaces the default title words stripped before comparing names
  (default: mr, mrs, ms, miss, dr, prof, sir, lady, lord). List only the titles your documents use.
- `surname_classes: [CLASS, ...]` names the classes where a one-word name folds onto the one
  full name ending in it (`Hart` onto `Maya Hart`). Declare only classes whose people are
  named by surname in the text; elsewhere a one-word name stays separate. Each must be a
  declared entity class (`domains validate` checks).

### Step 8b3 — Part classes (`identity: part`)

A part is a section of the document itself: a numbered clause, a schedule, an appendix.
artmind finds the candidates from the document's structure, a classification call picks
each one's class, type and values, and code keys it. A part class needs no
switch: linking is the only pipeline.

```yaml
entity_types:
  CLAUSE:
    kind: occurrent
    identity: part
    identifier: reference          # keys the part: CL-12.3 and cl 12.3 agree
    types:                         # closed; a map gives each type its family
      payment: {family: money}
      termination: {family: exit}
    properties:
      reference:
        hint: The clause number as written, e.g. 12.3.
      notice_days:
        unit: days                 # measure: the value keeps its unit
      payment_terms:
        values: [net_30, net_60, on_receipt]   # closed: one of these only
```

- A part class keeps only its `identifier:` property, measures (`unit:`) and closed values
  (`values:`). Do not declare free-text properties on it: the text is read from the document,
  not filled into a property, and `domains validate` warns.
- Declare `types:` as a closed list, each type with its `family` where a mart or view
  groups by it. A part class with `type_examples:` warns (`type_examples`), and so does
  one with no `types:` (`types`). A part class has no `guidance` that names parts.
- Do not declare `HAS_MEMBER` on a part class; artmind writes it from a titled list
  (`1. Parties` with its items) to the members it finds.
- Without an identifier value, a numbered part is keyed by its number and keeps that key in a
  later version while its title is unchanged; any other part is keyed by its position in the
  document, with the version in the key.

### Step 8c — Preparing converted text (`preprocess:`)

A domain whose binaries need their converted text prepared before extraction (an audio
transcript with misheard names, a deck that needs a rewrite) binds a preprocess recipe per
source type at the top level:

```yaml
preprocess:
  audio: voice-note
```

The recipe is authored with the `artmind-create-preprocess` skill; `domains validate` errors when
it is missing or does not list the source type. Not inherited by dotted children.

### Step 9 — Save and verify

Write the completed schema to:
```
domains/schemas/{domain_name}_schema.yaml
```

Then verify, in order:

```bash
artmind domains validate --domain {domain_name}
```
Fails loudly on a missing `kind`, a list-form `entity_types`, or a reserved
`_`-prefixed name — fix everything it reports before moving on. It also checks
properties: `properties` a map, `required`/`keep_reason` types, alias targets,
guidance and `RIGHT:` examples naming undeclared keys, keys colliding with an
observation field. A mart declaration or insights config reading an
undeclared `CLASS.key` is an error, a saved view reading one a warning (JSON
`property_references`); `meta_warnings` flags a run folder still on the old
open-schema properties template.

`domains validate` also reports the contract issues (per schema, a list of
`{code, text}` as `contract_warnings`, and a `contract_count`; each also makes
`ok` false). Ingest refuses a schema that has any. **A new schema must have
zero.** Fix each by its code:

| Code | Fix |
|---|---|
| `identity` | add `identity:` to the class |
| `roles` | give the occasion relationship `{name, role}`; give an occasion class a `who` or `where` relationship |
| `types` | add a closed `types:` to the occasion, category or part class |
| `family` | add `family:` to each type a mart or view groups by |
| `type_examples` | replace it with a closed `types:` on an occasion or part class |
| `part_free_text` | keep only the identifier, `unit:` and `values:` properties on a part class |
| `rel_properties` | remove `(properties: ...)`; declare distinct names with the same role |

```bash
artmind domains properties-prompt {domain_name}
```
This prints the **exact properties prompt** extraction will use, assembled at
runtime from what you just wrote: confirm each class's declared keys and hints
appear where you expect. A class that declares no properties gets no properties
call, so no entry is expected for it.

If this is a child schema in an existing family and you want it to inherit
classes it didn't declare:
```bash
artmind domains harmonize --domain {domain_name} --dryRun   # preview what would be added
artmind domains harmonize --domain {domain_name}
```

Finally, a light manual check:
- The `name:` field at the top matches the filename stem.
- `subject` is set if the default (description-derived subject) doesn't fit
  this domain's voice.

## Table mappings (structured data)

A structured table (csv/xlsx ingested with `artmind ingest sync`) needs no LLM to reach the
graph: its columns already are the properties. What it needs is a **table mapping** —
`domains/table_mappings/<name>.yaml`, a sibling of `domains/schemas/` — declaring which schema
classes each row yields, how their names and properties derive from columns, and which
relationships connect them. `artmind ingest table2graph TABLE` executes it deterministically.
The full format is in `references/table_mapping.md`; read it before writing one.

The schema comes first and the mapping serves it: a mapping may only use classes the schema
declares, and every property or rel_type it writes should be declared there too (the dry run
warns otherwise). So authoring a mapping is usually also a schema edit.

### Step T1 — Read the table, not just its header

```bash
artmind db list --domain DOMAIN --compact                       # table name, refresh_mode, business_key
artmind db schema TABLE --domain DOMAIN --compact               # every column + a value profile
artmind db sql 'SELECT "Col", count(*) FROM <domain>__<table> GROUP BY 1 ORDER BY 2 DESC'
```

Read-only SQL through `artmind db sql` only — never a raw database client. For each column
note: its **vocabulary** (the distinct values — `Top`/`Core`/`Low`/`--`), its **null tokens**
(`N/A`, `--`, `No Value Available` — these become `null_values`), its **format** (`"LAST,
First"` names, ISO dates stored as text, percentages as strings), and whether it is **unique**
(a natural key). Check the joins you intend to make: if a manager column should resolve to
another row, count how many of its values match no row, or several (`GROUP BY ... HAVING
count(*) > 1`).

### Step T2 — Decide what a row *is*

Usually one row is one core entity (a PERSON) plus the transactional facts about it at one
point in time (their PERFORMANCE_SEGMENT for a year), plus references to other rows (their
manager). Map each to a class. Keep core entities reusable: structural attributes (band,
location, practice) on the core class; measurements and statuses on the occurrent one.

### Step T3 — Design identity (the `name` template)

The rendered name *is* the aggregate-key identity. It must be unique per real thing and
stable across refreshes:

- If display names collide (three different "Pooja Jain"s), put the natural key in the name:
  `"{first_name} {last_name} ({talent_id})"`. Also keep the parts as separate properties
  (`first_name`, `last_name`, `full_name`, `talent_id`) so they stay queryable.
- An occurrent class's name carries its occurrence (`"{year} Performance Segment -
  {person.name}"`), never its values — a re-segmented practitioner is the same instance.

### Step T4 — Map columns to schema properties

For each property: which column, which transform (`title`, `date`, `year`, `number`,
`{split: ...}`), which value map (`{Top: top, Core: core}` — map onto the schema's declared
vocabulary), and what an empty cell means (`default:` — e.g. `"--"` → `not_applicable` rather
than dropping the row). Do not map a column just because it exists: 2nd/3rd-line managers are
a graph traversal over `reports_to`, not properties.

### Step T5 — Update the schema with what the data showed

Now edit `domains/schemas/{domain}_schema.yaml` so it declares what the mapping writes, with
hints that pin the format the data actually has (`band: "6B", "7", "10" — no "Band"
prefix`; `segment: top | core | low | not_applicable`). The schema is also what documents in
the same domain are extracted with — a hint written from real data makes a document's
extracted values line up with the table's. Tag the occurrent class's own date property
`temporal: valid_from` (e.g. `segmented_on`), not a bare year.

### Step T6 — Lookups and relationships

A column naming another row (a manager) is a `lookup` entity: `column` (this row's value),
`match_column` (the column it matches in other rows), `prefer` (tie-breaks such as "the one
who is a manager"), and what to do when nothing matches (`stub` — a name-only entity — or
`skip`). Then declare `relationships` between aliases with rel_types from the schema's
`relates_to`.

### Step T7 — Dry-run until clean, then commit

```bash
artmind domains validate --domain DOMAIN
artmind ingest table2graph TABLE --domain DOMAIN --dryRun
```

The dry run lists **every** error at once (unknown column, undeclared class, a template
variable nothing defines) and, when valid, the counts: per entity `built`/`kept`/`skipped`
(with reasons), per lookup `resolved`/`stubbed` with the distinct `unresolved_values` and
`ambiguous_values`, per relationship `written`/`skipped`, and `warnings` for schema drift.
Every skip and every unresolved value should be explainable; fix the mapping or the schema
until they are. Then drop `--dryRun`. Re-running replaces the previous run's contribution.

If the table will be refreshed, recommend ingesting it `--refreshMode temporal --businessKey
KEY` (SCD-2): `table2graph` then keeps history (see the reference's temporal rules).

### Table-mapping checklist

```
□ file is domains/table_mappings/<name>.yaml; `table:` glob matches the table (and its refreshes)
□ every `class` exists in the schema; every property and rel_type is declared there (no warnings)
□ `name` templates are unique per real thing — natural key included where names collide
□ occurrent names carry the occurrence (year/date), never a measured value
□ null tokens listed; empty cells that carry meaning have a `default:`
□ value maps land on the schema's vocabulary
□ lookups: unresolved/ambiguous values in the dry run are explained
□ `ingest table2graph TABLE --dryRun` reports no errors and no warnings
```

## YAML Structure Reference

```yaml
name: {domain_name}
description: {one-sentence description of documents in this domain}
subject: {optional — feeds {{SUBJECT}} in the assembled prompt; defaults to description[:120]}

temporal:                              # optional — only if documents carry their own date
  document:
    valid_from: [Label, alt_label]
  document_patterns:                   # optional — a date in the filename / first line
    valid_from:
    - filename: '^(\d{4}-\d{2}-\d{2})$'
  relative_anchor: document.valid_from

entity_types:
  CLASS_NAME:
    kind: recurrent | occurrent        # mandatory
    identity: name | category | occasion | part   # explicit on every class
    description: One or two sentences.
    guidance: A mention is ...         # what a mention of this class is (none for a part)
    types:                             # closed; required on occasion, category, part
      subtype_a: {family: group_one}
      subtype_b: {family: group_two}
    # type_examples: [...]             # name classes only, instead of types
    properties:
      property_name:
        hint: what this should contain, and its expected format
        temporal: valid_from           # optional, only on the class's own date property
      another_property: {}
    relates_to:
      OtherClass:
      - rel_type_one
      - {name: REL_WITH_ROLE, role: who}   # a role is required where an occasion is involved
      - rel_type_two

guidance:                              # optional — schema-wide, not per-class
  entities: ...
  properties: ...
  relationships: ...
```

## Final Quality Checklist

```
□ name and description fields at the top of the YAML
□ entity_types is a MAP (CLASS: {...}), never a list
□ every class declares kind: recurrent or occurrent — no exceptions
□ every class declares identity: name | category | occasion | part
□ every occasion, category and part class has a closed `types:` (families where counted), never `type_examples` on occasion/part
□ every relationship touching an occasion has a role (who | where | about | why); every occasion class has a who or where
□ no relationship properties, no `extraction:` key
□ each class's guidance says what a mention of the class is; parts get none
□ part classes keep only the identifier, `unit:` and `values:` properties
□ no class/property/relates_to name starts with an underscore
□ recurrent class names carry no measurement, amount, percentage, or date
□ an occasion class is named without its date; its date is in `temporal: valid_from`
□ 5–8 entity classes total, POOLE+ base types included (a journal: one EVENT occasion class, not EVENT + ACTIVITY + PLAN)
□ every non-obvious property's hint pins a FORMAT when the value could be
  written more than one way (currency, dates, ranges, percentages)
□ at most one or two properties per class tagged temporal: valid_from/valid_to;
  deadlines tagged temporal: due, review dates temporal: review (not event_at)
□ every occurrent class declares a temporal: valid_from property
□ relates_to covers all major class-pair combinations, declared from one side only
□ domain-specific vocabulary used throughout (no generic placeholders left in)
□ property names are singular, and one idea has one name across classes
  (`property_aliases` maps the variants already in use)
□ `artmind domains validate --domain {name}` reports no violations (`ok` true)
□ `artmind domains properties-prompt {name}` reads correctly end to end
```
