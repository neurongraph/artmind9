"""audio_convert: transcript layout, repeat collapsing, quality flags, routing.

Synthetic segments only; no model is loaded and no audio file is read.
"""

from pathlib import Path

import pytest

from artmind import audio_convert as ac
from artmind.audio_convert import Segment


def seg(start, end, text, speaker=None):
    return Segment(start, end, text, speaker)


def test_pause_starts_a_new_timestamped_paragraph():
    body = ac.render_transcript([
        seg(0, 2, "First sentence."),
        seg(2.5, 4, "Same paragraph."),
        seg(70, 72, "After a long pause."),
    ])
    assert body == "[00:00:00] First sentence. Same paragraph.\n\n[00:01:10] After a long pause.\n"


def test_long_paragraph_is_split_at_max_length():
    segments = [seg(t, t + 5, f"s{t}") for t in range(0, 200, 6)]
    paragraphs = ac.render_transcript(segments).strip().split("\n\n")
    assert len(paragraphs) > 2
    assert all(p.startswith("[") for p in paragraphs)


def test_speaker_label_written_where_speaker_changes():
    body = ac.render_transcript([
        seg(0, 1, "Hello.", "A"),
        seg(1, 2, "Still me.", "A"),
        seg(2, 3, "Hi.", "B"),
    ])
    assert body == "[00:00:00] **A:** Hello. Still me. **B:** Hi.\n"


def test_hours_in_stamp():
    assert ac._stamp(3725) == "01:02:05"


def test_empty_transcript_renders_empty():
    assert ac.render_transcript([]) == ""


def test_repeats_collapsed_and_counted():
    kept, dropped = ac.collapse_repeats([
        seg(0, 1, "Thank you."), seg(1, 2, "thank you!"), seg(2, 3, "Thank you."), seg(3, 4, "Different."),
    ])
    assert [s.text for s in kept] == ["Thank you.", "Different."]
    assert dropped == 2


def test_flags():
    assert ac.quality_flags([], 0) == ["no speech recognised"]
    ok = [seg(0, 1, "a"), seg(2, 3, "b")]
    assert ac.quality_flags(ok, 0) == []
    assert "repeats" in ac.quality_flags(ok, 5)[0]
    gap = [seg(0, 1, "a"), seg(200, 201, "b")]
    assert "no speech" in ac.quality_flags(gap, 0)[0]


def test_segments_of_reads_track_sources():
    from docling_core.types.doc import DocItemLabel, DoclingDocument
    from docling_core.types.doc.document import TrackSource

    doc = DoclingDocument(name="t")
    doc.add_text(label=DocItemLabel.TEXT, text="Later.", source=TrackSource(start_time=5.0, end_time=6.0))
    doc.add_text(label=DocItemLabel.TEXT, text="Earlier.", source=TrackSource(start_time=1.0, end_time=2.0, voice="X"))
    doc.add_text(label=DocItemLabel.TEXT, text="Untimed.")
    got = ac.segments_of(doc)
    assert [(s.start, s.text, s.speaker) for s in got] == [(1.0, "Earlier.", "X"), (5.0, "Later.", None)]


def test_settings_default_and_validation():
    assert ac.asr_settings({}) == ("large", None)
    assert ac.asr_settings({"ARTMIND_ASR_MODEL": "Turbo", "ARTMIND_ASR_LANGUAGE": " en "}) == ("turbo", "en")
    with pytest.raises(ValueError, match="ARTMIND_ASR_MODEL"):
        ac.asr_settings({"ARTMIND_ASR_MODEL": "huge"})


def test_options_pick_mlx_on_apple_silicon(monkeypatch):
    monkeypatch.setattr(ac, "_apple_silicon", lambda: True)
    monkeypatch.setattr(ac, "_cached_model_path", lambda repo_id: None)
    options = ac.asr_options("large", "en")
    assert options.repo_id == "mlx-community/whisper-large-mlx-8bit"
    assert options.language == "en"


@pytest.mark.parametrize("apple", [True, False])
def test_options_do_not_condition_on_previous_text(monkeypatch, apple):
    """Fed its own output as context, Whisper repeats a short phrase ("So.")
    to the end of the recording and drops the rest; docling's single
    temperature leaves it no fallback. Each 30 s window decodes on its own."""
    monkeypatch.setattr(ac, "_apple_silicon", lambda: apple)
    monkeypatch.setattr(ac, "_cached_model_path", lambda repo_id: None)
    for model in ("large", "turbo"):
        assert ac.asr_options(model, None).condition_on_previous_text is False


def test_downloaded_model_is_loaded_from_its_local_path(monkeypatch):
    monkeypatch.setattr(ac, "_apple_silicon", lambda: True)
    monkeypatch.setattr(ac, "_cached_model_path", lambda repo_id: "/models/snap")
    assert ac.asr_options("large", None).repo_id == "/models/snap"


def test_cached_model_path_none_when_not_downloaded(monkeypatch):
    import huggingface_hub

    def missing(*a, **k):
        raise huggingface_hub.errors.LocalEntryNotFoundError("absent")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", missing)
    assert ac._cached_model_path("org/not-downloaded") is None


def test_convert_audio_writes_transcript(tmp_path, monkeypatch):
    class Result:
        status = type("S", (), {"value": "success"})()
        errors: list = []
        document = None

    class Converter:
        def convert(self, source):
            return Result()

    monkeypatch.setattr(ac, "_converter", lambda model, language: Converter())
    monkeypatch.setattr(ac, "segments_of", lambda doc: [seg(0, 1, "Hi."), seg(1, 2, "Hi."), seg(3, 4, "Bye.")])
    md = tmp_path / "out.md"
    record = ac.convert_audio(Path("x.m4a"), md, env={})
    assert md.read_text() == "[00:00:00] Hi. Bye.\n"
    assert record["asr_model"] == "large" and record["repeats_dropped"] == 1 and record["segments"] == 2


def test_convert_audio_failure_raises(tmp_path, monkeypatch):
    class Result:
        status = type("S", (), {"value": "failure"})()
        errors = ["boom"]

    class Converter:
        def convert(self, source):
            return Result()

    monkeypatch.setattr(ac, "_converter", lambda model, language: Converter())
    with pytest.raises(RuntimeError, match="boom"):
        ac.convert_audio(Path("x.m4a"), tmp_path / "o.md", env={})


def test_ingest_routes_audio():
    from artmind import ingest

    assert ingest.is_supported(Path("memo.M4A"))
    assert ingest.AUDIO_SUFFIXES == ac.AUDIO_SUFFIXES
