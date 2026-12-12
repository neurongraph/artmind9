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
