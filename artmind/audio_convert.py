"""An audio recording converted to a markdown transcript.

`convert_audio` runs docling's ASR pipeline in-process (Whisper; the MLX
build on Apple Silicon) and writes the transcript beside the other converted
markdown. The audio never leaves the machine here; only the transcript text
goes to the extraction provider, like any other document.

Transcript layout
    Segments are joined into paragraphs, each opening with the time it starts
    at, so a chunk can be traced back to a moment in the recording::

        [00:00:00] First paragraph of speech ...

        [00:01:12] Next paragraph, after a pause ...

    A new paragraph starts after a pause of `PAUSE_S` or more, or when the
    paragraph has run `MAX_PARAGRAPH_S`. A speaker label, when the model gives
    one (`TrackSource.voice`), is written `**name:**` where the speaker changes.

Quality
    Whisper's usual failures are checked and recorded, never hidden:
    each window is decoded without the previous window's text as context
    (`condition_on_previous_text=False`, the main cause of repetition loops);
    consecutive identical segments that still occur are collapsed and
    counted; `conversion.flagged` names a transcript that is empty, has long
    stretches with no speech, or is mostly repetition.

Settings (environment / `config.env`)
    `ARTMIND_ASR_MODEL`     Whisper size: tiny, base, small, medium, large
                            (default), turbo. `large` is the most accurate.
    `ARTMIND_ASR_LANGUAGE`  ISO code (`en`); unset lets Whisper detect it.

Needs docling with its audio extra (a core dependency); imported on call.
"""

import platform
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

AUDIO_SUFFIXES = frozenset({".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac"})
DEFAULT_MODEL = "large"
# Bump when the transcript layout or the decoding settings change (goes to
# conversion.json). 2: no conditioning on previous text.
ASR_VERSION = 2

PAUSE_S = 2.5
MAX_PARAGRAPH_S = 75.0
LONG_GAP_S = 60.0
_REPEAT_FLAG_SHARE = 0.2


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str
    speaker: str | None = None


def is_audio(path: Path) -> bool:
    return Path(path).suffix.lower() in AUDIO_SUFFIXES


def _stamp(seconds: float) -> str:
    s = int(max(seconds, 0))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text).strip().lower()


def collapse_repeats(segments: list[Segment]) -> tuple[list[Segment], int]:
    """Segments with a run of identical consecutive ones reduced to the first
    (Whisper's repetition loop), and how many were dropped."""
    kept: list[Segment] = []
    dropped = 0
    for seg in segments:
        if kept and _norm(seg.text) and _norm(seg.text) == _norm(kept[-1].text):
            dropped += 1
            continue
        kept.append(seg)
    return kept, dropped


def render_transcript(segments: list[Segment]) -> str:
    """The markdown body for `segments` (in time order): timestamped paragraphs."""
    paragraphs: list[list[Segment]] = []
    for seg in segments:
        prev = paragraphs[-1][-1] if paragraphs else None
        if (
            prev is None
            or seg.start - prev.end >= PAUSE_S
            or seg.start - paragraphs[-1][0].start >= MAX_PARAGRAPH_S
        ):
            paragraphs.append([seg])
        else:
            paragraphs[-1].append(seg)
    blocks = []
    for para in paragraphs:
        parts: list[str] = []
        speaker = None
        for seg in para:
            text = seg.text.strip()
            if seg.speaker and seg.speaker != speaker:
                text = f"**{seg.speaker}:** {text}"
            speaker = seg.speaker or speaker
            parts.append(text)
        blocks.append(f"[{_stamp(para[0].start)}] " + " ".join(parts))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def quality_flags(segments: list[Segment], dropped_repeats: int) -> list[str]:
    """Plain-words problems with the transcript; empty when it looks sound."""
    if not segments:
        return ["no speech recognised"]
    flags = []
    total = len(segments) + dropped_repeats
    if dropped_repeats and dropped_repeats / total >= _REPEAT_FLAG_SHARE:
        flags.append(f"{dropped_repeats} of {total} segments were repeats (possible hallucination loop)")
    gaps = [b.start - a.end for a, b in zip(segments, segments[1:]) if b.start - a.end >= LONG_GAP_S]
    if gaps:
        flags.append(f"{len(gaps)} stretch(es) of {int(LONG_GAP_S)}s or more with no speech")
    return flags


