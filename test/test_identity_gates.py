"""Identity gates (spec 2026-11-15 §5.3). Recorder-based: assert on what was sent. Invented names."""
from unittest.mock import patch

import pytest
from _insights_helpers import ent, make_ctx
from _neo4j_recorder import Recorder

from artmind import conflicts, identity, identity_classes, refine_graph, sameas
from artmind.insights.detectors.same_as import SAME_AS_CANDIDATES

SCHEMA = {"entity_types": {"PERSON": {"kind": "recurrent"}, "EMOTION": {"kind": "recurrent", "identity": "category"},
                           "ACTIVITY": {"kind": "occurrent", "identity": "occasion"}}}


@pytest.fixture
def schema(monkeypatch):
    monkeypatch.setattr(sameas, "_schema_for", lambda domain: SCHEMA)


def test_named_classes():
    assert identity_classes.named_classes(SCHEMA) == {"PERSON", "EMOTION"}


# ── sameas.propose: the central guard ───────────────────────────────────────


def test_propose_refuses_occasions_on_different_days(schema):
    rec = Recorder()
    pid = sameas.propose(rec, ("tennis~2024-03-30", "ACTIVITY", "pj"), [("tennis match~2024-04-02", "ACTIVITY", "pj")],
                         source="test")
    assert pid is None and not rec.queries_containing("MERGE (p:SameAsProposal")


@pytest.mark.parametrize("coarse", ["tennis~2024-03", "tennis~2024-Q1", "tennis~2024-H1", "tennis~2024"])
def test_propose_refuses_a_coarse_occasion_with_a_day_inside_it(schema, coarse):
    """A month (quarter, half, year) occasion is not any day in it (amendment Q3, 2026-11-18)."""
    rec = Recorder()
    assert sameas.identity_refusal((coarse, "ACTIVITY", "pj"), [("tennis~2024-03-01", "ACTIVITY", "pj")],
                                   schema_for=lambda d: SCHEMA) == "identity:occasion (different dates)"
    assert sameas.propose(rec, (coarse, "ACTIVITY", "pj"), [("tennis~2024-03-01", "ACTIVITY", "pj")],
                          source="test") is None
    assert rec.calls == []


def test_propose_accepts_variants_of_one_month(schema):
    rec = Recorder()
    assert sameas.propose(rec, ("tennis~2024-03", "ACTIVITY", "pj"), [("tennis match~2024-03", "ACTIVITY", "pj")],
                          source="test")
    (_, params), = rec.queries_containing("MERGE (p:SameAsProposal")
    assert params["canonical"] == "tennis~2024-03|ACTIVITY|pj"


def test_propose_refuses_a_dated_and_an_undated_occasion(schema):
    rec = Recorder()
    assert sameas.propose(rec, ("tennis~2024-03-30", "ACTIVITY", "pj"), [("tennis match", "ACTIVITY", "pj")],
                          source="test") is None
    assert rec.calls == []


def test_propose_accepts_same_day_variants(schema):
    rec = Recorder()
    pid = sameas.propose(rec, ("tennis~2024-03-30", "ACTIVITY", "pj"), [("tennis match~2024-03-30", "ACTIVITY", "pj")],
                         source="test")
    (cypher, params), = rec.queries_containing("MERGE (p:SameAsProposal")
    assert pid == params["id"]
    assert params["members"] == ["tennis match~2024-03-30|ACTIVITY|pj", "tennis~2024-03-30|ACTIVITY|pj"]
    assert params["canonical"] == "tennis~2024-03-30|ACTIVITY|pj"


def test_propose_refuses_category_members(schema):
    rec = Recorder()
    assert sameas.propose(rec, ("calm", "EMOTION", "pj"), [("serenity", "EMOTION", "pj")], source="t") is None
    assert rec.calls == []


