"""The projection — `:Entity` rebuilt deterministically from `:Observation`.

Mechanism in `docs/projection-pipeline.md` §2. Two halves live here and the
split is load-bearing:

- **`merge_observations` and `affected_keys` are pure functions over dicts.**
  No session, no Cypher, no clock. Every judgment the projection makes -- who
  wins, what unions, what is a conflict and what is history, which keys get
  swept -- is decided here and is testable without a database. A bare
  `MagicMock()` Neo4j session returns a truthy result for *any* Cypher, so
  logic that lives inside a query is logic no test can actually check.
- **`rebuild` is the I/O.** It reads observations, calls the pure half, and
  writes the result.

The rebuild runs **inside the same transaction as the observation write**, and
a failure fails that commit. This is deliberately unlike the pre-redesign
temporal and supersession hooks, which caught their own exceptions and logged
a warning: a silently-skipped projection is a silently-stale query layer.
It also cannot call the embedding service (it is inside a transaction), which
is why it marks `embedding_stale` and **never nulls an embedding** -- a null
embedding is absent from `entity_embedding`, which makes the entity invisible
to `entity-resolve`'s vector leg rather than merely less accurate.
"""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from datetime import datetime, timezone

from loguru import logger

from artmind.observations import aggregate_key, entity_id, key_string, normalize_name

# `context` is unioned but capped -- it exists to give retrieval a few verbatim
# anchors, not to accumulate every passage that ever mentioned the entity.
CONTEXT_CAP = 12

# Observation properties that are machinery, not content. None of these is
# merged onto the Entity as a domain property.
_OBSERVATION_SYSTEM_KEYS = frozenset(
    {
        "id",
        "key",
        "canonical_name",
        "doc_id",
        "doc_version",
        "chunk_id",
        "_kind",
        "_valid_from",
        "_valid_to",
        "_valid_to_by",
        "_doc_valid_from",
        "_doc_valid_to",
        "_valid_time_source",
        "_valid_precision",
        "_valid_time_of_day",
        "_due",
        "_review",
        "_revised_at",
        "_retracts",
        # Record time (spec 2026-11-15 §6.1): when the graph held the observation, never content.
        "_recorded_at",
        "_revived_at",
        "_retired_at",
        "_retired_by",
        "_record_time_approx",
        # Merged onto the Entity by its own policy (stated > interpreted > inferred).
        "_derivation",
        # Parts (spec 2026-12-10 §6.5, §7.3): the key is the Entity's `key`, the member marker stays on
        # the observation; the part's place in the body is copied from the winner (`_PART_PLACE_KEYS`).
        "_key_identity",
        "_key_source",
        "_member_of",
        "_part_kind",
        "_part_number",
        "_part_path",
        "_span_start",
        "_span_end",
        # Clause citations (spec 2026-12-10 §8.3): `"<rel_type> <identity>"` strings, resolved to edges at rebuild.
        "_cites",
    }
)
# A part's place in the body, carried onto its Entity from the winning observation (text is read by span).
_PART_PLACE_KEYS = ("_part_kind", "_part_number", "_part_path", "_span_start", "_span_end")
# Merged by their own named policy rather than by shape.
_SPECIAL_KEYS = frozenset({"name", "entity_class", "_domain", "type", "description", "context", "aliases"})


def _record_now() -> str:
    """Record time is UTC (spec 2026-11-15 §6.1)."""
    return datetime.now(timezone.utc).isoformat()


# ── ordering ─────────────────────────────────────────────────────────────────


def _fact_date(observation: dict) -> str:
    """The observation's own `_valid_from`, or "" when it is only the document's
    default date (precision `none`): an ingestion day must never beat a real date
    (plan question 10)."""
    if observation.get("_valid_precision") == "none":
        return ""
    return observation.get("_valid_from") or ""


def _winner_sort_key(observation: dict, kind: str = "occurrent") -> tuple:
    """Order observations so the last one is the winner (spec 2026-11-15 §6.2).

    **Recurrent** classes: the latest *fact* wins, then the latest document --
    `(_valid_from, _doc_valid_from, doc_version, id)`, a `_valid_from` with
    precision `none` counting as empty. A later rate stated in an older document
    is the rate in force; choosing on the document date alone showed the fact's
    date beside an older fact's value.

    **Occurrent** classes keep the document order, `(_doc_valid_from,
    doc_version, id)`: a completed event's attributes do not drift, so a
    disagreement is a conflict and the latest document answers meanwhile.

    The winner is NOT the highest `doc_version`: in a healthy vault every
    document sits at version 1, so it supplies no ordering. `doc_version` and
    `id` are tiebreakers only, `id` purely so the order is total and therefore
    reproducible.
    """
    tail = (
        observation.get("_doc_valid_from") or "",
        observation.get("doc_version") or 0,
        observation.get("id") or "",
    )
    if kind == "recurrent":
        return (_fact_date(observation), *tail)
    return tail


def _winner(observations: list[dict], kind: str = "occurrent") -> dict:
    return max(observations, key=lambda o: _winner_sort_key(o, kind))


def _merge_kind(observations: list[dict]) -> str:
    """The class's kind, read independently of the winner (which depends on it):
    the `_kind` of the latest document's observation, so the choice is total."""
    latest = max(observations, key=_winner_sort_key)
    return latest.get("_kind") or "occurrent"


# ── merge by shape ───────────────────────────────────────────────────────────


def _is_list(value) -> bool:
    return isinstance(value, (list, tuple, set))


def _text_key(value) -> str:
    """The comparison form of an alias: case-folded, whitespace runs collapsed. Nothing else is
    folded (no dashes, punctuation or measurement tails), so a wording that says more survives."""
    return " ".join(str(value).casefold().split())


def _dedupe_text_variants(aliases: list, *, exclude) -> list:
    """`aliases` in order, minus any that differs from `exclude` or from an earlier one only in
    case or spacing. A non-text item (a coerced mixed-type union) compares as its text."""
    seen = {_text_key(exclude)}
    out: list = []
    for item in aliases:
        key = _text_key(item)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _union(values: list) -> list:
    """Order-preserving union, first-seen order — stable across rebuilds
    because the observations feeding it are sorted.

    Neo4j arrays must be homogeneously typed. Each individual observation's
    own value already passed `flatten_domain_props`, so a single observation
    never contributes a mixed bag — but two *different* observations can
    disagree on **type**, not just value, for the same property (one chunk
    extracts `training_required: true`, another extracts a descriptive
    string for the same key) — the same unformatted-hint failure mode the
    scorecard's property-hint watch list already names, just surfacing here
    as a hard write failure instead of a reviewable conflict, since a list
    property never reaches the conflict path (`rebuild_key`'s "lists never
    conflict" branch, above). Found live during the Phase 8 cutover: a real
    `banking.policy` union of `str`/`bool` crashed the whole rebuild
    transaction with `Neo.ClientError.Statement.TypeError`. Coerce to a
    single storable type rather than crash or silently drop a value — every
    distinct extraction survives, just as text.
    """
    out: list = []
    for value in values:
        for item in (value if _is_list(value) else [value]):
            if item not in (None, "") and item not in out:
                out.append(item)
    types = {type(item) for item in out}
    if len(types) > 1:
        logger.warning(
            "Projection: union produced mixed types {} ({!r}) — coercing to string "
            "for storage; likely an unformatted property hint",
            sorted(t.__name__ for t in types), out,
        )
        seen: set = set()
        stringified: list = []
        for item in out:
            s = str(item)
            if s not in seen:
                seen.add(s)
                stringified.append(s)
        out = stringified
    return out


def _choose_name(observations: list[dict]) -> str:
    """`name` = the longest `canonical_name`, tie-broken by frequency.

    Built from `canonical_name`, never from the verbatim `name`: raw wordings
    are preserved on the observations and unioned into `aliases`, so the
    Entity's display name is the reconciled one. Taking the longest raw name
    instead would surface exactly the measurement-laden strings the key
    function exists to strip.
    """
    names = [o.get("canonical_name") or "" for o in observations if o.get("canonical_name")]
    if not names:
        return ""
    frequency = Counter(names)
    return max(set(names), key=lambda n: (len(n), frequency[n], n))


def _conflicting_values(observations_by_valid_from: dict[str, list], prop_key: str) -> bool:
    """True when any single valid-time instant carries more than one distinct
    value -- the definition of a conflict, as opposed to history."""
    for observations in observations_by_valid_from.values():
        distinct = {_hashable(o[prop_key]) for o in observations}
        if len(distinct) > 1:
            return True
    return False


def _hashable(value):
    """Comparable form for a distinctness/variation check -- type-blind.

    A value extracted as `2` (int) in one observation and `"2"` (str) in
    another is not a genuine disagreement: `_write_conflicts()` stringifies
    every value before it ever reaches Neo4j (see below), so two values that
    render identically post-stringification must already compare equal here
    too, or a meaningless conflict gets raised over a distinction that
    disappears the moment it's stored. Coerce scalars to the same stringified
    form used at write time -- the same "coerce before comparing" policy
    `_union()` already applies to list-shaped properties, just for scalars.
    Found live: `METRIC_TARGET.value` flagged with `values=['2', '2']`. See
    neurongraph/artmind9#13.
    """
    return tuple(value) if _is_list(value) else str(value)


# Aliases that go into the name vector: short ones only. A long raw variant
# ("SmartSaver Account Tier 2 Rate - 4.70% AER (...)") would pull the vector
# off the name, so it stays in `aliases` and the fulltext index only.
NAME_EMBED_MAX_ALIASES = 8
NAME_EMBED_MAX_ALIAS_CHARS = 60


def name_embedding_text(name: str, aliases=None) -> str:
    """Text embedded as an entity's `name_embedding`: its name, then up to
    `NAME_EMBED_MAX_ALIASES` aliases of at most `NAME_EMBED_MAX_ALIAS_CHARS`
    characters, in stored order, `; `-joined. Pure."""
    name = str(name or "").strip()
    seen = {name.casefold()}
    short: list[str] = []
    for alias in aliases or ():
        text = str(alias or "").strip()
        if not text or len(text) > NAME_EMBED_MAX_ALIAS_CHARS or text.casefold() in seen:
            continue
        seen.add(text.casefold())
        short.append(text)
        if len(short) == NAME_EMBED_MAX_ALIASES:
            break
    return "; ".join([name, *short]) if short else name


def name_source(name: str, aliases=None) -> str:
    """`_name_src`: a short hash of `name_embedding_text(name, aliases)`."""
    return hashlib.sha256(name_embedding_text(name, aliases).encode("utf-8")).hexdigest()[:16]


