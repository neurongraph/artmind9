# 16 — "The Shape of Meaning" (Stakelum, June 2026): what it offers the design

Source: James Lee Stakelum, *The Shape of Meaning*, Medium, 8 June 2026 (about 170 k characters, read
in full on 2026-12-10). It describes the Symbol Grounding Framework (SGF): a knowledge substrate, its
extraction pipeline (GLEAN), a wire format, a governance language (Omega) and an "AI OS". This note keeps
only what bears on artmind's extraction design. Summary in our words; nothing quoted at length.

## What the article claims, in brief

- **Unit of meaning = one event ("synapse")**: a verb at the hub, participants on spokes typed by a
  **closed set of 15 semantic roles** (6 core: agent, patient, theme, experiencer, recipient,
  beneficiary; 9 context: time, location, source, destination, manner, instrument, cause, reason,
  attribute). The verb vocabulary stays open; the role vocabulary is closed, so systems share it.
- **Canonical identifiers carry the sense** (lemma + short disambiguating gloss + part of speech), into a
  layered lexicon: core (Wiktionary) → domain → business → corpus (people, characters) → document
  (a contract's defined terms). Every term chains by IS_A down to ~65 universal semantic primes.
- **Disambiguate only among same-name candidates** ("lemma-mates"); dense names (four Theodore
  Roosevelts) get role + year in the gloss; lexicon entries embed all fields (gloss, synonyms, example).
- **Pipeline: LLM proposes, deterministic code disposes.** A deterministic pre-scan (possessives,
  part-whole) runs before the LLM; unknown terms are never silently invented (a coverage gate halts or
  reports gaps); ambiguous mentions become provisional "ghost" nodes promoted when a hard identifier
  appears; identity decisions are edges, never merges.
- **Every claim carries a derivation tag** (stated in the source / inferred by a rule / interpolated by
  the LLM / synthesized from non-text), byte offsets to its source, its asserter's point of view, modal
  force (asserted, hedged, denied, counterfactual), rhetorical mode, and epistemic status.
- **Contradictions are kept**, resolved at query time by a chosen "lens" (recency, authority, consensus).
- **Not a property graph**: concept-valued attributes become edges to lexicon entries; only measures
  (amounts, lengths) stay as properties.
- **Composition**: events chain (sequence), star (many participants), nest (an event about an event),
  lattice, tree; a clause made of several claims becomes one addressable group.
- **Prose spectrum**: encyclopedic text (contracts, policies) extracts cleanly; narrative needs
  provisional identity and late naming; rhetorical/marketing text needs mode tagging and condensing
  first (an optional "defluffing" or objective-driven "distilling" pass, its output marked interpreted).
- **Reconstruction test**: an independent LLM regenerates prose from the stored claims; ingestion is
  rejected if claims, roles, modality or hedges do not survive.
- **Organising principle**: match through a finite, explicit structure, not through similarity.

Caveats: it is a manifesto. It cites no evaluation; "15 roles suffice" is the author's experience; the
wider stack (wire format, governance language, OS, packs, federation) is out of scope for artmind.

## Where it agrees with decisions already taken

| Article | artmind study |
|---|---|
| Finite structure instead of similarity | closed vocabulary linking; type and relation families (G1) |
| LLM proposes, deterministic core disposes | parts found by code, LLM only classifies (D1); identity in code |
| No silent invention of unknown terms | proposed names go to review (G5), not straight to the graph |
| Identity as edges, never merges | `SAME_AS` member → canonical already |
| Contradictions kept with provenance | observations per document, `:Conflict`, supersession history |
| A clause of several claims is one addressable group | numbered sections and titled lists as parts (D1a-D1c) |
| A contract's defined terms are a document-scoped lexicon | not yet covered (see B6) |

## What it adds: candidate design inputs (for discussion)

- **B1 Occasion roles from a small closed role set.** An occasion's who/where/when become role-typed
  edges (participant/agent, patient/theme, recipient, place, source, destination, instrument, cause),
  and a schema maps its predicates to roles. "Presence" is then just *participant + place of an
  occasion*, not a predicate list; views and the mart read roles. Answers note 13's predicate collapse
  (every occasion edge took the first declared predicate) and generalises G2.
- **B2 A derivation tag on every observation and relationship**: stated / inferred (and interpreted, for
  preprocessed or converted text). Resolves S1's "stated only vs clearly implied per domain": extract
  both, tag them, let queries and views choose. property-audit already measures an `inferred` share.
- **B3 A closed normative type for rule-like parts**: obligation, permission, prohibition, authority
  (power), right, condition/limit (a Hohfeld/deontic set). Schemas map their own types (banking's
  limit / authority / obligation families, contract term types) onto it. Answers S4 (type overlap) with a
  type that is shared across schemas, and gives every mart mention a family (R3).
- **B4 Concepts as relations, measures as properties.** A schema rule: a property whose value is a
  concept (a currency, a product, a department) should be a link to a category or named entity; only
  measures and free text stay properties. Feeds S3 (free-text churn: fill from the part's own text in
  code) and schema-authoring guidance.
- **B5 Who asserts it.** An optional asserter on claims: the narrator, a contract party, the vendor of a
  sales deck, a character in a story. Needed where the text reports someone's claim rather than a fact
  (a character's false story in fiction; a deck's product claims; a party's warranty).
- **B6 Document-defined terms.** A contract's Definitions clause ("the Buyer", "Services") as a
  document-scoped vocabulary layer above the domain vocabulary, found deterministically (a defined-term
  pattern in a definitions part). Resolves "the Agreement" for clause citations (D1b).
- **B7 Provisional identity for narrative.** A described, unnamed participant ("a man in grey") stays a
  document-local provisional entity until named; promotion is an identity edge. Test on the fiction
  corpus.
- **B8 Sequence as structure.** Order of occasions within a document from chunk and character position
  (deterministic): "what happened next" without an LLM relation.
- **B9 A sampled reconstruction check as an evaluation metric** (not an ingestion gate): regenerate a
  chunk's claims from the graph and compare with the source; also log every dropped item by reason
  (note 13). Measures extraction loss directly, which the benchmarks do not.
- **B10 Prose spectrum per domain.** Dense (contracts, policies), narrative (journal, fiction),
  promotional (sales decks). artmind's preprocess stage already gives the condense-first option; the
  design could let a domain declare its mode (e.g. promotional claims extracted with asserter = vendor).

## What not to take

- A universal lexicon, sense-coded identifiers, IS_A grounding to semantic primes, federation: no
  retrieval benefit for artmind's per-vault, schema-led graphs, and a large build.
- One event per clause for all text: that is open extraction at its most expensive; use the event
  shape for occasions only.
- Halting ingestion on unknown terms, and a hard 95 % reconstruction gate: too strict and too costly for
  a personal or team vault; review queues and sampled metrics instead.
- Omega, the OS, knowledge packs, trust lenses as a product feature.