def test_propose_accepts_name_members(schema):
    rec = Recorder()
    sameas.propose(rec, ("alex rivera", "PERSON", "pj"), [("alex", "PERSON", "pj")], source="t")
    (_, params), = rec.queries_containing("MERGE (p:SameAsProposal")
    assert params["members"] == ["alex rivera|PERSON|pj", "alex|PERSON|pj"]


def test_identity_reads_each_members_own_domain():
    seen = []

    def schema_for(domain):
        seen.append(domain)
        return SCHEMA if domain == "pj" else {"entity_types": {"EMOTION": {"kind": "recurrent"}}}

    # EMOTION is a category in pj, a name class in work: the pj member refuses the group.
    assert sameas.identity_refusal(("calm", "EMOTION", "work"), [("calm", "EMOTION", "pj")],
                                   schema_for=schema_for) == "identity:category (EMOTION)"
    assert sameas.identity_refusal(("calm", "EMOTION", "work"), [("calm", "EMOTION", "work2")],
                                   schema_for=schema_for) is None
    assert seen.count("pj") == 1  # one read per domain per call


def test_approve_rechecks_an_old_cross_day_proposal(schema):
    proposal = {"id": "p1", "status": "open", "canonical": "tennis~2024-03-30|ACTIVITY|pj",
                "members": ["tennis match~2024-04-02|ACTIVITY|pj", "tennis~2024-03-30|ACTIVITY|pj"]}
    with patch("artmind.sameas.get_proposal", return_value=proposal), \
         patch("artmind.same_as.load_groups", return_value=[]):
        with pytest.raises(ValueError, match="different dates"):
            sameas.approve("p1", dry_run=True)


# ── refine_graph: clustering and counting ───────────────────────────────────


def test_refine_graph_counts_identity_refusals(schema, monkeypatch):
    def respond(cypher, params):
        if "collect(DISTINCT e.entity_class)" in cypher:
            return [{"name": n, "classes": ["ACTIVITY"]} for n in params["names"]]
        if "collect(DISTINCT e.key)" in cypher:
            day = {"Tennis": "2024-03-30", "Tennis match": "2024-04-02"}
            return [{"name": n, "keys": [f"{n.lower()}~{day[n]}|ACTIVITY|pj"]} for n in params["names"]]
        return []

    rec = Recorder(respond)
    monkeypatch.setattr(refine_graph, "neo4j_session", lambda: rec)
    result = refine_graph.propose_merges({"Tennis match": "Tennis"}, "pj", "m")
    assert result["stats"]["skipped_identity"] == 1 and result["stats"]["proposed"] == 0
    assert result["proposal_ids"] == [] and not rec.queries_containing("SameAsProposal")


def test_refine_graph_clusters_no_category_names(schema, monkeypatch):
    rows = [{"name": "Calm", "entity_class": "EMOTION", "domain": "pj"},
            {"name": "Calmness", "entity_class": "EMOTION", "domain": "pj"},
            {"name": "Alex", "entity_class": "PERSON", "domain": "pj"},
            {"name": "Alexx", "entity_class": "PERSON", "domain": "pj"}]
    rec = Recorder(lambda cypher, params: rows if "RETURN DISTINCT e.name" in cypher else [])
    monkeypatch.setattr(refine_graph, "neo4j_session", lambda: rec)
    clustered = []
    monkeypatch.setattr(refine_graph, "llm_merge_cluster",
                        lambda cluster, model, timeout: clustered.append(sorted(cluster)) or {})
    monkeypatch.setattr("utils.functions.load_env", lambda: {})
    refine_graph.refine_graph("pj", None, "m", 0.7, dry_run=True, output_file=None, from_file=None)
    (fetch, params), = rec.queries_containing("RETURN DISTINCT e.name")
    assert "e._domain AS domain" in fetch and params["domain"] == "pj"
    assert clustered == [["Alex", "Alexx"]]


# ── conflicts.candidate_pairs ───────────────────────────────────────────────


