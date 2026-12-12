"""Undated occasion twins (P7b): evidence and decisions, pure functions on invented rows."""
from artmind import twins


def row(_id, name, token, *, doc_dates=("2026-03-06",), who=(), props=None, valid_from=None):
    return {"_id": _id, "key": f"{name}{'~' + token if token else '#d-aaaaaaaaaa'}|ASSESSMENT|ops",
            "name": name, "cls": "ASSESSMENT", "domain": "ops", "token": token,
            "valid_from": valid_from or (token if token else None), "doc_dates": list(doc_dates),
            "who_where": list(who), "about": ["case"], "props": props or {}, "linked": False}


DATED_40 = row("c40", "security logs identify 40 affected customers", "2026-03-02", who=["sec"],
               props={"count": 40, "source_team": "Security"})
DATED_38 = row("c38", "ops finds 38 confirmed customers", "2026-03-04", who=["ops"],
               props={"count": 38, "source_team": "Ops"})


def test_shared_who_and_equal_values_link_automatically():
    undated = row("u40", "initial security count of affected customers", None, who=["sec"],
                  props={"count": 40, "source_team": "Security"})
    d = twins.decide(undated, [DATED_40, DATED_38])
    assert d.action == "link" and d.canonical["_id"] == "c40"
    assert d.evidence["who_where"] and d.evidence["values"] == 2 and d.evidence["values_differ"] == 0


def test_a_different_value_rules_a_candidate_out():
    undated = row("u", "security count", None, who=["sec"], props={"count": 41})
    assert twins.decide(undated, [DATED_40]).action == "none"


def test_a_value_whose_words_contain_the_other_is_compatible_not_a_contradiction():
    undated = row("u40", "security potential impact count of 40", None, who=["sec"],
                  props={"count": 40, "source_team": "Security", "basis": "potentially affected"})
    dated = row("c40", "security logs identify 40 affected customers", "2026-03-02", who=["sec"],
                props={"count": 40, "source_team": "Security", "basis": "potentially affected customers"})
    ev = twins.score(undated, dated)
    assert ev["values"] == 2 and ev["values_differ"] == 0 and ev["values_compatible"] == 1
    assert twins.decide(undated, [dated]).action == "link"


def test_numbers_and_one_word_codes_must_match_exactly():
    assert not twins.values_compatible("120", "120 customers")
    assert not twins.values_compatible("pending", "pending review")
    assert not twins.values_compatible(40, 41)
    assert twins.values_compatible("Service disabled and logs preserved",
                                   "Customer-document export service disabled and logs preserved")
    assert not twins.values_compatible("reconciliation finding", "forensic referral")


def test_an_exact_name_links_without_roles():
    a = row("u", "service disabled and logs preserved", None)
    b = row("c", "service disabled and logs preserved", "2026-03-02")
    assert twins.decide(a, [b]).action == "link"


def test_similar_name_without_roles_is_a_proposal():
    a = row("u", "removal of two failed download events from count", None)
    b = row("c", "two failed download events sent for validation", "2026-03-05")
    d = twins.decide(a, [b])
    assert d.action == "propose" and 0.3 <= d.evidence["name"] < 0.8


def test_a_twin_dated_after_the_mentioning_document_is_only_proposed():
    a = row("u", "service disabled and logs preserved", None, doc_dates=("2026-03-01",))
    b = row("c", "service disabled and logs preserved", "2026-03-02")
    d = twins.decide(a, [b])
    assert d.action == "propose" and d.evidence["after_document"] is True


def test_two_strong_candidates_make_one_proposal_not_a_link():
    a = row("u", "service disabled", None)
    b1 = row("c1", "service disabled", "2026-03-02")
    b2 = row("c2", "service disabled", "2026-03-05")
    d = twins.decide(a, [b1, b2])
    assert d.action == "propose" and d.ambiguous == 1


def test_a_coarser_member_only_matches_inside_its_token():
    a = row("u", "service disabled", "2026-03")
    inside, outside = row("c1", "service disabled", "2026-03-02"), row("c2", "service disabled", "2026-04-02")
    d = twins.decide(a, [inside, outside])
    assert d.action == "link" and d.canonical["_id"] == "c1"


