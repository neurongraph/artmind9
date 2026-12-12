"""P6 Task 5: insights read the schema's roles, families, identity kinds and the narrator."""

from contextlib import contextmanager
from unittest.mock import MagicMock

import paths
from _insights_helpers import FakeProjector, ent, make_ctx
from artmind.insights import runner
from artmind.insights.config import parse_config
from artmind.insights.detectors.communities import COMMUNITIES
from artmind.insights.detectors.same_as import SAME_AS_CANDIDATES, load_alias_groups
from artmind.insights.detectors.transitions import TRANSITIONS
from artmind.insights.narrate import shared_context_classes
from artmind.insights.profile import build_profile, infer_anchors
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


def test_narrator_beats_type_self_and_absent_narrator_keeps_legacy():
    rows = [ent("a", "PERSON", DAYS, name="Rowan Vale"), ent("b", "PERSON", DAYS, name="Me", type="self")]
    cfg = parse_config({}, "demo")
    narrator = {"entity_class": "PERSON", "name": "Rowan Vale", "aliases": []}
    assert infer_anchors(rows, cfg, 10, narrator)[0]["_id"] == "a"
    assert infer_anchors(rows, cfg, 10, None) == [{"_id": "b", "name": "Me", "rule": "type=self"}]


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


def test_verbs_remain_the_fallback_without_a_family():
    from test_insights_transitions import ctx_for
    found = TRANSITIONS.run(ctx_for(), "anchor")
    assert any(e["label"] == "left Acme" for f in found for e in f.card["events"])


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


def test_communities_legacy_person_without_roles():
    ents = [ent(f"a{i}", "PERSON", DAYS, name=f"A{i}") for i in range(4)]
    assert COMMUNITIES.plan(make_ctx(ents)) == ["PERSON"]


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
    assert shared_context_classes(make_ctx(ents)) == {"ORGANIZATION", "LOCATION"}


# ── parts, HAS_MEMBER, stated ─────────────────────────────────────────────────

def test_part_classes_leave_the_profile():
    rows = [{"_id": "i1", "name": "Item", "cls": "ITEM", "days": list(DAYS), "docs": 3},
            {"_id": "a1", "name": "A", "cls": "ATTENDEE", "days": list(DAYS), "docs": 3}]
    _, entities = build_profile(FakeProjector({"entity_evidence": rows}), SCHEMA, parse_config({}, "demo"))
    assert [e._id for e in entities] == ["a1"]


def test_projections_skip_parts_has_member_and_inferred():
    for name in ("relation_triples", "anchor_relations", "entity_edges"):
        text = PROJECTIONS[name]
        assert "'HAS_MEMBER'" in text and "coalesce(r._derivation, 'stated') <> 'inferred'" in text
        assert "$skip_classes" in text
    assert "$skip_classes" in PROJECTIONS["entity_evidence"]
    calls = []
    proj = Projector(["demo"], session_factory=_rec_factory(calls), skip_classes={"ITEM"})
    proj.rows("entity_edges")
    proj.rows("entity_evidence")
    assert [c[1] for c in calls] == [{"domains": ["demo"], "skip_classes": ["ITEM"]}] * 2


# ── alias groups ──────────────────────────────────────────────────────────────

def test_vocabulary_aliases_become_groups(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DOMAIN_VOCABULARY_DIR", tmp_path)
    vocab = vocabulary.Vocabulary("demo", [
        vocabulary.Entry(id="v-1", name="Rowan Vale", entity_class="ATTENDEE", status="accepted", aliases=["Ro"]),
        vocabulary.Entry(id="v-2", name="Pending One", entity_class="ATTENDEE", status="pending", aliases=["PO"]),
    ])
    vocabulary.save(vocab)
    groups = load_alias_groups(domain="demo")
    assert frozenset({"rowan vale", "ro"}) in groups
    assert not any("po" in g for g in groups)
