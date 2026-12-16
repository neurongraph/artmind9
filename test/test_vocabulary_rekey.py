"""Rekey: staged keys follow the saved vocabulary (spec 2026-12-10 §10.3). Invented names only."""
import json
from unittest.mock import MagicMock

import pytest

from artmind import ingest
from artmind.observations import aggregate_key, key_string, observation_id, scope_token
from artmind.vocabulary import rekey
from artmind.vocabulary.model import Entry, Vocabulary

DOMAIN = "journal"
SCOPE = scope_token("note~abc123def456")


def obs(name, *, vid=None, chunk="c1", cls="PERSON", scope=None, canonical=None, **extra):
    canonical = canonical or name
    o = {
        "id": observation_id(chunk, canonical, cls, DOMAIN, scope=scope),
        "name": name, "canonical_name": canonical, "entity_class": cls, "_domain": DOMAIN,
        "chunk_id": chunk, "doc_id": "doc1",
        "key": key_string(aggregate_key(canonical, cls, DOMAIN, scope=scope)),
    }
    if vid:
        o["_vocabulary_id"] = vid
    if scope:
        o["_scope"] = "document"
    o.update(extra)
    return o


def vocab(*entries):
    return Vocabulary(DOMAIN, list(entries))


def plan(observations, v, relationships=None, promoted=None):
    return rekey.plan_folder(observations, relationships or [], v, scope=SCOPE, promoted=promoted)


def test_rename_sets_the_canonical_name_and_key():
    o = obs("Mara", vid="v-1", canonical="Mara Quill")
    p = plan([o], vocab(Entry("v-1", "Mara Quillen", "PERSON", "accepted")))
    assert p.changed
    new = p.observations[0]
    assert new["canonical_name"] == "Mara Quillen"
    assert new["key"] == key_string(aggregate_key("Mara Quillen", "PERSON", DOMAIN))
    assert new["id"] == observation_id("c1", "Mara Quillen", "PERSON", DOMAIN)
    assert new["name"] == "Mara"  # verbatim kept
    assert p.changes == [("rename", o["key"], new["key"])]


def test_merge_moves_the_dropped_id_onto_the_kept_entry():
    o = obs("Tobin", vid="v-drop", canonical="Tobin")
    p = plan([o], vocab(Entry("v-keep", "Tobin Vale", "PERSON", "accepted", merged_ids=["v-drop"])))
    new = p.observations[0]
    assert new["_vocabulary_id"] == "v-keep"
    assert new["canonical_name"] == "Tobin Vale"
    assert p.changes[0][0] == "merge"


def test_split_moves_only_the_aliass_mentions():
    both = [obs("Sam", vid="v-1", canonical="Sam Ford", chunk="c1"),
            obs("Sam R", vid="v-1", canonical="Sam Ford", chunk="c2")]
    v = vocab(Entry("v-1", "Sam Ford", "PERSON", "accepted"),
              Entry("v-2", "Sam Reed", "PERSON", "accepted", split_from="v-1", split_alias="sam r"))
    p = plan(both, v)
    assert [o["_vocabulary_id"] for o in p.observations] == ["v-1", "v-2"]
    assert p.observations[1]["canonical_name"] == "Sam Reed"
    assert p.observations[0]["canonical_name"] == "Sam Ford"
    assert [c[0] for c in p.changes] == ["split"]


def test_reject_scopes_the_mentions_to_the_document():
    o = obs("Kit", vid="v-1", canonical="Kit Vane")
    p = plan([o], vocab(Entry("v-1", "Kit Vane", "PERSON", "rejected")))
    new = p.observations[0]
    assert "_vocabulary_id" not in new
    assert new["_scope"] == "document"
    assert new["canonical_name"] == "Kit"
    assert new["key"] == key_string(aggregate_key("Kit", "PERSON", DOMAIN, scope=SCOPE))
    assert new["id"] == observation_id("c1", "Kit", "PERSON", DOMAIN, scope=SCOPE)
    assert p.changes[0][0] == "reject"


def test_an_id_that_resolves_to_nothing_is_document_scoped():
    p = plan([obs("Kit", vid="v-gone")], vocab(Entry("v-1", "Other", "PERSON", "accepted")))
    assert p.observations[0]["_scope"] == "document"


def test_promotion_unscopes_a_document_scoped_name():
    o = obs("Pia Moss", scope=SCOPE)
    entry = Entry("v-9", "Pia Moss", "PERSON", "pending")
    p = plan([o], vocab(entry), promoted={("PERSON", "pia moss"): entry})
    new = p.observations[0]
    assert new["_vocabulary_id"] == "v-9"
    assert "_scope" not in new
    assert new["key"] == key_string(aggregate_key("Pia Moss", "PERSON", DOMAIN))
    assert p.changes[0][0] == "promote"


