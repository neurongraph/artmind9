# test/test_extraction_drops.py
import json
from pathlib import Path

from artmind.extraction_check.drops import ADJUSTING, WARN_SHARE, summarise_drops


def _stage(kg: Path, domain: str, folder: str, observations: int, relationships: int, *, table=False):
    d = kg / domain / folder
    d.mkdir(parents=True)
    (d / "observations.json").write_text(json.dumps([{"id": f"o{i}"} for i in range(observations)]))
    (d / "relationships.json").write_text(json.dumps([{"rel_type": "R"} for _ in range(relationships)]))
    (d / "document.json").write_text(json.dumps({"source_kind": "table"} if table else {"name": folder}))


def _drops(logs: Path, domain: str, folder: str, items: list[tuple[str, str]]):
    d = logs / "extraction-debug" / domain / folder
    d.mkdir(parents=True)
    counts: dict = {}
    for reason, _ in items:
        counts[reason] = counts.get(reason, 0) + 1
    d.joinpath("drops.json").write_text(json.dumps(
        {"counts": counts, "items": [{"reason": r, "item": i} for r, i in items]}))


def _linking(domain):
    return "linking"


def test_counts_shares_and_documents_per_reason(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "cases", "a~1", observations=6, relationships=2)
    _stage(kg, "cases", "b~2", observations=1, relationships=0)
    _drops(logs, "cases", "a~1", [("undeclared_relationship", "PERSON-OWNS-SYSTEM"), ("downgraded", "x")])
    _drops(logs, "cases", "b~2", [("undeclared_relationship", "TEAM-RUNS-CASE")])

    out = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking)

    # items = kept 9 + removed 2 (downgraded adjusts, it removes nothing)
    assert out["items"] == 11
    assert out["dropped"] == 2 and out["adjusted"] == 1
    by = {r["reason"]: r for r in out["reasons"]}
    assert by["undeclared_relationship"] == {"reason": "undeclared_relationship", "count": 2,
                                             "share": round(2 / 11, 4), "effect": "dropped", "documents": 2}
    assert by["downgraded"]["effect"] == "adjusted" and by["downgraded"]["documents"] == 1
    assert [r["reason"] for r in out["reasons"]] == ["undeclared_relationship", "downgraded"]  # by count
    assert out["domains"] == [{"domain": "cases", "mode": "linking", "documents": 2, "logged": 2,
                               "kept": {"observations": 7, "relationships": 2}, "dropped": 2, "adjusted": 1}]


def test_item_text_only_with_samples(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "cases", "a~1", observations=1, relationships=0)
    _drops(logs, "cases", "a~1", [("bad_link", "C9"), ("bad_link", "C8"), ("bad_link", "C7")])

    plain = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking)
    assert "samples" not in plain["reasons"][0]

    two = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking, samples=2)
    assert two["reasons"][0]["samples"] == [{"folder": "a~1", "item": "C9"}, {"folder": "a~1", "item": "C8"}]


def test_over_threshold_warns(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "cases", "a~1", observations=9, relationships=0)
    _drops(logs, "cases", "a~1", [("unlinked_endpoint", "of 3")])  # 1 / 10 = 10 %

    out = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking)

    assert out["over_threshold"] == ["unlinked_endpoint"]
    assert any("unlinked_endpoint" in w and "5 %" in w for w in out["warnings"])
    assert WARN_SHARE == 0.05


def test_family_children_tables_scratch_and_open_mode(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "bank", "root~1", observations=1, relationships=0)
    _stage(kg, "bank.cases", "a~1", observations=2, relationships=1)
    _stage(kg, "bank.cases", "rows~1", observations=50, relationships=0, table=True)  # table2graph: skipped
    (kg / "bank.cases" / "a~1.artmind-tmp").mkdir()  # scratch sibling: skipped
    _stage(kg, "banking", "other~1", observations=5, relationships=0)  # not in the family
    modes = {"bank": "open", "bank.cases": "linking"}

    out = summarise_drops("bank", kg_dir=kg, logs_dir=logs, mode_of=modes.get)

    assert [d["domain"] for d in out["domains"]] == ["bank", "bank.cases"]
    assert out["domains"][1]["documents"] == 1 and out["domains"][1]["logged"] == 0
    assert out["items"] == 4 and out["reasons"] == [] and out["over_threshold"] == []
    assert any(w.startswith("bank: extracts in open mode") for w in out["warnings"])


def test_nothing_staged(tmp_path):
    out = summarise_drops("ghost", kg_dir=tmp_path / "kg", logs_dir=tmp_path / "logs", mode_of=_linking)
    assert out["items"] == 0 and out["domains"] == [] and out["reasons"] == []
    assert out["warnings"] == ["ghost: nothing staged"]


def test_unreadable_drops_file_is_warned_and_skipped(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "cases", "a~1", observations=1, relationships=0)
    bad = logs / "extraction-debug" / "cases" / "a~1"
    bad.mkdir(parents=True)
    (bad / "drops.json").write_text("{not json")

    out = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking)

    assert out["reasons"] == [] and out["domains"][0]["logged"] == 0
    assert any("a~1" in w and "unreadable" in w for w in out["warnings"])


def test_adjusting_set_matches_spec():
    assert ADJUSTING == {"downgraded", "undeclared_type", "undeclared_property", "bad_value",
                         "label_as_occasion", "unstorable_value"}


def test_non_dict_counts_or_non_int_value_skips_the_file(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "cases", "a~1", observations=1, relationships=0)
    _stage(kg, "cases", "b~2", observations=1, relationships=0)
    for folder, body in (("a~1", {"counts": ["x"], "items": []}), ("b~2", {"counts": {"bad_link": "many"}})):
        d = logs / "extraction-debug" / "cases" / folder
        d.mkdir(parents=True)
        (d / "drops.json").write_text(json.dumps(body))

    out = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking)

    assert out["reasons"] == [] and out["domains"][0]["logged"] == 0
    assert "cases/a~1: drops.json unreadable, skipped" in out["warnings"]
    assert "cases/b~2: drops.json unreadable, skipped" in out["warnings"]