def test_candidate_pairs_skip_categories_and_pair_occasions_on_one_day(schema, monkeypatch):
    sources = [{"id": "s1", "name": "Tennis", "entity_class": "ACTIVITY", "domain": "pj",
                "embedding": [0.1], "key": "tennis~2024-03-30|ACTIVITY|pj"}]
    neighbours = [
        {"id": "n1", "name": "Tennis match", "domain": "pj.b", "key": "tennis match~2024-03-30|ACTIVITY|pj.b",
         "score": 0.9},
        {"id": "n2", "name": "Tennis", "domain": "pj.b", "key": "tennis~2024-04-02|ACTIVITY|pj.b", "score": 0.95},
    ]
    rec = Recorder(lambda cypher, params: neighbours if "SEARCH node IN" in cypher else sources)
    monkeypatch.setattr(conflicts, "neo4j_session", lambda: rec)
    pairs = conflicts.candidate_pairs(["pj", "pj.b"], None, sim_threshold=0.5, max_pairs=10)
    assert [p["id_b"] for p in pairs] == ["n1"]
    (fetch, params), = [(c, p) for c, p in rec.calls if "SEARCH node IN" not in c]
    assert "NOT e.entity_class IN coalesce($categories[e._domain], [])" in fetch
    assert params["categories"] == {"pj": ["EMOTION"], "pj.b": ["EMOTION"]}
    (ann, ann_params), = rec.queries_containing("SEARCH node IN")
    assert "NOT node.entity_class IN coalesce($categories[node._domain], [])" in ann
    assert ann_params["categories"] == params["categories"]


def test_detect_conflicts_from_file_counts_identity_refusals(schema, monkeypatch, tmp_path):
    import json

    rec = Recorder()
    monkeypatch.setattr(conflicts, "neo4j_session", lambda: rec)
    item = {"pair": {"id_a": "a", "id_b": "b", "name_a": "Tennis", "name_b": "Tennis match",
                     "key_a": "tennis~2024-03-30|ACTIVITY|pj", "key_b": "tennis match~2024-04-02|ACTIVITY|pj"},
            "verdict": {"verdict": "same_entity_consistent", "aspect": "x"}, "evidence_a": [], "evidence_b": []}
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"conflicts": [item]}))
    report = conflicts.detect_conflicts(["pj"], from_file=path)
    assert report["stats"] == {"materialized": 0, "skipped_identity": 1}
    assert not rec.queries_containing("SameAsProposal")


# ── twins ───────────────────────────────────────────────────────────────────


def test_twins_skip_occasion_and_category_rows():
    rows = [{"entity": {"_id": i, "name": "Tennis", "entity_class": "ACTIVITY"}} for i in ("a", "b")]
    rows += [{"entity": {"_id": i, "name": "Calm", "entity_class": "EMOTION"}} for i in ("e", "f")]
    rows += [{"entity": {"_id": i, "name": "Alex", "entity_class": "PERSON"}} for i in ("c", "d")]
    groups = identity.twin_groups(rows, schema=SCHEMA)
    assert [g["entity_class"] for g in groups] == ["PERSON"]
    assert len(identity.twin_groups(rows)) == 3  # without a schema, nothing is gated


# ── the insights same-as detector ───────────────────────────────────────────


def test_detector_plans_no_category_class():
    ents = [ent("e1", "EMOTION", ["2023-01-01"], name="Calm"), ent("e2", "EMOTION", ["2023-01-02"], name="Calmness"),
            ent("p1", "PERSON", ["2023-01-01"], name="Alex"), ent("p2", "PERSON", ["2023-01-02"], name="Alexx"),
            ent("a1", "ACTIVITY", ["2023-01-01"], name="Tennis"), ent("a2", "ACTIVITY", ["2023-01-02"], name="Tennis")]
    ctx = make_ctx(ents, schema=SCHEMA)
    assert SAME_AS_CANDIDATES.plan(ctx) == ["ACTIVITY", "PERSON"]


