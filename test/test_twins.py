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