def asr_settings(env: dict) -> tuple[str, str | None]:
    """`(model, language)` from the environment, the model validated."""
    from docling.datamodel.asr_model_specs import WHISPER_ASR_PRESETS

    model = (env.get("ARTMIND_ASR_MODEL") or DEFAULT_MODEL).strip().lower()
    if model not in WHISPER_ASR_PRESETS:
        raise ValueError(
            f"ARTMIND_ASR_MODEL={model!r} is not one of {', '.join(WHISPER_ASR_PRESETS)}"
        )
    return model, (env.get("ARTMIND_ASR_LANGUAGE") or "").strip() or None


def _apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def asr_options(model: str, language: str | None):
    """docling's ASR options for Whisper `model`: the MLX build on Apple
    Silicon, docling's default engine elsewhere."""
    from docling.datamodel.asr_model_specs import WHISPER_ASR_PRESETS
    from docling.datamodel.pipeline_options_asr_model import InferenceAsrFramework

    preset = WHISPER_ASR_PRESETS[model]
    options = preset.to_options(InferenceAsrFramework.MLX_WHISPER) if _apple_silicon() else preset.to_options()
    # Each 30 s window is decoded on its own, not fed the previous window's
    # text: with that context Whisper falls into a loop on a short phrase
    # ("So." to the end of the recording) and drops everything after it, and
    # docling's single temperature leaves it no fallback. On a dozen journal
    # recordings this removed every loop (large and turbo) at no loss of
    # speech; punctuation and capitals are a little less consistent.
    options = options.model_copy(update={"condition_on_previous_text": False})
    if language:
        options = options.model_copy(update={"language": language})
    cached = _cached_model_path(options.repo_id)
    if cached:
        options = options.model_copy(update={"repo_id": cached})
    return options


def _cached_model_path(repo_id: str) -> str | None:
    """The local snapshot of `repo_id` when it is already downloaded, else None.
    Loading by repo id asks the Hugging Face hub to revalidate on every run,
    which can hang for minutes on a flaky network (an unreachable IPv6 address)
    even though the weights are on disk; a local path never touches the network."""
    try:
        from huggingface_hub import snapshot_download

        return snapshot_download(repo_id, local_files_only=True)
    except Exception:
        return None


_converters: dict[tuple[str, str | None], object] = {}


def _converter(model: str, language: str | None):
    key = (model, language)
    if key not in _converters:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import AsrPipelineOptions
        from docling.document_converter import AudioFormatOption, DocumentConverter
        from docling.pipeline.asr_pipeline import AsrPipeline

        pipeline_options = AsrPipelineOptions()
        pipeline_options.asr_options = asr_options(model, language)
        _converters[key] = DocumentConverter(
            allowed_formats=[InputFormat.AUDIO],
            format_options={
                InputFormat.AUDIO: AudioFormatOption(pipeline_cls=AsrPipeline, pipeline_options=pipeline_options)
            },
        )
    return _converters[key]


def segments_of(document) -> list[Segment]:
    """The timed segments of a docling document, in time order."""
    segments = []
    for item in document.texts:
        text = (item.text or "").strip()
        track = next((p for p in (item.source or []) if getattr(p, "start_time", None) is not None), None)
        if not text or track is None:
            continue
        end = track.end_time if track.end_time is not None else track.start_time
        segments.append(Segment(float(track.start_time), float(end), text, track.voice))
    return sorted(segments, key=lambda s: s.start)


def convert_audio(source: Path, md_file: Path, env: dict | None = None) -> dict:
    """Transcribe `source` into `md_file`; returns the record for
    `conversion.json` (model, language, segment counts, quality flags).
    Raises on a failed transcription."""
    import os

    model, language = asr_settings(env if env is not None else os.environ)
    logger.info("Transcribing {} with Whisper {}{}", source.name, model, f" ({language})" if language else "")
    result = _converter(model, language).convert(source)
    status = getattr(result.status, "value", str(result.status))
    if status not in ("success", "partial_success"):
        raise RuntimeError(f"transcription {status}: {'; '.join(str(e) for e in result.errors) or 'no detail'}")
    segments, dropped = collapse_repeats(segments_of(result.document))
    duration = segments[-1].end if segments else None
    flags = quality_flags(segments, dropped)
    for flag in flags:
        logger.warning("{}: {}", source.name, flag)
    md_file.write_text(render_transcript(segments), encoding="utf-8")
    return {
        "asr_version": ASR_VERSION,
        "asr_model": model,
        "asr_language": language or "auto",
        "segments": len(segments),
        "repeats_dropped": dropped,
        "duration_s": round(duration) if duration else None,
        "flagged": flags,
    }
