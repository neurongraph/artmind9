"""projection.rebuild's group-aware path (same-as merge/link) and
apply_retractions — I/O level, via a dispatch-based fake transaction.

Per CLAUDE.md: assert on the parameters actually sent and which query ran,
never on counts, and never trust a bare MagicMock's truthy-for-anything
default. `FakeTx` below answers only the specific queries these tests care
about with real data; everything else answers empty/falsy.
"""
import hashlib

from artmind.observations import aggregate_key, entity_id, key_string
from artmind.projection import apply_retractions, rebuild


class _Result:
    def __init__(self, rows=None, single_row=None):
        self._rows = rows or []
        self._single = single_row

    def data(self):
        return self._rows

    def single(self):
        return self._single

    def __iter__(self):
        return iter(self._rows)


class FakeTx:
    def __init__(
        self,
        observations_by_key=None,
        entity_exists=None,
        observation_keys=None,
        relates_to_outgoing=None,
        relates_to_incoming=None,
    ):
        self.observations_by_key = observations_by_key or {}
        self.entity_exists = entity_exists or set()
        # id -> key, for a retraction target's `RETURN o.key AS key`
        self.observation_keys = observation_keys or {}
        # canned rows for _relation_groups_batch's two ASSERTS_RELATION
        # queries -- outgoing rows carry `src_key`, incoming rows `tgt_key`,
        # both alongside `rel_type`/`other_key`/`doc_id`/`chunk_id`.
        self.relates_to_outgoing = relates_to_outgoing or []
        self.relates_to_incoming = relates_to_incoming or []
        self.calls: list[tuple[str, dict]] = []

    def run(self, cypher, **params):
        self.calls.append((cypher, params))
        cy = " ".join(cypher.split())

        if "UNWIND $keys AS key MATCH (o:Observation {key: key}) RETURN key, properties(o) AS p" in cy:
            rows = [
                {"key": k, "p": o}
                for k in params["keys"]
                for o in self.observations_by_key.get(k, [])
            ]
            return _Result(rows)

        if "UNWIND $ids AS id MATCH (e:Entity {_id: id}) RETURN id" in cy:
            rows = [{"id": i} for i in params["ids"] if i in self.entity_exists]
            return _Result(rows)

        if cy.startswith("UNWIND $keys AS key") and "ASSERTS_RELATION]->(t:Observation)" in cy:
            return _Result(self.relates_to_outgoing)
        if cy.startswith("UNWIND $keys AS key") and "ASSERTS_RELATION]->(o:Observation {key: key})" in cy:
            return _Result(self.relates_to_incoming)

        if cy.startswith("MATCH (o:Observation {id: $id})") and "ObservationHistory" in cy:
            target_key = self.observation_keys.get(params["id"])
            if target_key is None:
                return _Result(single_row=None)
            return _Result(single_row={"key": target_key})

        if "ASSERTS_RELATION {id: $id}]->() RETURN count(r) AS n" in cy:
            return _Result(single_row={"n": 0})

        return _Result()

    def calls_matching(self, needle: str):
        return [(cy, p) for cy, p in self.calls if needle in " ".join(cy.split())]


def _o(**kw):
    base = {
        "id": "o1", "name": "n", "canonical_name": "n", "entity_class": "REGULATOR",
        "_domain": "banking.reference", "_kind": "occurrent", "doc_version": 1,
        "_doc_valid_from": "2026-01-01", "_valid_from": "2026-01-01",
    }
    base.update(kw)
    return base


# ── rebuild: batched dynamic label/property Cypher, not APOC ──────────────────


