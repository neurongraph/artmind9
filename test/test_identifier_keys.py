"""A class's declared `identifier:` keys its entities, whatever their identity (P5a Task 1)."""
from artmind import ingest as ing
from artmind.observations import normalize_identifier
from artmind.retime import retime_observations
from artmind.vocabulary.model import Entry, Vocabulary
from artmind.vocabulary.rekey import plan_folder

SCHEMA = {
    "domain": "bank",
    "entity_types": {
        "TRANSACTION": {
            "identity": "occasion", "description": "A payment.",
            "identifier": "transaction_id",
            "properties": {"transaction_id": {"description": "Its id"}},
        },
    },
}
DOCUMENT = {"id": "doc1", "_valid_from": "2025-03-10", "version": 1}


def test_identifier_values_normalise_case_spaces_and_leading_zeros():
    assert normalize_identifier("CTL-017") == normalize_identifier("ctl 17") == normalize_identifier("CTL17")
    assert normalize_identifier("  TX-000123 ") == normalize_identifier("tx123")
    assert normalize_identifier("") is None and normalize_identifier(None) is None


def _build(props):
    entity = {"id": "e1", "name": "Payment to Acme", "entity_class": "TRANSACTION",
              "chunk_id": "doc1_001", "doc_id": "doc1", "_domain": "bank"}
    observations, _ = ing._build_observations(
        [entity], [{"id": "e1", "properties": props}], {}, SCHEMA, DOCUMENT)
    return observations[0]


def test_a_class_identifier_keys_the_observation_whatever_its_identity():
    obs = _build({"transaction_id": "TX-0042"})
    assert obs["key"] == "tx42|TRANSACTION|bank"
    assert obs["_key_identity"] == "tx42"
    plain = _build({})
    assert "_key_identity" not in plain
    assert plain["key"].startswith("payment to acme~2025-03-10|")


def test_retime_keeps_an_identifier_key():
    obs = _build({"transaction_id": "TX-0042"})
    (after,), _ = retime_observations([obs], {**DOCUMENT, "_valid_from": "2025-04-01"}, SCHEMA)
    assert after["key"] == obs["key"] and after["id"] == obs["id"]
    assert after["_key_identity"] == "tx42"


def test_rekey_keeps_an_identifier_key():
    obs = {**_build({"transaction_id": "TX-0042"}), "_vocabulary_id": "v-1"}
    entry = Entry(id="v-1", name="Acme Payment", entity_class="TRANSACTION", status="accepted")
    vocab = Vocabulary(domain="bank", entries=[entry])
    plan = plan_folder([obs], [], vocab, scope="d-0123456789")
    (new,) = plan.observations
    assert new["key"] == obs["key"] and new["id"] == obs["id"]
    assert new["canonical_name"] == "Acme Payment"


def test_identifiers_keep_number_boundaries():
    n = normalize_identifier
    assert n("CTL-017") == n("ctl 17") == n("CTL17") == n("ＣＴＬ–17")
    assert len({n("A-1-2"), n("A12")}) == 2
    assert len({n("1.10"), n("1.1.0"), n("110")}) == 3
    assert n("1.1") != n("11")
    assert n("SAR/2024/7") != n("SAR20247")
    assert n("007") == n("7") and n("0") == n("00") == "0"
    assert n("A‑1") == n("A-1") == n("A−1")


def test_a_very_long_digit_run_does_not_crash():
    assert normalize_identifier("1" * 5000) == "1" * 5000


def test_retime_derives_the_identifier_key_itself():
    plain = _build({})
    with_value = {**plain, "transaction_id": "TX-0042", "_scope": "document"}
    (after,), _ = retime_observations([with_value], DOCUMENT, SCHEMA)
    assert after["key"] == "tx42|TRANSACTION|bank" and after["_key_identity"] == "tx42"
    assert "_scope" not in after
    assert after["id"] == _build({"transaction_id": "TX-0042"})["id"]
    # the value is gone: normal key and id again
    (back,), _ = retime_observations([{k: v for k, v in after.items() if k != "transaction_id"}], DOCUMENT, SCHEMA)
    assert "_key_identity" not in back
    assert back["key"] == plain["key"] and back["id"] == plain["id"]


def test_rekey_drops_scope_on_an_identifier_keyed_observation():
    obs = {**_build({"transaction_id": "TX-1"}), "_scope": "document", "_vocabulary_id": "v-1"}
    entry = Entry(id="v-1", name="X", entity_class="TRANSACTION", status="accepted")
    plan = plan_folder([obs], [], Vocabulary(domain="bank", entries=[entry]), scope="d-0123456789")
    assert "_scope" not in plan.observations[0]


def test_table2graph_keys_by_a_declared_identifier():
    from artmind import table2graph as t2g
    from test_table2graph import COLUMNS, MAPPING, ROWS, TABLE

    schema = {"name": "perf", "entity_types": {
        "PERSON": {"kind": "recurrent", "identifier": "talent_id",
                   "properties": {"talent_id": {}, "first_name": {}, "last_name": {}, "full_name": {},
                                  "band": {}, "roles": {}, "is_functional_manager": {}}},
        "PERFORMANCE_SEGMENT": {"kind": "occurrent", "properties": {
            "segment": {}, "year": {}, "segmented_on": {"temporal": "valid_from"},
            "productive_utilization": {}}},
    }}
    staged, _ = t2g.build_staged(TABLE, ROWS, COLUMNS, t2g.parse_mapping(MAPPING), schema)
    people = [o for o in staged["observations"] if o["entity_class"] == "PERSON" and o.get("talent_id")]
    assert people and all(o["key"] == f"{normalize_identifier(o['talent_id'])}|PERSON|perf" for o in people)
    assert all(o["_key_identity"] == normalize_identifier(o["talent_id"]) for o in people)


def test_an_identifier_keyed_observation_carries_no_document_scope():
    entity = {"id": "e1", "name": "Payment to Acme", "entity_class": "TRANSACTION",
              "chunk_id": "doc1_001", "doc_id": "doc1", "_domain": "bank", "_scope": "document"}
    observations, _ = ing._build_observations(
        [entity], [{"id": "e1", "properties": {"transaction_id": "TX-0042"}}], {}, SCHEMA, DOCUMENT,
        scope_token="d-0123456789")
    assert observations[0]["key"] == "tx42|TRANSACTION|bank" and "_scope" not in observations[0]
