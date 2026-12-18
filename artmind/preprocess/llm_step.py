"""Prompted (`kind: llm`) preprocess steps (spec 2026-12-05 §6).

`per_paragraph` sends each blank-line paragraph in its own call, its `[HH:MM:SS]` stamp held out
and restored, so no paragraph can be dropped wholesale; `whole` sends the document in one call and
refuses a body over PREPROCESS_WHOLE_MAX_CHARS. Every answer is checked against its input
(`check_fidelity`); a failing answer is discarded and its input kept. A step never fails the
ingest. The text goes to the configured provider (`ARTMIND_KG_LLM_PROVIDER`), like the document
summary; answers are cached under `logs/preprocess-cache/` (private: it holds document text).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

PREPROCESS_WHOLE_MAX_CHARS = 24_000
CACHE_DIRNAME = "preprocess-cache"

_STAMP_RE = re.compile(r"\A\[\d{2,}:\d{2}:\d{2}\] ")
_SEP_RE = re.compile(r"\n[ \t]*\n\s*")
_NUMBER_RE = re.compile(r"\d+(?:[.,:]\d+)*")
_CAPITALISED_RE = re.compile(r"\b[A-Z][\w'’-]*")
_WORD_RE = re.compile(r"[\w'’-]+")
# Transcript scaffolding the checks look past: a paragraph's `[HH:MM:SS]` stamp and a
# `**speaker:**` label (transcripts made before hex carry both; hex's are plain text).
# A summary rightly drops them.
_SCAFFOLD_RE = re.compile(r"\[\d{2,}:\d{2}:\d{2}\]|\*\*[^*\n]{1,40}:\*\*")
# Words spoken or capitalised only by position, never names: fillers, plus the common
# words the names step already ignores (`name_correction.COMMON_WORDS`).
_FILLERS = frozenset("""
um umm uh uhh er erm hmm hm mm mhm ah aah huh yeah yep yup nope okay ok alright like well
right actually basically literally anyway anyways so oh hey sure cool i'm i've i'll i'd
""".split())
# Words a speaker opens a sentence with that a summary rightly drops; exempt only where every
# capitalised use starts a sentence, so a name there still counts.
_CONNECTIVES = frozenset("""
meanwhile thankfully essentially therefore hopefully unfortunately fortunately finally eventually
obviously apparently honestly overall besides otherwise instead afterwards afterward luckily sadly
suddenly initially frankly anyhow generally usually also then later looks seems little
""".split())
# A spoken time ("5 30") as the model writes it ("5.30"); `:` and `.` count as one separator.
_SPOKEN_TIME_RE = re.compile(r"\b(\d{1,2}) (\d{2})\b")
_SENTENCE_START_RE = re.compile(r"(?:\A|[.!?]\s+|\n\s*)$")
# A lost name of at least this many letters is kept when the answer has a capitalised word this
# close to it (difflib ratio): the step corrected a mishearing the names step did not know.
CLOSE_NAME_MIN_LEN = 5
CLOSE_NAME_RATIO = 0.75


@dataclass
class Paragraph:
    stamp: str
    body: str
    sep: str  # the separator that follows it (kept byte for byte)


def split_paragraphs(text: str) -> tuple[str, list[Paragraph]]:
    """`(leading whitespace, paragraphs)`: blank-line separated, each with its leading
    `[HH:MM:SS] ` stamp held apart and the separator after it, so `join_paragraphs` gives back
    the input byte for byte."""
    lead_len = len(text) - len(text.lstrip())
    lead, rest = text[:lead_len], text[lead_len:]
    out: list[Paragraph] = []
    pos = 0
    for m in _SEP_RE.finditer(rest):
        out.append(_paragraph(rest[pos:m.start()], m.group(0)))
        pos = m.end()
    tail = rest[pos:]
    body = tail.rstrip()
    if body:
        out.append(_paragraph(body, tail[len(body):]))
    elif out:
        out[-1].sep += tail
    return lead, out


def _paragraph(chunk: str, sep: str) -> Paragraph:
    m = _STAMP_RE.match(chunk)
    return Paragraph(m.group(0), chunk[m.end():], sep) if m else Paragraph("", chunk, sep)


def join_paragraphs(lead: str, paragraphs: list[Paragraph]) -> str:
    return lead + "".join(p.stamp + p.body + p.sep for p in paragraphs)


def render_prompt(template: str, text: str, *, proposals: list[dict], names: list[str]) -> str:
    """Fill `{text}`, `{proposals}`, `{names}` (`str.replace`, so braces in the text are safe).
    A template without `{text}` gets the text appended. Candidates are context, never authority."""
    shown = "\n".join(
        f"- {p['heard']}: possibly {', '.join(c['name'] for c in p['candidates'])}" for p in proposals
    ) or "(none)"
    out = template.replace("{proposals}", shown).replace("{names}", ", ".join(names) or "(none)")
    if "{text}" in out:
        return out.replace("{text}", text)
    return out.rstrip() + "\n\n" + text


def _preprocess_llm(model: str, prompt: str) -> str | None:
    """One provider call; None on any failure. The seam tests stub (conftest)."""
    from artmind.extraction import call_llm

    try:
        answer = call_llm(model, prompt, call_type="preprocess")
    except Exception as e:
        logger.warning("Preprocess call failed: {}", e)
        return None
    return str(answer) if answer is not None else None


def _cache_dir() -> Path:
    import paths

    return Path(paths.LOGS_DIR) / CACHE_DIRNAME


def cache_key(*, recipe: str, version: int, step_id: str, prompt: str, model: str, text: str) -> str:
    sha = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()  # noqa: E731
    blob = json.dumps([recipe, version, step_id, sha(prompt), model, sha(text)])
    return sha(blob)


def _cache_read(key: str) -> str | None:
    try:
        data = json.loads((_cache_dir() / f"{key}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data.get("answer") if isinstance(data, dict) and isinstance(data.get("answer"), str) else None


def _cache_write(key: str, answer: str) -> None:
    d = _cache_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".pp-", suffix=".tmp", dir=d)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"answer": answer}, f, ensure_ascii=False)
        os.replace(tmp, d / f"{key}.json")
    except OSError as e:  # a cache that cannot be written costs a later call, nothing else
        logger.warning("Preprocess cache not written: {}", e)


def _word_key(word: str) -> str:
    """A word as the checks compare it: case-folded, a trailing possessive dropped."""
    from artmind.name_correction import _without_possessive

    return _without_possessive(word).casefold()


def check_fidelity(inp: str, out: str, check: dict, corrected_from: set[str] = frozenset()) -> str | None:
    """Why `out` cannot replace `inp` under `check`, or None when it can.

    Both checks ask whether what matters survived, not whether the wording did, so a step that
    summarises can pass: transcript stamps and speaker labels are ignored, each distinct number
    must appear (a merged repeat is not a loss), and the capitalised words that must survive are
    the ones that can be names -- not fillers or words capitalised only because a sentence
    starts with them. A spoken time ("5 30") matches its written form ("5.30", "5:30"), and a
    name the answer respelled closely (a corrected mishearing) is not lost."""
    if not out.strip() and inp.strip():
        return "empty answer"
    inp_text, out_text = _SCAFFOLD_RE.sub(" ", inp), _SCAFFOLD_RE.sub(" ", out)
    if check.get("keep_numbers"):
        lost = _lost_numbers(inp_text, out_text)
        if lost:
            return f"numbers lost: {len(lost)}"
    if check.get("keep_capitalised"):
        lost_words = _lost_names(inp_text, out_text, corrected_from)
        if lost_words:
            return f"capitalised words lost: {len(lost_words)}"
    shrink = check.get("max_shrink")
    if shrink is not None and len(out) < (1 - float(shrink)) * len(inp):
        return f"shrank by more than {int(float(shrink) * 100)}%"
    return None



def _numbers(text: str) -> set[str]:
    return {n.replace(":", ".") for n in _NUMBER_RE.findall(text)}


def _lost_numbers(inp: str, out: str) -> set[str]:
    """The input's distinct numbers the output lacks; a spoken "5 30" is the time 5.30 and is
    also found when the output keeps both parts apart."""
    have = _numbers(out)
    lost = _numbers(_SPOKEN_TIME_RE.sub(r"\1.\2", inp)) - have
    return {n for n in lost if not ("." in n and all(part in have for part in n.split(".")))}


def _lost_names(inp: str, out: str, corrected_from) -> set[str]:
    """The input's capitalised words that can be names and that the output lacks, case-folded."""
    from difflib import SequenceMatcher

    from artmind.name_correction import COMMON_WORDS

    have = {_word_key(w) for w in _WORD_RE.findall(out)}
    out_caps = {_word_key(w) for w in _CAPITALISED_RE.findall(out)}
    lowercase = {_word_key(w) for w in _WORD_RE.findall(inp + " " + out) if w[:1].islower()}
    ignore = COMMON_WORDS | _FILLERS | {_word_key(w) for w in corrected_from}
    mid_sentence: set[str] = set()
    for m in _CAPITALISED_RE.finditer(inp):
        if not _SENTENCE_START_RE.search(inp[:m.start()]):
            mid_sentence.add(_word_key(m.group(0)))
    lost = set()
    for word in {_word_key(w) for w in _CAPITALISED_RE.findall(inp)} - have - ignore:
        if word not in mid_sentence and (word in _CONNECTIVES or word in lowercase):
            continue  # capitalised only by position
        if len(word) >= CLOSE_NAME_MIN_LEN and any(
                SequenceMatcher(None, word, c).ratio() >= CLOSE_NAME_RATIO for c in out_caps):
            continue  # respelled: a corrected mishearing
        lost.add(word)
    return lost