def merge_observations(
    observations: list[dict],
    *,
    synthesis: dict | None = None,
    override_key: tuple[str, str, str] | None = None,
) -> dict:
    """Merge one aggregate key's `latest` observations into an Entity. Pure.

    `override_key`, when given, is used as the Entity's identity instead of
    recomputing `aggregate_key` from the merged set's own chosen `name`. Only
    a same-as **merge unit** needs this: its unioned observations span more
    than one raw key by definition, so the longest-name choice among them can
    legitimately differ from the group's curated canonical -- and the
    canonical, being a human's assertion, must win over whatever the naming
    heuristic would have picked on its own. For an ordinary single-key merge
    the two always agree (every observation in the set already shares the
    same stored `key`), so passing it is harmless there too.

    Returns `{"props": {...}, "temporal_props": [...], "conflicts": [...]}`.

    Property merge is **by shape**, and there is no string concatenation
    anywhere -- the accretive `"A | B"` merge is what produced 512
    self-repeating descriptions:

    | shape                    | policy                                  |
    |--------------------------|-----------------------------------------|
    | scalar domain property   | winner (`_winner_sort_key` by kind)     |
    | `type`                   | winner                                  |
    | list domain property     | union                                   |
    | `context`                | union, capped                           |
    | `aliases`                | union of raw names + declared aliases   |
    | `name`                   | longest `canonical_name`, then frequency|
    | `description`            | synthesis when current, else winner's   |

    A scalar is never unioned: `rate_value: [3.75, 4.60, 4.50]` cannot answer
    "what is the rate?". The winner answers it, `_temporal_props` declares that
    it varies, and the observations hold the history.

    **Temporal variation and conflict are independent**, not alternatives. A
    recurrent property that takes different values at different instants goes
    into `_temporal_props`; a property with two values at the *same* instant
    raises a `:Conflict`. With three or more observations both can be true at
    once, and both are recorded.
    """
    if not observations:
        raise ValueError("merge_observations called with no observations")

    kind = _merge_kind(observations)
    ordered = sorted(observations, key=lambda o: _winner_sort_key(o, kind))
    winner = ordered[-1]
    entity_class = winner.get("entity_class") or ""
    domain = winner.get("_domain") or ""
    name = _choose_name(ordered)
    key = override_key if override_key is not None else aggregate_key(name, entity_class, domain)

    props: dict = {
        "_id": entity_id(key),
        "name": name,
        "key": key_string(key),
        "entity_class": entity_class,
        "_domain": domain,
        "_kind": kind,
    }

    # ── description: synthesis when its contributing set is still current ──
    observation_ids = sorted(o.get("id") or "" for o in ordered)
    set_hash = hashlib.sha256("|".join(observation_ids).encode("utf-8")).hexdigest()
    props["_observation_set_hash"] = set_hash
    props["_observation_count"] = len(ordered)

    description, description_source, description_stale = _resolve_description(
        winner, observation_ids, set_hash, synthesis
    )
    if description:
        props["description"] = description
    props["_description_source"] = description_source
    if description_stale:
        props["_description_stale"] = True

    # ── named policies ──
    if winner.get("type"):
        props["type"] = winner["type"]

    context = _union([o.get("context") for o in ordered if o.get("context")])
    if context:
        props["context"] = context[:CONTEXT_CAP]

    aliases = _union(
        [o.get("name") for o in ordered if o.get("name")]
        + [o.get("aliases") for o in ordered if o.get("aliases")]
    )
    # Excluded by EXACT match on the text, not by normalized key. A raw name
    # that merely shares the key -- "SmartSaver Account Tier 2 Rate - 4.70% AER
    # (£10,001-£50,000), effective 2026-01-15" -- is still a distinct thing a
    # document actually said, and dropping it would discard the most
    # informative wording in the set. Only the chosen name, however it is cased
    # or spaced, is redundant; and of two aliases that differ only in case or
    # spacing ("Dad" / "dad") the first one seen stays. Every lookup lowercases
    # both sides, so the second would add nothing but a slot in the three
    # aliases a prompt shows.
    aliases = _dedupe_text_variants(aliases, exclude=name)
    if aliases:
        props["aliases"] = aliases
    # Which name text the name vector should hold; the embed sweep re-embeds
    # `name_embedding` when this differs from the one it embedded.
    props["_name_src"] = name_source(name, aliases)

    # ── domain properties, by shape ──
    domain_keys: list[str] = []
    for observation in ordered:
        for prop_key in observation:
            if prop_key in _OBSERVATION_SYSTEM_KEYS or prop_key in _SPECIAL_KEYS:
                continue
            if prop_key not in domain_keys:
                domain_keys.append(prop_key)

    temporal_props: list[str] = []
    conflicts: list[dict] = []

    for prop_key in domain_keys:
        contributing = [o for o in ordered if o.get(prop_key) not in (None, "", [])]
        if not contributing:
            continue
        values = [o[prop_key] for o in contributing]

        # Shape decides the policy. If ANY observation asserts a list, the
        # property is a list property and unions. A set cannot disagree with a
        # set, so lists never conflict.
        if any(_is_list(v) for v in values):
            merged = _union(values)
            if merged:
                props[prop_key] = merged
            continue

        distinct = {_hashable(v) for v in values}
        if len(distinct) > 1:
            by_valid_from: dict[str, list] = defaultdict(list)
            for observation in contributing:
                # A default (precision `none`) date is not an instant: such
                # observations share the undated bucket (spec §2, question 10).
                by_valid_from[_fact_date(observation)].append(observation)

            # Temporal variation and conflict are INDEPENDENT facts, and with
            # three or more observations a property can be both. `rate_value`
            # across Jan(4.70, 5.25) / Feb(4.60) / Mar(4.50) genuinely varies
            # over time AND is disputed within January. Recording only the
            # conflict would answer "does this rate change over time?" with no.
            #
            # An earlier version made them mutually exclusive, and a single
            # bad extraction inside one document was enough to erase
            # `rate_value` from `_temporal_props` entirely.
            same_instant_disagreement = _conflicting_values(by_valid_from, prop_key)
            # Variation is measured over each instant's WINNER, not over its
            # full set of values. Comparing sets lets one bad extraction
            # manufacture history: January reading a boundary as both 10001 and
            # 10000 made `balance_min` differ from February's {10001} and land
            # in `_temporal_props`, when the range never actually changed. The
            # value AT an instant is the winner among that instant's
            # observations -- the same rule the Entity uses to answer "what is
            # it now" -- so that is what "did it change?" must compare.
            varies_across_instants = (
                len({
                    _hashable(_winner(obs_at_instant, kind)[prop_key])
                    for obs_at_instant in by_valid_from.values()
                }) > 1
            )

            if kind == "recurrent" and varies_across_instants:
                # The thing changed. That is history, not a defect.
                temporal_props.append(prop_key)

            # occurrent (a completed event's attributes do not drift), or two
            # sources disagreeing at the same instant.
            if kind != "recurrent" or same_instant_disagreement:
                conflicts.append(
                    {
                        "property": prop_key,
                        "kind": kind,
                        "values": [
                            {
                                "value": o[prop_key],
                                "observation_id": o.get("id"),
                                "doc_id": o.get("doc_id"),
                                "valid_from": o.get("_valid_from"),
                            }
                            for o in contributing
                        ],
                    }
                )

        # The winner answers the question either way -- including under a
        # conflict, where a resolvable answer beats no answer and the
        # :Conflict node carries the disagreement.
        winning = next(
            (o[prop_key] for o in reversed(ordered) if o.get(prop_key) not in (None, "", [])),
            None,
        )
        if winning not in (None, "", []):
            props[prop_key] = winning

    if temporal_props:
        props["_temporal_props"] = sorted(temporal_props)

    # ── derivation (linking occasions only): as on RELATES_TO. An entity none
    # of whose observations carry one gets no key, so the write's stale-key
    # REMOVE clears values left by an earlier linking-mode rebuild.
    derivations = [o.get("_derivation") for o in ordered if o.get("_derivation")]
    if derivations:
        props["_derivation"] = (
            "stated" if "stated" in derivations
            else "interpreted" if "interpreted" in derivations
            else "inferred"
        )
        props["stated_count"] = derivations.count("stated")
        props["inferred_count"] = derivations.count("inferred")

    # ── valid time: the window of the fact currently in force ──
    if winner.get("_valid_from"):
        props["_valid_from"] = winner["_valid_from"]
    if winner.get("_valid_to"):
        props["_valid_to"] = winner["_valid_to"]
    if winner.get("_valid_time_source"):
        props["_valid_time_source"] = winner["_valid_time_source"]
    for field in ("_valid_precision", "_valid_time_of_day"):
        if winner.get(field):
            props[field] = winner[field]
    for field in _PART_PLACE_KEYS:
        if winner.get(field) not in (None, ""):
            props[field] = winner[field]

    return {
        "props": props,
        "temporal_props": sorted(temporal_props),
        "conflicts": conflicts,
        "observation_ids": observation_ids,
    }


def _resolve_description(
    winner: dict, observation_ids: list[str], set_hash: str, synthesis: dict | None
) -> tuple[str, str, bool]:
    """Pick the Entity's description, and say where it came from.

    A synthesis is a rewrite of the entity's description drawn from *all* its
    observations (Phase 6's `projection synthesize`). It survives a rebuild in
    a sibling node, so the rebuild has to decide whether it is still honest:

    - contributing set unchanged -> use it
    - set **grew** -> keep it (it is still true, just incomplete) and flag
      `_description_stale` so the next synthesize picks it up
    - set **shrank** -> discard it. Observations were retired, so the synthesis
      may assert content the corpus no longer stands behind, and asserting
      retracted content is worse than a plainer description.
    """
    fallback = winner.get("description") or ""
    if not synthesis or not synthesis.get("text"):
        return fallback, "observation", False

    if synthesis.get("observation_set_hash") == set_hash:
        return synthesis["text"], "synthesis", False

    previous = set(synthesis.get("observation_ids") or [])
    current = set(observation_ids)
    if previous and previous < current:
        return synthesis["text"], "synthesis", True
    if previous and not previous <= current:
        return fallback, "observation", False
    # No recorded id set to compare against — treat as stale rather than trust it.
    return synthesis["text"], "synthesis", True


# ── affected keys ────────────────────────────────────────────────────────────


def affected_keys(
    *,
    incoming: list[tuple[str, str, str]] | None = None,
    prior: list[tuple[str, str, str]] | None = None,
    retired: list[tuple[str, str, str]] | None = None,
    same_as_groups: list[list[tuple[str, str, str]]] | None = None,
) -> set[tuple[str, str, str]]:
    """The union of four sets. Miss any one and orphans return.

    1. keys from the **incoming** observations
    2. keys from the **prior version's** observations -- an entity renamed
       between versions leaves its old key behind, and skipping this set
       rebuilds the very orphan bug the redesign removes
    3. keys in any **same-as group** touching either set -- merging or
       unmerging changes an aggregate the incoming document never mentioned
    4. for a retire: keys from the **retired document's** observations

    Every key in the result is then rebuilt, and any key with zero `latest`
    observations has its `:Entity` deleted. That one rule replaces
    `_retire_orphaned_entities`, the `size(docIds) = 1` heuristic and the
    scoped entity GC -- all three of which failed silently, leaving 235 live
    entities sourced only by superseded documents.
    """
    keys: set[tuple[str, str, str]] = set()
    keys.update(incoming or [])
    keys.update(prior or [])
    keys.update(retired or [])

    if same_as_groups:
        for group in same_as_groups:
            members = set(group)
            if members & keys:
                keys.update(members)
    return keys


# ── the I/O half ─────────────────────────────────────────────────────────────

import re  # noqa: E402  (kept beside the I/O half it serves)

# Entity properties the rebuild must never clear. Everything else on an
# `:Entity` is projection-owned and is recomputed from observations on every
# rebuild, so a property no longer asserted by any observation disappears
# rather than lingering.
# `_recorded_at` is set once, when the entity is first created (spec 2026-11-15 §6.1).
_PRESERVED_ENTITY_KEYS = (
    "embedding", "embedding_stale", "_embed_key", "name_embedding", "_name_embed_key", "_recorded_at",
)