def test_rebuild_merges_entities_via_one_batched_unwind_statement():
    """`SET e:$(row.label)` per row inside one UNWIND (Neo4j 5.24+) replaced
    the old apoc.create.addLabels/removeProperties pair AND the old
    one-call-per-key MERGE — assert the query text and the bound per-row
    `label`/`keep` values inside the single `rows` list, not a per-key call."""
    key = ("fca", "REGULATOR", "banking.reference")
    tx = FakeTx(observations_by_key={
        key_string(key): [_o(id="o1", canonical_name="FCA")],
    })

    rebuild(tx, {key}, same_as_groups=[])

    merge_calls = tx.calls_matching("MERGE (e:Entity {_id: row.id})")
    assert len(merge_calls) == 1, "one batched call, not one per key"
    cypher, params = merge_calls[0]

    assert "apoc.create.addLabels" not in cypher
    assert "apoc.create.removeProperties" not in cypher
    assert "SET e:$(row.label)" in cypher
    assert "REMOVE node[staleKey]" in cypher

    assert len(params["rows"]) == 1
    row = params["rows"][0]
    assert row["label"] == "REGULATOR"
    assert row["id"] == entity_id(key)
    assert "embedding" in row["keep"], "keep must protect embedding from the property sweep"
    assert "embedding_stale" in row["keep"]


# ── round-trip count: must stay flat as the batch grows, not scale with K ──
# This is the property the whole rewrite exists for. A regression back to a
# per-key call anywhere in `rebuild` would make this test fail long before
# anyone notices an 8-minute rebuild against AuraDB again.


def test_rebuild_call_count_does_not_scale_with_key_count():
    small_keys = {("entity", "REGULATOR", f"banking.d{i}") for i in range(2)}
    large_keys = {("entity", "REGULATOR", f"banking.d{i}") for i in range(200)}

    small_tx = FakeTx(observations_by_key={
        key_string(k): [_o(id=f"o{i}", canonical_name="entity", _domain=k[2])]
        for i, k in enumerate(small_keys)
    })
    large_tx = FakeTx(observations_by_key={
        key_string(k): [_o(id=f"o{i}", canonical_name="entity", _domain=k[2])]
        for i, k in enumerate(large_keys)
    })

    rebuild(small_tx, small_keys, same_as_groups=[])
    rebuild(large_tx, large_keys, same_as_groups=[])

    # Exact equality holds for this fixture: no folding (same_as_groups=[]),
    # no conflicts, no relationships, every key has one observation — all
    # batch operations scale O(1), not O(n), and the empty-set guards skip.
    assert len(large_tx.calls) == len(small_tx.calls), (
        f"call count scaled with key count: {len(small_tx.calls)} calls for "
        f"{len(small_keys)} keys vs {len(large_tx.calls)} calls for {len(large_keys)} keys"
    )


# ── synthesis_loader: called once for the whole batch, not once per key ─────
# Regression for the finding that `rebuild` still called `synthesis_loader`
# inside its per-key planning loop, which reintroduced an O(K) round-trip
# cost for every real caller (all of which pass a single-key
# `load_synthesis` wrapper) despite the rest of `rebuild` being batched. The
# fix moved the call to once, before the loop, with the loader now taking
# the whole key collection and returning a `{key: dict}` map.


