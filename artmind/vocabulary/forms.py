"""Text rules for vocabulary names: one normaliser, whole-word matching, and the forms the
proposal drops. Pure; English defaults (titles, pronouns) live here and nowhere else."""
from __future__ import annotations

import re
import unicodedata
from functools import cache
from importlib import resources

import yaml

_POSSESSIVE = re.compile(r"[’'ʼ]s\b", re.IGNORECASE)
_NOT_WORD = re.compile(r"[^\w\s&-]|_")

#: Words that never stand for a named thing on their own.
PRONOUNS = frozenset({"i", "me", "my", "we", "us", "our", "you", "your", "he", "him", "his", "she", "her",
                      "they", "them", "their", "it", "its"})
#: Words that may open a name but are not a first name (English default).
TITLES = frozenset({"the", "a", "an", "my", "our", "dr", "mr", "mrs", "ms", "mx", "prof", "sir", "dame"})
#: Generational suffixes that follow a name (English default); never the word an initial is taken from.
SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv"})


def normalise(text) -> str:
    """Case-folded, NFKC, possessive `'s` dropped, punctuation (but `&` and `-`) and `_` to
    spaces, whitespace collapsed. The one comparison form for vocabulary names."""
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = _POSSESSIVE.sub("", s)
    s = _NOT_WORD.sub(" ", s)
    return " ".join(s.split()).casefold()


def occurs(form: str, normalised_text: str) -> bool:
    """Whether the normalised `form` occurs in `normalised_text` as whole words."""
    return bool(form) and f" {form} " in f" {normalised_text} "


def is_filename_form(raw: str, stems) -> bool:
    """A name shaped like a file name: it contains `_`, or it equals one of the documents'
    file stems once normalised (`policy_aml`, `Policy AML` for a file `policy_aml.md`)."""
    if "_" in str(raw):
        return True
    n = normalise(raw)
    return bool(n) and n in {normalise(s) for s in stems}


def initial_form(raw: str) -> str | None:
    """`Mara Quill` -> `mara q`: first word + the last word's initial, when every word is
    written capitalised, the first is not a title and the last is not already an initial."""
    words = str(raw or "").split()
    if not all(w[:1].isupper() for w in words):
        return None
    while len(words) > 1 and _bare(words[-1]) in SUFFIXES:
        words.pop()
    if len(words) < 2:
        return None
    first, last = _bare(words[0]), _bare(words[-1])
    if first in TITLES or len(last) < 2 or not (first.isalpha() and last.isalpha()):
        return None
    return f"{first} {last[0]}"


def _bare(word: str) -> str:
    """The word without punctuation, case-folded."""
    return re.sub(r"[^\w]", "", word).casefold()


@cache
def kin_words() -> frozenset[str]:
    """Generic kin words (`dad`, `mum`, ...) from the shipped list (spec §10.1, C11). They are
    language, not this vault's facts: they only ever propose aliases."""
    groups = yaml.safe_load(resources.files("artmind.insights").joinpath("aliases.yaml").read_text()) or []
    return frozenset(normalise(w) for g in groups for w in g if normalise(w))
