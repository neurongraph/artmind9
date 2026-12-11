import pytest

from artmind.linking.dates import DEFAULT_WORDS, When, relative_words, resolve

ANCHOR = "2025-03-12"  # a Wednesday


@pytest.mark.parametrize("phrase,start,precision", [
    ("today", "2025-03-12", "day"),
    ("yesterday", "2025-03-11", "day"),
    ("tomorrow", "2025-03-13", "day"),
    ("3 days ago", "2025-03-09", "day"),
    ("two weeks ago", "2025-02-26", "day"),
    ("in 2 days", "2025-03-14", "day"),
    ("5 days later", "2025-03-17", "day"),
    ("last Monday", "2025-03-10", "day"),
    ("next Monday", "2025-03-17", "day"),
    ("this Friday", "2025-03-14", "day"),
    ("on Tuesday", "2025-03-11", "day"),
    ("Wednesday", "2025-03-12", "day"),
    ("last month", "2025-02-01", "month"),
    ("next year", "2026-01-01", "year"),
    ("in March", "2025-03-01", "month"),
    ("2 months ago", "2025-01-01", "month"),
])
def test_relative_patterns(phrase, start, precision):
    w = resolve(phrase, ANCHOR)
    assert (w.valid_from, w.precision, w.source) == (start, precision, "phrase")


def test_absolute_dates_need_no_anchor():
    w = resolve("14 March 2024", None)
    assert (w.valid_from, w.precision, w.source) == ("2024-03-14", "day", "phrase")


def test_last_week_is_a_range():
    w = resolve("last week", ANCHOR)
    assert (w.valid_from, w.valid_to, w.precision) == ("2025-03-03", "2025-03-10", "day")


def test_model_value_is_the_fallback_and_marked():
    w = resolve("after the holidays", ANCHOR, model_value="2025-01-06")
    assert (w.valid_from, w.source) == ("2025-01-06", "model")


def test_no_anchor_no_model_stays_undated():
    w = resolve("last Monday", None)
    assert w == When("last Monday", None, None, "none", None, "")


def test_empty_phrase():
    assert resolve("", ANCHOR).precision == "none"


def test_words_override_from_schema():
    words = relative_words({"temporal": {"relative_words": {"yesterday": ["gestern"]}}})
    assert resolve("gestern", ANCHOR, words=words).valid_from == "2025-03-11"
    assert "yesterday" not in words["yesterday"]
    assert DEFAULT_WORDS["yesterday"] == ("yesterday",)


def test_huge_counts_are_undated_not_raised():
    for phrase in ("99999999999 days ago", "in 99999999999 weeks", "20000 years ago"):
        w = resolve(phrase, ANCHOR)
        assert w.precision == "none" and w.source == "", phrase


@pytest.mark.parametrize("phrase,start,precision", [
    ("3 March", "2025-03-03", "day"),
    ("March 3", "2025-03-03", "day"),
    ("3rd March", "2025-03-03", "day"),
    ("Monday 3 March", "2025-03-03", "day"),
    ("last May", "2024-05-01", "month"),
    ("next May", "2025-05-01", "month"),
    ("last March", "2024-03-01", "month"),
    ("next March", "2026-03-01", "month"),
    ("last January", "2025-01-01", "month"),
    ("next April", "2025-04-01", "month"),
    ("in December", "2025-12-01", "month"),
])
def test_dates_without_a_year(phrase, start, precision):
    w = resolve(phrase, ANCHOR)
    assert (w.valid_from, w.precision, w.source) == (start, precision, "phrase")


def test_ordinal_words_are_overridable():
    assert "ordinals" in DEFAULT_WORDS
    words = relative_words({"temporal": {"relative_words": {"ordinals": ["te"]}}})
    assert resolve("3te March", ANCHOR, words=words).valid_from == "2025-03-03"


def test_impossible_day_is_undated():
    assert resolve("31 February", ANCHOR).precision == "none"


def test_empty_override_strings_are_ignored():
    assert relative_words({"temporal": {"relative_words": {"yesterday": [""]}}})["yesterday"] == ("yesterday",)
    words = relative_words({"temporal": {"relative_words": {"yesterday": ["", "gestern"]}}})
    assert words["yesterday"] == ("gestern",)