def test_an_already_linked_member_or_candidate_is_left_alone():
    a = {**row("u", "service disabled", None), "linked": True}
    b = row("c", "service disabled", "2026-03-02")
    assert twins.decide(a, [b]).action == "none"
    assert twins.decide(row("u", "service disabled", None), [{**b, "linked": True}]).action == "none"


def test_a_row_is_never_its_own_twin_and_equal_dates_are_not_twins():
    a = row("c", "service disabled", "2026-03-02")
    assert twins.decide(a, [a, row("d", "service disabled", "2026-03-02")]).action == "none"


def test_name_similarity_is_token_jaccard():
    assert twins.name_similarity("Service  disabled", "service disabled") == 1.0
    assert twins.name_similarity("a b", "c d") == 0.0
    assert twins.name_similarity("", "x") == 0.0


# ── load_candidates / plan_sweep ─────────────────────────────────────────────────

from _neo4j_recorder import Recorder  # noqa: E402

ROLES_SCHEMA = {"entity_types": {
    "ASSESSMENT": {"kind": "occurrent", "identity": "occasion",
                   "properties": {"count": {"type": "integer"}, "source_team": {"type": "string"},
                                  "on": {"type": "string", "temporal": "valid_from"}},
                   "relates_to": {"TEAM": [{"name": "BY", "role": "who"}]}},
    "TEAM": {"kind": "recurrent"}}}
NO_ROLES_SCHEMA = {"entity_types": {"ASSESSMENT": {"kind": "occurrent", "identity": "occasion"}}}


def _graph_row(r):
    return {"_id": r["_id"], "key": r["key"], "name": r["name"], "cls": r["cls"], "domain": r["domain"],
            "valid_from": r["valid_from"], "doc_dates": r["doc_dates"], "who_where": r["who_where"],
            "about": r["about"], "props": [[k, v] for k, v in r["props"].items()], "linked": r["linked"]}


def test_load_candidates_sends_one_scoped_read_and_reads_the_token_from_the_key():
    dated = row("c40", "security count of 40", "2026-03-02", who=["sec"], props={"count": 40})
    rec = Recorder(lambda c, p: [_graph_row(dated)])
    rows = twins.load_candidates(rec, ["ops"], ["ASSESSMENT"], ["count", "source_team"])
    assert len(rec.calls) == 1
    cypher, params = rec.calls[0]
    assert params == {"domains": ["ops"], "classes": ["ASSESSMENT"], "props": ["count", "source_team"]}
    for fragment in ("e.entity_class IN $classes", "_domain IN $domains", "r.role IN ['who', 'where']",
                     "r.role = 'about'", "[k IN $props | [k, e[k]]]", "(e)-[:SAME_AS]->(:Entity)",
                     "o._doc_valid_from IS NOT NULL"):
        assert fragment in cypher
    assert rows[0]["token"] == "2026-03-02" and rows[0]["props"] == {"count": 40} and rows[0]["linked"] is False


def _patch_schema(monkeypatch, schema):
    monkeypatch.setattr("artmind.schema_validate.family_schema", lambda d, **kw: schema)
    monkeypatch.setattr("artmind.same_as.load_groups", lambda *a, **k: [])


def test_plan_sweep_scans_only_occasion_classes_and_declared_keys(monkeypatch):
    _patch_schema(monkeypatch, ROLES_SCHEMA)
    dated = row("c40", "security count of 40", "2026-03-02", who=["sec"], props={"count": 40})
    undated = row("u40", "security count of 40", None, who=["sec"], props={"count": 40})
    rec = Recorder(lambda c, p: [_graph_row(dated), _graph_row(undated)])
    plan = twins.plan_sweep(["ops"], session=rec)
    _, params = rec.calls[0]
    assert params["classes"] == ["ASSESSMENT"] and params["props"] == ["count", "source_team"]  # `on` is temporal
    assert plan["scanned"] == 2 and plan["classes"] == ["ASSESSMENT"]
    assert [(x["member"], x["canonical"]) for x in plan["links"]] == [(undated["key"], dated["key"])]
    assert plan["proposals"] == []


def test_plan_sweep_without_roles_scans_nothing_and_says_so(monkeypatch):
    _patch_schema(monkeypatch, NO_ROLES_SCHEMA)
    rec = Recorder()
    plan = twins.plan_sweep(["ops"], session=rec)
    assert plan["classes"] == [] and rec.calls == [] and plan["warnings"]