def test_detector_pairs_occasions_only_on_one_date():
    """Paired by the key's date token, as `sameas` refuses: a month occasion never pairs with
    a day in it, though both are evidenced by one document date."""
    ents = [ent("a1", "ACTIVITY", ["2023-01-01"], name="Tennis", key="tennis~2023-01-01|ACTIVITY|pj"),
            ent("a2", "ACTIVITY", ["2023-01-01"], name="Tennis match", key="tennis match~2023-01-01|ACTIVITY|pj"),
            ent("a3", "ACTIVITY", ["2023-01-05"], name="Tennis", key="tennis~2023-01-05|ACTIVITY|pj"),
            ent("a4", "ACTIVITY", ["2023-01-01"], name="Tennis", key="tennis~2023-01|ACTIVITY|pj"),
            ent("a5", "ACTIVITY", ["2023-01-01"], name="Tennis match", key="tennis match~2023-01|ACTIVITY|pj")]
    ctx = make_ctx(ents, schema=SCHEMA, docs_per_period={"2023": 100})
    found = SAME_AS_CANDIDATES.run(ctx, "ACTIVITY")
    assert sorted(sorted(s["_id"] for s in f.subjects) for f in found) == [["a1", "a2"], ["a4", "a5"]]


def test_twins_still_fire_for_a_class_the_schema_does_not_declare():
    rows = [{"entity": {"_id": i, "name": "Kestrel", "entity_class": "VESSEL"}} for i in ("a", "b")]
    assert [g["entity_class"] for g in identity.twin_groups(rows, schema=SCHEMA)] == ["VESSEL"]
    assert [g["entity_class"] for g in identity.twin_groups(rows, schema={})] == ["VESSEL"]


def test_refine_graph_proposes_each_shared_day_of_an_occasion(schema, monkeypatch):
    keys = {"Tennis": ["tennis~2024-03-30|ACTIVITY|pj", "tennis~2024-04-02|ACTIVITY|pj",
                       "tennis~2024-04-09|ACTIVITY|pj"],
            "Tennis match": ["tennis match~2024-03-30|ACTIVITY|pj", "tennis match~2024-04-09|ACTIVITY|pj"],
            "Tennis game": ["tennis game~2024-05-01|ACTIVITY|pj"]}

    def respond(cypher, params):
        if "collect(DISTINCT e.entity_class)" in cypher:
            return [{"name": n, "classes": ["ACTIVITY"]} for n in params["names"]]
        if "collect(DISTINCT e.key)" in cypher:
            return [{"name": n, "keys": keys[n]} for n in params["names"]]
        return []

    rec = Recorder(respond)
    monkeypatch.setattr(refine_graph, "neo4j_session", lambda: rec)
    result = refine_graph.propose_merges({"Tennis match": "Tennis", "Tennis game": "Tennis"}, "pj", "m")
    sent = [(p["canonical"], p["members"]) for _, p in rec.queries_containing("MERGE (p:SameAsProposal")]
    assert sent == [
        ("tennis~2024-03-30|ACTIVITY|pj", ["tennis match~2024-03-30|ACTIVITY|pj", "tennis~2024-03-30|ACTIVITY|pj"]),
        ("tennis~2024-04-09|ACTIVITY|pj", ["tennis match~2024-04-09|ACTIVITY|pj", "tennis~2024-04-09|ACTIVITY|pj"]),
    ]
    assert result["stats"]["proposed"] == 2
    assert result["stats"]["skipped_identity"] == 1  # "Tennis game" shares no day
    assert result["stats"]["skipped_ambiguous"] == 0