def test_promotion_leaves_described_and_other_class_alone():
    entry = Entry("v-9", "Pia Moss", "PERSON", "pending")
    promoted = {("PERSON", "pia moss"): entry}
    described = obs("Pia Moss", scope=SCOPE, _described=True)
    place = obs("Pia Moss", scope=SCOPE, cls="PLACE")
    p = plan([described, place], vocab(entry), promoted=promoted)
    assert not p.changed


def test_idempotent_for_every_rule():
    v = vocab(Entry("v-keep", "Tobin Vale", "PERSON", "accepted", merged_ids=["v-drop"]),
              Entry("v-1", "Sam Ford", "PERSON", "accepted"),
              Entry("v-2", "Sam Reed", "PERSON", "accepted", split_from="v-1", split_alias="Sam R"),
              Entry("v-r", "Kit Vane", "PERSON", "rejected"),
              Entry("v-9", "Pia Moss", "PERSON", "pending"))
    entry = v.get("v-9")
    promoted = {("PERSON", "pia moss"): entry}
    first = plan([obs("Tobin", vid="v-drop"), obs("Sam R", vid="v-1", canonical="Sam Ford", chunk="c2"),
                  obs("Kit", vid="v-r", canonical="Kit Vane", chunk="c3"),
                  obs("Pia Moss", scope=SCOPE, chunk="c4")], v, promoted=promoted)
    assert first.changed
    again = plan(first.observations, v, promoted=promoted)
    assert not again.changed
    assert again.observations == first.observations


def test_occasions_and_unbound_names_are_untouched():
    occasion = obs("Dinner", cls="EVENT", scope=SCOPE, canonical="Dinner", _valid_time_source="undated")
    plain = obs("Zed")
    p = plan([occasion, plain], vocab(Entry("v-1", "Zed", "PERSON", "accepted")))
    assert not p.changed
    assert p.observations == [occasion, plain]


def test_no_affected_observation_is_unchanged():
    o = obs("Mara Quill", vid="v-1")
    p = plan([o], vocab(Entry("v-1", "Mara Quill", "PERSON", "accepted")))
    assert not p.changed and p.changes == []


def test_observations_that_now_share_an_id_collapse():
    a = obs("Tobin", vid="v-drop", canonical="Tobin", aliases=["T"], context=["one"])
    b = obs("Tobin Vale", vid="v-keep", canonical="Tobin Vale", aliases=["TV"], context=["one", "two"])
    v = vocab(Entry("v-keep", "Tobin Vale", "PERSON", "accepted", merged_ids=["v-drop"]))
    p = plan([a, b], v)
    assert len(p.observations) == 1
    assert p.observations[0]["aliases"] == ["T", "TV"]
    assert p.observations[0]["context"] == ["one", "two"]


def rel(src, tgt, **extra):
    return {"source_id": "e1", "target_id": "e2", "source_name": src["canonical_name"],
            "target_name": tgt["canonical_name"], "rel_type": "KNOWS", "chunk_id": "c1",
            "source_observation_id": src["id"], "target_observation_id": tgt["id"], **extra}


def test_relationship_endpoints_follow_their_observations():
    a = obs("Tobin", vid="v-drop")
    b = obs("Mara Quill", vid="v-1")
    v = vocab(Entry("v-keep", "Tobin Vale", "PERSON", "accepted", merged_ids=["v-drop"]),
              Entry("v-1", "Mara Quill", "PERSON", "accepted"))
    p = plan([a, b], v, [rel(a, b)])
    r = p.relationships[0]
    assert r["source_observation_id"] == p.observations[0]["id"] != a["id"]
    assert r["target_observation_id"] == b["id"]
    assert r["source_name"] == "Tobin Vale"
    assert r["rel_type"] == "KNOWS"


def test_a_relationship_that_became_a_self_loop_is_dropped():
    a = obs("Tobin", vid="v-drop")
    b = obs("Tobin Vale", vid="v-keep")
    v = vocab(Entry("v-keep", "Tobin Vale", "PERSON", "accepted", merged_ids=["v-drop"]))
    p = plan([a, b], v, [rel(a, b)])
    assert p.relationships == []
    assert p.changed


# ── rekey_domain ──────────────────────────────────────────────────────────

