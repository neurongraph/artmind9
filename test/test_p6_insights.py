"""P6 Task 5: insights read the schema's roles, families, identity kinds and the narrator."""

from contextlib import contextmanager
from unittest.mock import MagicMock

import paths
from _insights_helpers import FakeProjector, ent, make_ctx
from artmind.insights import runner
from artmind.insights.config import parse_config
from artmind.insights.detectors import Skip
from artmind.insights.detectors.communities import COMMUNITIES
from artmind.insights.detectors.same_as import SAME_AS_CANDIDATES, vocabulary_alias_groups
from artmind.insights.detectors.transitions import TRANSITIONS
from artmind.insights.narrate import shared_context_classes
from artmind.insights.profile import build_profile, infer_anchors, narrator_anchor
from artmind.insights.projections import PROJECTIONS, Projector
from artmind.vocabulary import model as vocabulary

DAYS = tuple(f"2023-{m:02d}-10" for m in range(1, 11))

SCHEMA = {"entity_types": {
    "ATTENDEE": {"kind": "recurrent"},
    "VENUE": {"kind": "recurrent"},
    "GADGET": {"kind": "recurrent"},
    "ITEM": {"kind": "occurrent", "identity": "part"},
    "MILESTONE": {
        "kind": "occurrent", "identity": "occasion",
        "types": {"relocation": {"family": "transition"}, "picnic": {}},
        "relates_to": {"ATTENDEE": [{"name": "INVOLVES", "role": "who"}],
                       "VENUE": [{"name": "HELD_AT", "role": "where"}]},
    },
}}


def _rec_factory(calls):
    @contextmanager
    def cm():
        session = MagicMock()

        def run(query, parameters=None, **kw):
            calls.append((getattr(query, "text", query), parameters))
            result = MagicMock()
            result.__iter__.return_value = iter([])
            return result
        session.run.side_effect = run
        yield session
    return cm


# ── anchor ────────────────────────────────────────────────────────────────────

def test_narrator_is_the_anchor_and_config_wins():
    rows = [ent("a", "ATTENDEE", DAYS, name="Rowan Vale"), ent("b", "ATTENDEE", DAYS, name="Ben")]
    narrator = {"entity_class": "ATTENDEE", "name": "Rowan Vale", "aliases": ["Ro"]}
    cfg = parse_config({}, "demo")
    assert infer_anchors(rows, cfg, 10, narrator) == [{"_id": "a", "name": "Rowan Vale", "rule": "narrator"}]
    by_alias = [ent("a", "ATTENDEE", DAYS, name="Ro"), ent("b", "ATTENDEE", DAYS, name="Ben")]
    assert infer_anchors(by_alias, cfg, 10, narrator)[0]["rule"] == "narrator"
    assert infer_anchors(rows, parse_config({"anchors": ["ben"]}, "demo"), 10, narrator)[0]["rule"] == "config"


def test_narrator_beats_type_self_and_absent_narrator_ignores_type_self():
    rows = [ent("a", "PERSON", DAYS, name="Rowan Vale"), ent("b", "PERSON", DAYS, name="Me", type="self")]
    cfg = parse_config({}, "demo")
    narrator = {"entity_class": "PERSON", "name": "Rowan Vale", "aliases": []}
    assert infer_anchors(rows, cfg, 10, narrator)[0]["_id"] == "a"
    # no narrator: `type: self` is not a rule any more (P8c); day coverage decides
    assert [a["rule"] for a in infer_anchors(rows, cfg, 10, None)] == ["coverage", "coverage"]


def test_narrator_matching_two_entities_falls_through():
    rows = [ent("a", "PERSON", DAYS, name="Rowan"), ent("b", "PERSON", DAYS, name="rowan")]
    narrator = {"entity_class": "PERSON", "name": "Rowan", "aliases": []}
    assert infer_anchors(rows, parse_config({}, "demo"), 10, narrator)[0]["rule"] != "narrator"


# ── transitions ───────────────────────────────────────────────────────────────

def _occ(_id, name, type, date, cls="MILESTONE"):
    return {"_id": _id, "name": name, "cls": cls, "type": type, "date": date}


