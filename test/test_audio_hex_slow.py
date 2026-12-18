"""The real hex CLI on invented speech (marker `slow_hex`, `just dev-test-hex`).

The audio is made in `tmp_path` by macOS `say` from invented sentences and deleted with
it; no recording is ever committed. Skips without hex, `say` or `afconvert`.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from artmind import audio_convert as ac

pytestmark = pytest.mark.slow_hex

SPEECH = ("The orange kite flew over the quiet harbour. "
          "Seven gulls followed it all the way to the lighthouse.")


def _needs(*tools):
    missing = [t for t in tools if shutil.which(t) is None]
    if missing:
        pytest.skip(f"needs {', '.join(missing)}")


@pytest.fixture
def hex_bin(monkeypatch):
    """The real hex, run with the real HOME: conftest points HOME at a temp dir, where
    hex finds no settings and so not the model selected in Hex."""
    import pwd

    monkeypatch.setenv("HOME", pwd.getpwuid(os.getuid()).pw_dir)
    found = ac.hex_binary()
    if found is None:
        pytest.skip("needs the hex CLI (brew install --cask anomalyco/tap/hex)")
    return found


def _say(tmp_path: Path, text: str, name: str) -> Path:
    _needs("say", "afconvert")
    aiff, wav = tmp_path / f"{name}.aiff", tmp_path / f"{name}.wav"
    subprocess.run(["say", "-o", str(aiff), text], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", str(aiff), str(wav)], check=True)
    return wav


def _silence(tmp_path: Path) -> Path:
    import wave

    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 16000 * 4)
    return path


def _words(text: str) -> set[str]:
    import re

    return set(re.findall(r"[a-z]+", text.lower()))


def test_invented_speech_comes_back_as_a_plain_transcript(tmp_path, hex_bin):
    wav = _say(tmp_path, SPEECH, "speech")
    md = tmp_path / "speech.md"
    record = ac.convert_audio(wav, md, env={"ARTMIND_ASR_LANGUAGE": "en"})
    body = md.read_text(encoding="utf-8")
    assert len(_words(SPEECH) & _words(body)) >= 0.8 * len(_words(SPEECH))
    assert "[" not in body and "**" not in body
    assert record["asr_engine"] == "hex" and record["hex_version"]
    assert record["asr_language"] == "en" and record["sentences"] >= 1 and record["flagged"] == []


def test_detects_the_language_when_unset(tmp_path, hex_bin):
    wav = _say(tmp_path, SPEECH, "speech")
    record = ac.convert_audio(wav, tmp_path / "o.md", env={})
    assert record["asr_language"] == "auto" and record["sentences"] >= 1


def test_silence_is_no_speech(tmp_path, hex_bin):
    md = tmp_path / "silence.md"
    record = ac.convert_audio(_silence(tmp_path), md, env={})
    assert md.read_text(encoding="utf-8") == ""
    assert record["flagged"] == ["no speech recognised"]


def test_an_unknown_model_fails_naming_the_setting(tmp_path, hex_bin):
    wav = _say(tmp_path, SPEECH, "speech")
    with pytest.raises(ac.TranscriptionError, match="ARTMIND_ASR_MODEL"):
        ac.convert_audio(wav, tmp_path / "o.md", env={"ARTMIND_ASR_MODEL": "no_such_model_x"})
