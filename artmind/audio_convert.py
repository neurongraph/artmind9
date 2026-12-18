"""An audio recording converted to a plain markdown transcript by the hex CLI.

`convert_audio` runs `hex transcribe <file> --json` (https://github.com/anomalyco/hex,
docs/cli.md) and writes the transcript beside the other converted markdown. hex
transcribes on the device: the audio never leaves the machine, only the transcript text
goes to the extraction provider, like any other document. hex decodes the audio itself
(no ffmpeg) and starts its own engine when the Hex app is not running.

Transcript layout
    Plain text, hex's words unchanged: no timestamps, no speaker labels. hex gives one
    line; it is split into sentences and written in blank-line paragraphs of
    `PARAGRAPH_SENTENCES`, so chunking and preprocess `per_paragraph` have breaks.

Quality
    Consecutive identical sentences (Whisper's repetition loop) are collapsed and
    counted; `conversion.flagged` names a transcript with no speech or one that is
    mostly repetition.

Settings (environment / `config.env`)
    `ARTMIND_ASR_MODEL`      a hex model id (`hex model list`); unset uses the model
                             selected in Hex. The legacy name `turbo` maps to
                             `whisper_large_v3_turbo`.
    `ARTMIND_ASR_LANGUAGE`   ISO code (`en`); unset asks hex to detect it.
    `ARTMIND_HEX_BIN`        the hex binary, when it is not on PATH.
    `ARTMIND_ASR_TIMEOUT_S`  seconds one recording may take (default 1800).

Stdlib only: the one subprocess is `run_hex`.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from loguru import logger

AUDIO_SUFFIXES = frozenset({".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac"})
# Bump when the transcript layout or the engine changes (goes to conversion.json).
# 2: Whisper without conditioning on previous text. 3: hex, plain text.
ASR_VERSION = 3
HEX_REPLY_VERSION = 6
PARAGRAPH_SENTENCES = 5
DEFAULT_TIMEOUT_S = 1800
_REPEAT_FLAG_SHARE = 0.2
INSTALL_HINT = "brew install --cask anomalyco/tap/hex (or set ARTMIND_HEX_BIN)"
MAC_APP_BINARY = Path("/Applications/Hex.app/Contents/MacOS/hex")
# Legacy Whisper size names (the docling engine's) and their hex model ids; a name
# mapped to None has no hex counterpart known to artmind.
LEGACY_MODELS = {
    "turbo": "whisper_large_v3_turbo",
    "tiny": None, "base": None, "small": None, "medium": None, "large": None,
}

_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+")


class TranscriptionError(RuntimeError):
    """A recording could not be transcribed; the message says why and how to fix it."""


def is_audio(path: Path) -> bool:
    return Path(path).suffix.lower() in AUDIO_SUFFIXES


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text).strip().lower()


def split_sentences(text: str) -> list[str]:
    return [s for s in (p.strip() for p in _SENTENCE_END_RE.split(text.strip())) if s]


def collapse_repeats(sentences: list[str]) -> tuple[list[str], int]:
    """`sentences` with each run of identical consecutive ones reduced to the first
    (Whisper's repetition loop), and how many were dropped."""
    kept: list[str] = []
    dropped = 0
    for sentence in sentences:
        if kept and _norm(sentence) and _norm(sentence) == _norm(kept[-1]):
            dropped += 1
            continue
        kept.append(sentence)
    return kept, dropped


def layout(sentences: list[str], per_paragraph: int = PARAGRAPH_SENTENCES) -> str:
    """The markdown body: blank-line paragraphs of `per_paragraph` sentences."""
    paragraphs = [" ".join(sentences[i:i + per_paragraph]) for i in range(0, len(sentences), per_paragraph)]
    return "\n\n".join(paragraphs) + ("\n" if paragraphs else "")


def quality_flags(sentences: list[str], dropped_repeats: int) -> list[str]:
    """Plain-words problems with the transcript; empty when it looks sound."""
    if not sentences:
        return ["no speech recognised"]
    total = len(sentences) + dropped_repeats
    if dropped_repeats and dropped_repeats / total >= _REPEAT_FLAG_SHARE:
        return [f"{dropped_repeats} of {total} sentences were repeats (possible hallucination loop)"]
    return []


def asr_settings(env) -> tuple[str | None, str | None]:
    """`(hex model id or None, language or None)`; None means hex's selected model / detect."""
    raw = (env.get("ARTMIND_ASR_MODEL") or "").strip()
    model: str | None = raw or None
    if raw.lower() in LEGACY_MODELS:
        model = LEGACY_MODELS[raw.lower()]
        if model is None:
            raise TranscriptionError(
                f"ARTMIND_ASR_MODEL={raw} names a Whisper size hex has no id for here; unset it to "
                "use the model selected in Hex, or set a hex model id (`hex model list`)"
            )
    return model, (env.get("ARTMIND_ASR_LANGUAGE") or "").strip() or None


def timeout_s(env) -> int:
    raw = (env.get("ARTMIND_ASR_TIMEOUT_S") or "").strip()
    if not raw:
        return DEFAULT_TIMEOUT_S
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value <= 0:
        raise TranscriptionError(f"ARTMIND_ASR_TIMEOUT_S={raw!r} is not a positive number of seconds")
    return value


def hex_binary(env=None) -> str | None:
    """The hex CLI: `ARTMIND_HEX_BIN`, else `hex` on PATH, else the macOS app's binary."""
    env = os.environ if env is None else env
    own = (env.get("ARTMIND_HEX_BIN") or "").strip()
    if own:
        return own if Path(own).is_file() else None
    found = shutil.which("hex")
    if found:
        return found
    return str(MAC_APP_BINARY) if MAC_APP_BINARY.is_file() else None


def run_hex(argv: list[str], timeout: float) -> tuple[int, str, str]:
    """Run hex; never reads stdin (so it never prompts to download a model)."""
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    return done.returncode, done.stdout, done.stderr


_versions: dict[str, str | None] = {}


def hex_version(binary: str) -> str | None:
    """`3.9.0` from `hex --version`, None when it cannot be read; cached per binary."""
    if binary not in _versions:
        try:
            code, out, _ = run_hex([binary, "--version"], 30)
        except (OSError, subprocess.SubprocessError):
            code, out = 1, ""
        m = re.search(r"\d+(?:\.\d+)+", out) if code == 0 else None
        _versions[binary] = m.group(0) if m else None
    return _versions[binary]


_CODE_HINTS = {
    "unknown-model": "check ARTMIND_ASR_MODEL (`hex model list`)",
    "invalid-value": "check ARTMIND_ASR_LANGUAGE",
}


def _transcribe(binary: str, source: Path, model: str | None, language: str | None, timeout: int) -> str | None:
    """hex's transcript text, None when it heard no speech. Raises `TranscriptionError`."""
    argv = [binary, "transcribe", str(source), "--json", "--language", language or "auto"]
    if model:
        argv += ["--model", model]
    try:
        code, out, err = run_hex(argv, timeout)
    except subprocess.TimeoutExpired:
        raise TranscriptionError(f"hex took longer than {timeout}s (ARTMIND_ASR_TIMEOUT_S)") from None
    except OSError as exc:
        raise TranscriptionError(f"could not run hex: {exc}") from None
    try:
        reply = json.loads(out)
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        detail = (err or out or "").strip() or f"exit {code}"
        raise TranscriptionError(f"hex gave no reply (exit {code}): {detail[:500]}")
    if reply.get("version") != HEX_REPLY_VERSION:
        raise TranscriptionError(
            f"hex replied in format version {reply.get('version')}, artmind reads {HEX_REPLY_VERSION}: "
            "upgrade hex or artmind")
    if reply.get("status") == "transcript":
        return str(reply.get("text") or "")
    hex_code = reply.get("code") or "error"
    if hex_code == "no-speech":
        return None
    message = f"hex {hex_code}: {reply.get('message') or 'no detail'}"
    hint = _CODE_HINTS.get(hex_code)
    raise TranscriptionError(f"{message}; {hint}" if hint else message)



def convert_audio(source: Path, md_file: Path, env=None) -> dict:
    """Transcribe `source` into `md_file`; returns the record for `conversion.json`
    (engine, model, language, sentence counts, quality flags). Raises
    `TranscriptionError` on a failed transcription; `md_file` is then not written."""
    env = os.environ if env is None else env
    model, language = asr_settings(env)
    timeout = timeout_s(env)
    binary = hex_binary(env)
    if binary is None:
        raise TranscriptionError(f"audio transcription needs the hex CLI: {INSTALL_HINT}")
    logger.info("Transcribing {} with hex{}{}", source.name, f" {model}" if model else "",
                f" ({language})" if language else "")
    text = _transcribe(binary, source, model, language, timeout)
    sentences, dropped = collapse_repeats(split_sentences(text or ""))
    flags = quality_flags(sentences, dropped)
    for flag in flags:
        logger.warning("{}: {}", source.name, flag)
    md_file.write_text(layout(sentences), encoding="utf-8")
    return {
        "asr_version": ASR_VERSION,
        "asr_engine": "hex",
        "hex_version": hex_version(binary),
        "asr_model": model or "hex default",
        "asr_language": language or "auto",
        "sentences": len(sentences),
        "repeats_dropped": dropped,
        "flagged": flags,
    }