def test_family_occasions_are_explicit_events():
    ents = [ent("me", "ATTENDEE", DAYS, name="Me")]
    ctx = make_ctx(ents, schema=SCHEMA, anchors={"me"}, anchor_occasions=[
        _occ("o1", "Move to the coast", "Relocation", "2023-05-02"),
        _occ("o2", "Beach day", "picnic", "2023-06-02"),
        _occ("o3", "Undated move", "relocation", None),
    ])
    assert TRANSITIONS.plan(ctx) == ["anchor"]
    found = TRANSITIONS.run(ctx, "anchor")
    labels = [e["label"] for f in found for e in f.card["events"]]
    assert labels == ["Relocation Move to the coast"]
    assert found[0].card["events"][0]["date"] == "2023-05-02"
    assert found[0].subjects == [{"_id": "o1", "name": "Move to the coast", "class": "MILESTONE"}]


def test_verbs_are_ignored_when_the_schema_declares_a_transition_family():
    from test_insights_transitions import rel
    ents = [ent("me", "ATTENDEE", DAYS, name="Me"), ent("org", "ORGANIZATION", DAYS, name="Acme")]
    ctx = make_ctx(ents, schema=SCHEMA, anchors={"me"},
                   anchor_relations=[rel("LEFT", "org", "Acme", "ORGANIZATION", ["2023-03-03"])])
    assert not any(e["kind"] == "explicit" for f in TRANSITIONS.run(ctx, "anchor") for e in f.card["events"])


def test_no_family_means_no_explicit_events():
    from test_insights_transitions import rel
    ents = [ent("me", "ATTENDEE", DAYS, name="Me"), ent("org", "ORGANIZATION", DAYS, name="Acme")]
    ctx = make_ctx(ents, anchors={"me"}, anchor_relations=[rel("LEFT", "org", "Acme", "ORGANIZATION", ["2023-03-03"])])
    found = TRANSITIONS.run(ctx, "anchor")
    assert not any(e["kind"] == "explicit" for f in found for e in f.card["events"])


def test_anchor_occasions_query_and_params():
    assert "r.role = 'who'" in PROJECTIONS["anchor_occasions"]
    assert "coalesce(r._derivation, 'stated') <> 'inferred'" in PROJECTIONS["anchor_occasions"]
    calls = []
    proj = Projector(["demo"], session_factory=_rec_factory(calls))
    runner.load_anchor_occasions(proj, [{"_id": "me"}], SCHEMA)
    cypher, params = calls[0]
    assert params == {"anchors": ["me"], "classes": ["MILESTONE"], "domains": ["demo"]}
    assert "o._valid_from" in cypher
    calls.clear()
    assert runner.load_anchor_occasions(proj, [{"_id": "me"}], {"entity_types": {"A": {}}}) == []
    assert calls == []


# ── classes ───────────────────────────────────────────────────────────────────

def test_communities_use_the_who_role_class():
    schema = {"entity_types": {**SCHEMA["entity_types"], "PERSON": {"kind": "recurrent"}}}
    ents = [ent(f"a{i}", "ATTENDEE", DAYS, name=f"A{i}") for i in range(4)] + \
           [ent(f"p{i}", "PERSON", DAYS, name=f"P{i}") for i in range(4)]
    ctx = make_ctx(ents, schema=schema)
    assert COMMUNITIES.plan(ctx) == ["ATTENDEE"]


ROLELESS = {"entity_types": {"PERSON": {"kind": "recurrent"}, "LOCATION": {"kind": "recurrent"}}}


def test_communities_skips_a_schema_without_roles():
    ents = [ent(f"a{i}", "PERSON", DAYS, name=f"A{i}") for i in range(4)]
    plan = COMMUNITIES.plan(make_ctx(ents, schema=ROLELESS))
    assert isinstance(plan, Skip) and "`who` role class" in plan.reason


def test_same_as_kinship_needs_a_who_class_not_the_name_person():
    ents = [ent("a", "PERSON", DAYS[:4], name="Pop"), ent("b", "PERSON", DAYS[4:8], name="Papa")]
    ctx = make_ctx(ents, schema=ROLELESS, docs_per_period={"2023": 100})
    assert SAME_AS_CANDIDATES.run(ctx, "PERSON") == []


