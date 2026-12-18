"""audio_convert: a recording transcribed by the hex CLI into a plain transcript.

`run_hex` is the only subprocess; every test stubs it with canned replies. Invented text
only; no audio file is read and no hex binary is needed.
"""

import json
import subprocess
from pathlib import Path

import pytest

from artmind import audio_convert as ac
from conftest import REAL_HEX_BINARY, REAL_RUN_HEX

HEX = "/usr/local/bin/hex"


def _reply(text=None, *, code=None, message="", version=6):
    if code is None:
        return json.dumps({"version": version, "status": "transcript", "text": text})
    return json.dumps({"version": version, "status": "error", "code": code, "message": message})


@pytest.fixture
def hex_calls(monkeypatch):
    """Records each hex argv; `replies` is what the next call answers (rc, stdout, stderr)."""
    calls: list[list[str]] = []
    replies: list[tuple[int, str, str]] = []

    def fake_run(argv, timeout):
        calls.append(list(argv))
        if argv[1:] == ["--version"]:
            return 0, "hex 9.9.9\n", ""
        return replies.pop(0)

    monkeypatch.setattr(ac, "run_hex", fake_run)
    monkeypatch.setattr(ac, "hex_binary", lambda env=None: HEX)
    ac._versions.clear()
    return calls, replies


def _transcribe_calls(calls):
    return [c for c in calls if c[1] == "transcribe"]


# ── layout ────────────────────────────────────────────────────────────────────


def test_sentences_split_at_end_punctuation():
    assert ac.split_sentences("One here. Two there!  Three? four") == [
        "One here.", "Two there!", "Three?", "four"]
    assert ac.split_sentences("   ") == []


def test_layout_groups_sentences_into_blank_line_paragraphs():
    sentences = [f"S{i}." for i in range(1, 8)]
    assert ac.layout(sentences, 5) == "S1. S2. S3. S4. S5.\n\nS6. S7.\n"
    assert ac.layout([], 5) == ""


def test_layout_has_no_stamps_or_speaker_labels(tmp_path, hex_calls):
    calls, replies = hex_calls
    replies.append((0, _reply("We walked to the lake. The water was cold."), ""))
    md = tmp_path / "memo.md"
    ac.convert_audio(Path("memo.m4a"), md, env={})
    body = md.read_text(encoding="utf-8")
    assert body == "We walked to the lake. The water was cold.\n"
    assert "[" not in body and "**" not in body


# ── repeats and flags ─────────────────────────────────────────────────────────


def test_consecutive_identical_sentences_collapsed_and_counted():
    kept, dropped = ac.collapse_repeats(["Hello.", "So.", "so", "So.", "Bye."])
    assert kept == ["Hello.", "So.", "Bye."]
    assert dropped == 2


def test_flags():
    assert ac.quality_flags([], 0) == ["no speech recognised"]
    assert ac.quality_flags(["a."] * 8, 2) == [
        "2 of 10 sentences were repeats (possible hallucination loop)"]
    assert ac.quality_flags(["a."] * 9, 1) == []


# ── settings ──────────────────────────────────────────────────────────────────


def test_settings_default_is_hex_selected_model_and_detection():
    assert ac.asr_settings({}) == (None, None)


def test_legacy_model_name_maps_to_hex_id_and_hex_id_passes_through():
    assert ac.asr_settings({"ARTMIND_ASR_MODEL": "Turbo"})[0] == "whisper_large_v3_turbo"
    assert ac.asr_settings({"ARTMIND_ASR_MODEL": "parakeet_v3"})[0] == "parakeet_v3"
    assert ac.asr_settings({"ARTMIND_ASR_LANGUAGE": " en "})[1] == "en"


@pytest.mark.parametrize("legacy", ["tiny", "base", "small", "medium", "large"])
def test_legacy_name_without_hex_counterpart_names_the_choice(legacy):
    with pytest.raises(ac.TranscriptionError, match="ARTMIND_ASR_MODEL"):
        ac.asr_settings({"ARTMIND_ASR_MODEL": legacy})