def test_refine_graph_never_groups_a_month_with_a_day_in_it(schema, monkeypatch):
    keys = {"Tennis": ["tennis~2024-03-01|ACTIVITY|pj", "tennis~2024-04|ACTIVITY|pj"],
            "Tennis match": ["tennis match~2024-03|ACTIVITY|pj", "tennis match~2024-04|ACTIVITY|pj"]}

    def respond(cypher, params):
        if "collect(DISTINCT e.entity_class)" in cypher:
            return [{"name": n, "classes": ["ACTIVITY"]} for n in params["names"]]
        if "collect(DISTINCT e.key)" in cypher:
            return [{"name": n, "keys": keys[n]} for n in params["names"]]
        return []

    rec = Recorder(respond)
    monkeypatch.setattr(refine_graph, "neo4j_session", lambda: rec)
    refine_graph.propose_merges({"Tennis match": "Tennis"}, "pj", "m")
    sent = [(p["canonical"], p["members"]) for _, p in rec.queries_containing("MERGE (p:SameAsProposal")]
    assert sent == [("tennis~2024-04|ACTIVITY|pj", ["tennis match~2024-04|ACTIVITY|pj", "tennis~2024-04|ACTIVITY|pj"])]


def test_schema_for_parses_a_schema_once_until_it_changes(tmp_path, monkeypatch):
    import os

    import paths
    import artmind.schema_validate as schema_validate

    (tmp_path / "pj_schema.yaml").write_text("name: pj\nentity_types:\n  PERSON: {kind: recurrent}\n")
    monkeypatch.setattr(paths, "DOMAIN_SCHEMAS_DIR", tmp_path)
    monkeypatch.setattr(sameas, "_SCHEMA_CACHE", {})
    reads = []
    real = schema_validate.family_schema
    monkeypatch.setattr(schema_validate, "family_schema", lambda d, schemas_dir=None: reads.append(d) or real(
        d, schemas_dir=schemas_dir))
    for _ in range(3):
        sameas.identity_refusal(("a", "PERSON", "pj"), [("b", "PERSON", "pj")])
    assert reads == ["pj"]
    path = tmp_path / "pj_schema.yaml"
    path.write_text("name: pj\nentity_types:\n  PERSON: {kind: recurrent, identity: category}\n")
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 10**9))
    assert sameas.identity_refusal(("a", "PERSON", "pj"), [("b", "PERSON", "pj")]) == "identity:category (PERSON)"
    assert reads == ["pj", "pj"]


def test_candidate_pairs_exclude_part_classes(monkeypatch):
    monkeypatch.setattr(sameas, "_schema_for", lambda domain: PART_SCHEMA)
    rec = Recorder(lambda cypher, params: [])
    monkeypatch.setattr(conflicts, "neo4j_session", lambda: rec)
    conflicts.candidate_pairs(["pj"], None, sim_threshold=0.5, max_pairs=10)
    (fetch, params), = rec.calls
    assert "NOT e.entity_class IN coalesce($categories[e._domain], [])" in fetch
    assert params["categories"] == {"pj": ["PROVISION"]}


# ── identity: part (spec 2026-12-10 §7.1) ────────────────────────────────────

PART_SCHEMA = {"entity_types": {
    "PERSON": {"kind": "recurrent"},
    "PROVISION": {"kind": "recurrent", "identity": "part", "types": ["rule"]},
}}


def test_twins_skip_part_classes():
    rows = [
        {"entity": {"_id": "a", "name": "Escalation", "entity_class": "PROVISION"}},
        {"entity": {"_id": "b", "name": "Escalation", "entity_class": "PROVISION"}},
    ]
    assert identity.twin_groups(rows, schema=PART_SCHEMA) == []


def test_sameas_refuses_parts():
    refusal = sameas.identity_refusal(("Escalation", "PROVISION", "d"), [("Escalation", "PROVISION", "d")],
                                      schema_for=lambda d: PART_SCHEMA)
    assert refusal == "identity:part (PROVISION)"


def test_vocabulary_classes_exclude_parts():
    assert identity_classes.named_classes(PART_SCHEMA) == {"PERSON"}