def test_same_as_skips_part_classes_and_kinship_follows_who():
    ents = [ent("a", "ITEM", DAYS, name="Clause one"), ent("b", "ITEM", DAYS, name="Clause one b"),
            ent("c", "ATTENDEE", DAYS[:5], name="Dad"), ent("d", "ATTENDEE", DAYS[5:], name="Father"),
            ent("e", "GADGET", DAYS[:5], name="Dad"), ent("f", "GADGET", DAYS[5:], name="Father")]
    ctx = make_ctx(ents, schema=SCHEMA)
    assert SAME_AS_CANDIDATES.plan(ctx) == ["ATTENDEE", "GADGET"]
    assert [f.stats["rule"] for f in SAME_AS_CANDIDATES.run(ctx, "ATTENDEE")] == ["kinship"]
    assert SAME_AS_CANDIDATES.run(ctx, "GADGET") == []


def test_shared_context_classes():
    ents = [ent("a", "ATTENDEE", DAYS), ent("v", "VENUE", DAYS), ent("g", "GADGET", DAYS), ent("i", "ITEM", DAYS)]
    ctx = make_ctx(ents, schema=SCHEMA)
    assert shared_context_classes(ctx) == {"VENUE", "GADGET"}
    assert shared_context_classes(make_ctx(ents, schema={"entity_types": {"ORGANIZATION": {}, "LOCATION": {}}})) == set()


# ── parts, HAS_MEMBER, stated ─────────────────────────────────────────────────

def test_part_classes_leave_the_profile():
    rows = [{"_id": "i1", "name": "Item", "cls": "ITEM", "days": list(DAYS), "docs": 3},
            {"_id": "a1", "name": "A", "cls": "ATTENDEE", "days": list(DAYS), "docs": 3}]
    _, entities = build_profile(FakeProjector({"entity_evidence": rows}), SCHEMA, parse_config({}, "demo"))
    assert [e._id for e in entities] == ["a1"]


def test_projections_skip_parts_and_inferred():
    # a part list's HAS_MEMBER leaves with its part-class source; a schema's own HAS_MEMBER between named
    # classes (an org unit's members) stays a relationship, so no rel_type filter (kgx_bank_a, 2026-12-12)
    for name in ("relation_triples", "anchor_relations", "entity_edges"):
        text = PROJECTIONS[name]
        assert "HAS_MEMBER" not in text and "coalesce(r._derivation, 'stated') <> 'inferred'" in text
        assert "$skip_classes" in text
    assert "$skip_classes" in PROJECTIONS["entity_evidence"]
    calls = []
    proj = Projector(["demo"], session_factory=_rec_factory(calls), skip_classes={"ITEM"})
    proj.rows("entity_edges")
    proj.rows("entity_evidence")
    assert [c[1] for c in calls] == [{"domains": ["demo"], "skip_classes": ["ITEM"]}] * 2


# ── alias groups ──────────────────────────────────────────────────────────────

def _save_vocab(tmp_path, monkeypatch, entries):
    monkeypatch.setattr(paths, "DOMAIN_VOCABULARY_DIR", tmp_path)
    vocabulary.save(vocabulary.Vocabulary("demo", entries))


def _entry(_id, name, status="accepted", aliases=(), cls="ATTENDEE", **kw):
    return vocabulary.Entry(id=_id, name=name, entity_class=cls, status=status, aliases=list(aliases), **kw)


def test_vocabulary_aliases_become_class_scoped_groups(tmp_path, monkeypatch):
    _save_vocab(tmp_path, monkeypatch, [_entry("v-1", "Rowan Vale", aliases=["Ro"]),
                                        _entry("v-2", "Pending One", "pending", ["PO"])])
    assert vocabulary_alias_groups("demo", "ATTENDEE") == [frozenset({"rowan vale", "ro"})]
    assert vocabulary_alias_groups("demo", "VENUE") == []


def test_vocabulary_alias_pairs_carry_their_own_rule_even_without_kinship(tmp_path, monkeypatch):
    _save_vocab(tmp_path, monkeypatch, [_entry("v-1", "Harbour Hall", aliases=["The Pier"], cls="VENUE")])
    ents = [ent("a", "VENUE", DAYS[:5], name="Harbour Hall"), ent("b", "VENUE", DAYS[5:], name="The Pier")]
    ctx = make_ctx(ents, schema=SCHEMA)
    assert [f.stats["rule"] for f in SAME_AS_CANDIDATES.run(ctx, "VENUE")] == ["vocabulary_alias"]