def _sanitize_label(value: str) -> str:
    """Mirror of `ingest._sanitize_label` — the class label shape the rest of
    the query layer already matches on. Duplicated rather than imported
    because `ingest` imports this module."""
    return re.sub(r"[^A-Za-z0-9_]", "_", (value or "").strip()).upper() or "UNKNOWN"


def read_latest_observations(tx, key: str) -> list[dict]:
    """Every `latest` observation for one aggregate key.

    `:Observation` is the label a node carries only while latest — a demoted
    one is relabelled to `:ObservationHistory` (see `ingest._retract_prior_version`
    / `lifecycle._transition`), so the label alone is the filter now; there is
    no `_status` property left to check.
    """
    rows = tx.run(
        "MATCH (o:Observation {key: $key}) RETURN properties(o) AS p",
        key=key,
    ).data()
    return [row["p"] for row in rows]


def _read_observations_for_keys(tx, keys: set[tuple[str, str, str]]) -> dict[str, list[dict]]:
    """Batch-read every `latest` observation for a whole set of aggregate
    keys in one round-trip, keyed by `key_string`. The batched sibling of
    `read_latest_observations`, used only by `rebuild`'s multi-key path --
    `read_latest_observations` itself stays a single-key function for
    `synthesize.py`'s own per-entity call, which gets no benefit from
    batching a single key.
    """
    if not keys:
        return {}
    key_strings = [key_string(k) for k in keys]
    rows = tx.run(
        "UNWIND $keys AS key MATCH (o:Observation {key: key}) RETURN key, properties(o) AS p",
        keys=key_strings,
    ).data()
    by_key: dict[str, list[dict]] = {k: [] for k in key_strings}
    for row in rows:
        by_key[row["key"]].append(row["p"])
    return by_key


def _entity_ids_that_exist(tx, ids: list[str]) -> set[str]:
    """Which of `ids` currently have an `:Entity` node -- batched sibling of
    `rebuild_key`'s single-id existence check, used to decide `deleted` vs
    `absent` for every zero-observation key in one round-trip instead of one
    per key."""
    if not ids:
        return set()
    rows = tx.run(
        "UNWIND $ids AS id MATCH (e:Entity {_id: id}) RETURN id", ids=ids
    ).data()
    return {row["id"] for row in rows}


def _parse_key(key_string_value: str | None) -> tuple[str, str, str] | None:
    """`"name|class|domain"` back to the aggregate-key tuple, or `None` if it
    isn't shaped that way. Defensive: a key is always written by
    `observations.key_string`, but a stray/corrupt value should be skipped
    rather than raise mid-rebuild."""
    parts = (key_string_value or "").split("|")
    return tuple(parts) if len(parts) == 3 else None  # type: ignore[return-value]


def _delete_entity(tx, eid: str) -> None:
    """The zero-observations GC rule.

    Any key in the affected set with no `latest` observations left has its
    `:Entity` deleted outright. This single rule replaces
    `_retire_orphaned_entities`, the `size(docIds) = 1` heuristic and the
    scoped entity GC — three mechanisms that between them left 235 entities
    live whose only source was a superseded document.

    `DETACH DELETE` removes every relationship touching the node, `RELATES_TO`
    included — nothing has to separately know an aggregate edge existed.
    """
    tx.run(
        """
        MATCH (e:Entity {_id: $id})
        OPTIONAL MATCH (c:Conflict {_source: 'projection'})-[:CONFLICT_OF]->(e)
        DETACH DELETE c, e
        """,
        id=eid,
    )


def _delete_entities_batch(tx, ids: list[str]) -> None:
    """Batched sibling of `_delete_entity` -- one DETACH DELETE covering
    every id in `ids`, whether it's a same-as-folded key or a key with zero
    remaining observations."""
    if not ids:
        return
    tx.run(
        """
        UNWIND $ids AS id
        MATCH (e:Entity {_id: id})
        OPTIONAL MATCH (c:Conflict {_source: 'projection'})-[:CONFLICT_OF]->(e)
        DETACH DELETE c, e
        """,
        ids=ids,
    )


def _clear_same_as_batch(tx, ids: list[str]) -> None:
    """Batched sibling of `rebuild`'s old per-key SAME_AS-clear loop."""
    if not ids:
        return
    tx.run(
        "UNWIND $ids AS id MATCH (e:Entity {_id: id}) OPTIONAL MATCH (e)-[r:SAME_AS]-(:Entity) DELETE r",
        ids=ids,
    )


def _merge_entities_batch(tx, rows: list[dict], recorded_at: str | None = None) -> None:
    """Batched sibling of `rebuild_key`'s Entity MERGE/label/property-sweep
    Cypher. One statement covering every entity in `rows`, each carrying its
    own `label` -- Neo4j 5.24+'s dynamic-label syntax accepts a per-row
    expression under UNWIND (confirmed live before writing this), not just a
    single top-level parameter.

    `rows`: `[{"id": eid, "label": str, "keep": [str, ...], "props": dict,
    "description": str | None}, ...]`. A new entity gets `_recorded_at`
    (UTC); a rebuilt one keeps its first.
    """
    if not rows:
        return
    recorded_at = recorded_at or _record_now()
    tx.run(
        """
        CYPHER 25
        UNWIND $rows AS row
        MERGE (e:Entity {_id: row.id})
        ON CREATE SET e.embedding_stale = true, e._recorded_at = $recorded_at
        WITH e, row, e.description AS prior_description
        SET e:$(row.label)
        WITH e AS node, row, prior_description
        FOREACH (staleKey IN [k IN keys(node) WHERE NOT k IN row.keep] | REMOVE node[staleKey])
        SET node += row.props
        SET node.embedding_stale = CASE
              WHEN node.embedding IS NULL THEN true
              WHEN prior_description IS NULL AND row.description IS NULL THEN coalesce(node.embedding_stale, false)
              WHEN prior_description IS NULL OR prior_description <> row.description THEN true
              ELSE coalesce(node.embedding_stale, false)
            END
        """,
        rows=rows, recorded_at=recorded_at,
    )


def _rewire_aggregates_batch(tx, rows: list[dict]) -> None:
    """Batched sibling of `rebuild_key`'s AGGREGATES-rewire Cypher.

    `rows`: `[{"id": eid, "observation_ids": [str, ...]}, ...]`.
    """
    if not rows:
        return
    tx.run(
        """
        UNWIND $rows AS row
        MATCH (e:Entity {_id: row.id})
        OPTIONAL MATCH (e)-[r:AGGREGATES]->(:Observation)
        DELETE r
        WITH DISTINCT e, row
        UNWIND row.observation_ids AS oid
        MATCH (o:Observation {id: oid})
        MERGE (e)-[:AGGREGATES]->(o)
        """,
        rows=rows,
    )


def _write_conflicts(tx, eid: str, conflicts: list[dict], domain: str) -> int:
    """Replace this entity's projection conflicts.

    Scoped by `_source: 'projection'` so the pairwise adjudicator's own
    `:Conflict` nodes (`artmind.conflicts`) are untouched — they are authored
    by a different mechanism with a different id scheme and survive until
    Phase 6 retires them.
    """
    tx.run(
        """
        MATCH (c:Conflict {_source: 'projection'})-[:CONFLICT_OF]->(:Entity {_id: $id})
        DETACH DELETE c
        """,
        id=eid,
    )
    for conflict in conflicts:
        conflict_id = hashlib.sha256(f"{eid}|{conflict['property']}".encode("utf-8")).hexdigest()
        tx.run(
            """
            MATCH (e:Entity {_id: $entity_id})
            MERGE (c:Conflict {id: $id})
            SET c._source = 'projection',
                c.property = $property,
                c.entity_id = $entity_id,
                c._domain = $domain,
                c.kind = $kind,
                c.status = 'open',
                c.values = $values,
                c.detected_by = 'projection_rebuild'
            MERGE (c)-[:CONFLICT_OF]->(e)
            WITH c
            UNWIND $observation_ids AS oid
            MATCH (o:Observation {id: oid})
            MERGE (c)-[:EVIDENCE]->(o)
            """,
            id=conflict_id,
            entity_id=eid,
            property=conflict["property"],
            domain=domain,
            kind=conflict["kind"],
            # Values are rendered as strings: a conflict spans heterogeneous
            # types by definition, and Neo4j list properties must be uniform.
            values=[str(v["value"]) for v in conflict["values"]],
            observation_ids=[v["observation_id"] for v in conflict["values"] if v.get("observation_id")],
        )
    return len(conflicts)


def _write_conflicts_batch(tx, clear_ids: list[str], conflict_rows: list[dict]) -> None:
    """Batched sibling of `_write_conflicts`. `clear_ids` is every entity id
    being rebuilt this pass -- conflicts are always cleared before
    (re)writing, matching the per-key function's own clear-then-write order,
    whether or not that entity ends up with any conflicts this time.

    `conflict_rows`: one row per (entity, conflicting property) pair --
    `[{"id": conflict_id, "entity_id": eid, "property": str, "domain": str,
    "kind": str, "values": [str, ...], "observation_ids": [str, ...]}, ...]`.
    """
    if clear_ids:
        tx.run(
            """
            UNWIND $ids AS id
            MATCH (c:Conflict {_source: 'projection'})-[:CONFLICT_OF]->(:Entity {_id: id})
            DETACH DELETE c
            """,
            ids=clear_ids,
        )
    if not conflict_rows:
        return
    tx.run(
        """
        UNWIND $rows AS row
        MATCH (e:Entity {_id: row.entity_id})
        MERGE (c:Conflict {id: row.id})
        SET c._source = 'projection',
            c.property = row.property,
            c.entity_id = row.entity_id,
            c._domain = row.domain,
            c.kind = row.kind,
            c.status = 'open',
            c.values = row.values,
            c.detected_by = 'projection_rebuild'
        MERGE (c)-[:CONFLICT_OF]->(e)
        WITH c, row
        UNWIND row.observation_ids AS oid
        MATCH (o:Observation {id: oid})
        MERGE (c)-[:EVIDENCE]->(o)
        """,
        rows=conflict_rows,
    )


def _relation_groups(tx, keys: list[tuple[str, str, str]]) -> tuple[list[dict], list[dict]]:
    """Every raw `ASSERTS_RELATION` edge touching any of these aggregate keys'
    `latest` observations, as two separate directional result sets.

    `keys` is a list rather than one key so a same-as **merge unit** can union
    the raw edges of every member it folds in — a relationship one document
    asserted under an alias's key must still reach the canonical entity.
    Ordinarily this is a list of one.

    Two passes rather than one bidirectional query, so an outgoing group and
    an incoming group never cross-multiply against each other in one result
    set. Both `MATCH` patterns require the **`:Observation`** label on both
    ends — an endpoint relabelled to `:ObservationHistory` (its document was
    retired, or superseded) simply stops matching, so a relationship whose
    other side has gone to history drops out of the aggregate on the next
    rebuild with no predicate anywhere having to know that happened.
    """
    outgoing: list[dict] = []
    incoming: list[dict] = []
    for key in keys:
        outgoing += tx.run(
            """
            MATCH (o:Observation {key: $key})-[r:ASSERTS_RELATION]->(t:Observation)
            RETURN r.rel_type AS rel_type, t.key AS other_key,
                   r.doc_id AS doc_id, r.chunk_id AS chunk_id,
                   r.role AS role, r._derivation AS derivation
            """,
            key=key_string(key),
        ).data()
        incoming += tx.run(
            """
            MATCH (s:Observation)-[r:ASSERTS_RELATION]->(o:Observation {key: $key})
            RETURN r.rel_type AS rel_type, s.key AS other_key,
                   r.doc_id AS doc_id, r.chunk_id AS chunk_id,
                   r.role AS role, r._derivation AS derivation
            """,
            key=key_string(key),
        ).data()
    return outgoing, incoming