# ── the hex call ──────────────────────────────────────────────────────────────


def test_argv_detects_language_and_uses_hex_model_by_default(tmp_path, hex_calls):
    calls, replies = hex_calls
    replies.append((0, _reply("Fine."), ""))
    ac.convert_audio(Path("/v/memo.m4a"), tmp_path / "o.md", env={})
    assert _transcribe_calls(calls) == [
        [HEX, "transcribe", "/v/memo.m4a", "--json", "--language", "auto"]]


def test_argv_carries_model_and_language(tmp_path, hex_calls):
    calls, replies = hex_calls
    replies.append((0, _reply("Fine."), ""))
    ac.convert_audio(Path("/v/memo.m4a"), tmp_path / "o.md",
                     env={"ARTMIND_ASR_MODEL": "turbo", "ARTMIND_ASR_LANGUAGE": "de"})
    assert _transcribe_calls(calls) == [[
        HEX, "transcribe", "/v/memo.m4a", "--json", "--language", "de",
        "--model", "whisper_large_v3_turbo"]]


def test_record(tmp_path, hex_calls):
    calls, replies = hex_calls
    replies.append((0, _reply("One. Two. Two. Three."), ""))
    record = ac.convert_audio(Path("memo.m4a"), tmp_path / "o.md", env={})
    assert record == {
        "asr_version": ac.ASR_VERSION,
        "asr_engine": "hex",
        "hex_version": "9.9.9",
        "asr_model": "hex default",
        "asr_language": "auto",
        "sentences": 3,
        "repeats_dropped": 1,
        "flagged": ["1 of 4 sentences were repeats (possible hallucination loop)"],
    }
    assert ac.ASR_VERSION == 3
    assert (tmp_path / "o.md").read_text(encoding="utf-8") == "One. Two. Three.\n"


def test_no_speech_is_an_empty_transcript_with_a_flag(tmp_path, hex_calls):
    calls, replies = hex_calls
    replies.append((4, _reply(code="no-speech", message="no speech was heard"), ""))
    md = tmp_path / "o.md"
    record = ac.convert_audio(Path("memo.m4a"), md, env={})
    assert md.read_text(encoding="utf-8") == ""
    assert record["flagged"] == ["no speech recognised"] and record["sentences"] == 0


@pytest.mark.parametrize("code, rc, expect", [
    ("model-unavailable", 1, "hex model install whisper_x"),
    ("unknown-model", 1, "ARTMIND_ASR_MODEL"),
    ("invalid-value", 1, "ARTMIND_ASR_LANGUAGE"),
    ("unsupported", 1, "cannot read"),
])
def test_hex_errors_fail_with_the_reason(tmp_path, hex_calls, code, rc, expect):
    calls, replies = hex_calls
    replies.append((rc, _reply(code=code, message=f"{code}: cannot read; run `hex model install whisper_x`"), ""))
    md = tmp_path / "o.md"
    with pytest.raises(ac.TranscriptionError, match=expect.replace("`", "")) as err:
        ac.convert_audio(Path("memo.m4a"), md, env={})
    assert code in str(err.value)
    assert not md.exists()


def test_unparseable_reply_fails(tmp_path, hex_calls):
    calls, replies = hex_calls
    replies.append((1, "", "thread panicked"))
    with pytest.raises(ac.TranscriptionError, match="thread panicked"):
        ac.convert_audio(Path("memo.m4a"), tmp_path / "o.md", env={})


def test_other_reply_version_asks_to_upgrade_hex(tmp_path, hex_calls):
    calls, replies = hex_calls
    replies.append((0, _reply("Fine.", version=7), ""))
    with pytest.raises(ac.TranscriptionError, match="upgrade hex"):
        ac.convert_audio(Path("memo.m4a"), tmp_path / "o.md", env={})


