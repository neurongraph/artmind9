from artmind import same_as

LINKED = """groups:
  - canonical: "security count of 40~2026-03-02|ASSESSMENT|ops"
    mode: link
    members: ["security count of 40~2026-03-02|ASSESSMENT|ops", "security count of 40#d-aaaaaaaaaa|ASSESSMENT|ops"]
  - canonical: "dana ortiz|PERSON|ops"
    members: ["dana ortiz|PERSON|ops", "d. ortiz|PERSON|ops"]
"""
C = ("security count of 40~2026-03-02", "ASSESSMENT", "ops")
M = ("security count of 40#d-aaaaaaaaaa", "ASSESSMENT", "ops")


def test_link_groups_are_read_alongside_merge_groups(tmp_path):
    path = tmp_path / "same_as.yaml"
    path.write_text(LINKED, encoding="utf-8")
    assert same_as.load_groups(path) == [[C, M], [("dana ortiz", "PERSON", "ops"), ("d. ortiz", "PERSON", "ops")]]
    assert same_as.load_link_groups(path) == [[C, M]]
    assert same_as.link_canonicals(path) == {C}


def test_link_canonicals_from_text_shares_the_parse():
    assert same_as.link_canonicals_from_text(LINKED) == {C}
    assert same_as.link_canonicals_from_text(None) == set()


def test_save_round_trips_the_mode(tmp_path):
    path = tmp_path / "same_as.yaml"
    path.write_text(LINKED, encoding="utf-8")
    groups = same_as.load_groups(path)
    same_as.save_groups(groups, path, link=same_as.link_canonicals(path))
    assert same_as.load_link_groups(path) == [[C, M]]
    assert "mode: link" in path.read_text(encoding="utf-8")


def test_save_without_link_keeps_existing_link_modes(tmp_path):
    """Every existing caller passes no `link=`: the file's link modes must survive it."""
    path = tmp_path / "same_as.yaml"
    path.write_text(LINKED, encoding="utf-8")
    same_as.save_groups(same_as.load_groups(path), path)
    assert same_as.link_canonicals(path) == {C}


def test_an_unknown_mode_is_a_merge_group_with_a_warning(tmp_path):
    path = tmp_path / "same_as.yaml"
    path.write_text(LINKED.replace("mode: link", "mode: fold"), encoding="utf-8")
    assert same_as.link_canonicals(path) == set()
    assert same_as.load_groups(path)[0] == [C, M]


def test_a_link_group_dropped_by_validation_leaves_no_link_canonical(tmp_path):
    """A merge group claims X first; a later `mode: link` group on the same canonical is dropped, and X must not
    stay in the link set (the surviving merge group would be planned as links)."""
    text = """groups:
  - canonical: "a|C|d"
    members: ["a|C|d", "b|C|d"]
  - canonical: "a|C|d"
    mode: link
    members: ["a|C|d", "c|C|d"]
"""
    a = ("a", "C", "d")
    assert same_as.parse_groups(text) == [[a, ("b", "C", "d")]]
    assert same_as.link_canonicals_from_text(text) == set()


def test_link_then_merge_on_one_canonical_keeps_the_link_group():
    text = """groups:
  - canonical: "a|C|d"
    mode: link
    members: ["a|C|d", "b|C|d"]
  - canonical: "a|C|d"
    members: ["a|C|d", "c|C|d"]
"""
    a = ("a", "C", "d")
    assert same_as.link_canonicals_from_text(text) == {a}
    assert same_as.parse_groups(text) == [[a, ("b", "C", "d")]]