def _group_relations(rows: list[dict]) -> dict[tuple[str, str], dict]:
    """Group raw `ASSERTS_RELATION` rows by `(rel_type, other_key)`, deduping
    and aggregating provenance. Pure — the I/O half (`_relation_groups` for a
    single entity, `_relation_groups_batch` for a whole rebuild pass)
    supplies the rows.

    Also merges what the linking extraction put on each edge: `role` (the
    most common declared role, ties by name; None when no edge has one) and
    `_derivation` (`stated` if any edge is stated, else `interpreted` if any,
    else `inferred`; None when none carries one, i.e. open-mode edges) with
    `stated_count` / `inferred_count`. `interpreted_count` only decides the
    merged value and is not returned, so it never reaches the graph;
    `stated_count + inferred_count` therefore excludes interpreted and
    open-mode observations and can be below `observation_count`.
    """
    groups: dict[tuple[str, str], dict] = {}
    for row in rows:
        other_key, rel_type = row.get("other_key"), row.get("rel_type")
        if not other_key or not rel_type:
            continue
        g = groups.setdefault((rel_type, other_key), {
            "chunk_ids": [], "doc_ids": [], "observation_count": 0,
            "stated_count": 0, "inferred_count": 0, "interpreted_count": 0, "_roles": {},
        })
        g["observation_count"] += 1
        if row.get("role"):
            g["_roles"][row["role"]] = g["_roles"].get(row["role"], 0) + 1
        d = row.get("derivation")
        if d in ("stated", "inferred", "interpreted"):
            g[f"{d}_count"] += 1
        if row.get("chunk_id") and row["chunk_id"] not in g["chunk_ids"]:
            g["chunk_ids"].append(row["chunk_id"])
        if row.get("doc_id") and row["doc_id"] not in g["doc_ids"]:
            g["doc_ids"].append(row["doc_id"])
    for g in groups.values():
        roles = g.pop("_roles")
        g["role"] = min(roles, key=lambda r: (-roles[r], r)) if roles else None
        g["_derivation"] = ("stated" if g["stated_count"] else "interpreted" if g["interpreted_count"]
                            else "inferred" if g["inferred_count"] else None)
        del g["interpreted_count"]
    return groups


def _edge_agg(agg: dict) -> dict:
    """A group as written to `RELATES_TO`: an edge no linking extraction touched
    (no derivation: open mode) gets null counts too, so SET writes none of
    `role` / `_derivation` / `stated_count` / `inferred_count`."""
    if agg.get("_derivation"):
        return agg
    return {**agg, "role": None, "stated_count": None, "inferred_count": None}


def _relation_groups_batch(tx, keys: list[tuple[str, str, str]]) -> tuple[list[dict], list[dict]]:
    """Every raw `ASSERTS_RELATION` edge touching any of `keys`' `latest`
    observations, across the WHOLE batch in two round-trips total (one
    outgoing, one incoming) -- the batched sibling of `_relation_groups`,
    which scoped to one entity's own `member_keys` per call. Each row is
    tagged with the raw key it came from (`src_key`/`tgt_key`) so the caller
    can regroup rows back per-entity in Python -- the same grouping
    `_relation_groups` used to hand back pre-scoped for a single entity.
    """
    if not keys:
        return [], []
    key_strings = [key_string(k) for k in keys]
    outgoing = tx.run(
        """
        UNWIND $keys AS key
        MATCH (o:Observation {key: key})-[r:ASSERTS_RELATION]->(t:Observation)
        RETURN key AS src_key, r.rel_type AS rel_type, t.key AS other_key,
               r.doc_id AS doc_id, r.chunk_id AS chunk_id,
               r.role AS role, r._derivation AS derivation
        """,
        keys=key_strings,
    ).data()
    incoming = tx.run(
        """
        UNWIND $keys AS key
        MATCH (s:Observation)-[r:ASSERTS_RELATION]->(o:Observation {key: key})
        RETURN key AS tgt_key, r.rel_type AS rel_type, s.key AS other_key,
               r.doc_id AS doc_id, r.chunk_id AS chunk_id,
               r.role AS role, r._derivation AS derivation
        """,
        keys=key_strings,
    ).data()
    return outgoing, incoming


def _delete_relates_to_batch(tx, ids: list[str]) -> None:
    """Delete every `RELATES_TO` edge touching any entity in `ids`, both
    directions -- the batched sibling of `_sync_relates_to`'s own two
    delete statements, run once up front for the whole pass so
    `_write_relates_to_batch` always writes onto a clean slate."""
    if not ids:
        return
    tx.run("UNWIND $ids AS id MATCH (e:Entity {_id: id})-[r:RELATES_TO]->(:Entity) DELETE r", ids=ids)
    tx.run("UNWIND $ids AS id MATCH (:Entity)-[r:RELATES_TO]->(e:Entity {_id: id}) DELETE r", ids=ids)


def _write_relates_to_batch(tx, rows: list[dict]) -> None:
    """Batched sibling of `_sync_relates_to`'s per-edge write. `rows`: one
    per resolved RELATES_TO edge across the whole batch --
    `[{"src": eid, "tgt": eid, "rel_type": str, "observation_count": int,
    "chunk_ids": [...], "doc_ids": [...], "role": str|None, "_derivation": str|None,
    "stated_count": int, "inferred_count": int}, ...]`. A null `role` /
    `_derivation` (an open-mode edge) makes SET drop the property.
    """
    if not rows:
        return
    tx.run(
        """
        UNWIND $rows AS row
        MATCH (e:Entity {_id: row.src})
        MATCH (t:Entity {_id: row.tgt})
        MERGE (e)-[r:RELATES_TO {rel_type: row.rel_type}]->(t)
        SET r.observation_count = row.observation_count, r.chunk_ids = row.chunk_ids, r.doc_ids = row.doc_ids,
            r.role = row.role, r._derivation = row._derivation,
            r.stated_count = row.stated_count, r.inferred_count = row.inferred_count
        """,
        rows=rows,
    )


def _domain_root(domain: str | None) -> str:
    return (domain or "").split(".")[0]


def _write_citation_edges(tx, domains: set[str], rebuilt_ids: set[str], unit_of: dict,
                          skip: set[tuple[str, str, str]] = frozenset()) -> int:
    """Clause citations (spec 2026-12-10 §8.3) as `RELATES_TO {rel_type: AMENDS|REFERS_TO}` edges from the
    citing part's Entity to the cited part's.

    A part observation carries `_cites`: `"<rel_type> <identity>"` strings. The cited Entity is the one in
    the same domain family whose `key` starts with `<normalised identity>|` (the key `build_observation`
    composes from `_key_identity`: `normalize_identity`, then `|class|domain`). `_delete_relates_to_batch`
    has already removed every edge touching a rebuilt entity, so writing those whose citing or cited
    Entity was rebuilt this pass is idempotent and drops a citation a new version no longer makes. One read
    of the family's citing observations, one resolving query, one write. Returns how many citations of a
    rebuilt citing entity have no cited Entity yet (it resolves at the rebuild after that document lands).

    `skip`: `(src, tgt, rel_type)` already written from declared relationships this pass; a citation
    never overwrites one. The read selects by `_domain` (indexed) before `_cites`."""
    from artmind.observations import normalize_identity

    roots = sorted({_domain_root(d) for d in domains})
    if not roots or not rebuilt_ids:
        return 0
    rows = tx.run(
        "UNWIND $roots AS root MATCH (o:Observation) "
        "WHERE (o._domain = root OR o._domain STARTS WITH root + '.') AND o._cites IS NOT NULL "
        "RETURN o.key AS key, o._cites AS cites, o._domain AS domain, o.doc_id AS doc_id, "
        "o.chunk_id AS chunk_id",
        roots=roots,
    ).data()
    wanted: list[tuple[str, str, str, str, dict]] = []  # (src eid, rel_type, prefix, root, row)
    for row in rows:
        parsed = _parse_key(row.get("key"))
        if not parsed or not isinstance(row.get("cites"), list):
            continue
        src = entity_id(unit_of.get(parsed, parsed))
        for cite in row["cites"]:
            rel_type, _, identity = str(cite).partition(" ")
            if not rel_type or not identity:
                continue
            wanted.append((src, rel_type, normalize_identity(identity) + "|", _domain_root(row.get("domain")), row))
    if not wanted:
        return 0
    probes = sorted({(prefix, root) for _, _, prefix, root, _ in wanted})
    found: dict[tuple[str, str], set[str]] = defaultdict(set)
    for hit in tx.run(
        "UNWIND $probes AS p MATCH (t:Entity) "
        "WHERE t.key STARTS WITH p.prefix AND split(coalesce(t._domain, ''), '.')[0] = p.root "
        "RETURN p.prefix AS prefix, p.root AS root, t._id AS id",
        probes=[{"prefix": p, "root": r} for p, r in probes],
    ).data():
        found[(hit["prefix"], hit["root"])].add(hit["id"])
    edges: dict[tuple[str, str, str], dict] = {}
    unresolved: set[tuple[str, str, str]] = set()
    for src, rel_type, prefix, root, row in wanted:
        targets = found.get((prefix, root), set()) - {src}
        if not targets:
            if src in rebuilt_ids:
                unresolved.add((src, rel_type, prefix))
            continue
        for tgt in targets:
            if (src not in rebuilt_ids and tgt not in rebuilt_ids) or (src, tgt, rel_type) in skip:
                continue
            edge = edges.setdefault((src, tgt, rel_type), {"observations": set(), "chunk_ids": set(), "doc_ids": set()})
            edge["observations"].add((row.get("key"), row.get("chunk_id"), row.get("doc_id")))
            if row.get("chunk_id"):
                edge["chunk_ids"].add(row["chunk_id"])
            if row.get("doc_id"):
                edge["doc_ids"].add(row["doc_id"])
    _write_relates_to_batch(tx, [
        {"src": src, "tgt": tgt, "rel_type": rel_type, "observation_count": len(e["observations"]),
         "chunk_ids": sorted(e["chunk_ids"]), "doc_ids": sorted(e["doc_ids"]), "role": None,
         "_derivation": "stated", "stated_count": len(e["observations"]), "inferred_count": 0}
        for (src, tgt, rel_type), e in sorted(edges.items())
    ])
    return len(unresolved)