def test_a_member_already_in_a_same_as_group_is_left_alone(monkeypatch):
    _patch_schema(monkeypatch, ROLES_SCHEMA)
    dated = row("c", "service disabled", "2026-03-02")
    undated = row("u", "service disabled", None)
    ukey = tuple(undated["key"].split("|"))
    ckey = tuple(dated["key"].split("|"))
    monkeypatch.setattr("artmind.same_as.load_groups", lambda *a, **k: [[ckey, ukey]])
    rec = Recorder(lambda c, p: [_graph_row(dated), _graph_row(undated)])
    plan = twins.plan_sweep(["ops"], session=rec)
    assert plan["links"] == [] and plan["proposals"] == []


# ── the daily sweep in the servers ───────────────────────────────────────────────

def test_run_twin_checks_sweeps_each_family_root_that_declares_roles(monkeypatch, tmp_path):
    import paths
    from artmind.catalogue import refresh

    for name in ("ops_schema.yaml", "ops.sub_schema.yaml", "plain_schema.yaml"):
        (tmp_path / name).write_text("entity_types: {}\n")
    monkeypatch.setattr(paths, "DOMAIN_SCHEMAS_DIR", tmp_path)
    monkeypatch.setattr("artmind.schema_validate.family_schema",
                        lambda d, **kw: ROLES_SCHEMA if d == "ops" else NO_ROLES_SCHEMA)
    monkeypatch.setattr("artmind.data_model.require_current", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr("artmind.twins.sweep", lambda domains, dry_run=False: calls.append((domains, dry_run)) or {})
    refresh.run_twin_checks()
    assert calls == [(["ops"], False)]


def test_run_twin_checks_skips_while_the_data_model_is_behind(monkeypatch, tmp_path):
    import paths
    from artmind import data_model
    from artmind.catalogue import refresh

    (tmp_path / "ops_schema.yaml").write_text("entity_types: {}\n")
    monkeypatch.setattr(paths, "DOMAIN_SCHEMAS_DIR", tmp_path)
    monkeypatch.setattr("artmind.schema_validate.family_schema", lambda d, **kw: ROLES_SCHEMA)

    def behind(*a, **k):
        raise data_model.DataModelBehind("behind")

    monkeypatch.setattr(data_model, "require_current", behind)
    calls = []
    monkeypatch.setattr("artmind.twins.sweep", lambda *a, **k: calls.append(a))
    assert refresh.run_twin_checks() == []
    assert calls == []


def test_a_failing_sweep_is_logged_not_raised_and_the_next_domain_still_runs(monkeypatch, tmp_path):
    import paths
    from artmind.catalogue import refresh

    for name in ("a_schema.yaml", "b_schema.yaml"):
        (tmp_path / name).write_text("entity_types: {}\n")
    monkeypatch.setattr(paths, "DOMAIN_SCHEMAS_DIR", tmp_path)
    monkeypatch.setattr("artmind.schema_validate.family_schema", lambda d, **kw: ROLES_SCHEMA)
    monkeypatch.setattr("artmind.data_model.require_current", lambda *a, **k: None)
    seen = []

    def sweep(domains, dry_run=False):
        seen.append(domains)
        if domains == ["a"]:
            raise RuntimeError("neo4j down")
        return {}

    monkeypatch.setattr("artmind.twins.sweep", sweep)
    refresh.run_twin_checks()
    assert seen == [["a"], ["b"]]


def test_start_twin_checks_starts_once(monkeypatch):
    from artmind.catalogue import refresh

    monkeypatch.setattr(refresh, "_twin_thread", None)
    monkeypatch.setattr(refresh, "TWIN_CHECK_FIRST_S", 3600.0)
    try:
        assert refresh.start_twin_checks() is True
        assert refresh.start_twin_checks() is False
    finally:
        monkeypatch.setattr(refresh, "_twin_thread", None)


# ── review fixes ────────────────────────────────────────────────────────────────

def _sweep_world(monkeypatch, graph, decisions=(), groups=(), link=frozenset()):
    """A sweep over `graph` rows (Task 5 shape), with proposal rows `decisions`, patched files."""
    monkeypatch.setattr("artmind.schema_validate.family_schema", lambda d, **kw: ROLES_SCHEMA)
    monkeypatch.setattr("artmind.sameas._schema_for", lambda d: ROLES_SCHEMA)
    monkeypatch.setattr("artmind.same_as.load_groups", lambda *a, **k: [list(g) for g in groups])
    monkeypatch.setattr("artmind.same_as.link_canonicals", lambda *a, **k: set(link))
    saved, proposals = [], []
    monkeypatch.setattr("artmind.same_as.save_groups", lambda g, path=None, link=None: saved.append((list(g), link)))
    monkeypatch.setattr("artmind.projection.rebuild_in_batches", lambda keys, **k: {"keys": len(keys)})
    monkeypatch.setattr("artmind.backfill.refuse_while_worker_runs", lambda: None)
    monkeypatch.setattr("artmind.twins.neo4j_session", lambda *a, **k: Recorder(), raising=False)

    def respond(cypher, params):
        return list(decisions) if "SameAsProposal" in cypher else [_graph_row(r) for r in graph]

    rec = Recorder(respond)
    monkeypatch.setattr("artmind.graph_query.read_session", lambda *a, **k: rec)
    monkeypatch.setattr("artmind.graph_query.neo4j_session", lambda *a, **k: rec)

    import artmind.sameas as sa
    monkeypatch.setattr(sa, "propose", lambda session, c, m, **k: proposals.append((c, m, k)) or "pid")
    return rec, saved, proposals


PAIR_C = row("c", "service disabled", "2026-03-02")
PAIR_M = row("m", "service disabled", None)


def test_a_rejected_or_unlinked_pair_is_neither_linked_nor_proposed_again(monkeypatch):
    dec = [{"canonical": PAIR_C["key"], "members": [PAIR_C["key"], PAIR_M["key"]], "status": "rejected"}]
    rec, saved, proposals = _sweep_world(monkeypatch, [PAIR_C, PAIR_M], dec)
    plan = twins.plan_sweep(["ops"], session=rec)
    assert plan["links"] == [] and plan["proposals"] == []
    assert twins.sweep(["ops"], dry_run=True)["links"] == []


def test_the_member_can_still_be_linked_to_a_different_canonical(monkeypatch):
    other = row("c2", "service disabled", "2026-03-05")
    dec = [{"canonical": PAIR_C["key"], "members": [PAIR_C["key"], PAIR_M["key"]], "status": "rejected"}]
    rec, _, _ = _sweep_world(monkeypatch, [PAIR_C, other, PAIR_M], dec)
    plan = twins.plan_sweep(["ops"], session=rec)
    assert [(x["member"], x["canonical"]) for x in plan["links"]] == [(PAIR_M["key"], other["key"])]


def test_an_open_proposal_waits_and_is_not_listed_again(monkeypatch):
    dec = [{"canonical": PAIR_C["key"], "members": [PAIR_C["key"], PAIR_M["key"]], "status": "open"}]
    rec, saved, proposals = _sweep_world(monkeypatch, [PAIR_C, PAIR_M], dec)
    result = twins.sweep(["ops"], dry_run=False)
    assert result["links"] == [] and result["proposals"] == [] and saved == [] and proposals == []
    kinds = {c["kind"]: c["count"] for c in result["effect"]["changes"]}
    assert kinds == {"same_as_link": 0, "same_as_proposal": 0}


def test_the_decisions_query_reads_link_proposals_with_both_statuses(monkeypatch):
    rec, _, _ = _sweep_world(monkeypatch, [PAIR_C, PAIR_M])
    twins.plan_sweep(["ops"], session=rec)
    q = rec.queries_containing("SameAsProposal")
    assert len(q) == 1 and "p.mode = 'link'" in q[0][0] and "'rejected'" in q[0][0] and "'open'" in q[0][0]


def test_chain_year_month_day_links_one_pair_and_defers_the_other(monkeypatch):
    # Y~M and M~D are each unique and strong; Y and D differ on `extra`, so Y never matches D.
    shared = {"count": 40, "source_team": "Security"}
    y = row("y", "service disabled", "2026", who=["sec"], props={**shared, "extra": 1})
    mth = row("mo", "service disabled", "2026-03", who=["sec"], props=shared)
    d = row("d", "service disabled", "2026-03-02", who=["sec"], props={**shared, "extra": 2})
    rec, saved, _ = _sweep_world(monkeypatch, [y, mth, d])
    result = twins.sweep(["ops"], dry_run=False)
    assert len(result["links"]) == 1
    assert [s["reason"] for s in result["skipped"]] == ["chain; resolves on the next sweep"]
    assert len(saved[0][0]) == 1


def test_a_canonical_that_is_a_link_member_is_refused_with_its_own_reason(monkeypatch):
    c, m = tuple(PAIR_C["key"].split("|")), tuple(PAIR_M["key"].split("|"))
    top = ("service disabled~2026-03", "ASSESSMENT", "ops")
    _sweep_world(monkeypatch, [PAIR_C, PAIR_M], groups=[[top, c]], link={top})
    item = {"member": PAIR_M["key"], "canonical": PAIR_C["key"], "member_name": "x", "canonical_name": "y",
            "evidence": {}}
    monkeypatch.setattr("artmind.twins.plan_sweep", lambda *a, **k: {
        "links": [item], "proposals": [], "ambiguous": 0, "scanned": 2, "classes": ["ASSESSMENT"],
        "warnings": [], "skipped": []})
    result = twins.sweep(["ops"], dry_run=True)
    assert result["links"] == [] and [s["reason"] for s in result["skipped"]] == [
        "canonical is itself a member of a link group"]


def test_a_canonical_in_a_merge_group_is_refused(monkeypatch):
    c = tuple(PAIR_C["key"].split("|"))
    other = ("service disabled~2026-03-02 (alt)", "ASSESSMENT", "ops")
    _sweep_world(monkeypatch, [PAIR_C, PAIR_M], groups=[[c, other]])
    result = twins.sweep(["ops"], dry_run=True)
    assert result["links"] == [] and [s["reason"] for s in result["skipped"]] == [
        "canonical already in a merge group"]


def test_a_member_that_heads_a_group_is_left_alone(monkeypatch):
    m = tuple(PAIR_M["key"].split("|"))
    x = ("something else", "ASSESSMENT", "ops")
    rec, _, _ = _sweep_world(monkeypatch, [PAIR_C, PAIR_M], groups=[[m, x]])
    assert twins.plan_sweep(["ops"], session=rec)["links"] == []


def test_a_new_member_joins_an_existing_link_group(monkeypatch):
    c = tuple(PAIR_C["key"].split("|"))
    old = ("service disabled#d-oldoldoldo", "ASSESSMENT", "ops")
    _, saved, _ = _sweep_world(monkeypatch, [PAIR_C, PAIR_M], groups=[[c, old]], link={c})
    twins.sweep(["ops"], dry_run=False)
    groups, link = saved[0]
    assert groups == [[c, old, tuple(PAIR_M["key"].split("|"))]] and link == {c}


def test_a_second_run_changes_nothing(monkeypatch):
    c, m = tuple(PAIR_C["key"].split("|")), tuple(PAIR_M["key"].split("|"))
    _sweep_world(monkeypatch, [PAIR_C, PAIR_M], groups=[[c, m]], link={c})
    result = twins.sweep(["ops"], dry_run=False)
    assert result["links"] == [] and result["proposals"] == [] and "projection" not in result


def test_propose_returning_none_is_not_counted(monkeypatch):
    a = row("u", "removal of two failed download events", None)
    b = row("c", "two failed download events sent", "2026-03-05")
    rec, _, proposals = _sweep_world(monkeypatch, [a, b])
    import artmind.sameas as sa
    monkeypatch.setattr(sa, "propose", lambda *a, **k: None)
    result = twins.sweep(["ops"], dry_run=False)
    assert result["proposed"] == 0


def test_a_no_evidence_rival_does_not_stop_a_strong_link():
    undated = row("u", "service disabled", None)
    strong = row("c1", "service disabled", "2026-03-02")
    rival = row("c2", "unrelated payment batch", "2026-03-03")
    d = twins.decide(undated, [strong, rival])
    assert d.action == "link" and d.canonical["_id"] == "c1"


def test_no_document_date_proposes_instead_of_linking():
    a = row("u", "service disabled", None, doc_dates=())
    b = row("c", "service disabled", "2026-03-02")
    d = twins.decide(a, [b])
    assert d.action == "propose" and d.evidence["document_date_unknown"] is True


def test_who_where_and_one_value_with_an_unrelated_name_is_only_a_proposal():
    a = row("u", "alpha", None, who=["sec"], props={"count": 40})
    b = row("c", "zulu quebec", "2026-03-02", who=["sec"], props={"count": 40})
    assert twins.decide(a, [b]).action == "propose"
    a2 = row("u", "alpha", None, who=["sec"], props={"count": 40, "source_team": "Security"})
    b2 = row("c", "zulu quebec", "2026-03-02", who=["sec"], props={"count": 40, "source_team": "Security"})
    assert twins.decide(a2, [b2]).action == "link"


def test_an_unparseable_key_is_skipped_and_counted_not_fatal(monkeypatch):
    bad = {**row("x", "a|b", "2026-03-02"), "key": "a|b|c|d"}
    rec, _, _ = _sweep_world(monkeypatch, [bad, PAIR_C, PAIR_M])
    plan = twins.plan_sweep(["ops"], session=rec)
    assert plan["skipped"] == [{"member": "a|b|c|d", "reason": "key does not parse as name|CLASS|domain"}]
    assert len(plan["links"]) == 1
    assert twins.sweep(["ops"], dry_run=True)["skipped"][0]["member"] == "a|b|c|d"


# ── the daily loop: lock, stamp, retry ────────────────────────────────────────────

def _loop_world(monkeypatch, tmp_path):
    import paths
    from artmind.catalogue import refresh

    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "ops_schema.yaml").write_text("entity_types: {}\n")
    monkeypatch.setattr(paths, "DOMAIN_SCHEMAS_DIR", tmp_path / "schemas")
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr("artmind.schema_validate.family_schema", lambda d, **kw: ROLES_SCHEMA)
    monkeypatch.setattr("artmind.data_model.require_current", lambda *a, **k: None)
    return refresh