@pytest.fixture
def tree(tmp_path, monkeypatch):
    kg = tmp_path / "kg"
    monkeypatch.setattr(ingest, "KG_DIR", kg)
    monkeypatch.setattr(rekey, "_refuse_while_worker_runs", lambda: None)

    def make(name, observations, source_kind=None):
        folder = kg / DOMAIN / name
        folder.mkdir(parents=True)
        doc = {"id": f"id-{name}", "name": name}
        if source_kind:
            doc["source_kind"] = source_kind
        (folder / "document.json").write_text(json.dumps(doc))
        (folder / "observations.json").write_text(json.dumps(observations))
        (folder / "relationships.json").write_text("[]")
        return folder

    return make


def test_dry_run_writes_and_commits_nothing(tree, monkeypatch):
    folder = tree("note~aaa", [obs("Mara", vid="v-1", canonical="Mara Quill")])
    before = (folder / "observations.json").read_text()
    commit, rebuild = MagicMock(return_value=True), MagicMock()
    monkeypatch.setattr(ingest, "commit_to_graph", commit)
    monkeypatch.setattr(ingest, "rebuild_projection", rebuild)
    out = rekey.rekey_domain(DOMAIN, vocab(Entry("v-1", "Mara Quillen", "PERSON", "accepted")), dry_run=True)
    assert (folder / "observations.json").read_text() == before
    commit.assert_not_called()
    rebuild.assert_not_called()
    assert out["folders"] == 1 and out["observations"] == 1 and out["committed"] == 0
    assert out["sample"] and len(out["sample"]) <= 10


def test_real_run_writes_changed_folders_and_rebuilds_once(tree, monkeypatch):
    changed = tree("note~aaa", [obs("Mara", vid="v-1", canonical="Mara Quill")])
    same = tree("note~bbb", [obs("Zed", vid="v-2")])
    table = tree("tab~ccc", [obs("Mara", vid="v-1", canonical="Mara Quill")], source_kind="table")
    same_before = (same / "observations.json").read_text()
    table_before = (table / "observations.json").read_text()
    commit, rebuild = MagicMock(return_value=True), MagicMock(return_value={"ok": 1})
    monkeypatch.setattr(ingest, "commit_to_graph", commit)
    monkeypatch.setattr(ingest, "rebuild_projection", rebuild)
    v = vocab(Entry("v-1", "Mara Quillen", "PERSON", "accepted"), Entry("v-2", "Zed", "PERSON", "accepted"))
    out = rekey.rekey_domain(DOMAIN, v, dry_run=False)
    saved = json.loads((changed / "observations.json").read_text())
    assert saved[0]["canonical_name"] == "Mara Quillen"
    assert (same / "observations.json").read_text() == same_before
    assert (table / "observations.json").read_text() == table_before
    commit.assert_called_once_with(changed, DOMAIN, defer_rebuild=True)
    rebuild.assert_called_once_with(DOMAIN)
    assert out["committed"] == 1 and out["commit_failed"] == [] and out["rebuild"] == {"ok": 1}


def test_rebuild_can_be_left_to_the_caller(tree, monkeypatch):
    tree("note~aaa", [obs("Mara", vid="v-1", canonical="Mara Quill")])
    monkeypatch.setattr(ingest, "commit_to_graph", MagicMock(return_value=True))
    rebuild = MagicMock()
    monkeypatch.setattr(ingest, "rebuild_projection", rebuild)
    out = rekey.rekey_domain(DOMAIN, vocab(Entry("v-1", "Mara Quillen", "PERSON", "accepted")),
                             dry_run=False, rebuild=False)
    rebuild.assert_not_called()
    assert out["committed"] == 1 and out["rebuild"] is None


def test_a_failed_commit_is_recorded_and_retry_recommits_it(tree, monkeypatch, tmp_path):
    monkeypatch.setattr(ingest, "LOGS_DIR", tmp_path / "logs")
    folder = tree("note~aaa", [obs("Mara", vid="v-1", canonical="Mara Quill")])
    commit = MagicMock(return_value=False)
    monkeypatch.setattr(ingest, "commit_to_graph", commit)
    rebuild = MagicMock()
    monkeypatch.setattr(ingest, "rebuild_projection", rebuild)
    v = vocab(Entry("v-1", "Mara Quillen", "PERSON", "accepted"))
    out = rekey.rekey_domain(DOMAIN, v, dry_run=False)
    assert out["commit_failed"] == ["note~aaa"] and out["committed"] == 0
    assert rekey.failed_folders(DOMAIN) == ["note~aaa"]
    rebuild.assert_not_called()
    # staging is already rewritten: a plain re-run finds nothing, `retry` commits exactly it
    commit.return_value = True
    assert rekey.rekey_domain(DOMAIN, v, dry_run=False)["committed"] == 0
    out = rekey.rekey_domain(DOMAIN, v, dry_run=False, retry=True)
    assert out["committed"] == 1
    commit.assert_called_with(folder, DOMAIN, defer_rebuild=True)
    assert rekey.failed_folders(DOMAIN) == []
    assert rekey.rekey_domain(DOMAIN, v, dry_run=False, retry=True)["committed"] == 0