def _sync_relates_to(
    tx, keys: list[tuple[str, str, str]], eid: str, unit_of: dict[tuple[str, str, str], tuple[str, str, str]]
) -> int:
    """Recompute every `RELATES_TO` edge touching this entity, from scratch,
    from the raw `ASSERTS_RELATION` observation edges — the relationship
    analogue of the property rebuild above. Deduped by `(srcKey, rel_type,
    tgtKey)`, carrying `observation_count` / `chunk_ids` / `doc_ids`.

    `keys` is every raw aggregate key feeding this entity (more than one when
    it is a same-as merge unit's canonical); `unit_of` resolves an edge's
    OTHER endpoint to the entity it actually lives under today — an endpoint
    that was itself folded into some other canonical no longer has its own
    `:Entity`, so an edge to its raw key would otherwise point at nothing.
    An edge whose resolved other end turns out to BE this same entity (two
    merged aliases that asserted a relationship to each other) is a same-as
    artifact, not a real self-relationship, and is dropped.

    Both directions are independently authoritative: an edge FROM this entity
    is fully determined by this key's own outgoing `ASSERTS_RELATION` edges,
    and an edge INTO it by its incoming ones — so each can be deleted and
    recreated here without depending on the *other* endpoint's own rebuild
    having already run. Relationship endpoints can only ever be entities
    extracted in the same document (see `ingest._write_relation_observations`),
    so both keys of any edge are always in the same affected-key set; whichever
    of the two is rebuilt **second** in this pass is the one that finds the
    other endpoint's `:Entity` already `MERGE`d and actually writes the edge —
    order-independent, since either side can be "second".
    """
    outgoing_rows, incoming_rows = _relation_groups(tx, keys)
    outgoing = _group_relations(outgoing_rows)
    incoming = _group_relations(incoming_rows)

    tx.run("MATCH (e:Entity {_id: $id})-[r:RELATES_TO]->(:Entity) DELETE r", id=eid)
    tx.run("MATCH (:Entity)-[r:RELATES_TO]->(e:Entity {_id: $id}) DELETE r", id=eid)

    written = 0
    for (rel_type, other_key), agg in outgoing.items():
        parsed = _parse_key(other_key)
        if not parsed:
            continue
        tgt = entity_id(unit_of.get(parsed, parsed))
        if tgt == eid:
            continue
        tx.run(
            """
            MATCH (e:Entity {_id: $src})
            MATCH (t:Entity {_id: $tgt})
            MERGE (e)-[r:RELATES_TO {rel_type: $rel_type}]->(t)
            SET r.observation_count = $observation_count, r.chunk_ids = $chunk_ids, r.doc_ids = $doc_ids,
                r.role = $role, r._derivation = $_derivation,
                r.stated_count = $stated_count, r.inferred_count = $inferred_count
            """,
            src=eid, tgt=tgt, rel_type=rel_type, **_edge_agg(agg),
        )
        written += 1
    for (rel_type, other_key), agg in incoming.items():
        parsed = _parse_key(other_key)
        if not parsed:
            continue
        src = entity_id(unit_of.get(parsed, parsed))
        if src == eid:
            continue
        tx.run(
            """
            MATCH (s:Entity {_id: $src})
            MATCH (e:Entity {_id: $tgt})
            MERGE (s)-[r:RELATES_TO {rel_type: $rel_type}]->(e)
            SET r.observation_count = $observation_count, r.chunk_ids = $chunk_ids, r.doc_ids = $doc_ids,
                r.role = $role, r._derivation = $_derivation,
                r.stated_count = $stated_count, r.inferred_count = $inferred_count
            """,
            src=src, tgt=eid, rel_type=rel_type, **_edge_agg(agg),
        )
        written += 1
    return written


def rebuild_key(
    tx,
    key: tuple[str, str, str],
    *,
    member_keys: list[tuple[str, str, str]] | None = None,
    unit_of: dict[tuple[str, str, str], tuple[str, str, str]] | None = None,
    synthesis: dict | None = None,
    recorded_at: str | None = None,
) -> str:
    """Rebuild one aggregate key. Returns `rebuilt`, `deleted`, or `absent`.

    `member_keys` is every raw key whose `latest` observations feed this
    entity — more than one only when `key` is a same-as merge unit's
    canonical (see `rebuild`'s group planning); otherwise just `[key]`.
    `unit_of` resolves a `RELATES_TO` edge's other endpoint the same way, for
    entities merged away by the same groups.

    `recorded_at` (UTC) stamps a newly created entity only (default: now).

    Runs inside the caller's transaction — a raise here fails the commit that
    dirtied the projection, by design.
    """
    eid = entity_id(key)
    member_keys = member_keys or [key]
    unit_of = unit_of or {}
    observations: list[dict] = []
    for member_key in member_keys:
        observations.extend(read_latest_observations(tx, key_string(member_key)))

    if not observations:
        existing = tx.run("MATCH (e:Entity {_id: $id}) RETURN count(e) AS c", id=eid).single()
        if existing and existing["c"]:
            _delete_entity(tx, eid)
            return "deleted"
        return "absent"

    merged = merge_observations(observations, synthesis=synthesis, override_key=key)
    props = merged["props"]
    label = _sanitize_label(props.get("entity_class") or "")
    keep = list(props.keys()) + list(_PRESERVED_ENTITY_KEYS)

    # MERGE on the deterministic id — never delete-and-recreate. Recreating
    # churns `elementId` and breaks every external reference to the node.
    #
    # Dynamic label/property Cypher (`SET e:$(...)`, `REMOVE node[...]`,
    # Neo4j 5.24+) replaces the old `apoc.create.addLabels` /
    # `apoc.create.removeProperties` pair — same effect, no APOC dependency,
    # and `label` now travels as a real bound parameter instead of being
    # string-spliced into the query text. The property removal clears what
    # this rebuild no longer asserts, while `keep` protects `embedding` and
    # `embedding_stale`. The embedding is LEFT IN PLACE and merely flagged
    # when the description changes: the rebuild is inside a transaction and
    # cannot call the embed service, and a null embedding is absent from
    # `entity_embedding`, which would make the entity invisible to
    # `entity-resolve`'s vector leg rather than merely less accurate. Stale
    # still finds the entity; null deletes it.
    #
    # `label` must never sanitize to `ENTITY` -- it would collide with the
    # structural `:Entity` label above (Neo4j labels are case-sensitive, so
    # the two coexist rather than merging, and a node ends up looking like it
    # carries the same label twice). No schema should define a class named
    # `entity`/`Entity`/`ENTITY` for exactly this reason (general_schema.yaml
    # used to, as its generic fallback; renamed to `THING`).
    tx.run(
        """
        CYPHER 25
        MERGE (e:Entity {_id: $id})
        ON CREATE SET e.embedding_stale = true, e._recorded_at = $recorded_at
        WITH e, e.description AS prior_description
        SET e:$($label)
        WITH e AS node, prior_description
        FOREACH (staleKey IN [k IN keys(node) WHERE NOT k IN $keep] | REMOVE node[staleKey])
        SET node += $props
        SET node.embedding_stale = CASE
              WHEN node.embedding IS NULL THEN true
              WHEN prior_description IS NULL AND $description IS NULL THEN coalesce(node.embedding_stale, false)
              WHEN prior_description IS NULL OR prior_description <> $description THEN true
              ELSE coalesce(node.embedding_stale, false)
            END
        RETURN node
        """,
        id=eid,
        label=label,
        keep=keep,
        props=props,
        description=props.get("description"),
        recorded_at=recorded_at or _record_now(),
    )

    # Rewire provenance: the Entity aggregates exactly its current observations.
    tx.run(
        """
        MATCH (e:Entity {_id: $id})
        OPTIONAL MATCH (e)-[r:AGGREGATES]->(:Observation)
        DELETE r
        WITH DISTINCT e
        UNWIND $observation_ids AS oid
        MATCH (o:Observation {id: oid})
        MERGE (e)-[:AGGREGATES]->(o)
        """,
        id=eid,
        observation_ids=merged["observation_ids"],
    )

    _write_conflicts(tx, eid, merged["conflicts"], props.get("_domain") or "")
    _sync_relates_to(tx, member_keys, eid, unit_of)
    return "rebuilt"


# ── same-as groups: merge within (class, domain), link across it ───────────


def _plan_groups(
    keys, groups: list[list[tuple[str, str, str]]], link_canonicals: set | None = None
) -> tuple[
    dict[tuple[str, str, str], tuple[str, str, str]],
    dict[tuple[str, str, str], list[tuple[str, str, str]]],
    list[tuple[tuple[str, str, str], tuple[str, str, str]]],
]:
    """Pure. Turn the groups touching `keys` into a rebuild plan.

    A group's members are split against its own canonical (`group[0]`, see
    `same_as.py`) — never against each other, so the group stays a bounded,
    canonical-centric assertion rather than a transitive closure:

    - same `(entity_class, domain)` as the canonical -> **merge**: folded into
      one Entity, written at `entity_id(canonical)`.
    - different class or domain -> **link**: keeps its own Entity, joined to
      the canonical's by a `SAME_AS` edge. `_domain` stays scalar on both —
      merging across domains would force it into a list, and Neo4j can't
      index-back an `any(...)` predicate over a list property, which is what
      every domain-scoped query in the system relies on.

    Returns `(unit_of, members_of, links)`:
      `unit_of[key]`     -- the key whose Entity `key`'s observations feed.
                             Present only for merge units; a key mapping to
                             itself IS the merge unit's canonical.
      `members_of[key]`  -- for a merge canonical, every raw key unioned in
                             (itself included).
      `links`            -- `(member_key, canonical_key)` pairs to `SAME_AS`.

    A group whose canonical is in `link_canonicals` (`mode: link` in
    `same_as.yaml`) links **every** member, whatever its class or domain: the
    member keeps its own Entity (undated occasion twins, P7b).

    Relies on the caller's `keys` already containing every member of any
    group it touches — `affected_keys`'s set 3 guarantees this for every
    normal (document/chat-triggered) rebuild; a rebuild seeded any other way
    should pass the full key population (e.g. via `full_rebuild`).
    """
    in_scope = set(keys)
    unit_of: dict[tuple[str, str, str], tuple[str, str, str]] = {}
    members_of: dict[tuple[str, str, str], list[tuple[str, str, str]]] = {}
    links: list[tuple[tuple[str, str, str], tuple[str, str, str]]] = []

    for group in groups:
        if not (in_scope & set(group)):
            continue
        canonical = group[0]
        merge_members = [canonical]
        link_all = bool(link_canonicals) and canonical in link_canonicals
        for member in group[1:]:
            if not link_all and member[1] == canonical[1] and member[2] == canonical[2]:
                merge_members.append(member)
            else:
                links.append((member, canonical))
        if len(merge_members) > 1:
            for member in merge_members:
                unit_of[member] = canonical
            members_of[canonical] = merge_members

    return unit_of, members_of, links


def endpoint_units(
    groups: list[list[tuple[str, str, str]]], link_canonicals: set | None = None,
) -> dict[tuple[str, str, str], tuple[str, str, str]]:
    """Pure. Where a `RELATES_TO` endpoint lands: every merge member of every
    group mapped to its canonical (same rule as `_plan_groups`).

    Unlike `_plan_groups`'s `unit_of`, this is never scoped to the keys
    being rebuilt. An entity in the batch can hold an edge to an alias whose
    group is outside the batch; that alias has no Entity of its own (it was
    folded), so resolving it to itself makes the write's `MATCH` drop the
    edge silently.
    """
    out: dict[tuple[str, str, str], tuple[str, str, str]] = {}
    for group in groups:
        canonical = group[0]
        if link_canonicals and canonical in link_canonicals:
            continue  # a link member keeps its own Entity, so an edge to it stays on it
        for member in group:
            if member[1] == canonical[1] and member[2] == canonical[2]:
                out[member] = canonical
    return out