def test_synthesis_loader_is_called_once_per_batch_not_once_per_key():
    a = ("alice", "PERSON", "banking.d1")
    b = ("bob", "PERSON", "banking.d2")
    tx = FakeTx(observations_by_key={
        key_string(a): [_o(id="oa", canonical_name="Alice", entity_class="PERSON", _domain="banking.d1")],
        key_string(b): [_o(id="ob", canonical_name="Bob", entity_class="PERSON", _domain="banking.d2")],
    })

    # Shape `_resolve_description` needs to actually adopt the synthesis
    # text: `observation_set_hash` must match the merged set's own hash
    # (sha256 of the sorted, "|"-joined observation ids) for the "current"
    # branch, and `observation_ids` backs the staleness check on later runs.
    synthesis_map = {
        a: {
            "text": "Alice synthesized bio",
            "observation_set_hash": hashlib.sha256(b"oa").hexdigest(),
            "observation_ids": ["oa"],
        },
        b: {
            "text": "Bob synthesized bio",
            "observation_set_hash": hashlib.sha256(b"ob").hexdigest(),
            "observation_ids": ["ob"],
        },
    }
    loader_calls: list[list[tuple[str, str, str]]] = []

    def recording_loader(keys):
        loader_calls.append(list(keys))
        return synthesis_map

    rebuild(tx, {a, b}, same_as_groups=[], synthesis_loader=recording_loader)

    assert len(loader_calls) == 1, "loader must be called once for the whole batch, not once per key"
    assert set(loader_calls[0]) == {a, b}, "the single call must cover every key in the batch"

    merge_calls = tx.calls_matching("MERGE (e:Entity {_id: row.id})")
    assert len(merge_calls) == 1
    _, params = merge_calls[0]
    rows_by_id = {row["id"]: row for row in params["rows"]}

    assert rows_by_id[entity_id(a)]["props"]["description"] == "Alice synthesized bio"
    assert rows_by_id[entity_id(b)]["props"]["description"] == "Bob synthesized bio"


# ── merge: same (class, domain) as canonical ─────────────────────────────────


def test_merge_unions_both_members_observations_into_the_canonical_entity():
    canonical = ("fca", "REGULATOR", "banking.reference")
    member = ("financial conduct authority", "REGULATOR", "banking.reference")
    tx = FakeTx(observations_by_key={
        key_string(canonical): [_o(id="o1", canonical_name="FCA", scope="banking")],
        key_string(member): [_o(id="o2", canonical_name="Financial Conduct Authority", scope="uk")],
    })

    rebuild(tx, {canonical, member}, same_as_groups=[[canonical, member]])

    merge_calls = tx.calls_matching("MERGE (e:Entity {_id: row.id})")
    assert len(merge_calls) == 1
    _, params = merge_calls[0]
    assert len(params["rows"]) == 1, "ONE entity written, not two"
    row = params["rows"][0]
    assert row["id"] == entity_id(canonical)
    assert row["props"]["_id"] == entity_id(canonical)


def test_merge_deletes_the_folded_members_own_entity():
    canonical = ("fca", "REGULATOR", "banking.reference")
    member = ("financial conduct authority", "REGULATOR", "banking.reference")
    tx = FakeTx(observations_by_key={
        key_string(canonical): [_o(id="o1")],
        key_string(member): [_o(id="o2")],
    })

    rebuild(tx, {canonical, member}, same_as_groups=[[canonical, member]])

    detach_deletes = tx.calls_matching("DETACH DELETE c, e")
    deleted_ids = {i for _, p in detach_deletes for i in p.get("ids", [])}
    assert entity_id(member) in deleted_ids
    # the canonical's own id must NEVER be deleted by the same pass
    assert entity_id(canonical) not in deleted_ids


def test_removing_the_group_lets_both_keys_rebuild_independently():
    """The un-merge gate: with no group, each key gets its OWN entity at its
    OWN deterministic id -- proving a merge never mutates what a standalone
    rebuild of either key would produce."""
    canonical = ("fca", "REGULATOR", "banking.reference")
    member = ("financial conduct authority", "REGULATOR", "banking.reference")
    tx = FakeTx(observations_by_key={
        key_string(canonical): [_o(id="o1")],
        key_string(member): [_o(id="o2")],
    })

    rebuild(tx, {canonical, member}, same_as_groups=[])  # group removed

    merge_calls = tx.calls_matching("MERGE (e:Entity {_id: row.id})")
    assert len(merge_calls) == 1, "still one batched call"
    ids = {row["id"] for row in merge_calls[0][1]["rows"]}
    assert ids == {entity_id(canonical), entity_id(member)}


# ── link: different class or domain from canonical ──────────────────────────