# ── review fixes ──────────────────────────────────────────────────────────────

def test_narrator_in_two_child_domains_anchors_both():
    rows = [ent("a", "ATTENDEE", DAYS, name="Rowan Vale", key="rowan vale|ATTENDEE|demo.one"),
            ent("b", "ATTENDEE", DAYS, name="Rowan  Vale", key="rowan vale|ATTENDEE|demo.two")]
    narrator = {"entity_class": "ATTENDEE", "name": "Rowan Vale", "aliases": []}
    got = infer_anchors(rows, parse_config({}, "demo"), 10, narrator)
    assert [a["_id"] for a in got] == ["a", "b"] and {a["rule"] for a in got} == {"narrator"}
    twins = rows + [ent("c", "ATTENDEE", DAYS, name="Rowan Vale", key="rowan vale|ATTENDEE|demo.one")]
    assert all(a["rule"] != "narrator" for a in infer_anchors(twins, parse_config({}, "demo"), 10, narrator))


def test_unmatched_narrator_is_logged():
    from loguru import logger
    seen = []
    sink = logger.add(lambda m: seen.append(str(m)), level="WARNING")
    try:
        narrator_anchor([ent("a", "ATTENDEE", DAYS, name="Ben")],
                        {"entity_class": "ATTENDEE", "name": "Rowan Vale", "aliases": []})
    finally:
        logger.remove(sink)
    assert any("matches no" in m for m in seen)


def test_anchor_occasion_rows_drop_undated_and_default_dated():
    proj = FakeProjector({"anchor_occasions": [
        {"_id": "o1", "name": "Move", "cls": "MILESTONE", "type": "relocation", "valid_from": "2023-05-02",
         "precision": "day", "time_source": "property"},
        {"_id": "o2", "name": "Doc dated", "cls": "MILESTONE", "type": "relocation", "valid_from": "2023-06-02",
         "precision": "none", "time_source": "document_label"},
        {"_id": "o3", "name": "Defaulted", "cls": "MILESTONE", "type": "relocation", "valid_from": "2023-07-02",
         "precision": "day", "time_source": "default_ingestion"},
    ]})
    got = runner.load_anchor_occasions(proj, [{"_id": "me"}], SCHEMA)
    assert [o["_id"] for o in got] == ["o1"]
    text = PROJECTIONS["anchor_occasions"]
    assert "o._valid_precision" in text and "coalesce(o._derivation, 'stated') <> 'inferred'" in text


def test_classless_entities_are_not_dropped_by_the_skip_filter():
    for name in ("entity_evidence", "relation_triples", "anchor_relations", "entity_edges",
                 "property_stats", "open_conflicts"):
        text = PROJECTIONS[name]
        assert "$skip_classes" in text
        assert "NOT coalesce(" in text and "NOT e.entity_class IN" not in text and "NOT a.entity_class IN" not in text


def test_communities_skip_a_small_first_who_class():
    schema = {"entity_types": {**SCHEMA["entity_types"]}}
    schema["entity_types"]["ATTENDEE"] = {"kind": "recurrent"}
    schema["entity_types"]["GUEST"] = {"kind": "recurrent"}
    schema["entity_types"]["MILESTONE"] = {**SCHEMA["entity_types"]["MILESTONE"], "relates_to": {
        "ATTENDEE": [{"name": "INVOLVES", "role": "who"}, {"name": "ALSO", "role": "who"}],
        "GUEST": [{"name": "INVITES", "role": "who"}]}}
    ents = [ent("a0", "ATTENDEE", DAYS, name="A0")] + [ent(f"g{i}", "GUEST", DAYS, name=f"G{i}") for i in range(4)]
    assert COMMUNITIES.plan(make_ctx(ents, schema=schema)) == ["GUEST"]


# ── runner wiring ─────────────────────────────────────────────────────────────

def _env(tmp_path, monkeypatch, schema):
    monkeypatch.setattr(paths, "INSIGHTS_DIR", tmp_path / "insights")
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(paths, "DOMAIN_INSIGHTS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(paths, "DOMAIN_VOCABULARY_DIR", tmp_path / "vocab")
    monkeypatch.setattr(runner, "load_schema", lambda d: schema)
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "demo.yaml").write_text("min_period_docs: 5\nnarrate: false\n")