def _call(text: str, step, template: str, *, recipe: str, version: int, model: str, proposals, names,
          stats: dict) -> str | None:
    prompt = render_prompt(template, text, proposals=proposals, names=names)
    # Keyed by the filled-in prompt: it carries the template, this text and the proposals and
    # names shown, any of which changes the answer.
    key = cache_key(recipe=recipe, version=version, step_id=step.id, prompt=prompt, model=model, text=text)
    cached = _cache_read(key)
    if cached is not None:
        stats["cached"] += 1
        return cached
    stats["calls"] += 1
    answer = _preprocess_llm(model, prompt)
    if answer is None:
        return None
    answer = answer.strip()
    _cache_write(key, answer)
    return answer


def run_llm_step(
    text: str, step, template: str, *, recipe: str, version: int, model: str,
    proposals: list[dict] = (), names: list[str] = (), corrected_from: set[str] = frozenset(),
) -> tuple[str, dict]:
    """`(text, record)`. Record: `{id, calls, cached, fell_back, reason?, fell_back_paragraphs?}`."""
    stats = {"calls": 0, "cached": 0}
    record: dict = {"id": step.id, "calls": 0, "cached": 0, "fell_back": False}
    kwargs = dict(recipe=recipe, version=version, model=model, proposals=list(proposals), names=list(names))
    if step.mode == "whole":
        if len(text) > PREPROCESS_WHOLE_MAX_CHARS:
            return text, {**record, "fell_back": True,
                          "reason": f"too long for a whole step ({len(text)} > {PREPROCESS_WHOLE_MAX_CHARS} chars)"}
        answer = _call(text, step, template, stats=stats, **kwargs)
        reason = "no answer" if answer is None else check_fidelity(text, answer, step.check, corrected_from)
        record.update(stats)
        if reason:
            return text, {**record, "fell_back": True, "reason": reason}
        trail = text[len(text.rstrip()):]
        return answer + trail, record

    lead, paragraphs = split_paragraphs(text)
    failed: list[str] = []
    for p in paragraphs:
        if not p.body.strip():
            continue
        answer = _call(p.body, step, template, stats=stats, **kwargs)
        reason = "no answer" if answer is None else check_fidelity(p.body, answer, step.check, corrected_from)
        if reason:
            failed.append(reason)
            continue
        p.body = answer
    record.update(stats)
    worked = [p for p in paragraphs if p.body.strip()]
    if failed:
        record["fell_back_paragraphs"] = len(failed)
        record["reason"] = failed[0] if len(set(failed)) == 1 else f"{failed[0]} (and {len(failed) - 1} more)"
        if len(failed) == len(worked):
            record["fell_back"] = True
    return join_paragraphs(lead, paragraphs), record