def test_link_keeps_both_entities_and_syncs_same_as_both_directions():
    canonical = ("fca", "REGULATOR", "banking.reference")
    member = ("fca", "AUTHORITY", "banking.risk_governance")  # different class+domain
    tx = FakeTx(observations_by_key={
        key_string(canonical): [_o(id="o1", entity_class="REGULATOR", domain="banking.reference")],
        key_string(member): [_o(id="o2", entity_class="AUTHORITY", domain="banking.risk_governance")],
    })

    rebuild(tx, {canonical, member}, same_as_groups=[[canonical, member]])

    merge_calls = tx.calls_matching("MERGE (e:Entity {_id: row.id})")
    assert len(merge_calls) == 1
    ids = {row["id"] for row in merge_calls[0][1]["rows"]}
    assert ids == {entity_id(canonical), entity_id(member)}, "LINK keeps both entities -- no fold"

    same_as_calls = tx.calls_matching("MERGE (m)-[r:SAME_AS]->(c)")
    assert len(same_as_calls) == 1
    _, params = same_as_calls[0]
    assert len(params["rows"]) == 1
    assert params["rows"][0]["member"] == entity_id(member)
    assert params["rows"][0]["canonical"] == entity_id(canonical)
    cypher, _ = same_as_calls[0]
    assert "MERGE (c)-[:SAME_AS]->(m)" not in cypher, "one edge per pair, member -> canonical"
    assert "SET r.mode = 'link'" in cypher, "readers fold only link-mode edges (review 2026-12-12)"


def test_link_clears_stale_same_as_edges_before_resyncing():
    canonical = ("fca", "REGULATOR", "banking.reference")
    tx = FakeTx(observations_by_key={key_string(canonical): [_o(id="o1")]})

    # No group this pass -- any previously-linked SAME_AS edge must be cleared.
    rebuild(tx, {canonical}, same_as_groups=[])

    clears = tx.calls_matching("OPTIONAL MATCH (e)-[r:SAME_AS]-(:Entity) DELETE r")
    assert len(clears) == 1, "one batched clear, not one per key"
    assert entity_id(canonical) in clears[0][1]["ids"]


# ── RELATES_TO: an edge between two co-rebuilt entities must write once ─────


def test_relates_to_between_two_batch_entities_is_written_only_once():
    """A→B, with BOTH A and B rebuilt in the same pass, resolves from two
    directions -- A's outgoing loop and B's incoming loop -- and both
    resolutions carry identical `agg` payloads for the same underlying
    ASSERTS_RELATION edge. Regression for the double-write the batched
    rewrite introduced: unlike the old per-key `rebuild_key`, which relied
    on entity-creation ORDER to silently no-op one of the two attempts, the
    batched path creates every entity before RELATES_TO resolution runs, so
    nothing here naturally prevents both resolutions from reaching
    `_write_relates_to_batch` unless they are deduped first.
    """
    a = ("acme corp", "COMPANY", "banking.reference")
    b = ("fca", "REGULATOR", "banking.reference")
    tx = FakeTx(
        observations_by_key={
            key_string(a): [_o(id="oa", canonical_name="Acme Corp", entity_class="COMPANY")],
            key_string(b): [_o(id="ob", canonical_name="FCA", entity_class="REGULATOR")],
        },
        # The real query is one UNWIND over the whole key batch; only A
        # actually has an outgoing ASSERTS_RELATION edge (to B), so that is
        # the only row a real Neo4j MATCH would return.
        relates_to_outgoing=[
            {"src_key": key_string(a), "rel_type": "REGULATED_BY", "other_key": key_string(b),
             "doc_id": "d1", "chunk_id": "c1"},
        ],
        # Symmetrically, only B has an incoming edge (from A).
        relates_to_incoming=[
            {"tgt_key": key_string(b), "rel_type": "REGULATED_BY", "other_key": key_string(a),
             "doc_id": "d1", "chunk_id": "c1"},
        ],
    )

    rebuild(tx, {a, b}, same_as_groups=[])

    relates_to_calls = tx.calls_matching("MERGE (e)-[r:RELATES_TO")
    assert len(relates_to_calls) == 1, "one batched write, not one per key"
    _, params = relates_to_calls[0]
    assert len(params["rows"]) == 1, "the same edge resolved from both ends must collapse to one row"
    row = params["rows"][0]
    assert row["src"] == entity_id(a)
    assert row["tgt"] == entity_id(b)
    assert row["rel_type"] == "REGULATED_BY"