def test_dry_run_does_not_touch_the_failure_record(tree, monkeypatch, tmp_path):
    monkeypatch.setattr(ingest, "LOGS_DIR", tmp_path / "logs")
    tree("note~aaa", [obs("Mara", vid="v-1", canonical="Mara Quill")])
    rekey.rekey_domain(DOMAIN, vocab(Entry("v-1", "Mara Quillen", "PERSON", "accepted")), dry_run=True)
    assert not (tmp_path / "logs").exists()


def test_a_real_run_refuses_while_the_worker_runs(tree, monkeypatch):
    tree("note~aaa", [])
    monkeypatch.setattr(rekey, "_refuse_while_worker_runs", MagicMock(side_effect=ValueError("worker")))
    with pytest.raises(ValueError, match="worker"):
        rekey.rekey_domain(DOMAIN, vocab(), dry_run=False)
    assert rekey.rekey_domain(DOMAIN, vocab(), dry_run=True)["scanned"] == 1


# ── review findings ───────────────────────────────────────────────────────

def test_a_split_after_a_merge_reaches_the_final_state_in_one_run():
    v = vocab(Entry("v-b", "Yara", "PERSON", "accepted", merged_ids=["v-a"]),
              Entry("v-s", "Zeddy Fox", "PERSON", "accepted", split_from="v-b", split_alias="Zeddy"))
    o = [obs("Zeddy", vid="v-a", canonical="Zed"), obs("Zed", vid="v-a", canonical="Zed", chunk="c2")]
    p = plan(o, v)
    assert [x["_vocabulary_id"] for x in p.observations] == ["v-s", "v-b"]
    assert not plan(p.observations, v).changed


def test_collapse_keeps_the_dropped_wording_and_remaps_name_only_relationships():
    a = obs("Tobin", vid="v-drop", canonical="Tobin")
    b = obs("Tobin Vale", vid="v-keep", canonical="Tobin Vale")
    other = obs("Lena", cls="PERSON", canonical="Lena")
    v = vocab(Entry("v-keep", "Tobin Vale", "PERSON", "accepted", merged_ids=["v-drop"]))
    r1 = {"source_name": "Tobin", "target_name": "Lena", "rel_type": "KNOWS", "chunk_id": "c1"}
    r2 = {"source_name": "Tobin Vale", "target_name": "Lena", "rel_type": "KNOWS", "chunk_id": "c1"}
    loop = {"source_name": "Tobin", "target_name": "Tobin Vale", "rel_type": "SAME", "chunk_id": "c1"}
    p = plan([b, a, other], v, [r1, r2, loop])
    assert "Tobin" in p.observations[0]["aliases"]
    assert p.relationships == [{**r1, "source_name": "Tobin Vale"}]


def test_reject_then_reaccept_stays_scoped_until_promoted():
    rejected = vocab(Entry("v-1", "Mara Quillen", "PERSON", "rejected"))
    scoped = plan([obs("Mara", vid="v-1", canonical="Mara Quillen")], rejected).observations
    accepted = Entry("v-1", "Mara Quillen", "PERSON", "accepted")
    v = vocab(accepted)
    assert not plan(scoped, v).changed  # documented: accepting does not pull them back
    back = plan(scoped, v, promoted={("PERSON", "mara"): accepted})
    assert back.observations[0]["_vocabulary_id"] == "v-1"
    assert "_scope" not in back.observations[0]


def test_a_retyped_entry_reaches_its_staged_mentions_and_clearing_it_removes_the_type():
    o = obs("Mara", vid="v-1", canonical="Mara Quill")
    typed = plan([o], vocab(Entry("v-1", "Mara Quill", "PERSON", "accepted", type="friend")))
    assert typed.changed and typed.observations[0]["type"] == "friend"
    assert typed.observations[0]["id"] == o["id"]  # a type never moves the key
    cleared = plan(typed.observations, vocab(Entry("v-1", "Mara Quill", "PERSON", "accepted")))
    assert cleared.changed and "type" not in cleared.observations[0]
    again = plan(typed.observations, vocab(Entry("v-1", "Mara Quill", "PERSON", "accepted", type="friend")))
    assert not again.changed
