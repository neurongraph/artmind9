from artmind.vocabulary import forms


def test_normalise_folds_case_possessive_punctuation_and_underscores():
    assert forms.normalise("  Mara   Quill's ") == "mara quill"
    assert forms.normalise("Northwind-Mills, Ltd.") == "northwind-mills ltd"
    assert forms.normalise("policy_aml") == "policy aml"
    assert forms.normalise("Ｍara") == "mara"          # NFKC
    assert forms.normalise(None) == ""


def test_occurs_matches_whole_words_only():
    text = forms.normalise("We met Mara Quill at Northwind Mills.")
    assert forms.occurs("mara quill", text)
    assert forms.occurs("northwind mills", text)
    assert not forms.occurs("mara q", text)
    assert not forms.occurs("mill", text)


def test_filename_forms():
    stems = ["policy_aml", "2024-03-01 board minutes"]
    assert forms.is_filename_form("policy_aml", stems)
    assert forms.is_filename_form("Policy AML", stems)          # equals a stem once normalised
    assert forms.is_filename_form("risk_register", stems)        # underscore = file-name shape
    assert not forms.is_filename_form("Anti-Money Laundering Policy", stems)


def test_initial_form():
    assert forms.initial_form("Mara Quill") == "mara q"
    assert forms.initial_form("Dr Mara Quill") is None          # title first
    assert forms.initial_form("mara quill") is None             # not written capitalised
    assert forms.initial_form("Mara") is None
    assert forms.initial_form("Mara Q") is None                 # already an initial


def test_kin_words_come_from_the_shipped_list():
    words = forms.kin_words()
    assert {"dad", "mum", "mother"} <= words
    assert "mara" not in words


def test_normalise_possessive_any_case_and_apostrophe():
    assert forms.normalise("MARA'S") == "mara"
    assert forms.normalise("Maraʼs") == "mara"


def test_initial_form_keeps_compound_names_whole_and_skips_suffixes():
    assert forms.initial_form("Mara O'Brien") == "mara o"
    assert forms.initial_form("Mara Quill-Smith") == "mara q"
    assert forms.initial_form("Mara Quill Jr") == "mara q"
    assert forms.initial_form("Mara Quill Jr.") == "mara q"
    assert forms.initial_form("Mara Jr") is None