# ── apply_retractions ─────────────────────────────────────────────────────────


def test_apply_retractions_demotes_the_target_observation():
    tx = FakeTx(observation_keys={"old-obs-1": "smartsaver tier 2|RATE_ENTRY|banking.reference"})
    retracted = apply_retractions(tx, [_o(id="new-obs-1", _retracts="old-obs-1")])
    assert retracted == {("smartsaver tier 2", "RATE_ENTRY", "banking.reference")}

    demote_calls = tx.calls_matching("REMOVE o:Observation SET o:ObservationHistory")
    assert any(p["id"] == "old-obs-1" for _, p in demote_calls)


def test_apply_retractions_deletes_a_relationship_edge_when_no_observation_matches():
    class RelTx(FakeTx):
        def run(self, cypher, **params):
            self.calls.append((cypher, params))
            cy = " ".join(cypher.split())
            if cy.startswith("MATCH (o:Observation {id: $id})") and "ObservationHistory" in cy:
                return _Result(single_row=None)  # no such Observation
            if "ASSERTS_RELATION {id: $id}]->() RETURN count(r) AS n" in cy:
                return _Result(single_row={"n": 1})  # the edge DOES exist
            return _Result()

    tx = RelTx()
    retracted = apply_retractions(tx, [_o(id="new-obs-1", _retracts="rel-edge-1")])
    assert retracted == set()  # a relationship edge has no aggregate key of its own

    delete_calls = tx.calls_matching("ASSERTS_RELATION {id: $id}]->() DELETE r")
    assert any(p["id"] == "rel-edge-1" for _, p in delete_calls)


def test_apply_retractions_is_tolerant_of_an_unmatched_target():
    tx = FakeTx()  # nothing matches anything
    retracted = apply_retractions(tx, [_o(id="new-obs-1", _retracts="nowhere")])
    assert retracted == set()


def test_apply_retractions_ignores_observations_with_no_retracts_field():
    tx = FakeTx()
    retracted = apply_retractions(tx, [_o(id="new-obs-1")])
    assert retracted == set()
    assert tx.calls == []


# ── RELATES_TO endpoints folded by a same-as group outside the rebuild ───────


def test_an_edge_to_a_folded_alias_outside_the_batch_lands_on_its_canonical():
    """A partial rebuild of `parent` must aim `dr. lee -> parent` at the
    canonical `dr. mira lee`, even when that group is not in the batch.
    Resolving the alias to itself writes nothing: its Entity was folded
    away, and the write's `MATCH` on both ends drops the row."""
    p = "journal"
    parent = ("parent", "PERSON", p)
    alias = ("dr. lee", "PERSON", p)
    canonical = ("dr. mira lee", "PERSON", p)
    tx = FakeTx(
        observations_by_key={key_string(parent): [_o(id="od", canonical_name="Parent", entity_class="PERSON", _domain=p)]},
        relates_to_incoming=[
            {"tgt_key": key_string(parent), "rel_type": "CARES_FOR", "other_key": key_string(alias),
             "doc_id": "d1", "chunk_id": "c1"},
        ],
    )

    rebuild(tx, {parent}, same_as_groups=[[canonical, alias]])

    (_, params), = tx.calls_matching("MERGE (e)-[r:RELATES_TO")
    assert [(r["src"], r["tgt"], r["rel_type"]) for r in params["rows"]] == [
        (entity_id(canonical), entity_id(parent), "CARES_FOR")
    ]


