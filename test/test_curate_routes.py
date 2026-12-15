"""Curate tab routes (spec 2026-11-12 §2): library calls mocked, parameters asserted. Synthetic data only."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from artmind.webui import curate_routes


def prop(pid, canonical, members, source="adjudicator", status="open", reason="same thing"):
    return {"id": pid, "canonical": canonical, "members": members, "source": source, "status": status,
            "reason": reason, "detected_at": "2026-11-01T00:00:00Z"}


A = "Acme Ltd|ORG|demo.one"
B = "ACME Limited|ORG|demo.one"
C = "Acme|ORG|demo.two"
D = "Acme Ltd|PRODUCT|demo.one"


@pytest.fixture
def client():
    app = FastAPI()
    curate_routes.register_curate_routes(app)
    return TestClient(app)


def test_classify_merge_vs_link():
    assert curate_routes.classify_proposal(prop("1", A, [A, B]))["action"] == "merge"
    assert curate_routes.classify_proposal(prop("2", A, [A, C]))["action"] == "link"
    assert curate_routes.classify_proposal(prop("3", A, [A, D]))["action"] == "link"


def test_parse_member_and_domain_match():
    assert curate_routes.parse_member(A) == {"key": A, "name": "Acme Ltd", "class": "ORG", "domain": "demo.one"}
    assert curate_routes.domain_matches("banking.a", "banking")
    assert curate_routes.domain_matches("banking", "banking")
    assert not curate_routes.domain_matches("bankingx", "banking")


def test_list_filters_by_domain_and_source(client, monkeypatch):
    rows = [prop("1", A, [A, B]), prop("2", C, [C, "Other|ORG|elsewhere"], source="refine_graph")]
    seen = {}
    monkeypatch.setattr(curate_routes, "_list_proposals", lambda status: seen.setdefault("status", status) and rows)
    body = client.get("/api/curate/sameas", params={"status": "open", "domain": "demo.one"}).json()
    assert seen["status"] == "open"
    assert [r["id"] for r in body["rows"]] == ["1"]
    assert body["rows"][0]["action"] == "merge" and body["rows"][0]["members"][0]["name"] == "Acme Ltd"
    body = client.get("/api/curate/sameas", params={"source": "refine_graph"}).json()
    assert [r["id"] for r in body["rows"]] == ["2"] and body["rows"][0]["action"] == "link"


def test_approve_passes_parameters(client, monkeypatch):
    calls = []
    monkeypatch.setattr(curate_routes, "_approve_many",
                        lambda ids, canonical, dry_run: calls.append((ids, canonical, dry_run)) or
                        {"approved": [], "skipped": [], "projection": None, "effect": {"summary": "x"}})
    r = client.post("/api/curate/sameas/approve", json={"ids": ["a", "b"], "dry_run": True})
    assert r.status_code == 200 and r.json()["effect"] == {"summary": "x"}
    client.post("/api/curate/sameas/approve", json={"ids": ["a"], "canonical": A, "dry_run": False})
    assert calls == [(["a", "b"], None, True), (["a"], A, False)]


def test_canonical_needs_one_id(client):
    r = client.post("/api/curate/sameas/approve", json={"ids": ["a", "b"], "canonical": A, "dry_run": True})
    assert r.status_code == 400


def test_approve_value_error_is_400(client, monkeypatch):
    def boom(ids, canonical, dry_run):
        raise ValueError("already approved")
    monkeypatch.setattr(curate_routes, "_approve_many", boom)
    r = client.post("/api/curate/sameas/approve", json={"ids": ["a"], "dry_run": True})
    assert r.status_code == 400 and "already approved" in r.json()["detail"]


def test_reject_each_id_with_reason(client, monkeypatch):
    calls = []
    monkeypatch.setattr(curate_routes, "_reject",
                        lambda pid, reason, dry_run: calls.append((pid, reason, dry_run)) or
                        {"id": pid, "status": "rejected", "effect": {"summary": "r"}})
    r = client.post("/api/curate/sameas/reject", json={"ids": ["a", "b"], "reason": "different firms", "dry_run": False})
    assert r.status_code == 200 and len(r.json()["results"]) == 2
    assert calls == [("a", "different firms", False), ("b", "different firms", False)]
    assert client.post("/api/curate/sameas/reject", json={"ids": ["a"], "reason": " ", "dry_run": True}).status_code == 400


def test_evidence_per_member(client, monkeypatch):
    monkeypatch.setattr(curate_routes, "_proposal", lambda pid: prop(pid, A, [A, B]))
    monkeypatch.setattr(curate_routes, "_evidence", lambda key: [{"doc_id": "d", "text": f"about {key}"}])
    body = client.get("/api/curate/sameas/p1/evidence").json()
    assert [m["key"] for m in body["members"]] == [A, B]
    assert body["members"][0]["evidence"][0]["text"] == f"about {A}"
    monkeypatch.setattr(curate_routes, "_proposal", lambda pid: None)
    assert client.get("/api/curate/sameas/zz/evidence").status_code == 404


def test_sweep_dry_run_plans_only(client, monkeypatch):
    monkeypatch.setattr(curate_routes, "_plan_sweep", lambda: {"keys": 3, "rebuilt": 3, "deleted": 0, "absent": 0})
    started = []
    monkeypatch.setattr(curate_routes, "_run_sweep", lambda: started.append(1) or {"keys": 3})
    r = client.post("/api/curate/sweep", json={"dry_run": True})
    assert r.json()["dry_run"] is True and r.json()["plan"]["keys"] == 3 and not started


def test_overview_fails_soft(client, monkeypatch):
    monkeypatch.setattr(curate_routes, "_list_proposals", lambda status: [prop("1", A, [A, B])])

    def bad():
        raise RuntimeError("neo4j down")
    monkeypatch.setattr(curate_routes, "_open_conflicts", bad)
    monkeypatch.setattr(curate_routes, "_projection_status", lambda: {"drift": True})
    body = client.get("/api/curate/overview").json()
    assert body["sameas_open"] == 1 and body["conflicts_open"] is None and body["drift"] is True
    assert any("conflicts" in w for w in body["warnings"])


def test_registered_only_on_admin_app():
    from artmind.webui.app import create_app

    admin = TestClient(create_app(admin_routes=True))
    chat = TestClient(create_app())
    paths = {r.path for r in admin.app.routes}
    assert "/api/curate/overview" in paths
    assert "/api/curate/overview" not in {r.path for r in chat.app.routes}


# ── conflicts (step 2) ───────────────────────────────────────────────
def conflict(cid="c1", docs=("d1", "d2")):
    return {"conflict": {"id": cid, "aspect": "rate", "status": "open", "severity": "high", "claim_a": "5%", "claim_b": "6%"},
            "entities": [{"_id": "e1", "name": "Rate", "entity_class": "TERM", "_domain": "demo.one"}],
            "evidence": [{"side": "a", "doc_id": docs[0], "text": "five"}, {"side": "b", "doc_id": docs[1], "text": "six"}]}


def test_conflicts_list_groups_and_flags_older_version(client, monkeypatch):
    seen = {}
    monkeypatch.setattr(curate_routes, "_list_conflicts", lambda status, domain: seen.update(s=status, d=domain) or [conflict(), conflict("c2")])
    monkeypatch.setattr(curate_routes, "_closed_documents", lambda ids: {"d1"})
    body = client.get("/api/curate/conflicts", params={"status": "open", "domain": "demo.one"}).json()
    assert seen == {"s": "open", "d": "demo.one"}
    assert body["groups"][0]["aspect"] == "rate" and len(body["groups"][0]["rows"]) == 2
    assert body["groups"][0]["rows"][0]["older_side_docs"] == ["d1"]


def test_conflict_close_passes_parameters(client, monkeypatch):
    calls = []
    monkeypatch.setattr(curate_routes, "_resolve_conflict",
                        lambda cid, status, reason, dry_run: calls.append((cid, status, reason, dry_run)) or {"effect": {"summary": "s"}})
    assert client.post("/api/curate/conflicts/c1/close", json={"status": "dismissed", "reason": "same fact", "dry_run": True}).json()["effect"] == {"summary": "s"}
    client.post("/api/curate/conflicts/c1/close", json={"status": "resolved", "reason": "newer wins", "dry_run": False})
    assert calls == [("c1", "dismissed", "same fact", True), ("c1", "resolved", "newer wins", False)]
    assert client.post("/api/curate/conflicts/c1/close", json={"status": "resolved", "reason": "", "dry_run": True}).status_code == 400


# ── tables (step 4) ──────────────────────────────────────────────────
def test_table_mapping_dry_run_states_change_and_writes_nothing(client, monkeypatch):
    writes = []
    monkeypatch.setattr(curate_routes, "_table_write", lambda *a: writes.append(a))
    r = client.post("/api/curate/tables/t1/mapping", json={"domain": "demo", "action": "clear", "column": "c", "dry_run": True}).json()
    assert "every class" in r["effect"]["summary"] and not writes


def test_table_mapping_real_write_parameters(client, monkeypatch):
    writes = []
    monkeypatch.setattr(curate_routes, "_table_write", lambda *a: writes.append(a) or {"ok": True})
    client.post("/api/curate/tables/t1/mapping", json={"domain": "demo", "action": "confirm", "column": "c", "entity_class": "ORG", "dry_run": False})
    client.post("/api/curate/tables/t1/grain", json={"domain": "demo", "grain": "lookup", "dry_run": False})
    client.post("/api/curate/tables/t1/bridge", json={"domain": "demo", "action": "clear", "column": "c", "dry_run": False})
    assert writes == [("mapping", "t1", "demo", "confirm", "c", "ORG"), ("grain", "t1", "demo", "set", None, "lookup"),
                      ("bridge", "t1", "demo", "clear", "c", None)]


def test_table_bad_action_is_400(client):
    assert client.post("/api/curate/tables/t1/mapping", json={"domain": "d", "action": "nuke", "column": "c", "dry_run": True}).status_code == 400
    assert client.post("/api/curate/tables/t1/mapping", json={"domain": "d", "action": "confirm", "column": "c", "dry_run": True}).status_code == 400  # needs entity_class


def test_tables_list_joins_samples(client, monkeypatch):
    monkeypatch.setattr(curate_routes, "_cli", lambda args: {"tables": [{"table": "t1", "domain": "demo", "mappings": [{"column": "c"}]}]} if args[:2] == ["db", "review"]
                        else {"tables": [{"table_name": "t1", "columns": [{"name": "c", "profile_json": "{\"distinct_sample\": [\"x\", \"y\"]}"}]}]})
    body = client.get("/api/curate/tables", params={"domain": "demo"}).json()
    assert body["tables"][0]["samples"] == {"c": ["x", "y"]}


def test_catalogue_runs_cli(client, monkeypatch):
    seen = []
    monkeypatch.setattr(curate_routes, "_cli", lambda args: seen.append(args) or {"ok": 1})
    client.post("/api/curate/catalogue", json={"domain": "demo"})
    assert seen == [["db", "catalogue", "--domain", "demo"]]


# ── mart (step 5) ───────────────────────────────────────────
def test_mart_status_and_member_set(client, monkeypatch):
    seen = []
    monkeypatch.setattr(curate_routes, "_cli", lambda args: seen.append(args) or {"effect": {"summary": "e"}, "rows": []})
    monkeypatch.setattr(curate_routes, "_mart_vocabulary", lambda d: {"levels": {}, "values": {}})
    client.get("/api/curate/mart", params={"domain": "demo", "dimension": "place", "match": " cafe ", "max_confidence": 0.7,
                                           "limit": 25, "offset": 50})
    client.post("/api/curate/mart/member", json={"domain": "demo", "dimension": "place", "member": "Paris|PLACE|demo", "levels": {"country": "FR"}, "dry_run": True})
    client.post("/api/curate/mart/build", json={"domain": "demo", "dry_run": False})
    assert seen[:2] == [["mart", "review", "list", "--domain", "demo", "--sort", "confidence", "--limit", "25",
                         "--offset", "50", "--dimension", "place", "--match", "cafe", "--maxConfidence", "0.7"],
                        ["mart", "status", "--domain", "demo"]]
    assert seen[2] == ["mart", "review", "set", "--domain", "demo", "--dimension", "place", "--member", "Paris|PLACE|demo",
                       "--level", "country=FR", "--dryRun"]
    assert seen[3] == ["mart", "build", "--domain", "demo"]


def test_mart_page_without_status_skips_the_status_call(client, monkeypatch):
    seen = []
    monkeypatch.setattr(curate_routes, "_cli", lambda args: seen.append(args) or {"rows": [], "rows_total": 0})
    client.get("/api/curate/mart", params={"domain": "demo", "status": "false"})
    assert [a[:2] for a in seen] == [["mart", "review"]]


def test_mart_batch_plans_then_applies(client, monkeypatch):
    from artmind.mart import review

    calls = []
    monkeypatch.setattr(curate_routes, "_mart_declaration", lambda d: "decl")
    monkeypatch.setattr(review, "plan", lambda decl, ops: calls.append(("plan", ops)) or [
        {"action": "reject", "id": "a", "dimension": "place", "member_key": "x", "levels": None}])
    monkeypatch.setattr(review, "apply", lambda decl, planned: calls.append(("apply", planned)) or planned)
    body = {"domain": "demo", "ops": [{"action": "reject", "id": "a"}]}
    dry = client.post("/api/curate/mart/batch", json=body).json()
    assert dry["dry_run"] is True and [c[0] for c in calls] == ["plan"]
    real = client.post("/api/curate/mart/batch", json={**body, "dry_run": False}).json()
    assert real["dry_run"] is False and [c[0] for c in calls] == ["plan", "plan", "apply"]
    assert calls[0][1] == [{"action": "reject", "id": "a", "levels": None}]


def test_mart_batch_refuses_a_bad_op(client, monkeypatch):
    monkeypatch.setattr(curate_routes, "_mart_declaration", lambda d: "decl")
    r = client.post("/api/curate/mart/batch", json={"domain": "demo", "ops": [{"action": "nuke", "id": "a"}]})
    assert r.status_code == 400


# ── P7b: twin proposals and link groups ──────────────────────────────
T1 = "Review call|MEETING|demo.one"
T2 = "Review call~2026-07-02|MEETING|demo.one"


def test_classify_uses_link_mode_for_same_class_twins():
    row = curate_routes.classify_proposal({**prop("t", T2, [T2, T1]), "mode": "link"})
    assert row["action"] == "link" and row["mode"] == "link"


def test_classify_merge_mode_keeps_class_domain_rule():
    row = curate_routes.classify_proposal({**prop("m", A, [A, B]), "mode": "merge"})
    assert row["action"] == "merge" and row["mode"] == "merge"
    row = curate_routes.classify_proposal({**prop("m2", A, [A, C]), "mode": "merge"})
    assert row["action"] == "link" and row["mode"] == "merge"
    assert curate_routes.classify_proposal(prop("old", A, [A, B]))["mode"] == "merge"


def test_link_groups_listed(client, monkeypatch):
    monkeypatch.setattr(curate_routes, "_link_groups", lambda: [[T2, T1], ["X~2026|MEETING|demo.two", "X|MEETING|demo.two"]])
    body = client.get("/api/curate/sameas/links", params={"domain": "demo.one"}).json()
    assert len(body["rows"]) == 1
    row = body["rows"][0]
    assert row["canonical"]["name"] == "Review call~2026-07-02" and row["canonical"]["class"] == "MEETING"
    assert [m["key"] for m in row["members"]] == [T1]


def test_unlink_dry_run_and_real(client, monkeypatch):
    calls = []
    monkeypatch.setattr(curate_routes, "_unlink",
                        lambda member, dry_run: calls.append((member, dry_run)) or
                        {"member": member, "effect": {"summary": "Unlink"}})
    r = client.post("/api/curate/sameas/unlink", json={"member": T1, "dry_run": True})
    assert r.status_code == 200 and r.json()["effect"] == {"summary": "Unlink"}
    client.post("/api/curate/sameas/unlink", json={"member": T1, "dry_run": False})
    assert calls == [(T1, True), (T1, False)]


def test_unlink_error_is_400(client, monkeypatch):
    def boom(member, dry_run):
        raise ValueError("not a member of a link group")
    monkeypatch.setattr(curate_routes, "_unlink", boom)
    r = client.post("/api/curate/sameas/unlink", json={"member": T1})
    assert r.status_code == 400 and "not a member" in r.json()["detail"]


def test_unlink_library_dry_run_writes_nothing(monkeypatch):
    from artmind import same_as
    from artmind import sameas
    seen = []
    monkeypatch.setattr(same_as, "load_groups", lambda *a, **k: [[sameas._parse_key(T2), sameas._parse_key(T1)]])
    monkeypatch.setattr(same_as, "link_canonicals", lambda *a, **k: {sameas._parse_key(T2)})
    monkeypatch.setattr(same_as, "save_groups", lambda *a, **k: seen.append("save"))
    out = curate_routes._unlink(T1, True)
    assert seen == [] and out["effect"]["summary"]


def test_curate_js_uses_no_inner_html():
    from pathlib import Path
    js = Path(curate_routes.__file__).parent.joinpath("static", "curate.js").read_text()
    assert "innerHTML" not in js
    assert "/api/curate/sameas/unlink" in js and "/api/curate/sameas/links" in js


# ── vocabulary pane ─────────────────────────────────────────
def test_vocabulary_list_runs_the_pending_list_and_adds_the_status(client, monkeypatch):
    seen = []
    monkeypatch.setattr(curate_routes, "_cli", lambda args: seen.append(args) or {"rows": [{"id": "v-1", "name": "Ann Ex"}], "rows_total": 1})
    monkeypatch.setattr(curate_routes, "_vocabulary_status", lambda d: {"domain": d, "documents": 4, "empty": True})
    body = client.get("/api/curate/vocabulary", params={"domain": "demo"}).json()
    assert seen == [["vocabulary", "list", "--domain", "demo", "--status", "pending", "--limit", "5000"]]
    assert body["rows"][0]["id"] == "v-1" and body["status"]["empty"] is True and body["rows_total"] == 1
    assert client.get("/api/curate/vocabulary").status_code == 400


@pytest.mark.parametrize("action,body,expected", [
    ("accept", {"id": "v-1", "aliases": ["A. Ex"], "narrator": True},
     ["vocabulary", "accept", "v-1", "--domain", "demo", "--alias", "A. Ex", "--narrator"]),
    ("reject", {"id": "v-1"}, ["vocabulary", "reject", "v-1", "--domain", "demo"]),
    ("rename", {"id": "v-1", "name": "Anne Ex"}, ["vocabulary", "rename", "v-1", "--domain", "demo", "--name", "Anne Ex"]),
    ("merge", {"id": "v-1", "drop_id": "v-2"}, ["vocabulary", "merge", "v-1", "v-2", "--domain", "demo"]),
    ("split", {"id": "v-1", "alias": "Al", "name": "Al Ex", "disambiguator": "brother"},
     ["vocabulary", "split", "v-1", "--domain", "demo", "--alias", "Al", "--name", "Al Ex", "--disambiguator", "brother"]),
])
def test_vocabulary_action_defaults_to_a_dry_run(client, monkeypatch, action, body, expected):
    seen = []
    monkeypatch.setattr(curate_routes, "_cli", lambda args: seen.append(args) or {"effect": {"summary": "s"}})
    r = client.post(f"/api/curate/vocabulary/{action}", json={"domain": "demo", **body})
    assert r.status_code == 200 and r.json()["effect"] == {"summary": "s"}
    client.post(f"/api/curate/vocabulary/{action}", json={"domain": "demo", **body, "dry_run": False})
    assert seen == [[*expected, "--dryRun"], expected]


def test_vocabulary_action_needs_its_arguments_and_a_known_name(client, monkeypatch):
    monkeypatch.setattr(curate_routes, "_cli", lambda args: {})
    assert client.post("/api/curate/vocabulary/rename", json={"domain": "demo", "id": "v-1"}).status_code == 400
    assert client.post("/api/curate/vocabulary/nuke", json={"domain": "demo", "id": "v-1"}).status_code == 404


def test_vocabulary_cli_failure_is_400(client, monkeypatch):
    def boom(args):
        raise ValueError("no entry v-9")
    monkeypatch.setattr(curate_routes, "_cli", boom)
    r = client.post("/api/curate/vocabulary/reject", json={"domain": "demo", "id": "v-9"})
    assert r.status_code == 400 and "no entry v-9" in r.json()["detail"]


def test_vocabulary_propose_dry_run_by_default_starts_no_job(client, monkeypatch):
    seen = []
    monkeypatch.setattr(curate_routes, "_cli", lambda args: seen.append(args) or {"effect": {"llm": {"calls": 3}}})
    r = client.post("/api/curate/vocabulary/propose", json={"domain": "demo", "match": "*2026*"})
    assert r.status_code == 200 and r.json()["effect"]["llm"]["calls"] == 3
    assert seen == [["vocabulary", "propose", "--domain", "demo", "--match", "*2026*", "--dryRun"]]
    assert curate_routes._propose.get("state", "idle") == "idle"


def test_vocabulary_propose_real_run_is_a_background_job(client, monkeypatch):
    import threading

    seen, done = [], threading.Event()
    monkeypatch.setattr(curate_routes, "_cli", lambda args: (seen.append(args), done.set(), {"stats": {"added": 2}})[2])
    monkeypatch.setattr(curate_routes, "_propose", {"state": "idle"})
    r = client.post("/api/curate/vocabulary/propose", json={"domain": "demo", "dry_run": False})
    assert r.json() == {"dry_run": False, "state": "running"}
    assert done.wait(5)
    for _ in range(100):
        state = client.get("/api/curate/vocabulary/propose").json()
        if state["state"] != "running":
            break
        import time
        time.sleep(0.02)
    assert state["state"] == "done" and state["result"]["stats"]["added"] == 2
    assert seen == [["vocabulary", "propose", "--domain", "demo"]]


def test_vocabulary_propose_refuses_a_second_job(client, monkeypatch):
    monkeypatch.setattr(curate_routes, "_propose", {"state": "running"})
    assert client.post("/api/curate/vocabulary/propose", json={"domain": "demo", "dry_run": False}).status_code == 409


def test_overview_counts_pending_vocabulary(client, monkeypatch):
    monkeypatch.setattr(curate_routes, "_list_proposals", lambda status: [])
    monkeypatch.setattr(curate_routes, "_open_conflicts", lambda: 0)
    monkeypatch.setattr(curate_routes, "_projection_status", lambda: {"drift": False})
    monkeypatch.setattr(curate_routes, "_vocabulary_pending_total", lambda: 4)
    assert client.get("/api/curate/overview").json()["vocabulary_pending"] == 4


def test_vocabulary_pane_is_wired_into_the_page():
    from pathlib import Path

    web = Path(curate_routes.__file__).parent
    page = (web / "templates" / "dashboard.html").read_text()
    js = (web / "static" / "curate_panes.js").read_text()
    assert 'data-queue="vocabulary"' in page and 'data-queue-pane="vocabulary"' in page
    assert "vocabulary: cpLoadVocabulary" in js


def test_vocabulary_batch_route_runs_one_batch_command_and_defaults_to_a_dry_run(client, monkeypatch):
    seen = []
    monkeypatch.setattr(curate_routes, "_cli", lambda args: seen.append(args) or {"effect": {"summary": "s"}, "refused": []})
    ops = [{"action": "accept", "id": "v-1"}, {"action": "reject", "id": "v-2"}]
    assert client.post("/api/curate/vocabulary/batch", json={"domain": "demo", "ops": ops}).status_code == 200
    client.post("/api/curate/vocabulary/batch", json={"domain": "demo", "ops": ops, "dry_run": False})
    assert seen[0][:4] == ["vocabulary", "batch", "--domain", "demo"] and seen[0][-1] == "--dryRun"
    assert seen[1][-1].startswith("@") and "--dryRun" not in seen[1]
    assert client.post("/api/curate/vocabulary/batch", json={"domain": "demo", "ops": []}).status_code == 400


def test_vocabulary_batch_route_passes_type_and_class_through_to_the_ops_file(client, monkeypatch):
    import json

    seen = []

    def fake(args):
        seen.append(json.loads(open(args[args.index("--ops") + 1][1:], encoding="utf-8").read()))
        return {"effect": {"summary": "s"}, "refused": []}

    monkeypatch.setattr(curate_routes, "_cli", fake)
    ops = [{"action": "retype", "id": "v-1", "type": "venue"}, {"action": "reclass", "id": "v-2", "class": "PROJECT", "type": "coding"}]
    r = client.post("/api/curate/vocabulary/batch", json={"domain": "demo", "ops": ops, "dry_run": False})
    assert r.status_code == 200
    assert seen[0][0]["type"] == "venue" and seen[0][1]["class"] == "PROJECT" and seen[0][1]["type"] == "coding"