def test_the_loop_checks_the_data_model_without_stamping_a_fresh_vault(monkeypatch, tmp_path):
    refresh = _loop_world(monkeypatch, tmp_path)
    seen = []
    monkeypatch.setattr("artmind.data_model.require_current", lambda *a, **k: seen.append(k))
    monkeypatch.setattr("artmind.twins.sweep", lambda *a, **k: {})
    refresh.run_twin_checks()
    assert seen == [{"stamp_fresh": False}]


def test_a_root_swept_less_than_20_hours_ago_is_skipped(monkeypatch, tmp_path):
    refresh = _loop_world(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr("artmind.twins.sweep", lambda d, dry_run=False: calls.append(d) or {})
    assert refresh.run_twin_checks() == ["ops"]
    assert refresh.run_twin_checks() == [] and calls == [["ops"]]
    import json, time
    stamp = tmp_path / "logs" / "twin-last-swept.json"
    stamp.write_text(json.dumps({"ops": time.time() - 21 * 3600}))
    assert refresh.run_twin_checks() == ["ops"]


def test_a_held_lock_skips_the_pass(monkeypatch, tmp_path):
    import fcntl

    refresh = _loop_world(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr("artmind.twins.sweep", lambda d, dry_run=False: calls.append(d) or {})
    (tmp_path / "logs").mkdir()
    with open(tmp_path / "logs" / "twin-sweep.lock", "a+") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert refresh.run_twin_checks() == []
    assert calls == []


def test_a_running_worker_stops_the_pass_and_asks_for_a_one_hour_retry(monkeypatch, tmp_path):
    refresh = _loop_world(monkeypatch, tmp_path)
    monkeypatch.setattr("artmind.backfill.refuse_while_worker_runs",
                        lambda: (_ for _ in ()).throw(ValueError("the ingest worker is running")))
    monkeypatch.setattr("artmind.twins.plan_sweep", lambda *a, **k: pytest_fail())
    assert refresh.run_twin_checks() == []
    assert refresh._twin_retry.is_set() and refresh.TWIN_RETRY_S == 3600.0
    assert not (tmp_path / "logs" / "twin-last-swept.json").exists()


def pytest_fail():
    raise AssertionError("the sweep must stop before planning")


def test_chat_ui_does_not_start_the_twin_sweep():
    import inspect
    from artmind.webui import app

    assert "start_twin_checks" not in inspect.getsource(app.run_chat_ui)
    assert "start_twin_checks" in inspect.getsource(app.run_admin_ui)
