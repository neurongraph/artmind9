from _parts import PART_SCHEMA, POLICY
from artmind.parts.candidates import candidates
from artmind.parts.keys import (
    assign_keys, document_identity, member_key, normalise_title, part_key, positions, prior_titles,
)
from artmind.structure import parse

FOLDER = "lending-policy~abc123def456"


def _cands():
    nodes = parse(POLICY)
    return nodes, candidates(nodes, POLICY)


def _named(cands, name):
    return next(c for c in cands if c.name == name)


def _key(cand, **kw):
    args = dict(identifier=None, doc_identity=FOLDER, folder=FOLDER, version=1, prior={})
    args.update(kw)
    return part_key(cand, **args)


def test_numbered_section_key_uses_document_identity_and_number():
    _, cands = _cands()
    assert _key(_named(cands, "Purpose"), doc_identity="CN12") == "CN12#1"
    assert _key(_named(cands, "Branch managers may approve loans up to £50,000")) == f"{FOLDER}#2.1"


def test_same_number_and_title_in_a_later_version_keeps_the_key():
    _, cands = _cands()
    c = _named(cands, "Purpose")
    prior = {("1", 1): normalise_title(" purpose. ")}
    assert _key(c, version=2, prior=prior) == f"{FOLDER}#1"


def test_changed_title_gains_the_version():
    _, cands = _cands()
    c = _named(cands, "Purpose")
    assert _key(c, version=2, prior={("1", 1): normalise_title("Aims")}) == f"{FOLDER}#1@2"


def test_identifier_wins_over_a_number():
    _, cands = _cands()
    assert _key(_named(cands, "Purpose"), identifier="cc-7") == "cc-7"


def test_row_and_list_keys_by_path():
    nodes, cands = _cands()
    pos = positions(nodes, cands)
    a, b = _named(cands, "A"), _named(cands, "B")
    assert _key(a, version=3, position=pos[a.n]) == f"{FOLDER}@3#Lending Policy/2 Approval Limits/2.2/row:1"
    assert _key(b, version=3, position=pos[b.n]) == f"{FOLDER}@3#Lending Policy/2 Approval Limits/2.2/row:2"
    lst = _named(cands, "Required documents")
    assert _key(lst, version=1) == f"{FOLDER}@1#Lending Policy/2 Approval Limits/2.2/Required documents"


def test_member_key():
    assert member_key("k", 3) == "k/item:3"


def test_title_normalisation_ignores_case_space_and_trailing_punctuation():
    assert normalise_title("  Approval   Limits. ") == normalise_title("approval limits")


def test_prior_titles_from_part_observations():
    obs = [{"name": "Purpose.", "_part_number": "1"}, {"name": "Other"}, {"name": "A", "_part_number": ""}]
    assert prior_titles(obs) == {("1", 1): ("purpose", "")}
    twice = obs[:1] + [{"name": "Appendix", "_part_number": "1", "_key_identity": "D#1@2~2"}]
    assert prior_titles(twice) == {("1", 1): ("purpose", ""), ("1", 2): ("appendix", "@2")}


def test_document_identity():
    schema = {"entity_types": {"CONTRACT": {"identity": "name"}}, "document_entity": {"classes": ["CONTRACT"]}}
    assert document_identity(schema, "Agreement CN012", "cn012.md", FOLDER) == "CN12"
    assert document_identity(schema, "Agreement", "plain.md", FOLDER) == FOLDER
    assert document_identity(schema, "CN12 and CN13", "x.md", FOLDER) == FOLDER   # two references
    assert document_identity(PART_SCHEMA, "Agreement CN012", "cn012.md", FOLDER) == FOLDER  # not opted in


def test_assign_keys_gives_repeated_paths_and_numbers_distinct_keys():
    body = "# Doc\n\n## Notes\nText.\n\n## Notes\nMore.\n\n## 1 Body\n1.1 Alpha clause here.\n\n## 2 Appendix\n1.1 Beta clause here.\n"
    nodes = parse(body)
    cands = candidates(nodes, body)
    keys = assign_keys(cands, nodes, identifiers={}, doc_identity="D", folder=FOLDER, version=1, prior={})
    notes = [c for c in cands if c.name == "Notes"]
    assert [keys[c.n] for c in notes] == [f"{FOLDER}@1#Doc/Notes", f"{FOLDER}@1#Doc/Notes~2"]
    clauses = [c for c in cands if c.number == "1.1"]
    assert [keys[c.n] for c in clauses] == ["D#1.1", "D#1.1~2"]
    assert len(set(keys.values())) == len(keys)


def test_assign_keys_leaves_identifier_keys_alone():
    _, cands = _cands()
    a, b = cands[1], cands[2]
    keys = assign_keys(cands, parse(POLICY), identifiers={a.n: "cc-7", b.n: "cc-7"}, doc_identity="D",
                       folder=FOLDER, version=1, prior={})
    assert keys[a.n] == keys[b.n] == "cc-7"