def merge_unit(
    key: tuple[str, str, str], groups: list[list[tuple[str, str, str]]], link_canonicals: set | None = None,
) -> tuple[list[tuple[str, str, str]], dict[tuple[str, str, str], tuple[str, str, str]]]:
    """`(member_keys, unit_of)` for one key, planned exactly as `rebuild`
    plans it: every raw key whose observations feed `key`'s Entity, and the
    unit map for its `RELATES_TO` endpoints. `([key], {})` outside any merge
    group. For a single-key caller (`synthesize`) that must read -- and hash
    -- the same observation set the rebuild aggregates."""
    touching = [group for group in groups if key in group]
    in_scope = {member for group in touching for member in group} | {key}
    _unit_of, members_of, _ = _plan_groups(in_scope, touching, link_canonicals)
    return members_of.get(key, [key]), endpoint_units(groups, link_canonicals)


def _sync_same_as_links_batch(tx, links: list[tuple[tuple[str, str, str], tuple[str, str, str]]]) -> None:
    """`MERGE` one `SAME_AS` edge, member -> canonical, for every link pair in
    `rebuild`'s plan in one batched UNWIND instead of one MERGE per pair. A
    no-op, safely, for any row whose endpoint Entity does not (yet) exist --
    the `MATCH` simply finds nothing for that row.

    One edge, not one each way: a pattern matches it in either direction, and
    its direction says which side is the group's canonical. The clear before it
    (`_clear_same_as_batch`) deletes edges in both directions, so a graph built
    with the old two-edge form loses the reverse edge on its next rebuild.
    """
    if not links:
        return
    rows = [{"member": entity_id(member), "canonical": entity_id(canonical)} for member, canonical in links]
    tx.run(
        """
        UNWIND $rows AS row
        MATCH (m:Entity {_id: row.member}), (c:Entity {_id: row.canonical})
        MERGE (m)-[r:SAME_AS]->(c)
        SET r.mode = 'link'
        """,
        rows=rows,
    )


def apply_retractions(
    tx, observations: list[dict], *, retired_at: str | None = None,
) -> set[tuple[str, str, str]]:
    """Apply every `_retracts` pointer among `observations`, before the keys
    they touch are rebuilt.

    A retracting observation names an existing `Observation.id` or
    `ASSERTS_RELATION.id` it declares no longer true (see
    `observations.build_observation`'s `retracts` parameter). Declarative:
    the retracting observation is written like any other, by the caller,
    before this runs; nothing here mutates it.

    - Retracting an **Observation** demotes it to `:ObservationHistory` — the
      same label swap `lifecycle._transition` uses for a whole document, here
      scoped to one fact. It is never deleted, only removed from the `latest`
      pool that feeds the aggregate. It records when and by what:
      `_retired_at` (`retired_at`, UTC; default now) and `_retired_by =
      'retract:<retracting observation id>'` (spec 2026-11-15 §6.1).
    - Retracting a **relationship** deletes the `ASSERTS_RELATION` edge
      outright. Edges carry no history label, and `RELATES_TO` is already
      recomputed from scratch on every rebuild (`rebuild`'s own batched
      resolution, or `_sync_relates_to` for `rebuild_key`'s single-key path),
      so deleting the raw edge is sufficient — the aggregate just stops
      asserting it on the next sync.

    Tolerant by design: a `_retracts` pointer matching nothing (already
    retracted, already retired, a typo) is logged and skipped rather than
    failing the commit.

    Returns the aggregate keys the retracted **targets** belonged to — these
    can differ from the retracting observation's own key (a chat may retract
    a fact about a different entity than the one it is adding), so the caller
    must union this into the affected-key set or the target's aggregate goes
    unrebuilt.
    """
    keys: set[tuple[str, str, str]] = set()
    now = retired_at or _record_now()
    for observation in observations:
        target = observation.get("_retracts")
        if not target:
            continue
        rec = tx.run(
            """
            MATCH (o:Observation {id: $id})
            REMOVE o:Observation
            SET o:ObservationHistory, o._retired_at = $now, o._retired_by = 'retract:' + $retractor
            RETURN o.key AS key
            """,
            id=target, retractor=observation.get("id"), now=now,
        ).single()
        if rec:
            parsed = _parse_key(rec["key"])
            if parsed:
                keys.add(parsed)
            logger.info("Retracted observation {} -> :ObservationHistory", target)
            continue

        edge_exists = tx.run(
            "MATCH ()-[r:ASSERTS_RELATION {id: $id}]->() RETURN count(r) AS n", id=target
        ).single()
        if edge_exists and edge_exists["n"]:
            tx.run("MATCH ()-[r:ASSERTS_RELATION {id: $id}]->() DELETE r", id=target)
            logger.info("Retracted relationship {} (ASSERTS_RELATION deleted)", target)
            continue

        logger.warning(
            "retraction target {!r} matched no Observation or ASSERTS_RELATION edge; skipped",
            target,
        )
    return keys


def rebuild(
    tx, keys, *, same_as_groups: list[list[tuple[str, str, str]]] | None = None, synthesis_loader=None,
    recorded_at: str | None = None, link_canonicals: set | None = None,
) -> dict:
    """Rebuild the given aggregate keys inside the caller's transaction.

    `same_as_groups` defaults to `same_as.load_groups()` — pass an explicit
    (possibly filtered) list only when the caller has one in hand already.
    `link_canonicals` (canonicals of `mode: link` groups) defaults to
    `same_as.link_canonicals()`; a caller reading groups from elsewhere (`vault
    sync`, from git text) passes its own.
    `synthesis_loader(keys) -> dict[key, dict]` is the synthesize seam, called
    once for the whole batch -- absent, every description falls back to the
    winner observation's. `recorded_at` (UTC; default now) stamps entities
    this pass creates -- a document commit passes its own, so one commit has
    one record time.

    Batched: each phase below issues a small, fixed number of Cypher
    statements (most just one; a few are a clear-then-write or delete-then-
    write pair) covering the WHOLE `keys` batch, never one per key -- see
    `docs/superpowers/specs/2026-09-25-projection-rebuild-batching-design.md`.
    The outcome (which entities exist, their properties, their edges) is
    identical to the old per-key implementation; only the round-trip count
    changes.
    """
    if same_as_groups is None:
        from artmind import same_as

        same_as_groups = same_as.load_groups()
    if link_canonicals is None:
        from artmind import same_as

        link_canonicals = same_as.link_canonicals()

    unit_of, members_of, links = _plan_groups(keys, same_as_groups, link_canonicals)
    endpoint_of = endpoint_units(same_as_groups, link_canonicals)

    sorted_keys = sorted(keys)
    effective_keys = [k for k in sorted_keys if unit_of.get(k) in (None, k)]
    folded_keys = [k for k in sorted_keys if unit_of.get(k) not in (None, k)]

    # Clear stale SAME_AS edges up front, for every key keeping its own
    # Entity this pass -- re-synced from `links` at the very end.
    _clear_same_as_batch(tx, [entity_id(k) for k in effective_keys])

    # ── read every member key's observations in ONE round-trip ─────────────
    all_member_keys: set[tuple[str, str, str]] = set()
    for k in effective_keys:
        all_member_keys.update(members_of.get(k, [k]))
    obs_by_key = _read_observations_for_keys(tx, all_member_keys)
    synthesis_by_key = synthesis_loader(effective_keys) if synthesis_loader else {}

    to_write: list[tuple[tuple[str, str, str], list[tuple[str, str, str]], dict]] = []
    no_observation_keys: list[tuple[str, str, str]] = []
    for k in effective_keys:
        member_keys = members_of.get(k, [k])
        observations = [o for mk in member_keys for o in obs_by_key.get(key_string(mk), [])]
        if not observations:
            no_observation_keys.append(k)
            continue
        merged = merge_observations(observations, synthesis=synthesis_by_key.get(k), override_key=k)
        to_write.append((k, member_keys, merged))

    # ── zero-observation keys: GC if an Entity exists, else "absent" ───────
    no_obs_ids = [entity_id(k) for k in no_observation_keys]
    existing_ids = _entity_ids_that_exist(tx, no_obs_ids)
    to_delete_ids = [eid for eid in no_obs_ids if eid in existing_ids]

    summary = {
        "rebuilt": len(to_write),
        "deleted": len(to_delete_ids) + len(folded_keys),
        "absent": len(no_obs_ids) - len(to_delete_ids),
        "keys": len(effective_keys) + len(folded_keys),
    }

    # folded-away keys are always deleted, unconditionally -- never their own entity.
    _delete_entities_batch(tx, to_delete_ids + [entity_id(k) for k in folded_keys])

    # ── write every "to_write" entity's props/labels in ONE statement ──────
    merge_rows = []
    aggregates_rows = []
    conflict_rows = []
    relates_to_context = []  # (eid, member_keys)
    for key, member_keys, merged in to_write:
        eid = entity_id(key)
        props = merged["props"]
        label = _sanitize_label(props.get("entity_class") or "")
        keep = list(props.keys()) + list(_PRESERVED_ENTITY_KEYS)
        merge_rows.append({
            "id": eid, "label": label, "keep": keep, "props": props,
            "description": props.get("description"),
        })
        aggregates_rows.append({"id": eid, "observation_ids": merged["observation_ids"]})
        for conflict in merged["conflicts"]:
            conflict_rows.append({
                "id": hashlib.sha256(f"{eid}|{conflict['property']}".encode("utf-8")).hexdigest(),
                "entity_id": eid,
                "property": conflict["property"],
                "domain": props.get("_domain") or "",
                "kind": conflict["kind"],
                "values": [str(v["value"]) for v in conflict["values"]],
                "observation_ids": [v["observation_id"] for v in conflict["values"] if v.get("observation_id")],
            })
        relates_to_context.append((eid, member_keys))

    _merge_entities_batch(tx, merge_rows, recorded_at)
    _rewire_aggregates_batch(tx, aggregates_rows)
    _write_conflicts_batch(tx, [r["id"] for r in merge_rows], conflict_rows)

    # ── RELATES_TO: one batched read, delete, and write for the WHOLE pass ─
    all_relates_keys = [mk for _, member_keys in relates_to_context for mk in member_keys]
    outgoing_rows, incoming_rows = _relation_groups_batch(tx, all_relates_keys)
    _delete_relates_to_batch(tx, [eid for eid, _ in relates_to_context])

    # Indexed once by key, up front, so the per-entity loop below is a direct
    # lookup rather than a linear scan of the whole batch's rows for every
    # entity -- O(entities + rows) instead of O(entities * rows).
    outgoing_by_key: dict[str, list[dict]] = defaultdict(list)
    for r in outgoing_rows:
        outgoing_by_key[r["src_key"]].append(r)
    incoming_by_key: dict[str, list[dict]] = defaultdict(list)
    for r in incoming_rows:
        incoming_by_key[r["tgt_key"]].append(r)

    # Keyed on (src, tgt, rel_type): an edge between two entities BOTH in
    # this batch gets resolved from both ends -- once via the source's
    # outgoing loop, once via the target's incoming loop. The dict collapses
    # the duplicate, keeping whichever resolution is written last. For an
    # ordinary (non-merged) key on both ends the two resolutions are
    # provably identical (the same underlying ASSERTS_RELATION edges, just
    # queried from opposite sides), so either survivor is fine. When either
    # endpoint is a same-as merge unit, though, each side groups its own raw
    # member keys independently, and the two resolutions are not guaranteed
    # to carry identical `chunk_ids`/`doc_ids`/`observation_count` payloads
    # -- which survivor wins then depends on dict insertion order. This is
    # not a new bug: the old per-key code had the same order-dependent
    # behavior for this exact case, so this is not a regression, just not
    # proven equivalent either.
    relates_to_rows: dict[tuple[str, str, str], dict] = {}
    for eid, member_keys in relates_to_context:
        outgoing = _group_relations([r for mk in member_keys for r in outgoing_by_key.get(key_string(mk), [])])
        incoming = _group_relations([r for mk in member_keys for r in incoming_by_key.get(key_string(mk), [])])
        for (rel_type, other_key), agg in outgoing.items():
            parsed = _parse_key(other_key)
            if not parsed:
                continue
            tgt = entity_id(endpoint_of.get(parsed, parsed))
            if tgt == eid:
                continue
            relates_to_rows[(eid, tgt, rel_type)] = {"src": eid, "tgt": tgt, "rel_type": rel_type, **_edge_agg(agg)}
        for (rel_type, other_key), agg in incoming.items():
            parsed = _parse_key(other_key)
            if not parsed:
                continue
            src = entity_id(endpoint_of.get(parsed, parsed))
            if src == eid:
                continue
            relates_to_rows[(src, eid, rel_type)] = {"src": src, "tgt": eid, "rel_type": rel_type, **_edge_agg(agg)}
    _write_relates_to_batch(tx, list(relates_to_rows.values()))
    # Only a pass that rebuilt part observations can have citations to write or resolve.
    has_parts = any(o.get("_part_kind") for obs in obs_by_key.values() for o in obs)
    summary["citations_unresolved"] = _write_citation_edges(
        tx, {k[2] for k in sorted_keys}, {eid for eid, _ in relates_to_context}, unit_of,
        skip=set(relates_to_rows)) if has_parts else 0

    _sync_same_as_links_batch(tx, links)

    # The catalogue's change counter: once per domain this pass touched
    # (key = name|class|domain), in the same transaction (spec 2026-11-02 §3).
    from artmind.catalogue import state as catalogue_state

    catalogue_state.bump(tx, {k[2] for k in sorted_keys})

    logger.info(
        "Projection rebuild: {} key(s) — rebuilt={} deleted={} absent={}",
        summary["keys"], summary["rebuilt"], summary["deleted"], summary["absent"],
    )
    return summary