def test_identity_tools_gate_is_the_single_gate(monkeypatch):
    from artmind import schema_validate as sv

    # Pretend the gate also excludes `category`: the set and the same-as refusal both follow it.
    monkeypatch.setattr(sv, "identity_tools_apply", lambda schema, cls: sv.class_identity(schema, cls) != "category")
    assert sv.classes_without_identity_tools(SCHEMA) == {"EMOTION"}
    assert sv.classes_without_identity_tools(PART_SCHEMA) == set()
    assert sameas.identity_refusal(("Escalation", "PROVISION", "d"), [("Escalation", "PROVISION", "d")],
                                   schema_for=lambda d: PART_SCHEMA) is None
    assert sameas.identity_refusal(("calm", "EMOTION", "d"), [], schema_for=lambda d: SCHEMA) \
        == "identity:category (EMOTION)"


# ── link mode (P7b): an undated or coarser twin of one dated canonical ──────

from artmind.sameas import identity_refusal  # noqa: E402
from artmind.twins import token_contains  # noqa: E402

D = ("tennis~2024-03-30", "ACTIVITY", "pj")


@pytest.mark.parametrize("member", ["tennis#d-aaaaaaaaaa", "tennis~2024-03", "tennis~2024-Q1", "tennis~2024-H1", "tennis~2024"])
def test_link_accepts_undated_or_containing_member(schema, member):
    assert identity_refusal(D, [(member, "ACTIVITY", "pj")], mode="link") is None


@pytest.mark.parametrize("member,reason", [
    ("tennis~2024-04", "link member dated outside its canonical"),
    ("tennis~2024-03-30", "link member dated outside its canonical"),   # equal day: a merge, not a link
])
def test_link_refuses_other_dates(schema, member, reason):
    assert identity_refusal(D, [(member, "ACTIVITY", "pj")], mode="link") == f"identity:occasion ({reason})"


def test_link_needs_a_dated_canonical(schema):
    undated = ("tennis#d-bbbbbbbbbb", "ACTIVITY", "pj")
    assert identity_refusal(undated, [("tennis#d-aaaaaaaaaa", "ACTIVITY", "pj")], mode="link") == \
        "identity:occasion (link needs a dated canonical)"


def test_merge_mode_is_unchanged(schema):
    assert identity_refusal(D, [("tennis#d-aaaaaaaaaa", "ACTIVITY", "pj")]) == "identity:occasion (different dates)"


def test_link_across_classes_or_domain_families_is_refused(schema):
    assert identity_refusal(D, [("tennis#d-aaaaaaaaaa", "PERSON", "pj")], mode="link") == \
        "identity:occasion (link across classes)"
    assert identity_refusal(D, [("tennis#d-aaaaaaaaaa", "ACTIVITY", "ops")], mode="link") == \
        "identity:occasion (link across classes)"


def test_link_within_one_domain_family_is_accepted(schema):
    assert identity_refusal(D, [("tennis#d-aaaaaaaaaa", "ACTIVITY", "pj.sub")], mode="link") is None


def test_a_category_class_in_link_mode_is_still_refused(schema):
    assert identity_refusal(("calm", "EMOTION", "pj"), [("calm down", "EMOTION", "pj")], mode="link") == \
        "identity:category (EMOTION)"


def test_a_name_class_keeps_its_rule_in_link_mode(schema):
    assert identity_refusal(("dana ortiz", "PERSON", "pj"), [("d. ortiz", "PERSON", "pj")], mode="link") is None


def test_token_contains():
    assert token_contains("2026-07", "2026-07-02") and token_contains("2026", "2026-Q3")
    assert token_contains("2026-Q3", "2026-08") and token_contains("2026-H2", "2026-Q4")
    assert not token_contains("2026-07", "2026-07") and not token_contains("2026-06", "2026-07-02")
    assert not token_contains("2026-07-02", "2026-07")


def test_link_refuses_a_canonical_whose_token_does_not_parse(schema):
    assert identity_refusal(("tennis~garbage", "ACTIVITY", "pj"), [("tennis#d-aaaaaaaaaa", "ACTIVITY", "pj")],
                            mode="link") == "identity:occasion (link needs a dated canonical)"
