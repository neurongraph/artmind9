import re

from artmind.linking.candidates import build
from artmind.linking.check import Drops, check_links, check_relationships, declared_direction, sentence
from _linking import SCHEMA, vocabulary

TEXT = ("Mara met Tobin Vale at Northwind Harbour last Monday. A man in a grey suit watched. "
        "I felt anxious about it.")
ANCHOR = "2025-03-12"


def run(answer, *, text=TEXT, interpreted=False, stems=("journal_note",)):
    """Answers name a candidate as "@<entry name>"; mapped here to its C<n> (numbers depend on
    match length, so tests never hard-code them)."""
    cands, _ = build(text, vocabulary(), SCHEMA)
    number = {c.name: c.number for c in cands}
    mentions = answer.get("mentions") if isinstance(answer, dict) else None
    for m in mentions if isinstance(mentions, list) else []:
        if isinstance(m, dict) and str(m.get("link", "")).startswith("@"):
            m["link"] = f"C{number[m['link'][1:]]}"
    return check_links([answer], text, SCHEMA, cands, anchor=ANCHOR, stems=stems, interpreted=interpreted)


def by_name(entities):
    return {e["name"]: e for e in entities}


def test_linked_mention_takes_the_entry_name_and_id():
    ents, edges, drops = run({"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}]})
    e = by_name(ents)["Mara Quill"]
    assert e["entity_class"] == "PERSON" and e["_vocabulary_id"] == "v-00000001"
    assert e["aliases"] == ["Mara"] and e["context"] == ["Mara met Tobin Vale at Northwind Harbour last Monday."]
    assert drops.counts == {}


def test_span_not_in_text_is_dropped():
    _, _, drops = run({"mentions": [{"m": 1, "span": "Zed Unknown", "link": "@Mara Quill"}]})
    assert drops.counts == {"span_missing": 1}


def test_bad_candidate_number_is_dropped():
    _, _, drops = run({"mentions": [{"m": 1, "span": "Mara", "link": "C99"}]})
    assert drops.counts == {"bad_link": 1}


def test_span_must_be_a_form_of_the_linked_entry_unless_first_person():
    _, _, drops = run({"mentions": [{"m": 1, "span": "Tobin Vale", "link": "@Mara Quill"}]})
    assert drops.counts == {"bad_link": 1}
    ents, _, _ = run({"mentions": [{"m": 1, "span": "I", "link": "@Ash Ren"}]})
    assert by_name(ents)["Ash Ren"]["_vocabulary_id"] == "v-00000004"


def test_proposed_name_is_document_scoped():
    text = "Mara met Ilse Fern at the harbour."
    ents, _, drops = run({"mentions": [{"m": 1, "span": "Ilse Fern", "proposed": {"name": "Ilse Fern", "class": "PERSON"}}]}, text=text)
    e = by_name(ents)["Ilse Fern"]
    assert e["_scope"] == "document" and "_vocabulary_id" not in e and drops.counts == {}


def test_proposed_rejects_pronoun_filename_and_wrong_class():
    text = "She read journal_note and saw Ilse Fern."
    _, _, drops = run({"mentions": [
        {"m": 1, "span": "She", "proposed": {"name": "She", "class": "PERSON"}},
        {"m": 2, "span": "journal_note", "proposed": {"name": "journal_note", "class": "PERSON"}},
        {"m": 3, "span": "Ilse Fern", "proposed": {"name": "Ilse Fern", "class": "EVENT"}},
    ]}, text=text)
    assert drops.counts == {"not_admitted": 3}


def test_described_person_only_as_who():
    answer = {
        "mentions": [{"m": 3, "span": "A man in a grey suit", "described": {"class": "PERSON"}}],
        "occasions": [],
    }
    _, _, drops = run(answer)
    assert drops.counts == {"described_not_who": 1}
    answer["occasions"] = [{"o": 1, "class": "EVENT", "what": "watching the harbour", "type": "meeting",
                            "who": [{"ref": "m3", "rel": "PARTICIPATES_IN"}],
                            "context": "A man in a grey suit watched.", "derivation": "stated"}]
    ents, edges, drops = run(answer)
    e = by_name(ents)["A man in a grey suit"]
    assert e["_scope"] == "document" and e["_described"] is True
    assert [(x["source_name"], x["rel_type"], x["role"]) for x in edges] == [
        ("A man in a grey suit", "PARTICIPATES_IN", "who")]


def test_occasion_with_roles_date_type_and_derivation():
    answer = {
        "mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}, {"m": 2, "span": "Northwind Harbour", "link": "@Northwind Harbour"}],
        "occasions": [{"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting", "when": "last Monday",
                       "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}], "where": [{"ref": "m2", "rel": "OCCURS_AT"}],
                       "context": "Mara met Tobin Vale at Northwind Harbour last Monday.", "derivation": "stated"}],
    }
    ents, edges, drops = run(answer)
    occ = by_name(ents)["harbour meeting"]
    assert occ["entity_class"] == "EVENT" and occ["type"] == "meeting" and occ["_derivation"] == "stated"
    assert occ["_when"]["valid_from"] == "2025-03-10" and occ["_when"]["source"] == "phrase"
    got = {(x["source_name"], x["rel_type"], x["target_name"], x["role"]) for x in edges}
    assert got == {("Mara Quill", "PARTICIPATES_IN", "harbour meeting", "who"),
                   ("harbour meeting", "OCCURS_AT", "Northwind Harbour", "where")}
    assert all(x["_derivation"] == "stated" for x in edges)
    assert drops.counts == {}


def test_occasion_checks():
    answer = {
        "mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
        "occasions": [
            {"o": 1, "class": "EVENT", "what": "", "type": "meeting"},
            {"o": 2, "class": "EVENT", "what": "a party", "type": "party", "context": "not in the text",
             "derivation": "stated", "who": [{"ref": "m1", "rel": "KNOWS"}, {"ref": "m9", "rel": "PARTICIPATES_IN"}]},
            {"o": 3, "class": "PLACE", "what": "x"},
        ],
    }
    ents, edges, drops = run(answer)
    occ = by_name(ents)["a party"]
    assert occ["type"] == "" and occ["_derivation"] == "inferred"
    assert occ["_when"]["precision"] == "none"
    assert edges == []
    assert drops.counts == {"no_name": 1, "undeclared_type": 1, "downgraded": 1,
                            "undeclared_relationship": 1, "unlinked_endpoint": 1, "bad_class": 1}


def test_why_runs_from_the_occasion_holding_it():
    answer = {"occasions": [
        {"o": 1, "class": "EVENT", "what": "storm", "type": "trip"},
        {"o": 2, "class": "EVENT", "what": "harbour closed", "type": "trip",
         "why": [{"ref": "o1", "rel": "CAUSED_BY"}]},
    ]}
    _, edges, _ = run(answer)
    assert [(e["source_name"], e["rel_type"], e["target_name"], e["role"]) for e in edges] == [
        ("harbour closed", "CAUSED_BY", "storm", "why")]


def test_interpreted_text_marks_stated_items():
    answer = {"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
              "occasions": [{"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
                             "context": "Mara met Tobin Vale at Northwind Harbour last Monday.", "derivation": "stated",
                             "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}]}]}
    ents, edges, _ = run(answer, interpreted=True)
    assert by_name(ents)["harbour meeting"]["_derivation"] == "interpreted"
    assert edges[0]["_derivation"] == "interpreted"


def test_labels_attach_to_declared_values_only():
    answer = {"mentions": [{"m": 1, "span": "I", "link": "@Ash Ren"}],
              "labels": [{"class": "EMOTION", "value": "Anxiety", "of": 1, "span": "anxious"},
                         {"class": "EMOTION", "value": "rage", "of": 1}]}
    ents, _, drops = run(answer)
    assert by_name(ents)["anxiety"]["entity_class"] == "EMOTION"
    assert by_name(ents)["anxiety"]["type"] == "anxiety"  # a label is its own type
    assert drops.counts == {"undeclared_label": 1}


def test_split_answers_get_prefixed_ids():
    cands, _ = build(TEXT, vocabulary(), SCHEMA)
    mara = next(c.number for c in cands if c.name == "Mara Quill")
    a = {"mentions": [{"m": 1, "span": "Mara", "link": f"C{mara}"}]}
    ents, _, _ = check_links([a, a], TEXT, SCHEMA, cands, anchor=ANCHOR, stems=(), interpreted=False)
    assert sorted(e["id"] for e in ents) == ["a1_m1", "a2_m1"]


def test_garbage_shapes_are_dropped_not_raised():
    _, _, drops = run({"mentions": "nope", "occasions": [None, 3], "labels": {}})
    assert drops.counts.get("malformed", 0) >= 1


def test_helpers():
    assert sentence("One. Two words here. Three.", "words") == "Two words here."
    assert declared_direction(SCHEMA, "EVENT", "PERSON", "PARTICIPATES_IN") == ("PERSON", "EVENT")
    assert declared_direction(SCHEMA, "PERSON", "PLACE", "OCCURS_AT") is None
    d = Drops()
    d.add("x", item="a")
    d.extend(Drops.from_json(d.to_json()))
    assert d.counts == {"x": 2}


ENTS = [
    {"id": "m1", "name": "Mara Quill", "entity_class": "PERSON"},
    {"id": "m2", "name": "Tobin Vale", "entity_class": "PERSON"},
    {"id": "m3", "name": "Northwind Harbour", "entity_class": "PLACE"},
    {"id": "o1", "name": "harbour meeting", "entity_class": "EVENT"},
    {"id": "o2", "name": "storm", "entity_class": "EVENT"},
]


def test_relationships_checked_and_oriented():
    answer = {"relationships": [
        {"source": "m1", "target": "m2", "name": "knows", "derivation": "stated",
         "context": "Mara met Tobin Vale at Northwind Harbour last Monday."},
        {"source": "m3", "target": "m1", "name": "LIVES_IN", "derivation": "inferred"},
        {"source": "o1", "target": "o2", "name": "CAUSED_BY", "derivation": "stated", "context": "nowhere"},
        {"source": "m1", "target": "m3", "name": "OWNS"},
        {"source": "m1", "target": "m9", "name": "KNOWS"},
        {"source": "m1", "target": "m1", "name": "KNOWS"},
    ]}
    rels, drops = check_relationships([answer], TEXT, SCHEMA, ENTS, interpreted=False)
    got = {(r["source_name"], r["rel_type"], r["target_name"], r["role"], r["_derivation"]) for r in rels}
    assert got == {
        ("Mara Quill", "KNOWS", "Tobin Vale", None, "stated"),
        ("Mara Quill", "LIVES_IN", "Northwind Harbour", None, "inferred"),
        ("harbour meeting", "CAUSED_BY", "storm", "why", "inferred"),
    }
    assert drops.counts == {"downgraded": 1, "undeclared_relationship": 1, "unlinked_endpoint": 1, "self_loop": 1}


def test_relationships_ids_resolve_per_answer_prefix():
    ents = [{**e, "id": f"a1_{e['id']}"} for e in ENTS[:2]]
    answer = {"relationships": [{"source": "m1", "target": "m2", "name": "KNOWS"}]}
    rels, _ = check_relationships([answer], TEXT, SCHEMA, ents, interpreted=False)
    assert rels[0]["source_id"] == "a1_m1"


def test_literal_candidate_link_from_the_prompt_example_shape():
    ents, _, drops = run({"mentions": [{"m": 1, "span": "I", "link": "C1"}]})
    assert by_name(ents)["Ash Ren"]["_vocabulary_id"] == "v-00000004" and drops.counts == {}


def test_mention_keys_are_normalised():
    answer = {"mentions": [{"m": "M1", "span": "Mara", "link": "@Mara Quill"},
                           {"m": " 02 ", "span": "Northwind Harbour", "link": "@Northwind Harbour"}],
              "occasions": [{"o": "O1", "class": "EVENT", "what": "harbour meeting", "type": "meeting",
                             "who": [{"ref": "M1", "rel": "PARTICIPATES_IN"}],
                             "where": [{"ref": 2, "rel": "OCCURS_AT"}]}]}
    ents, edges, drops = run(answer)
    assert drops.counts == {} and len(edges) == 2
    assert {e["id"] for e in ents} == {"m1", "m2", "o1"}
    for ref in ("m1", "M1", 1, "01"):
        answer["occasions"][0]["who"] = [{"ref": ref, "rel": "PARTICIPATES_IN"}]
        assert len(run(answer)[1]) == 2, ref


def test_missing_and_duplicate_ids_are_dropped():
    answer = {"mentions": [{"span": "Mara", "link": "@Mara Quill"},
                           {"m": 1, "span": "Tobin Vale", "link": "@Tobin Vale"},
                           {"m": "m1", "span": "Northwind Harbour", "link": "@Northwind Harbour"},
                           {"m": 1, "span": "A man in a grey suit", "described": {"class": "PERSON"}}]}
    ents, _, drops = run(answer)
    assert [e["name"] for e in ents] == ["Tobin Vale"]
    assert drops.counts == {"no_id": 1, "duplicate_id": 2}


def test_described_kept_only_when_its_own_edge_resolved():
    answer = {"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"},
                           {"m": 2, "span": "A man in a grey suit", "described": {"class": "PERSON"}}],
              "occasions": [{"o": 1, "class": "EVENT", "what": "watching", "type": "meeting",
                             "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}]}]}
    ents, _, drops = run(answer)
    assert "A man in a grey suit" not in by_name(ents) and drops.counts == {"described_not_who": 1}


def test_stated_needs_whole_words_and_four_words():
    base = {"o": 1, "class": "EVENT", "what": "x", "type": "meeting", "derivation": "stated"}
    ents, _, d = run({"occasions": [{**base, "context": "Mara met Tobin"}]})
    assert ents[0]["_derivation"] == "inferred" and d.counts == {"downgraded": 1}
    ents, _, d = run({"occasions": [{**base, "context": "ara met Tobin Va"}]})
    assert ents[0]["_derivation"] == "inferred" and d.counts == {"downgraded": 1}
    ents, _, d = run({"occasions": [{**base, "context": "Mara met Tobin Vale"}]})
    assert ents[0]["_derivation"] == "stated" and d.counts == {}


def test_short_quote_stays_stated_when_it_is_a_whole_sentence():
    text = "I met Mara. Then we left for the harbour."
    base = {"o": 1, "class": "EVENT", "what": "x", "type": "meeting", "derivation": "stated"}
    ents, _, d = run({"occasions": [{**base, "context": "I met Mara."}]}, text=text)
    assert ents[0]["_derivation"] == "stated" and d.counts == {}
    ents, _, d = run({"occasions": [{**base, "context": "met Mara"}]}, text=text)
    assert ents[0]["_derivation"] == "inferred" and d.counts == {"downgraded": 1}


def test_no_and_etc_do_not_hide_a_sentence_end():
    assert sentence("I said no. Then Tobin left.", "Tobin") == "Then Tobin left."
    assert sentence("Tea, etc. Then Tobin left.", "Tobin") == "Then Tobin left."


def test_role_edges_are_deduplicated():
    answer = {"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
              "occasions": [{"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
                             "who": [{"ref": 1, "rel": "PARTICIPATES_IN"}, {"ref": "M01", "rel": "PARTICIPATES_IN"}]}]}
    _, edges, _ = run(answer)
    assert len(edges) == 1


def test_label_of_resolves_to_a_mention_entity():
    answer = {"mentions": [{"m": 1, "span": "I", "link": "@Ash Ren"}],
              "labels": [{"class": "EMOTION", "value": "anxiety", "of": "M1"},
                         {"class": "EMOTION", "value": "joy", "of": 7},
                         {"class": "EMOTION", "value": "joy"}]}
    ents, _, drops = run(answer)
    labels = [e for e in ents if e["entity_class"] == "EMOTION"]
    assert labels[0]["_label_of"] == "m1"
    assert "_label_of" not in labels[1] and "_label_of" not in labels[2]
    assert drops.counts == {"unlinked_endpoint": 1}


def test_proposed_form_of_an_offered_candidate_links_to_it():
    ents, _, drops = run({"mentions": [{"m": 1, "span": "Mara", "proposed": {"name": "Mara", "class": "PERSON"}}]})
    e = by_name(ents)["Mara Quill"]
    assert e["_vocabulary_id"] == "v-00000001" and "_scope" not in e and drops.counts == {}
    ents, _, drops = run({"mentions": [{"m": 1, "span": "Mara", "proposed": {"name": "Mara", "class": "PLACE"}}]})
    assert by_name(ents)["Mara"]["_scope"] == "document" and drops.counts == {}


def test_occasion_cannot_be_its_own_role_endpoint():
    answer = {"occasions": [{"o": 1, "class": "EVENT", "what": "storm", "type": "trip",
                             "why": [{"ref": "o1", "rel": "CAUSED_BY"}]}]}
    _, edges, drops = run(answer)
    assert edges == [] and drops.counts == {"self_loop": 1}


def test_relationships_skip_existing_and_reverse_pairs():
    existing = [{"source_id": "m1", "rel_type": "KNOWS", "target_id": "m2"}]
    answer = {"relationships": [{"source": "m1", "target": "m2", "name": "KNOWS"},
                                {"source": "o1", "target": "o2", "name": "CAUSED_BY"},
                                {"source": "o2", "target": "o1", "name": "CAUSED_BY"}]}
    rels, drops = check_relationships([answer], TEXT, SCHEMA, ENTS, existing=existing)
    assert [(r["source_id"], r["target_id"]) for r in rels] == [("o1", "o2")]
    assert drops.counts == {}


def test_sentence_survives_abbreviations_and_decimals():
    t = "Intro here. Dr. Quill arrived at 3.5pm with Mara! Then left.\nNew line."
    assert sentence(t, "Mara") == "Dr. Quill arrived at 3.5pm with Mara!"
    assert sentence("The cat sat. Cathedral bells rang.", "cat") == "The cat sat."
    assert sentence("A. Quill came. Done.", "came") == "A. Quill came."


ABOUT_SCHEMA = {
    **SCHEMA,
    "entity_types": {
        **SCHEMA["entity_types"],
        "PLACE": {**SCHEMA["entity_types"]["PLACE"],
                  "relates_to": {"EVENT": [{"name": "HOSTS", "role": "about"}]}},
    },
}


def run_with(schema, answer, text=TEXT):
    cands, _ = build(text, vocabulary(), schema)
    return check_links([answer], text, schema, cands, anchor=ANCHOR, stems=())


def test_label_naming_an_occasion_type_becomes_an_occasion():
    text = "Mara visited Northwind Harbour. The trip was cut short by the storm."
    answer = {"mentions": [{"m": 1, "span": "Northwind Harbour", "proposed": {"name": "Northwind Harbour", "class": "PLACE"}}],
              "labels": [{"class": "EVENT", "value": "Trip", "of": 1, "span": "The trip was cut short by the storm"}]}
    ents, edges, drops = run_with(ABOUT_SCHEMA, answer, text)
    occ = by_name(ents)["The trip was cut short by the storm"]
    assert occ["entity_class"] == "EVENT" and occ["type"] == "trip"
    assert occ["_when"]["precision"] == "none"
    assert occ["context"] == ["The trip was cut short by the storm."] and occ["_derivation"] == "stated"
    assert occ["id"] not in {e["id"] for e in ents if e is not occ}
    assert not re.fullmatch(r"o\d+", occ["id"])
    assert [(e["rel_type"], e["role"], e["source_name"], e["target_name"]) for e in edges] == [
        ("HOSTS", "about", "Northwind Harbour", "The trip was cut short by the storm")]
    assert drops.counts == {"label_as_occasion": 1}
    assert drops.items == [{"reason": "label_as_occasion", "item": "EVENT.trip"}]


def test_converted_label_without_span_or_declared_about_has_no_edge():
    answer = {"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
              "labels": [{"class": "EVENT", "value": "meeting", "of": 1}]}
    ents, edges, drops = run(answer)
    occ = by_name(ents)["meeting"]
    assert occ["type"] == "meeting" and occ["context"] == [] and edges == []
    assert drops.counts == {"label_as_occasion": 1}


def test_an_occasion_class_label_with_an_undeclared_value_is_still_bad_class():
    ents, _, drops = run({"labels": [{"class": "EVENT", "value": "erasure", "span": "Mara"}]})
    assert ents == [] and drops.counts == {"bad_class": 1}


def test_linked_mention_carries_the_entry_type():
    from artmind.vocabulary import model

    v = vocabulary()
    for e in v.entries:
        if e.name == "Mara Quill":
            e.type = "friend"
    cands, _ = build(TEXT, v, SCHEMA)
    number = {c.name: c.number for c in cands}
    ents, _, _ = check_links([{"mentions": [{"m": 1, "span": "Mara", "link": f"C{number['Mara Quill']}"}]}],
                             TEXT, SCHEMA, cands, anchor=ANCHOR, stems=("journal_note",), interpreted=False)
    assert by_name(ents)["Mara Quill"]["type"] == "friend"
    assert model.Entry  # noqa: B018 (import used)