def plan_rebuild(
    tx, keys, *, same_as_groups: list[list[tuple[str, str, str]]] | None = None, link_canonicals: set | None = None,
) -> dict:
    """What `rebuild` would report for `keys`, from reads alone. The `--dryRun` path.

    Runs `rebuild`'s own planning steps (`_plan_groups`, the batched observation
    read, the existence check for zero-observation keys) and stops before the
    first write, so the returned `rebuilt` / `deleted` / `absent` / `keys` are the
    counts a real `rebuild` over the same keys returns.
    """
    if same_as_groups is None:
        from artmind import same_as

        same_as_groups = same_as.load_groups()
    if link_canonicals is None:
        from artmind import same_as

        link_canonicals = same_as.link_canonicals()
    unit_of, members_of, _links = _plan_groups(keys, same_as_groups, link_canonicals)
    sorted_keys = sorted(keys)
    effective_keys = [k for k in sorted_keys if unit_of.get(k) in (None, k)]
    folded_keys = [k for k in sorted_keys if unit_of.get(k) not in (None, k)]
    member_keys_all: set[tuple[str, str, str]] = set()
    for k in effective_keys:
        member_keys_all.update(members_of.get(k, [k]))
    obs_by_key = _read_observations_for_keys(tx, member_keys_all)
    empty = [
        k for k in effective_keys
        if not any(obs_by_key.get(key_string(mk)) for mk in members_of.get(k, [k]))
    ]
    existing = _entity_ids_that_exist(tx, [entity_id(k) for k in empty])
    deleted = sum(1 for k in empty if entity_id(k) in existing)
    return {
        "rebuilt": len(effective_keys) - len(empty),
        "deleted": deleted + len(folded_keys),
        "absent": len(empty) - deleted,
        "keys": len(effective_keys) + len(folded_keys),
    }


def plan_full_rebuild(domains: list[str] | None = None) -> dict:
    """`full_rebuild_batched` without a write: the totals it would return.

    Plans batch by batch, as the real rebuild commits them, so the read
    transactions stay as small as the write ones.
    """
    from artmind import same_as
    from artmind.graph_query import neo4j_session

    groups = same_as.load_groups()
    link = same_as.link_canonicals()
    with neo4j_session() as session:
        keys = session.execute_read(lambda tx: all_keys(tx, domains))
        batches = batch_keys(sorted(keys), groups, REBUILD_BATCH)
        totals = {"rebuilt": 0, "deleted": 0, "absent": 0, "keys": 0, "batches": len(batches)}
        for batch in batches:
            summary = session.execute_read(lambda tx: plan_rebuild(tx, batch, same_as_groups=groups, link_canonicals=link))
            for name in ("rebuilt", "deleted", "absent", "keys"):
                totals[name] += summary[name]
    totals["domains"] = sorted({k[2] for k in keys if k[2]})
    totals["recorded"] = domains is None
    return totals


def all_keys(tx, domains: list[str] | None = None) -> set[tuple[str, str, str]]:
    """Every aggregate key with at least one `latest` observation, plus every
    key an existing `:Entity` claims — so a full rebuild also sweeps entities
    whose observations have all gone.

    `:Observation` already means latest (a demoted node carries
    `:ObservationHistory` instead — see `read_latest_observations`), so there
    is no status clause left to add here. Both labels carry the same
    domain-property name (`_domain`) now, so one clause covers both — this
    used to differ by label (`Entity._domain` vs. `Observation.domain`), which
    is exactly the split docs/CAPABILITIES.md's "Hierarchical domain rollup"
    warns is easy to get backwards.
    """
    keys: set[tuple[str, str, str]] = set()
    params: dict = {}
    domain_clause = ""
    if domains:
        params["domains"] = domains
        domain_clause = (
            " AND (n._domain IN $domains OR any(d IN $domains WHERE n._domain STARTS WITH d + '.'))"
        )

    for label in ("Observation", "Entity"):
        rows = tx.run(
            f"MATCH (n:{label}) WHERE n.key IS NOT NULL{domain_clause} "
            "RETURN DISTINCT n.key AS key",
            **params,
        ).data()
        for row in rows:
            parsed = _parse_key(row["key"])
            if parsed:
                keys.add(parsed)
    return keys


def full_rebuild(tx, domains: list[str] | None = None, *, synthesis_loader=None) -> dict:
    """Rebuild every key. The deferred path for a directory ingest, and the
    recovery path for drift a hand-edited `same_as.yaml` or a schema change
    introduced.

    `domains=None` (every domain) is also the only shape that updates
    `:ProjectionState` — same_as.yaml and the schema set are both global, so a
    partial, one-domain-family full_rebuild can't honestly claim the whole
    projection has caught up with them.

    One transaction for every key: only for callers that already hold a
    transaction and a bounded key set (`sameas approve`, snapshot import).
    Everything else uses `full_rebuild_batched`.
    """
    from artmind import same_as

    groups = same_as.load_groups()
    keys = all_keys(tx, domains)
    logger.info("Full projection rebuild over {} key(s)", len(keys))
    summary = rebuild(
        tx, keys, same_as_groups=groups, synthesis_loader=synthesis_loader,
        link_canonicals=same_as.link_canonicals(),
    )
    if domains is None:
        record_rebuild(tx, same_as_hash=same_as.content_hash(), schema_hash=schema_set_hash())
    return summary


#: Keys rebuilt per transaction. Neo4j caps a transaction's memory
#: (`db.memory.transaction.total.max`), and a rebuild's footprint grows with
#: its key count: a 1223-row table (2450 keys) failed at commit on a 343 MiB
#: cap once its entities carried embeddings, and a 4,332-key directory ingest
#: ran a 2 GB colima VM out of memory and killed Neo4j (2026-10-03).
REBUILD_BATCH = 400


def batch_keys(keys, groups: list[list[tuple]], size: int = REBUILD_BATCH) -> list[list[tuple]]:
    """Split `keys` into rebuild batches of about `size`. Pure.

    A same-as group never straddles two batches: `_plan_groups` only folds a
    group whose members are all in the keys it is given, so the group is kept
    whole even when that overfills a batch. Deterministic (sorted), so a rerun
    rebuilds in the same order.
    """
    group_of: dict[tuple, int] = {}
    for index, group in enumerate(groups):
        for member in group:
            group_of.setdefault(tuple(member), index)
    units: dict[object, list[tuple]] = {}
    for key in sorted({tuple(k) for k in keys}):
        units.setdefault(("group", group_of[key]) if key in group_of else ("key", key), []).append(key)
    batches: list[list[tuple]] = []
    current: list[tuple] = []
    for unit in units.values():
        if current and len(current) + len(unit) > size:
            batches.append(current)
            current = []
        current.extend(unit)
    if current:
        batches.append(current)
    return batches


def rebuild_in_batches(
    keys, groups: list | None = None, *, size: int | None = None, link_canonicals: set | None = None,
) -> dict:
    """Rebuild `keys`, one write transaction per batch of `size` (default
    `REBUILD_BATCH`).

    The end state equals one big `rebuild`: each batch deletes and rewrites
    every `RELATES_TO` edge touching its own entities, resolving them from
    both ends, so an edge to an entity in a later batch is written when that
    batch runs. A zero-observation key is GC'd in whichever batch holds it.

    The cost is a window in which part of the projection is stale, and if a
    batch fails it stays stale until repaired. Every batch is idempotent, so
    the repair is to run the same command again (or `artmind projection
    rebuild --sweep`).

    `groups` are the same-as groups to batch and rebuild with. None reads
    `same_as.yaml` from disk -- right for `ingest table2graph`, wrong for
    `vault sync`, which passes the file as committed at `head` so an
    uncommitted edit never reaches the graph (spec 2026-09-26 §6 A1). `link_canonicals`
    likewise (None: the file's).
    """
    from artmind import same_as
    from artmind.graph_query import neo4j_session

    groups = same_as.load_groups() if groups is None else groups
    if link_canonicals is None:
        link_canonicals = same_as.link_canonicals()
    batches = batch_keys(keys, groups, REBUILD_BATCH if size is None else size)
    totals = {"rebuilt": 0, "deleted": 0, "absent": 0, "keys": 0, "batches": len(batches)}
    with neo4j_session() as session:
        for number, batch in enumerate(batches, start=1):
            try:
                # A deferred rebuild (after N commits) stamps entities it creates with its own
                # UTC now, not any commit's timestamp: the entity first exists in this pass.
                summary = session.execute_write(
                    lambda tx: rebuild(
                        tx, batch, same_as_groups=groups, link_canonicals=link_canonicals,
                        synthesis_loader=lambda ks: load_synthesis_batch(tx, ks),
                    )
                )
            except Exception as e:
                raise RuntimeError(
                    f"projection rebuild failed on batch {number}/{len(batches)} ({e}); the "
                    "observations are committed but part of the projection is stale -- re-run "
                    "the same command (every batch is idempotent) or `artmind projection rebuild --sweep`"
                ) from e
            for field_name in ("rebuilt", "deleted", "absent", "keys"):
                totals[field_name] += summary.get(field_name, 0)
            if summary.get("citations_unresolved"):  # only when there are some: the plugin reads this JSON
                totals["citations_unresolved"] = totals.get("citations_unresolved", 0) + summary["citations_unresolved"]
            logger.info("projection: rebuilt batch {}/{} ({} key(s))", number, len(batches), len(batch))
    return totals


