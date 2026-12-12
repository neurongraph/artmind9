"""Measure-shaped objects ({value, unit}) flatten to one value, on observations and edges."""
import pytest

from artmind.ingest import _flatten_props
from artmind.observations import flatten_domain_props, measure_value

FLATTENERS = [flatten_domain_props, _flatten_props]


@pytest.mark.parametrize("flatten", FLATTENERS)
@pytest.mark.parametrize("obj,expected", [
    ({"value": 4, "unit": "hours"}, "4 hours"),
    ({"amount": 100000, "currency": "GBP"}, "100000 GBP"),
    ({"value": "<0.5%"}, "<0.5%"),
    ({"quantity": 3}, 3),
    ({"number": 7, "unit": "kg"}, "7 kg"),
])
def test_measure_object_becomes_one_value(flatten, obj, expected):
    assert flatten({"k": obj}) == {"k": expected}


@pytest.mark.parametrize("flatten", FLATTENERS)
@pytest.mark.parametrize("obj", [
    {"value": [1, 2], "unit": "hours"},
    {"value": {"a": 1}},
    {"value": 4, "unit": "hours", "note": "x"},
    {"unit": "hours"},
    {"value": 4, "amount": 5},
    {"value": 4, "unit": "h", "currency": "GBP"},
])
def test_other_objects_still_dropped(flatten, obj):
    assert flatten({"k": obj}) == {}


def test_measure_value_helper():
    assert measure_value({"value": 4, "unit": "hours"}) == "4 hours"
    assert measure_value({"value": 4, "extra": 1}) is None
    assert measure_value("x") is None


def test_lost_records_unstorable_keys_only():
    lost: list = []
    out = flatten_domain_props({
        "m": {"value": 4, "unit": "hours"},          # a measure: stored, not lost
        "d": {"a": "x", "b": "y"},                    # a map: lost
        "l": ["ok", {"n": 1}, ["x"], ""],             # nested/empty items removed: lost once
        "fine": ["a", "b"], "s": "v", "empty": "",    # nothing lost
    }, lost=lost)
    assert out == {"m": "4 hours", "l": ["ok"], "fine": ["a", "b"], "s": "v"}
    assert sorted(lost) == ["d", "l"]


def test_lost_defaults_to_none():
    assert flatten_domain_props({"d": {"a": 1}}) == {}