def test_timeout_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "hex_binary", lambda env=None: HEX)
    ac._versions.clear()

    def slow(argv, timeout):
        if argv[1:] == ["--version"]:
            return 0, "hex 1.0.0", ""
        raise subprocess.TimeoutExpired(argv, timeout)

    monkeypatch.setattr(ac, "run_hex", slow)
    with pytest.raises(ac.TranscriptionError, match="ARTMIND_ASR_TIMEOUT_S"):
        ac.convert_audio(Path("memo.m4a"), tmp_path / "o.md", env={"ARTMIND_ASR_TIMEOUT_S": "5"})


def test_timeout_setting():
    assert ac.timeout_s({}) == ac.DEFAULT_TIMEOUT_S
    assert ac.timeout_s({"ARTMIND_ASR_TIMEOUT_S": "60"}) == 60
    with pytest.raises(ac.TranscriptionError, match="ARTMIND_ASR_TIMEOUT_S"):
        ac.timeout_s({"ARTMIND_ASR_TIMEOUT_S": "soon"})


def test_missing_hex_names_the_install(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "hex_binary", lambda env=None: None)
    monkeypatch.setattr(ac, "run_hex", lambda *a, **k: pytest.fail("hex must not run"))
    with pytest.raises(ac.TranscriptionError, match="brew install --cask anomalyco/tap/hex"):
        ac.convert_audio(Path("memo.m4a"), tmp_path / "o.md", env={})


# ── finding hex ───────────────────────────────────────────────────────────────


def test_hex_binary_order(monkeypatch, tmp_path):
    monkeypatch.setattr(ac, "hex_binary", REAL_HEX_BINARY)
    own = tmp_path / "myhex"
    own.write_text("")
    monkeypatch.setattr(ac.shutil, "which", lambda name: "/opt/bin/hex" if name == "hex" else None)
    assert ac.hex_binary({"ARTMIND_HEX_BIN": str(own)}) == str(own)
    assert ac.hex_binary({}) == "/opt/bin/hex"
    monkeypatch.setattr(ac.shutil, "which", lambda name: None)
    app = tmp_path / "Hex.app" / "hex"
    monkeypatch.setattr(ac, "MAC_APP_BINARY", app)
    assert ac.hex_binary({}) is None
    app.parent.mkdir()
    app.write_text("")
    assert ac.hex_binary({}) == str(app)


def test_hex_binary_set_but_missing_is_none(monkeypatch, tmp_path):
    monkeypatch.setattr(ac, "hex_binary", REAL_HEX_BINARY)
    monkeypatch.setattr(ac.shutil, "which", lambda name: "/opt/bin/hex")
    assert ac.hex_binary({"ARTMIND_HEX_BIN": str(tmp_path / "nope")}) is None


def test_hex_version_parsed_and_none_on_failure(monkeypatch):
    ac._versions.clear()
    monkeypatch.setattr(ac, "run_hex", lambda argv, timeout: (0, "hex 3.9.0\n", ""))
    assert ac.hex_version(HEX) == "3.9.0"
    ac._versions.clear()
    monkeypatch.setattr(ac, "run_hex", lambda argv, timeout: (1, "", "no"))
    assert ac.hex_version(HEX) is None


def test_run_hex_never_reads_stdin(monkeypatch):
    seen = {}

    def fake(argv, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(argv, 0, "out", "err")

    monkeypatch.setattr(ac.subprocess, "run", fake)
    assert REAL_RUN_HEX(["hex", "--version"], 10) == (0, "out", "err")
    assert seen["stdin"] is subprocess.DEVNULL and seen["timeout"] == 10


def test_module_imports_no_docling():
    import ast

    tree = ast.parse(Path(ac.__file__).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not any(m.startswith(("docling", "huggingface_hub", "mlx", "whisper")) for m in names)


def test_ingest_routes_audio():
    from artmind import ingest

    assert ingest.is_supported(Path("memo.M4A"))
    assert ingest.AUDIO_SUFFIXES == ac.AUDIO_SUFFIXES