def full_rebuild_batched(domains: list[str] | None = None) -> dict:
    """Rebuild every key (in `domains`, or every domain), in batches.

    The deferred path for a directory ingest and the recovery path for drift.
    Unlike `full_rebuild`, it opens its own sessions: one read transaction for
    `all_keys`, one write transaction per batch (`rebuild_in_batches`), and,
    when `domains is None`, one final write transaction for `:ProjectionState`.
    That final write runs only after the last batch committed, so a failure
    part-way leaves `projection status` reporting drift. The hashes it records
    are taken before the first batch, so a `same_as.yaml` edit made while the
    rebuild runs also stays visible as drift.

    Returns `rebuild_in_batches`' totals plus `domains` (every domain a
    rebuilt key belongs to) and `recorded`.
    """
    from artmind import same_as
    from artmind.graph_query import neo4j_session

    groups = same_as.load_groups()
    same_as_hash = same_as.content_hash()
    schema_hash = schema_set_hash()
    with neo4j_session() as session:
        keys = session.execute_read(lambda tx: all_keys(tx, domains))
    logger.info("Full projection rebuild over {} key(s), in batches of {}", len(keys), REBUILD_BATCH)
    summary = rebuild_in_batches(sorted(keys), groups, link_canonicals=same_as.link_canonicals())
    summary["domains"] = sorted({k[2] for k in keys if k[2]})
    if domains is None:
        with neo4j_session() as session:
            session.execute_write(
                lambda tx: record_rebuild(tx, same_as_hash=same_as_hash, schema_hash=schema_hash)
            )
    summary["recorded"] = domains is None
    return summary


def passage_domains(tx) -> set[str]:
    """Every domain a `:DocPassage` belongs to, so a chunks-only domain
    (`graph_extraction: false`, no entity keys) still gets its passage sweep."""
    rows = tx.run("MATCH (p:DocPassage) WHERE p._domain IS NOT NULL RETURN DISTINCT p._domain AS domain").data()
    return {row["domain"] for row in rows}


def keys_for_document(tx, doc_id: str, *, status: str | None = None) -> set[tuple[str, str, str]]:
    """The aggregate keys a document's observations contribute to.

    `status` selects by **label**, not by a property — there is none left:
    `"latest"` matches only `:Observation`, `"history"` only
    `:ObservationHistory`, and `None` (the default) matches either, which is
    what set 2 of `affected_keys` needs — the *prior* version's keys are
    exactly the ones a rename would otherwise strand, whichever pool they're
    currently in.
    """
    if status == "latest":
        cypher = (
            "MATCH (o:Observation {doc_id: $doc_id}) WHERE o.key IS NOT NULL "
            "RETURN DISTINCT o.key AS key"
        )
    elif status == "history":
        cypher = (
            "MATCH (o:ObservationHistory {doc_id: $doc_id}) WHERE o.key IS NOT NULL "
            "RETURN DISTINCT o.key AS key"
        )
    else:
        cypher = (
            "MATCH (o) WHERE (o:Observation OR o:ObservationHistory) "
            "AND o.doc_id = $doc_id AND o.key IS NOT NULL "
            "RETURN DISTINCT o.key AS key"
        )
    rows = tx.run(cypher, doc_id=doc_id).data()
    keys: set[tuple[str, str, str]] = set()
    for row in rows:
        parsed = _parse_key(row["key"])
        if parsed:
            keys.add(parsed)
    return keys


# ── synthesize seam ──────────────────────────────────────────────────────────


def load_synthesis_batch(tx, keys: list[tuple[str, str, str]]) -> dict[tuple[str, str, str], dict]:
    """The real `synthesis_loader`: read every key's `:Synthesis` sibling node
    in one round-trip, keyed back by aggregate key. Every `rebuild`/
    `full_rebuild` call site should pass `lambda ks: load_synthesis_batch(tx,
    ks)` so a synthesis actually survives a rebuild — see
    `docs/projection-pipeline.md` §3.

    The `:Synthesis` node is keyed on the entity's own deterministic id, not
    on the key string, so it is untouched by a same-as group forming or
    dissolving around a *different* key mapping to the same canonical --
    hence the `id_to_key` unscramble below, to hand results back keyed the
    way `rebuild`'s callers actually think in.
    """
    if not keys:
        return {}
    id_to_key = {entity_id(k): k for k in keys}
    rows = tx.run(
        "UNWIND $ids AS id MATCH (s:Synthesis {id: id}) RETURN id, properties(s) AS p",
        ids=list(id_to_key.keys()),
    ).data()
    return {id_to_key[row["id"]]: row["p"] for row in rows}


# ── :ProjectionState — drift detection ──────────────────────────────────────

_PROJECTION_STATE_ID = "singleton"


def schema_set_hash(domains_dir=None) -> str:
    """Hash of every domain schema file's content, sorted by filename.
    Detects any schema edit (a `kind` flip, a new domain, a property change)
    without needing to interpret *what* changed — same shape as
    `same_as.content_hash`."""
    from pathlib import Path

    from paths import DOMAIN_SCHEMAS_DIR

    target_dir = Path(domains_dir) if domains_dir else DOMAIN_SCHEMAS_DIR
    if not target_dir.exists():
        return ""
    hasher = hashlib.sha256()
    for f in sorted(target_dir.glob("*.yaml")):
        hasher.update(f.name.encode("utf-8"))
        hasher.update(f.read_bytes())
    return hasher.hexdigest()


def record_rebuild(tx, *, same_as_hash: str, schema_hash: str) -> None:
    """Update the `:ProjectionState` singleton after a FULL (all-domain)
    rebuild. Scoped/incremental rebuilds never call this — drift is about
    whether a full rebuild has caught up with the curation/schema files, and
    an incremental rebuild proves nothing about the keys it didn't touch."""
    tx.run(
        """
        MERGE (s:ProjectionState {id: $id})
        SET s.same_as_hash = $same_as_hash,
            s.schema_hash = $schema_hash,
            s.last_rebuilt_at = $now
        """,
        id=_PROJECTION_STATE_ID,
        same_as_hash=same_as_hash,
        schema_hash=schema_hash,
        now=datetime.now(timezone.utc).isoformat(),
    )


def read_state(tx) -> dict | None:
    rec = tx.run(
        "MATCH (s:ProjectionState {id: $id}) RETURN properties(s) AS p", id=_PROJECTION_STATE_ID
    ).single()
    return rec.get("p") if rec else None


_UNEMBEDDED_ENTITIES_BY_DOMAIN = """
MATCH (e:Entity)
WHERE e.name IS NOT NULL
  AND (e.embedding IS NULL OR e.embedding_stale OR e._embed_key IS NULL OR e._embed_key <> $embed_key)
RETURN e._domain AS domain, count(e) AS n
"""

_UNPROJECTED_KEYS_BY_DOMAIN = """
MATCH (o:Observation)
WHERE o.key IS NOT NULL AND NOT EXISTS { MATCH (:Entity)-[:AGGREGATES]->(o) }
RETURN o._domain AS domain, count(DISTINCT o.key) AS n
"""

_UNEMBEDDED_PASSAGES_BY_DOMAIN = """
MATCH (p:DocPassage) WHERE p.embedding IS NULL OR p._embed_key IS NULL OR p._embed_key <> $embed_key
RETURN p._domain AS domain, count(p) AS n
"""

_GAP_FIELDS = ("unembedded_entities", "unprojected_keys", "unembedded_passages")


def _gaps_by_domain(tx) -> dict[str, dict[str, int]]:
    """`{domain: {unembedded_entities, unprojected_keys, unembedded_passages}}`
    in three grouped reads -- never one query per domain. An entity counts
    exactly when the entity embed sweep would pick it up; an observation key
    counts when no Entity AGGREGATES its observation yet (so a same-as
    member, which hangs off its canonical's Entity, does not). A node with no
    domain is grouped under "(none)"."""
    from artmind.extraction import embed_key
    from utils.functions import load_env

    current_embed_key = embed_key(load_env().get("ARTMIND_KG_EMBEDDINGS_MODEL", "nomic-embed-text:latest"))
    domains: dict[str, dict[str, int]] = {}
    for field_name, cypher in zip(
        _GAP_FIELDS,
        (_UNEMBEDDED_ENTITIES_BY_DOMAIN, _UNPROJECTED_KEYS_BY_DOMAIN, _UNEMBEDDED_PASSAGES_BY_DOMAIN),
    ):
        for row in tx.run(cypher, embed_key=current_embed_key).data():
            entry = domains.setdefault(row["domain"] or "(none)", dict.fromkeys(_GAP_FIELDS, 0))
            entry[field_name] = row["n"]
    return {d: domains[d] for d in sorted(domains)}


def status(tx) -> dict:
    """Compare the recorded `:ProjectionState` against `same_as.yaml` and the
    schema set right now, and count what the projection is still missing.
    Read-only, deliberately: queries run through `read_session()`
    (`READ_ACCESS`), so drift is reported, never auto-fixed.

    `drift` is true when there is no recorded state or either hash differs.
    `unembedded_entities`, `unprojected_keys` and `unembedded_passages` are
    totals of `domains`' per-domain counts; any of them non-zero, or `drift`,
    means `projection rebuild --sweep` has work to do."""
    from artmind import same_as

    current_same_as = same_as.content_hash()
    current_schema = schema_set_hash()
    recorded = read_state(tx)
    gaps = _gaps_by_domain(tx)
    totals = {f: sum(g[f] for g in gaps.values()) for f in _GAP_FIELDS}
    if not recorded:
        return {
            "known": False,
            "drift": True,
            "same_as_drift": True,
            "schema_drift": True,
            "current_same_as_hash": current_same_as,
            "current_schema_hash": current_schema,
            **totals,
            "domains": gaps,
        }
    same_as_drift = recorded.get("same_as_hash") != current_same_as
    schema_drift = recorded.get("schema_hash") != current_schema
    return {
        "known": True,
        "drift": same_as_drift or schema_drift,
        "last_rebuilt_at": recorded.get("last_rebuilt_at"),
        "same_as_drift": same_as_drift,
        "schema_drift": schema_drift,
        "recorded_same_as_hash": recorded.get("same_as_hash"),
        "current_same_as_hash": current_same_as,
        "recorded_schema_hash": recorded.get("schema_hash"),
        "current_schema_hash": current_schema,
        **totals,
        "domains": gaps,
    }