def _tables():
    days = [f"2023-{m:02d}-{d:02d}" for m in (1, 6) for d in range(1, 11)]
    rows = [{"_id": "a1", "name": "Rowan Vale", "cls": "ATTENDEE", "type": None, "days": days, "docs": 20,
             "key": "rowan vale|ATTENDEE|demo"}]
    rows += [{"_id": f"x{i}", "name": f"X{i}", "cls": "ATTENDEE", "type": None, "days": days, "docs": 20,
              "key": f"x{i}|ATTENDEE|demo"} for i in range(3)]
    rows.append({"_id": "i1", "name": "Item", "cls": "ITEM", "type": None, "days": days, "docs": 5, "key": "i|ITEM|demo"})
    docs = [{"id": f"d{i}", "valid_from": d, "time_source": "document_label"} for i, d in enumerate(days)]
    return {"entity_evidence": rows, "documents": docs, "property_stats": [], "relation_triples": [],
            "open_conflicts": []}


def test_refresh_passes_skip_classes_and_narrator(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch, SCHEMA)
    monkeypatch.setattr(runner, "_hashes", lambda d: {"schema": "s"})
    monkeypatch.setattr(runner, "domain_narrator",
                        lambda d: {"entity_class": "ATTENDEE", "name": "Rowan Vale", "aliases": []})
    calls = []
    proj = runner.projector_for("demo", SCHEMA, session_factory=_rec_factory(calls))
    assert proj.skip_classes == ["ITEM"]
    result = runner.refresh("demo", projector=FakeProjector(_tables()), now="2026-10-17T09:00:00Z")
    assert result["anchors"] == [{"_id": "a1", "name": "Rowan Vale", "rule": "narrator"}]
    proj.rows("entity_edges")
    assert calls[0][1] == {"domains": ["demo"], "skip_classes": ["ITEM"]}


def test_fingerprint_follows_the_narrator_and_accepted_aliases(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch, SCHEMA)
    narrator = {"entity_class": "ATTENDEE", "name": "Rowan Vale", "aliases": []}
    state = {"narrator": narrator}
    monkeypatch.setattr(runner, "domain_narrator", lambda d: state["narrator"])
    monkeypatch.setattr(runner, "_hashes", lambda d: {"schema": "s", "vocabulary": runner._vocabulary_hash(d)})

    def go(now):
        return runner.refresh("demo", projector=FakeProjector(_tables()), now=now)["status"]

    assert go("2026-10-17T09:00:00Z") == "written"
    assert go("2026-10-17T10:00:00Z") == "up_to_date"
    state["narrator"] = {**narrator, "aliases": ["Ro"]}
    assert go("2026-10-17T11:00:00Z") == "written"
    assert go("2026-10-17T12:00:00Z") == "up_to_date"
    _save_vocab(tmp_path / "vocab", monkeypatch, [_entry("v-1", "Harbour Hall", aliases=["Pier"], cls="VENUE")])
    assert go("2026-10-17T13:00:00Z") == "written"
    _save_vocab(tmp_path / "vocab", monkeypatch,
                [_entry("v-1", "Harbour Hall", aliases=["Pier"], cls="VENUE", documents=9)])
    assert go("2026-10-17T14:00:00Z") == "up_to_date"  # a field insights does not read


def test_entity_evidence_folds_link_members_into_their_canonical():
    # P7b Task 8e: a SAME_AS link member is not a row; its days and documents join its canonical's
    text = " ".join(PROJECTIONS["entity_evidence"].split())
    from artmind import graph_query as gq
    scope = lambda v: f"{v}._domain IN $domains"
    assert " ".join(gq.member_hidden("e", scope).split()) in text
    assert " ".join(gq.members_pattern("e", "x").split()) + "-[:AGGREGATES]->(o:Observation)" in text
    assert " ".join(gq.member_of("x", "e", scope).split()) in text   # a double-linked member counts once
    assert "-[:SAME_AS {mode: 'link'}]->" in text
    assert "$domains" in text and "$skip_classes" in text