def test_merge_unit_resolves_endpoints_through_every_group():
    """`synthesize` rebuilds one key with `merge_unit`'s `unit_of`; an edge
    from that key to an alias of another group must still resolve."""
    from artmind.projection import merge_unit

    p = "journal"
    parent = ("parent", "PERSON", p)
    alias = ("dr. lee", "PERSON", p)
    canonical = ("dr. mira lee", "PERSON", p)

    member_keys, unit_of = merge_unit(parent, [[canonical, alias]])

    assert member_keys == [parent]
    assert unit_of.get(alias) == canonical


# ── link-mode groups (P7b): every member links, none merges ─────────────────


def test_a_link_group_of_one_class_links_and_never_merges():
    from artmind.projection import _plan_groups, endpoint_units
    c = ("count of 40~2026-03-02", "ASSESSMENT", "ops")
    m = ("count of 40#d-aaaaaaaaaa", "ASSESSMENT", "ops")
    unit_of, members_of, links = _plan_groups({c, m}, [[c, m]], link_canonicals={c})
    assert unit_of == {} and members_of == {}
    assert links == [(m, c)]
    assert endpoint_units([[c, m]], link_canonicals={c}) == {}


def test_without_link_canonicals_the_same_group_merges_as_before():
    from artmind.projection import _plan_groups
    c = ("count of 40~2026-03-02", "ASSESSMENT", "ops")
    m = ("count of 40#d-aaaaaaaaaa", "ASSESSMENT", "ops")
    unit_of, members_of, links = _plan_groups({c, m}, [[c, m]])
    assert unit_of == {c: c, m: c} and links == []


def test_merge_unit_does_not_map_a_link_member():
    from artmind.projection import merge_unit
    c = ("count of 40~2026-03-02", "ASSESSMENT", "ops")
    m = ("count of 40#d-aaaaaaaaaa", "ASSESSMENT", "ops")
    members, unit_of = merge_unit(c, [[c, m]], link_canonicals={c})
    assert members == [c] and unit_of == {}


def test_rebuild_of_a_link_group_keeps_both_entities_and_writes_the_edge():
    c = ("count of 40~2026-03-02", "ASSESSMENT", "ops")
    m = ("count of 40#d-aaaaaaaaaa", "ASSESSMENT", "ops")
    tx = FakeTx(observations_by_key={
        key_string(c): [_o(id="o1", entity_class="ASSESSMENT", domain="ops", _domain="ops")],
        key_string(m): [_o(id="o2", entity_class="ASSESSMENT", domain="ops", _domain="ops")],
    })
    rebuild(tx, {c, m}, same_as_groups=[[c, m]], link_canonicals={c})
    merge_calls = tx.calls_matching("MERGE (e:Entity {_id: row.id})")
    assert {row["id"] for row in merge_calls[0][1]["rows"]} == {entity_id(c), entity_id(m)}
    same_as_calls = tx.calls_matching("MERGE (m)-[r:SAME_AS]->(c)")
    assert same_as_calls[0][1]["rows"] == [{"member": entity_id(m), "canonical": entity_id(c)}]


def test_rebuild_defaults_link_canonicals_from_the_file(monkeypatch, tmp_path):
    from artmind import same_as
    c = ("count of 40~2026-03-02", "ASSESSMENT", "ops")
    m = ("count of 40#d-aaaaaaaaaa", "ASSESSMENT", "ops")
    path = tmp_path / "same_as.yaml"
    same_as.save_groups([[c, m]], path, link={c})
    monkeypatch.setattr(same_as, "SAME_AS_PATH", path)
    tx = FakeTx(observations_by_key={key_string(c): [_o(id="o1")], key_string(m): [_o(id="o2")]})
    rebuild(tx, {c, m})
    assert tx.calls_matching("MERGE (m)-[r:SAME_AS]->(c)")
