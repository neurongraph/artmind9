---
name: artmind-query
description: The artmind system stores information from ingested documents. Using this skill respond to natural-language questions from the user given a particular domain. These questions would be in the form of Q&A between the user and artmind. Every turn: orient first (`artmind query orient`), then write the question's parts in the corpus's terms (a `Parts:` list), then run one retrieval loop per part, never one search for the whole question.
---

# artmind Query

Use this skill to answer user questions over an artmind domain through the deterministic query CLI. The skill provides the reasoning layer; the CLI provides saved views, templated graph/vector retrieval and JSON output.

## Every turn, in this order

1. **Orient** — `artmind query orient --compact` (and `--domain` for the domains you pick). See below.
2. **Write the parts** — before any retrieval command, write a `Parts:` list in your reply: one
   line per thing the answer must state, each restated in the corpus's terms from orient, with
   its domains and first command. A one-part question gets one line. See "Plan the parts".
3. **One loop per part** — each part gets its own searches, with only that part's terms in the
   query text. Never put two parts, or a guessed answer, into one `survey` or `vector-text` call.
   Once a brief `survey` has found the documents, look for each part inside them first:
   `artmind query find <handle> "<the part's terms>"` (the survey's `handle`; see "Find").
4. **Answer part by part** — every part from its own evidence; say which part has none. A part
   about a named person or thing starts in the graph (`entity-resolve`, then `entity-context`), not
   in `survey`. Before answering, check what you read against what matched (rules 6–7 of "Read
   every result before you answer").

Asked to show, draw or graph the answer: after retrieval, load `artmind-present`.

## Step 0 — other vaults (federated surfaces only)

Run this step only when your instructions say this surface is **federated** (the admin
console says so). On every other surface, and when you are yourself a vault reader sent by
another agent, skip it and start at Orient.

1. Once per conversation, before the first orient: `artmind vault list --compact`. Its
   `vaults` rows name every vault on this machine; the one with `local: true` is yours. The
   others with `federation: true` are the **enlisted** vaults. None → stop here: answer
   exactly as below, and say nothing about other vaults.
2. For each enlisted vault, start one sub-agent, all in parallel, with the contract in
   `references/federated-subagent.md` filled with that row's `name`, `vault` path and the
   question. A row whose `health` is `missing-dir` gets no sub-agent; name it in the answer as
   not on this machine. On opencode, launch the `artmind-vault-reader` subagent with the
   vault's name, path and the question instead of pasting the contract.
3. Answer your own vault with the flow below, unchanged.
4. Put the answers side by side, one section per vault: never one blended list. Every
   citation names the vault and the document (document ids and entity names can repeat across
   vaults). Where two vaults disagree, say so and show both; do not average them. A vault that
   answered `nothing relevant` gets one line saying so.
5. To go deeper into one vault's digest, run the command yourself with the same prefix:
   `ARTMIND_VAULT=<path> artmind query <command> ... --compact`. Query commands only.

Where you cannot start sub-agents, query the enlisted vaults yourself, one at a time, with
`ARTMIND_VAULT=<path> artmind query orient --compact` and then `--shape brief` retrievals.
Open one vault's results further only when its brief result is worth it.

## Orient — read the corpus first

`orient` describes the corpus in two peels. It never sees the question: you match the
question against what it says.

1. `artmind query orient --compact` once per conversation. Each card says what a domain
   is (`purpose`), what one document is (`unit`), whose voice it is (`voice`: "I" is the
   narrator), how documents are dated (`time`), its stores and its `vocabulary` (top classes).
   `tables` lists the structured tables registered at that domain (rows, bridge classes);
   a card with `tables_at: <domain>` has none of its own but that domain's tables apply to it.
   A question about specific records (a customer, a case, a count, "which/how many") goes to
   those tables (`references/structured-store.md`), even when the wording does not name a table.
2. Pick the domains the question touches from `purpose`, `vocabulary` and `family`. A
   collapsed family row opens with `--domain <family>`; in peel 2 open only the children the
   question needs (a whole family is cut hard). Policies and the SOPs about the same subject
   often sit in sibling domains: take both when the question spans them.
3. `artmind query orient --domain <d> [--domain <d2>] --compact` for those domains. It lists
   classes (definition, `types` with counts, `dated` share), relation shapes
   (`from -rel-> to`), structured tables, saved views, topic plans, insights and superseded
   documents.
4. A saved view whose `summary` or `examples` fit the question → `views show` / `views run`
   (Views below). Otherwise choose the command from the classes, types, relation shapes and stores,
   and spell `--entityClass`, type values and relation names exactly as orient listed them. A
   general phrasing ("obligations", "authority limits", "life changes") names a type family, not
   one type: use the families peel 2 shows, not an invented exact type name. Name classes
   (people, places, organisations, objects) carry types too, when their vocabulary entries or the
   schema give them: a class row's `types.top` lists the values held by at least two entities (with
   counts), so a question about a kind of person, place or thing ("my colleagues", "venues I
   visited", "work projects") maps to a listed type. Filter by it with `--type` (below); a class whose
   row has no `types` has no usable type, so use its names or a search instead. A
   `chunks-only` card has documents and chunks but no entities: skip views, insights, entity and pattern commands there:
   - a fact → `artmind query vector-text --shape brief --domain <d> --topK 10 --compact "<question>"`;
   - a question across documents → `artmind query survey --shape brief --domain <d> --compact "<question>"`;
   - a whole document → `artmind query graph pattern10 --documentName "<name>"`; more context
     around a hit → `artmind query chunks --shape brief --idList <id> --expand 1`;
   - in a mixed set, leave chunks-only domains out of graph commands but keep them in the
     shared `vector-text` call. Tables listed under `structured` still apply.
5. Orient again only when the user moves to a new area. A part named in `warnings` was not
   read: never treat it as empty. `null` means declared absent (no narrator, no snapshot).
6. Every result's `next`, `cuts` and `warnings` matter as much as its rows: see "Read every
   result before you answer".

## Plan the parts — after orient, before any retrieval

Rewrite the question before the first retrieval command. Write the plan in your reply, one
line per part:

```
Parts:
1. <the part in the user's words> → <the same part in the corpus's terms> · <domains> · <first command>
2. ...
```

- **A part is one thing the answer must state:** one who / what / when / which, one side of a
  comparison, one condition. "Who owns the fix, who handles the customer, who must be told" is
  three parts. A one-part question gets a one-line plan; do not invent parts.
- **Restate each part in the corpus's terms.** Take class names, type values, definitions and
  `vocabulary` from the orient cards and peel 2. When the user's word is not the corpus's, use
  the corpus's ("online banking" → the platform or system the cards list; "kept informed" →
  notification, escalation, oversight). Keep names the user gave verbatim for `entity-resolve`.
- **A scenario question has a part for each consequence, not only for what it names.** A
  question that describes one event ("this broke", "that was skipped", "we want to do X while Y is
  open") still asks what the event does to the people and money affected, what they are owed or
  must be told, which rules or control bodies must hear of it, and what the rules say about
  proceeding. Write each as its own part, in the corpus's words (the compensation rule, the
  look-back or screening rule, the conditions to proceed), and run it as its own loop. A part
  nobody wrote is a part nobody searched.
- **Choose the command per part**, from orient rule 4 and the Query Protocol: a record part goes
  to the tables, a fact part to the graph or `vector-text`, a part spread over documents to
  `survey`. Parts of one question often need different commands.
- **A part that asks whether something is allowed, or what must happen before it, goes to the
  document that governs it.** Open that document whole (`graph pattern10 --documentName "<name>"`,
  paging to the end) and read its checks and conditions. A `find` for the rule's wording returns
  the passages that mention the topic, and the line that states the condition is often one bullet
  inside a larger step that no phrase search ranks first. Do not conclude "the corpus has no rule"
  from a search; conclude it only after reading the governing document.
- **A part about a named person, thing or place goes to the graph first.** Resolve it
  (`entity-resolve`), then `entity-context --shape brief --entityId <id> --includeChunks 8
  --query "<the part>"`: one call per anchor ("my parents and my kids" is several anchors). For a
  part that lists or traces what happened to it over time ("how has X progressed", "what has X
  done", "X's Y over the years"), also run `graph pattern8 --shape brief --entityId <id>
  --entityClass <an occurrent class from orient> --via mentions --all --compact "<the part>"` for each
  such class (the part as the last argument ranks the rows that answer it first; each row carries its
  `date`), and `happenings --with <id>` when the part names a kind of happening. A hub's list is cut
  to what fits the budget: `rows_shown` below `rows_total` means page it (`query page <handle> --from N`)
  until the dated rows stop matching the part, or the set ends. Use `survey` and `find` only for
  what those did not cover, and make the first command of such a part `entity-resolve`, not `survey`.
- **Run each part as its own loop:** a search whose question holds only that part's terms (never
  two parts, never a guessed answer), then read every result, follow `next`, rephrase once in the
  corpus's terms if the result is thin, and stop when the part has evidence. A result that also
  answers another part counts for that part too: note it and do not search that part again. A
  `survey` row whose `gist` speaks to an open part is the next document to open.
- **Before answering,** check that every part has its own evidence. Answer in the parts' order,
  and for a part with none, say what you searched.
- **Follow-up turns:** rewrite the new question with what the conversation already settled
  (resolved names, domains, dates) before planning its parts.

## Read every result before you answer

Every `artmind` command returns the same envelope: `command`, `warnings`, `next`, then the
data. The command knows things about its own result that you cannot see from the rows: what
it cut, what it could not read, what is incomplete. Treat those fields as part of the
evidence, after every call:

1. **Is the result whole?** Look for `complete: false`, `truncated: true`, `hub: true`,
   a `cut` block, `cuts[]`, or `rows_total` above the rows shown. Any of these means the
   rows are a sample, not the set.
2. **Does the question need the whole set?** "Which", "how many", "every", "all", "list",
   "each year", a total or a comparison across members all do. A single fact usually does not.
3. **If the set is partial and the question needs all of it, run the first `next` (or the
   cut's `rest`) before answering.** `next` holds runnable commands separated by `; `, the
   ones that act on this result first. Run them as written (copy ids, handles and flags
   verbatim; fill only a `<placeholder>`, from orient or the question). Do not count, rank
   or say "none" from a partial set.
4. **Empty or thin result:** run `next` when it names a different command for the same
   question; otherwise follow the Fallback Ladder.
5. **`warnings`:** a part named there was not read. Never treat it as empty, and say so in
   the answer if it limits what you can claim.
6. **A predecessor is evidence too.** When a row carries `replaced` (survey, vector-text) or
   `superseded_by`, or the question asks how something changed, what it was before, or what an
   earlier version said, read the earlier version before answering:
   `artmind query graph pattern10 --domain <d> --documentName "<the replaced name>" --includeHistory --compact`.
   `document-history` on the newer document lists observation changes inside that one document's
   own versions; it does not open a predecessor document. State each version's dates and what it said.
7. **A rule beats its example.** When a document gives both a rule (a threshold, a table, a band
   by size, duration or amount) and an example of the same thing, answer from the rule and say
   which band the scenario falls in. State the rule's tiers and thresholds as the document gives
   them; an example shows one point of it. If the scenario does not say which band applies (it
   gives no duration, amount or count), give each band.
8. **Check what you read against what matched.** For a part that spans documents, compare the
   documents you opened with `coverage.matching_documents` and with the survey rows whose `gist`
   speaks to the part; open the ones you skipped (`find`, or `chunks --idList`). For a part that
   traces something over time, check that each period with evidence is represented. Say what
   remains unread.
9. **A thing's history is more than its entity.** When the question asks what happened to something,
   how it came to be, or everything about it (a vehicle, a house, a project), the entity's own
   links hold only part of it: events such as a payment, a test or a comparison are often recorded
   as their own entities with no edge to it. So: (a) `entity-resolve` the name and open every
   same-class row it returns (variants of one thing), not only the first; (b) run a dated
   `survey` (or `happenings`) on the thing's name for each part of the question, alongside
   `entity-context`; (c) read the dated passages those return, and keep each date and amount
   they give. Before answering, list the dates you have and look for gaps between them.
10. **Stop** when the result is whole for what the question needs, or `next` is null, or the
   same `next` comes back twice. Then say what you could not cover, and why.

`next` is a fact about this result, never a guess about your question: it is safe to follow
and safe to skip when the question does not need what it offers.

## Running commands

On the grounded Q&A surfaces a shell command is allowed only as a single `artmind ...` invocation with nothing before or after it: no `cd`, `&&`, `;`, pipes, redirects or `$(...)`. The working directory is already the vault, so never `cd` into it. A refused command is not a reason to stop: re-run it bare. The one exception is step 0's `ARTMIND_VAULT=<path>` prefix, on federated surfaces only.

## Grounding Rule

Use only the structured KG data and chunk text returned by artmind query commands. If the data is insufficient, say so clearly. Do not invent entities, events, relationships, motivations, or source details not present in the returned data.

Any stderr line starting `artmind: ` about a store being behind, unreachable, not pulled, or unable to sync — e.g. `artmind: graph is N docs / M tables behind the vault`, `artmind: structured store is M tables behind the vault`, `artmind: the graph store's sync bookmark is not in this clone's history -- let Obsidian Git pull...`, or `artmind: the graph store's sync would fail -- ...` — is advisory, not an error and not query data: the answer may miss recently pulled documents, or the vault owner may need to pull or fix something before syncing. Tell the user once, in your own words; never run `vault sync` (or any of its flags) yourself.

## Required Inputs

- `domain`: take it from the orient cards. Ask the user only when the question names none and orient leaves
  several domains equally plausible.

## Graph model

The graph has two layers. `:Entity` is the projection: one node per real-world thing, current by
construction, with id `_id`. `:Observation` is what one chunk of one document version asserted: provenance,
never the answer to "what is true now". Every entity-to-entity relationship is one `RELATES_TO` edge whose
meaning is its `rel_type` property. Output shows `_id` and `_domain` as they are (underscore included).
Before you read, judge or hand-edit any Cypher (`text2cypher`, `--dryRun`), or reason about history labels,
read `references/graph-model.md`: it names every label, relationship and property.

Add `--compact` to every command — it drops the pretty-printing whitespace. It does not
shrink what a command returns; bounding that is each command's own options (see
"Hub entities" below).

A domain can also have tabular data (csv/xlsx ingested via `artmind ingest`) living
in a separate SQL store, independent of the graph — see "Store routing" below.

## Insights — for broad or retrospective questions

Some questions are about patterns rather than facts. Examples:
- "what's changed this year";
- "who matters most at work now";
- "what tends to go with bad days";
- "who have I lost touch with".

The domain owner's insights snapshot already answers those. Check it after Orient and Views (a saved view still comes first), before Resolve:

```bash
artmind query insights list --domain <domain> --compact
```

Each finding has a `title`, a `narration` (a checked one-line caption, or null) and its `subjects` with their `_id`s.
- Use `--detector` to focus: for example `outcome_lift` for associations, `transitions` for life changes, `dormancy` for people gone quiet, or `communities` for circles.
- Use `--new` for "what changed".
- Use `artmind query insights show <key> --domain <domain> --shape brief --compact` for the numbers behind a finding.

When you answer from insights:
- **Ground each subject** you name with `artmind query entity-context --shape brief --domain <domain> --entityId <_id> --compact`, and cite as usual.
- **outcome_lift findings** always carry the caption "Co-occurrence on the same day, not cause." Pass it on. Never describe a lift as a cause.
- **Freshness:** state the snapshot's `as_of`. If an `artmind:` stderr line says the graph is behind the vault, say that the insights may be older than the latest notes.
- **Refresh:** never run `artmind insights refresh` yourself. If there is no snapshot, say so; the domain owner runs it.

## Catalogue and assets — what is already known

Before building an answer from the raw graph, check what the system already holds for the domain:

```bash
artmind query assets --domain <domain> --like "<the question>" --compact
artmind query catalogue --domain <domain> --compact
```

`assets` lists saved views, topic plans, insight findings and summary coverage, each with an `open` command and a `stale` flag. An insight is a lead to the cited sources, never evidence itself: ground what you take from it as usual. `catalogue` reports the domain's classes, stores, time coverage and `health`; `health` may be `absent`, and you must not run `artmind catalogue refresh` yourself.

## Survey — questions that span documents

Some questions need coverage, not one passage: "what do the contracts say about
termination", "compare the approaches to X", "overview of Y", "which reports mention Z".
`vector-text` returns its top passages, which cluster in one or two documents. Use:

```bash
artmind query survey --shape brief --domain <d1> --domain <d2> --compact "<question>"
```

It ranks documents by their summaries and passages and returns, per document, its
`summary`, its best `passages` (with `id` and `chunk_id`) and its best `chunk_summary`;
`warnings` says when documents in scope have no summaries yet. `coverage` says how many
documents match the question's words in scope (`matching_documents`) and how many the
payload shows evidence for (`shown`).

Use `--shape brief` for these retrieval commands: rows carry title, date and status. A
survey lists every document: full passages for the strongest matches, a question-matched
`gist` for the next ones, and one line for the rest. `gist_source: passage` is evidence;
a summary gist is only a guide. Open a document with `artmind query survey --domain <d>
--shape brief --expand <doc_id> "<question>"` or `artmind query chunks --shape brief
--idList <chunk_id>`.

**Find.** A brief survey shows one passage for a few documents, but the fact a part needs is
often in another passage of a document it listed (a gist or line row, or a section the
question's words did not reach). Its `handle` lets you search every passage of the listed
documents for one part: `artmind query find <handle> "<part>" --compact`. Use the part's own
terms (a code, an amount, a role, a deadline), not the whole question. Rows are passages with
the `matched` terms and their `doc`; a `find` row is evidence, cited like a passage. Run a new
survey only when `find` warns that nothing contains the part's words. A `truncated: true` result's `next` is `artmind query page <handle> --from N` (no `--domain`).

| The question asks for | Command |
|---|---|
| A fact (who, when, a figure, a quote) | the graph steps below, or `vector-text --topK 10` in a chunks-only domain |
| One document ("summarise X", "what does X say about Y") | `query graph pattern10 --documentName X`: its `summaries` holds the stored summary; read chunks only for detail |
| One entity broadly ("tell me about Acme") | `entity-context` (graph domains) |
| Each time / every year / how many times / when did … happen | `artmind query happenings --domain d --match "<term>" [--by year] [--with <id>] --shape brief`; then `query chunks --shape brief --idList <chunk_ids>` for detail. `happenings` matches the words in an occasion's name, so a same-day entry named differently ("New Year Celebration" vs "Eve") is not in its rows: when `coverage.matching_documents` is larger than `documents_in_rows`, or the question asks for "every" or "each" occasion of a kind, also read the dated documents themselves (`survey --by year`, then `graph pattern10 --documentName "<date>"` for each date not in the rows) before answering. Never say a date was not checked |
| A topic across documents | a fitting topic plan (`query topics run`), else `query survey`, then `query chunks --shape brief --idList <chunk_id>` for the passages you cite |
| Patterns over time | insights |

Rules:
- A summary is LLM text, not evidence. Use summaries to choose documents and sketch an
  overview; quote facts from passages and cite their documents. For "summarise X" the
  stored summary may be the answer, labelled as artmind's summary of X, with X cited.
- One `query survey` call covers every domain in the set, as with `vector-text`.

### Topic plans

A topic plan is a reviewed retrieval program for an overview or trend question: its
subjects, its slices (per year or month, per child domain) and how many documents each
cell reads. Plans are built by the domain owner.

```bash
artmind query topics plan --list --domain <d> --compact    # slug, topic, subjects
artmind query topics run <slug> --shape brief --compact    # add --subject N or --cell <period|domain> for part
```

`orient --domain`'s `levels` block lists the domain's plans (slug, topic, subjects). One rule:

> A topic plan whose topic and subjects fit the question is a reviewed way to cover it:
> run `query topics run <slug>` (one subject or cell at a time if the question needs only
> part), and answer from those rows. When none fits and `survey`'s `coverage` shows the
> answer rests on a small share of `matching_documents` for an overview or trend question,
> answer from what you read, say how many more documents match, and end with one line: `Offer: a topic plan on
> <topic> (subjects: <s1>; <s2>; span <from>–<to>) would cover all <N> matching documents.` Never build it yourself.

- Each row is ordinary survey evidence: cite its passage and document as usual. A cell
  marked `partial` has more matching documents than it shows; say so.
- `topic build` / `refresh` cost LLM calls: the owner's (admin console, `artmind-build-topic`), never yours.

## The Query Protocol: Views → Resolve → Retrieve → Ground → Adjudicate

This is the loop for a part that the graph answers, after orient and the parts list. A part that goes to
the tables, to `survey`, to a topic plan or to insights starts with that command (sections above) and
joins this loop at Ground when it needs source text.

### 1. Views — check for a saved view first

A **view** is a reviewed, parameterised, read-only graph query that a domain owner saved
for a question that keeps coming up, together with guidance on how to present it. A
matching view replaces Resolve and Retrieve: one call instead of several.

The views come from `orient --domain`: match **every** new question against them, not only the first.

A question **matches** a view when the view's `summary` or `examples` describe the same
kind of question, even in different words or about a different entity: the `params` are
there to carry the entity, date or name the user gave. "Who reports to Priya?" matches a
view whose example is "show me Alex's team". When in doubt, `views show` it and let its
`skill_md` say whether it fits — that is one cheap call.

If the question matches a view:

1. `artmind query views show <name> --compact` and follow the view's `skill_md`: it says
   when the view is the wrong tool, what each column means, and how to present the result.
2. Run it, passing one `--param name=value` per entry in the view's `params`:

   ```bash
   artmind query views run <name> --domain <domain> --param <p>=<value> --render markdown --compact
   ```

   If you already resolved the entity, pass the id as `--param <p>=@<_id>`:
   an `@` value skips name resolution. Otherwise give the name as the user said it; the
   view resolves it.
3. Read `status`:
   - `ok`: state which entity each `params` entry resolved to (so the user can catch a
     wrong interpretation), then present `rendered` as the view's `skill_md` directs. Do
     not re-format the rows. If `truncated` is true, say how many rows were shown of
     `rows_total`. Continue to Ground when the answer needs source text.
   - `needs_disambiguation`: show the `candidates` (name, class, `observation_count`),
     ask the user which one, then rerun with `--param <param>=@<_id>`.
   - `no_match`: tell the user nothing matched `input`. If `suggestions` is non-empty,
     offer them as "did you mean" (name, class); if the user picks one, rerun with
     `--param <param>=@<_id>`. Otherwise continue with Resolve.

If no view fits, or the result is empty or does not answer the question, continue with
Store routing and then Resolve as normal. Never invent a view name; only run names `orient --domain` listed.

#### Store routing — once no view fits

`orient --domain` lists the domain's structured tables and their bridge classes. No `structured` key means a pure-graph domain. If tables are listed, read `references/structured-store.md` before classifying the question.

For a question over records (a count, an average, a comparison between groups, anything joining tables), ask `artmind query text2sql "<question>" --domain <d> --compact` first: it knows the tables' joins and how values are spelled, and repairs its own SQL. Use `db sql` only to refine or check the SQL it returned (`generated_sql`).

A card with `mart` has the domain's facts, dimensions and wholes as tables (`<d>__mart_*`: happenings, dated mentions, people, places, event types, dates, and wholes such as trips). Questions about counts, sets or groups over people, places, event types or periods (how many, which places, trips with someone, every year) go there through `text2sql`; cite the evidence columns (`chunk_ids`, `doc_ids`) of the rows you use. Mart rows hold only what extraction found, so a count, a ranking or a list from them is a floor, not the whole set: run the survey its `next` gives, then answer from both. **Every returned row goes in the answer** (a trip list names every trip the rows hold), and the survey adds what the rows miss; drop a row only when a note contradicts it, and say which note. A row you did not mention is a row the user never sees.

### 2. Resolve — map question names to exact graph nodes

Most wrong answers come from name mismatch: the user says "Holmes", the graph has "Sherlock Holmes" AND "Mycroft Holmes", and substring matching silently merges them. Before running retrieval patterns:

1. Resolve every entity reference in the question:

```bash
artmind query entity-resolve --domain <domain> --topK 5 --compact "<name fragment or description>"
```

This combines Lucene full-text over entity names/descriptions with vector similarity over entity embeddings (RRF), so it handles both name fragments ("Holmes") and purely descriptive references ("the detective"). Each row's `entity` carries `_id`, `name`, `entity_class`, `description`, plus `observation_count` and `connection_count` — how much the entity has aggregated. `score` is the fused RRF score (rows from both legs rank highest; `matched_by` names the legs), comparable across rows. (Alternatives: `entity-listing --nameFilter` for plain fragments, `pattern7 --searchTerm` for fulltext-only.)

`entity-resolve` maps I/me to the narrator and groups same-class twins (`twins`): treat a twin group as one entity unless the text distinguishes them. A curated alias matches like the name (`matched_by: alias`). An entity with `same_as` (also on `entity-context` rows) is linked by curation to the same thing in another class or domain (a `SAME_AS` edge): when the question spans those domains, ground the linked `_id`s too and treat their facts as one subject's. Use the chosen entity's exact `_id` in retrieval (`--entityId` / `--entityId1` / `--entityId2` / `--entityIdList`).

**No match, so you read the name another way.** Sometimes no row is the person or thing the question means, and you decide the name is a typo or a nickname ("grnadma" or "gran" for "grandma"). Then run `entity-resolve` again on your reading, and use that entity. Do not go to `pattern7` or `vector-text` with the name the user typed. In the answer, say which reading you used.

**Same-name rows of an occasion class are separate happenings, not duplicates.** Orient's classes
mark them `identity: occasion`: five "Photography" ACTIVITY rows are five days, and
`entity-resolve` no longer groups them as `twins`. When the question is about the activity in
general ("his photography over the years"), read them together: `pattern8` on the person
(`--entityClass ACTIVITY --via mentions --all`) or `happenings --match "<name>"`, not one row.

**A `happenings` row with `members` and `member_doc_ids`** is one happening that also has undated mentions of it (other entities linked to it as twins); `member_doc_ids` are those mentions' documents. Cite them as the same event, never as another occurrence, and do not add them to a count.

**Identity.** "I" and "me" resolve to the narrator the vocabulary names. A name seen in one document
is scoped to that document until promoted, so `entity-resolve` may show a scoped twin beside the
promoted entity: read both, and use `entity-context` on each to see which document it comes from. A described person ("the
man in grey") is linked to a named one only by same-as review (`same_as` on the row); without that
link, do not say they are the same.

**Stated and inferred.** Relationship rows (`entity-context`, `pattern3/4/6/8`) carry `role` and
`derivation` (`stated_count` / `inferred_count` where a row folds several edges). Write "the documents
state" for stated rows and "it appears that" for inferred ones; never blend them. `happenings` returns
stated rows only: add `--inferred` only when the question asks what is implied, and then say which rows
are inferred (`derivation`). A relation shape marked `structural: true` in orient (a list's `HAS_MEMBER`) is
document structure, not a fact about the world; an unmarked `HAS_MEMBER` is a stated membership.

**Presence and participation.** "Where was X", "who attended", "trips with Y" are answered through
occasions and their `who` / `where` roles (`happenings --with <id>`, `role` on entity-context rows),
never by guessing a predicate name. An occasion is named by what happened; an undated one belongs to its
one document, so cite that document rather than a date. A part entity row carries
`part: {number, path, kind}`: it says where in its document the thing sits.

### 3. Retrieve — run the right pattern

Every command below is written in full. The `pattern*` commands, `text2cypher`,
`timeline`, `conflicts`, `metadata`, `structural-metadata` and
`entity-listing` all live under the `graph` sub-group (`artmind query graph <cmd>`);
`views`, `entity-context`, `entity-history`, `document-history`, `chunks`, `vector-text`, `entity-resolve` and
`orient` sit directly under `query` (`artmind query <cmd>`). Copy the prefix
as written — do not infer it.

This table is for questions the Views check found no view for. A question a saved view
covers is answered by `artmind query views run <name>` (see Views), not by a row below.

| Question shape | Command |
|---|---|
| Any question matching a saved view's `summary`/`examples` | `artmind query views run <name> --param <p>=<value> --render markdown` — see Views |
| "Tell me about X / X's role / why did X…" / any question anchored on one entity — facts + relationships + source text in ONE call | `artmind query entity-context --shape brief --entityId <id> --query "<the question>" [--includeChunks 5] [--relType <REL>]` |
| Domain-wide history / sequence of events for a class of things, ordered by date | `artmind query graph timeline --domain <d> [--from <date>] [--to <date>]` — every entity of an `identity: occasion` class, ordered by `valid_from` (undated last). Domain-scoped, NOT entity-scoped — there is no `--entityId` |
| "Each time / every year / how many times / when did X happen" — dated happenings of an `identity: occasion` class | `artmind query happenings --domain <d> --match "<term>" [--entityClass C] [--from <date>] [--to <date>] [--by year|month] [--with <id>] --shape brief` — one row per happening (date, class, `type`, participants, places by `who` / `where` role, `derivation`, `chunk_ids`; stated only unless `--inferred`), matched on name or aliases holding every word of the term, or an equal `type`, plus its same-as group; undated rows sort last and never fall inside a window. Then `query chunks --shape brief --idList <chunk_ids>` for detail. `happenings` matches the words in an occasion's name, so a same-day entry named differently ("New Year Celebration" vs "Eve") is not in its rows: when `coverage.matching_documents` is larger than `documents_in_rows`, or the question asks for "every" or "each" occasion of a kind, also read the dated documents themselves (`survey --by year`, then `graph pattern10 --documentName "<date>"` for each date not in the rows) before answering. Never say a date was not checked (`next` names the survey) |
| "What was property P of X before it changed" / X's value at a past date | `artmind query entity-history --entityId <id> [--property P] [--asOf <date>]` (a point in valid time: facts whose own window contains it; `--knownAsOf <date>` instead reads what the graph held then) — every observation behind X, ordered by fact-level valid time (`_valid_from`), spanning both current and history sources; each row's `status` is `current` or `history` |
| An entity entity-resolve no longer finds (a misspelling a corrected note dropped, a retired document's entity) | `artmind query entity-history --name "<name>" [--entityClass <LABEL>]` or `--key "<name>\|<CLASS>\|<domain>"` — matches observations directly, so it works after the entity is gone; `keys` lists every key the name matched |
| The exact text of one clause, section, step or table of a named document ("what does clause 12.3 say", "the Cap on Liability section") | `artmind query part --domain <d> --document "<name>" (--number 12.3 \| --path "Cap on Liability")` — `--number 12` returns passages that start in 12 (or 12.1, 12.3.1) or contain its start, so it may include the tail of clause 11; `--path` is a case-insensitive fragment of the heading path. `rows` are the passages in order; concatenating their `text` gives the section. When the domain extracted parts, `part` is the clause itself: `key`, `name`, `class`, `type`, `family`, declared `properties` (units and closed values), `members` (list items), `cites` (what this clause amends or refers to), `cited_by` (what amends or refers to it, each with its `rel_type`: `AMENDS` or `REFERS_TO`), and `versions` (earlier versions of the same clause, with `doc_version`); each row's `text` is cut to the clause's own span, so the text is the clause only. `document.status` is `current`, `superseded` or `retired` (a retired document is still read); a superseded one carries a `next` for the successor; an ambiguous name returns `candidates`, an unknown one `closest`; an empty result says whether the passages predate structure-aware splitting (`ingest embed-passages`) or the section is absent |
| "What changed when document D was edited / re-ingested" / earlier version of a note | `artmind query document-history --documentName "<name or path>"` — current vs history observations with the `doc_version` that last asserted each; `dropped_keys` = entities an earlier version stated and the current one no longer does. A name missing its extension is matched when exactly one document fits (`matched_name` + a warning); a miss returns `closest` names and a `next` command. See `references/temporal.md` |
| List entities of a class | `artmind query graph pattern1 --shape brief --entityClass <LABEL> [--type <T>] [--limit N]` |
| Entities of a class that are of one kind ("venues I visited", "my colleagues", "work projects") | `artmind query graph pattern1 --shape brief --entityClass <LABEL> --type <T>`, or `entity-listing --entityClass <LABEL> --type <T>` for names grouped by type. `<T>` is a type value spelled exactly as orient's `types.top` lists it (case, spaces and hyphens are folded), or a type family the class declares (`families` in peel 2; a family stands for all its types); repeat `--type` or comma-split for several (OR). Brief rows carry `type`. An empty result with a `no entity has that type` warning means the spelling or the class is wrong: reread orient, do not invent a nearby value. A type orient lists only with a small count is a floor: an entity whose type is missing is not in the rows, so for "every" or "all" also check the class's names (`pattern1` without `--type`) or search before saying a set is complete |
| "Main / key / most important / top" entities | `artmind query graph pattern9 --entityClass <LABEL> --topN 5` (default ranks by entity-entity links; `--degreeMode mentions` ranks by how often sources mention it) |
| Facts/properties of named entities (no text needed, e.g. comparing many) | `artmind query graph pattern2 --shape brief --entityIdList <id>` (or `--entityNameList`); each brief row's `properties` holds the declared values, required first, with `truncated_properties`/`cut_properties` naming what the row cut |
| Properties + relationship summary | `artmind query graph pattern3 --entityIdList <id>` |
| Full one-hop neighborhood / contextual role | `artmind query graph pattern4 --entityClass <LABEL> --entityId <id>` |
| Everyone under X / X's whole reporting line / full org subtree / chain of command | `artmind query graph hierarchy --entityId <id> --childOf <REL> [--parentOf <REL>] [--direction up] [--maxDepth N]` — omit `--childOf`/`--parentOf` for discovery mode first; see `references/hierarchy.md` |
| Text of specific chunks by id (doc_sources / evidence ids) | `artmind query chunks --shape brief --idList <id>[,<id>…] [--expand 1]` (repeat the flag or comma-join ids; `--domain <d>` is optional and only scopes the lookup, the output's domains come from the chunks) |
| Does a direct link exist between X and Y, and of what type | `artmind query graph pattern6 --entityId1 <id> --entityId2 <id>` |
| Nature/quality of a relationship, "how are X and Y related/connected" | `artmind query graph pattern5 --mode shortest --entityClass1/2 --entityId1/2` (paths traverse entity-entity edges only); `--mode all` for up to 3 paths |
| Search entities by name/description fragment | `artmind query graph pattern7 --shape brief --searchTerm "<fragment>"` (Lucene-backed; punctuation is stripped automatically). Each row's `documents` (up to 3 source documents, empty for entities built from tables) feed the Sources list |
| Entities of class X connected to entity Y ("CLASS connected to ENTITY") | `artmind query graph pattern8 --entityClass CLASS --entityId <id> --all` (add `--via mentions` for everyone named alongside it) |
| All chunks of / summarize a document | `artmind query graph pattern10 --documentName "<name>" [--limit N] [--offset N]` — add `--includeHistory` for retired/superseded versions; zero rows with `history_matches` means only a retired version matches |
| Aggregations, custom filters, multi-hop combinations none of the above cover | `artmind query graph text2cypher "<question>"` — run `--dryRun` first to inspect the Cypher, then run it without `--dryRun` (a dry run executes nothing and returns no rows); rows are capped (`--maxRows`, default 200, `rows_total`/`truncated` alongside) since the generated Cypher carries no LIMIT of its own |

Every command also needs `--domain <domain>` (repeatable) and `--compact`, omitted above for brevity.

Routing notes:
- **Orient already holds the metadata.** Run `graph metadata`, `entity-listing --countAll` or
  `structural-metadata` only when a `cuts` entry names them as the `rest`, or for a document list
  (`structural-metadata`); never as an opener. Document/chunk rows carry `valid_from`/`valid_to`/
  `superseded_by`: use them to judge currency.
- **entity-context vs pattern4**: for a question anchored on ONE resolved entity that
  needs evidence text, `artmind query entity-context --shape brief --domain <d> --entityId <id>
  --query "<question>"` replaces the pattern4 + Ground sequence — it returns
  properties, one-hop relationships, and the text of the entity's source chunks most
  relevant to the question (the first `--includeChunks` with full text, the next ids
  in `more_chunks`, fetchable via `chunks --idList`). Always pass the user's question
  (as the last argument, or `--query`): without it, chunks come newest-first and connections by evidence
  weight, which for a busy entity rarely includes the one that answers. Its output is
  bounded — see "Hub entities" below. Use pattern4 when you only need structure, or
  patterns 2/3 for several entities at once.
- **pattern6 vs pattern5**: pattern6 answers "is there a direct relationship and what type". For the *nature or quality* of a relationship, use pattern5 — then ground with vector-text for narrative evidence.
- **pattern4 vs hierarchy**: pattern4 is one hop only. For a transitive walk — everyone under X, X's whole reporting line, chain of command — use `hierarchy` instead; see `references/hierarchy.md`.
- Patterns 2/3/4 return `doc_sources` (chunk ids) and `source_documents` (the documents those chunks belong to, with `path`/`source_path` for the Sources list) — use the ids to know *where* a fact came from, and pull the actual text deterministically with `artmind query chunks --shape brief --idList <chunk_id> [--expand 1]` (`--domain <d>` optional; never re-search for text you already have ids for). `--expand 1` adds the adjacent chunks of the same document when one chunk is too little context.
- **Counts and lists.** Answer a count only from `complete: true`; otherwise say N of M. For "every year / each time" questions use `survey --by year` (or `month`): it reports every period with a hit. `pattern10` pages with `--offset` when `truncated`. For "which / how many X did Y …", list the set with `pattern8 --entityId <Y> --entityClass X --via mentions --all`: `linked: true` rows have a relation to Y (check it is the relation the question asks about); `linked: false` rows were only named in the same notes — confirm each with `artmind query chunks --idList <its chunk_ids>` before counting it.
- **text2cypher has no `--offset`.** The generated Cypher is LLM-written per call, so
  there's no generic way to inject a `SKIP`. If `truncated` is true, don't ask it to
  "get the next page" — rephrase the question to be more selective (name the entity/date
  range the row you need falls under), or add a dedicated `ORDER BY` to the dry-run
  Cypher yourself if you need a specific slice.
- All commands accept repeatable `--domain` (comma-splittable) and roll sub-domains up.
  Rows carry `_domain` on chunks/documents — every fact you state must be attributed
  to BOTH its document name AND its domain.
- **No `--asOf` on entity commands, and none needed** — the projection (`:Entity`) is
  current by construction, so none of the ten `pattern*` commands, `entity-listing`,
  `entity-resolve`, `entity-context`, or `graph metadata` accept it. For a temporal
  question ("as of <date>", "history of…", "what changed"), or an entity carrying
  `_temporal_props`, read `references/temporal.md` — it covers `--asOf`'s narrower
  per-command meaning, `--knownAsOf` (what the graph held at a moment), `timeline` vs `entity-history`, `_temporal_props`, and what a
  re-ingested document keeps of its earlier versions (`document-history`).
- **History questions go to `entity-history` / `document-history`, not text2cypher.**
  History observations hang off *current* chunks (chunk ids are reused across
  versions), so a generated query that looks for `:ObservationHistory` under
  `:DocChunkHistory` — or chains a second `MATCH` after a `count()` — returns nothing
  and reads as "no history" when there is plenty.

**Superseded history.** Retired documents are not in search results. A result whose `doc.replaced` lists an older version, or a dated / 'what changed' question, goes to the graph: read the older document itself with `pattern10 --includeHistory`, and use `document-history` / `entity-history` for what changed inside one document's own versions. See "A predecessor is evidence too" under "Read every result before you answer".

#### Hub entities

Some entities aggregate a lot — the protagonist of a novel series, the bank in a
policy corpus: hundreds of observations, hundreds of edges. `entity-resolve`'s
`observation_count`/`connection_count` show it up front. Their full dossier is far too
big to read (and agent harnesses truncate it — a `...output truncated...` notice means
you never saw the part that answers), so `entity-context` returns a bounded one:

- `connection_summary` — `{rel_type, direction, count}` over **every** edge: the shape
  of the entity. `connections_total` is the edge count; `connections` lists only the
  top `--maxConnections` (default 25), each `{rel_type, direction, target{id, name,
  entity_class}, observation_count, doc_count}`.
- `chunks_total` / `source_documents_total` count everything behind the entity;
  `chunks`, `more_chunks` (≤20) and `source_documents` (≤10, the returned chunks'
  documents first) are the cut.
- List properties keep their newest `--maxListItems` (default 10) entries;
  `truncated_properties` gives each cut list's full length.
- With `--shape brief` the entity line carries `properties`: its class's declared
  values (required keys first, temporal keys left out), up to 600 characters a row
  (200 on a pattern1/7/8 listing row). `truncated_properties` names each list shown in
  part with its full length, `cut_properties` each value cut or left out with its full
  length in characters. Read them before reaching for `--shape full`; a key named
  there is the one to fetch whole.

Pass the question to `entity-context`; on a hub its `cut` block says what is hidden.

**A cut set is read to the end of what matters.** `pattern8 --via mentions --all` on a hub can return
hundreds of rows, and the budget shows the first few (`rows_shown` of `rows_total`, `next` =
`artmind query page <handle> --from N`). Pass the question as the last argument so the rows that answer it
come first, read each page's `date` column, and run `query page` while the next page still holds rows
that match the question. Stop when a page adds nothing for the part, and say how many of
`rows_total` you read. An answer built from the first page alone, when `rows_total` is far larger, has
not read the set.

**A set question on a hub.** The question asks for every X linked to Y ("which suppliers did Acme use", "how many people did I meet there"), and `entity-context` on Y returns `hub: true` with `cut.connections`. Then the 25 connections you got are a sample, not the set. Next, run `artmind query graph pattern8 --shape brief --domain <d> --entityId <Y> --entityClass <X> --via mentions --all --compact`. It lists every X named in Y's notes, with `complete`. Build the answer from those rows. Do not use `survey` or `vector-text` to fill gaps that `pattern8` covers.

**Patterns 2/3/4 are bounded like entity-context, without its ranking.** `doc_sources`/
`source_documents` are capped (`--maxDocSources` default 20, `--maxSourceDocuments`
default 10) with `*_total` counts; patterns 3/4's `connections` are capped
(`--maxConnections`, default 25, `connections_total` alongside), and pattern4's
`connected_to.data` list properties are additionally capped (`--maxListItems`, default
10, `truncated_properties` per connection). Each `rel_properties`/`properties` map on a
connection no longer carries the edge's raw `chunk_ids`/`doc_ids` (those are unbounded
per edge) — only `observation_count` and a `doc_count`. Unlike entity-context, these
three patterns only ever sort alphabetically/deterministically, so raising a `--max*`
option is a blunt instrument: for a genuine hub entity, route to `entity-context
--relType <type> --query "<question>"` instead (see "Hub entities" below) so the edge
that answers the question sorts to the top rather than needing a bigger page.

### Clauses and rules — numbered parts of a document

Use this when a domain's documents are numbered clauses or rules (contracts, policies, regulations) and the
orient card shows part classes. A domain with no part classes answers as above, unchanged.

- **The exact text of a clause** ("what does 12.3 say") → `query part` (its `part` block and rows, as in the table).
- **What changed, or what amended clause X** → `query part` on X; read its `cited_by` for `AMENDS` (an amendment)
  and `REFERS_TO` (a reference), then `query part` on the amending clause for its text. Do not infer an amendment
  from a vector hit.
- **Clause history** ("what did 12.3 say before", "how has it changed") → the `versions` list of `query part` on the
  current clause, then `query part --document` on each earlier version's document for its text.
- **Listing questions** ("all approval thresholds", "every obligation of the supplier") → the entities of the part
  class, filtered by `type` or `family`: `artmind query graph pattern1 --shape brief --entityClass <CLASS>` (or
  `entity-listing`), then `query part` for the text of each clause that matters. Do not answer a listing question
  from a vector search: it returns the clauses that sound similar, not the set.
- An empty `cites` or `cited_by` does not mean no amendment: a citation the document does not resolve to a clause
  is not in the graph. When the question depends on amendments, say the relations were not found, and do not guess
  the target. A `warnings` line that relations are not shown (the document has no current entity) is the same case.

### 4. Ground — pull source text when narrative evidence is needed

Grounding has a deterministic path and a search path — prefer the deterministic one:

1. **You already have chunk ids** (doc_sources from patterns 2/3/4, evidence from
   conflicts) → `artmind query chunks --shape brief --domain <d> --idList <id> [--expand 1]`.
2. **The question is anchored on one resolved entity** → you should have used
   `entity-context` in Retrieve, which grounds in the same call.
3. **Otherwise** (no entity anchor, or the ids you pulled don't answer it):

```bash
artmind query vector-text --shape brief --domain <d1> --domain <d2> --topK 10 --compact "<question>"
```

vector-text searches passages (~1200-char spans of the source text) by meaning and by keyword, fuses both rankings, groups hits into their parent chunk and returns them in relevance order. Each row is a parent chunk: `chunk.text` (the whole chunk), `passage` (`char_start`/`char_end` of the span that matched, inside `chunk.text` — quote from there), `relevance` (0-1, how close the best passage is to the question; comparable across questions; `null` when only keywords matched), `matched_by` (`vector`, `fulltext` or both) and `score` (rank order only — never compare it across calls). Ask for 10 rows: the right chunk is often just below the top 5. `--context passage` returns only the matching passages (smaller, for scanning many hits). Use it for "where/when/how did X happen", motivations, quotes, or whenever graph output is too thin. In hybrid answers, take entity/relationship facts from the graph and narrative evidence from chunk text. When you picked several domains, Ground should query all of them together in one call so results can be compared side by side.

### 5. Adjudicate — surface disagreements, never blend

Never average, reconcile silently, or drop one side when two sources disagree —
surface both claims with both provenances. `:Conflict` has two shapes sharing one
label (adjudicator-produced and projection-produced); before concluding nothing
disagrees, or whenever a question involves comparing claims across documents or
entities, read `references/conflicts.md` for how to check for both shapes, the
fan-out caveat, and how to qualify a claim by time (superseded documents are
history, not a live disagreement).

## Fallback Ladder

The ladder starts after the Views check: a view that fits is tried before any rung below.

1. Thin results → re-run with sibling domains from orient before concluding data is absent.
2. Pattern output empty or too thin → vector-text. Two cases come first: an `entity-resolve` miss on a name you then read another way (see Resolve), and a set question on a hub (see "Hub entities"). Neither is a reason to go to vector-text.
3. A question that spans documents, whose `vector-text` rows come from one or two documents → `query survey`.
4. vector-text sparse or weak → state that the available artmind data does not answer the question.

## Answer Style

Answer directly and naturally. An event counts for a person only when the notes put them in it. Keep provenance concise: say whether the answer comes from graph relationships, entity properties, chunk text, or a combination. Mention unresolved ambiguity when you picked between candidate entities. Do not expose raw JSON unless asked.

If an answer came from reading a note directly (possible on the admin console) rather than from
`artmind query` output, say plainly that the graph does not hold it, and suggest the operator check
`artmind ingest empty-extractions` and re-extract the note — a fact only the note holds is missed by every later query.

### Provenance in web UIs

Ground every claim in the query output and name the relevant document naturally in
the answer (for example, "per Delivery Leads.md"). Do **not** create a `### Sources`
section or calculate a link target: chat-ui and admin-ui append a deterministic,
passage-level source block from the final query trace after the turn completes.

Never write an `obsidian://` URI or invent a file path. If an interface that does not
have automatic provenance needs citations, its host owns that presentation policy.
