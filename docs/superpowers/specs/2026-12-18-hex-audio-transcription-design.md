# Audio transcription through the hex CLI — design

Status: design, for review (2026-12-18). Nothing in this document is built yet.

## Goal

Replace artmind's in-process audio transcription (docling's ASR pipeline: Whisper,
MLX on Apple Silicon) with the external `hex` CLI
(<https://github.com/anomalyco/hex/blob/dev/docs/cli.md>), with **no change in
functionality**: the same files are transcribed, the same transcript layout comes out,
the same quality flags and `conversion.json` record are written, the same
re-extraction rules apply, and the audio still never leaves the machine.

## 1. What exists today

`artmind/audio_convert.py`, called from `ingest._convert_audio_in_process` inside
`_convert_binary_via_docling` (`suffix in AUDIO_SUFFIXES`).

| # | Behaviour / contract | Where |
|---|---|---|
| B1 | Suffixes `.wav .mp3 .m4a .aac .ogg .flac` (`AUDIO_SUFFIXES`) are ingested as binaries; also read by `schema_validate.domain_preprocess_binding` (`audio` group) and `preprocess.model` (`applies_to: [audio]`). `index_lite/convert.py` keeps its own copy (audio is never transcribed for an index). | `audio_convert`, `ingest.SUPPORTED_SUFFIXES` |
| B2 | In-process docling `DocumentConverter` with `AsrPipeline`, cached per (model, language). | `_converter` |
| B3 | `ARTMIND_ASR_MODEL` = `tiny\|base\|small\|medium\|large\|turbo`, default `large`, validated against docling's `WHISPER_ASR_PRESETS` (bad value fails the file). | `asr_settings` |
| B4 | `ARTMIND_ASR_LANGUAGE` = ISO code; unset = Whisper detects. | `asr_settings` |
| B5 | Apple Silicon: MLX Whisper (`large` as the 8-bit build); elsewhere docling's default engine. | `asr_options` |
| B6 | `condition_on_previous_text=False`: each 30 s window decoded without the previous window's text (stops repeat loops). | `asr_options` |
| B7 | A downloaded model is loaded from its local HF snapshot path (no hub revalidation, no hang on a flaky network). | `_cached_model_path` |
| B8 | Timed segments `(start, end, text, speaker)` from docling's `TrackSource`. | `segments_of` |
| B9 | Identical consecutive segments collapsed, count kept (`repeats_dropped`). | `collapse_repeats` |
| B10 | Body: paragraphs opening `[HH:MM:SS] `; new paragraph after a pause ≥ 2.5 s (`PAUSE_S`) or once a paragraph has run 75 s (`MAX_PARAGRAPH_S`); `**speaker:**` where the speaker changes; blank line between paragraphs. | `render_transcript` |
| B11 | `flagged`: `no speech recognised` (empty), `N of M segments were repeats (possible hallucination loop)` (≥ 20 %), `N stretch(es) of 60s or more with no speech`. Each flag also a log warning. | `quality_flags` |
| B12 | `conversion.json` `conversion`: `render_version`, `asr_version` (2), `asr_model`, `asr_language` (`auto` when unset), `segments`, `repeats_dropped`, `duration_s` (end of last segment), `flagged`, `page_check: skipped`, `why: audio has no pages`. | `convert_audio`, `_convert_audio_in_process` |
| B13 | A failed transcription (`status` not success/partial) fails the file (`Docling conversion failed`); the error text goes to the log. | `_convert_audio_in_process` |
| B14 | Audio never leaves the machine; the transcript goes to the extraction provider like any document. | — |
| B15 | `--reextract` of an unchanged recording chunks the stored markdown (`_reextract_converted_binary`): no re-transcription, version unchanged, the stored `conversion` record carried over. A recording is transcribed again only when its source changed, the stored markdown is missing, or the stored body is not the one last extracted. | `ingest` |
| B16 | Preprocess stage: `preprocess: {audio: NAME}` binds a recipe; raw converter text kept as `<key>_chunks/raw.md`; the `llm` step's checks look past `[HH:MM:SS]` and `**speaker:**` (`llm_step._STAMP_RE`, `_SCAFFOLD_RE`). Path 3 writes the prepared text as a vault note. All read the body, not the engine. | `preprocess/` |
| B17 | `vault doctor` row `ffmpeg (audio transcription)` (WARN, fix `brew install ffmpeg`). | `vault_doctor.check_ffmpeg` |
| B18 | `docling[audio]>=2.156.0` is a core dependency (`test_core_install.test_docling_with_audio_is_core`). | `pyproject.toml` |
| B19 | Docs: CLAUDE.md row, `docs/INSTALL.md` "Audio transcription", `env.example`, skills mention "Whisper transcript". | — |

Tests touching it: `test_audio_convert.py` (layout, repeats, flags, settings, options,
cached path, convert, routing), `test_ingest_conversion.py` (in-process routing,
failure), `test_core_install.py`, `test_vault_doctor.py`, and the preprocess/path-3
tests, which stub `convert_audio` or write fake audio bytes and do not depend on the
engine.

What brain01-v2 holds today (12 recordings, 39–406 s): every `conversion` is
`asr_version: 2`, `asr_model: turbo`, `asr_language: auto`, no flags, **no speaker
labels in any body** (docling's Whisper pipeline gives no voices; B10's speaker path has
never produced output on real data).

## 2. What hex offers

Measured with hex 3.9.0 (installed here as `/Applications/Hex.app`, CLI linked into
`/opt/homebrew/bin/hex`) and from `docs/cli.md`, `docs/transcript-cli.md`,
`docs/streams.md` on the `dev` branch.

- `hex transcribe <file> [--model <id>] [--language L] [--json]`. Works with the Hex app
  stopped (it starts its own `hex service --embedded` and stops it on exit) or running
  (it uses the app's engine). Reads WAV, AIFF, CAF, FLAC, MP3, Ogg (Vorbis and Opus),
  WebM, MP4/M4A/MOV (AAC, ALAC). It decodes in-process, with no ffmpeg. Raw `.aac` (ADTS)
  also worked when tried.
- **Output is plain text only:** `{"version":6,"status":"transcript","text":"…"}`. The
  file is cut into pieces of at most 30 s and the pieces' text is joined with one space.
  There are **no timestamps, no segments and no speakers**.
- Errors on stdout with `--json`: `{"status":"error","code":…,"message":…}`.
  - `no-speech`: exit 4.
  - `unknown-model`, `model-unavailable` (not downloaded; names `hex model install <id>`),
    `invalid-value` (a language the model does not take), `unsupported` (a file it
    cannot read): all exit 1.
  - Exit 2 is a usage error. Exit 130 is Ctrl-C.
  - It offers a download prompt only when stdin and stderr are terminals and `--json` is
    off. artmind always passes `--json` and `stdin=DEVNULL`, so it never prompts.
- Its default model is the model selected in Hex. On this machine that is
  `whisper_large_v3_turbo` (GGUF Q8_0, 845 MB, already downloaded), and that model was
  used for every measurement here. Its default language is the language saved in Hex
  (`en` here), not detection: `--language auto` asks for detection. Ids such as
  `whisper_large_v3` were refused as `unknown-model`. `hex model list --json` needs the
  running app (exit 3 otherwise), so the full id list is not known yet.
- On-device: the first run downloads the model from Hugging Face; after that nothing
  leaves the machine. `transcribe` "never pastes, records History, runs mode processing,
  or logs the transcript". Hex's **Vocabulary** list (names) is read by Whisper models
  while they transcribe, so it biases artmind's transcripts too.
- Other surfaces, none of them a good fit:
  - `meetings import` gives `entries[{start_ms, end_ms, text, speaker?}]` and Labs
    diarization. But it is macOS Labs only, needs the running app, and stores, summarises
    and exports a meeting into Hex's own store. That is a side effect artmind must not
    have.
  - `/streams` gives `segments[{startMs, endMs, text}]`. But it needs the running app with
    a model loaded by dictation, and it uses dictation's model and language.
  - `POST /transcriptions` (the route `hex transcribe` itself uses) gives text and
    `durationMs` per piece.
- Platforms: macOS arm64, Windows, Linux (no Intel Mac build listed). Install on macOS:
  `brew install --cask anomalyco/tap/hex` (the cask links the CLI). Alternatively,
  download the app and link `Hex.app/Contents/MacOS/hex`.

### Measured on brain01-v2 (counts only; no transcript text left the session)

`hex transcribe <file> --json --language auto`, whole file, Hex app stopped:

| recording (s) | hex wall time (s) | words before → hex | 3-gram overlap with the stored transcript |
|---|---|---|---|
| 39 | 1.2 | 71 → 70 | 0.62 |
| 45 | 1.3 | 82 → 78 | 0.91 |
| 99 | 1.9 | 129 → 118 | 0.86 |
| 127–239 (7 files) | 2.3–3.8 | within 4 % | 0.87–0.98 |
| 406 | 6.2 | 704 → 689 | 0.86 |

The whole-file run is about 60× realtime. Overlap is agreement with the current Whisper
turbo/MLX transcript, not accuracy against the truth. Both are Whisper large-v3-turbo, at
different quantisation and with different decoding. The 39 s recording (0.62) should be
listened to before cutover.

A prototype of §3.1 (ffmpeg `silencedetect`, then one `hex transcribe` per piece of at
most 28 s) gave these results:

| recording (s) | pieces | wall time (s) | overlap |
|---|---|---|---|
| 41 | 2 | 1.8 | 0.60 |
| 138 | 5 | 4.5 | 0.96 |
| 408 | 19 | 16.7 | 0.90 (whole file: 0.86) |

The overlap is the same or better than the whole-file run. The 406 s recording takes
16.7 s, about 0.6 s of process start-up per piece. That is still about 25× realtime.

## 3. Mapping each behaviour onto hex

| # | With hex | Artmind still does |
|---|---|---|
| B1 | Unchanged suffix set. hex reads all six formats. | — |
| B2 | `subprocess.run(["hex", "transcribe", piece, "--json", "--model", M?, "--language", L], stdin=DEVNULL, timeout=…)`. No converter cache. | Run it and map the errors (§5). |
| B3, B4 | See §4 (config). | Validate the value and map legacy names. |
| B5 | hex picks the engine (whisper.cpp/GGUF, Metal on macOS). | — |
| B6 | Each piece is a separate `hex transcribe` call, so no text carries across pieces by construction. Within a piece hex decodes at most 30 s, the same as one Whisper window. | Nothing more. |
| B7 | hex loads its own downloaded models and does not revalidate a cached model on each run. Measured with the network up; **not yet checked with an unreachable network** (§6, G6). | Delete `_cached_model_path`. |
| B8 | **Gap G1:** no timestamps. | Split the audio itself (§3.1). |
| B9 | **Gap G3:** hex joins a piece's text into one string, so a loop inside one piece is not a run of consecutive segments. | Collapse at sentence level (§3.2). |
| B10 | — | `render_transcript` is unchanged, fed with segments built in §3.1. |
| B11 | Exit 4 for the whole file → `no speech recognised`. | Repeat share as in §3.2; the 60 s gap rule reads the silence map. |
| B12 | — | Same keys, plus `asr_engine: hex`, `hex_version`, `pieces`; `asr_version: 3` (§7). |
| B13 | Any hex error except `no-speech` fails the file, with hex's `message` (and fix) in the error. | §5. |
| B14 | Holds. hex is on-device after the model download. | Docs say so, and say that Hex's Vocabulary applies. |
| B15 | Unchanged: the re-extraction path never converts (§7). | — |
| B16 | Unchanged: the body format is the same. | — |
| B17 | ffmpeg stays (artmind cuts the audio). A new `hex` row is added. | §5. |
| B18 | `docling[audio]` → `docling` (§8). | — |

### 3.1 Segments: artmind cuts the recording at silences (G1)

hex returns no times, and the body needs a time on every paragraph. So artmind finds the
pieces itself and gives hex one piece at a time.

1. `ffmpeg -i SRC -af silencedetect=noise=-35dB:d=0.5 -f null -` reads the duration and
   the silence intervals. This is one decode pass, about 1 s for 7 minutes. ffmpeg is
   already required today.
2. The speech spans are what lies between the silences. They are packed into pieces of at
   most `PIECE_MAX_S` = 28 s. A gap of `PAUSE_S` (2.5 s) or more always closes a piece, so
   a paragraph break can still fall exactly there. A span longer than 28 s is cut at its
   longest silence of 0.2 s or more inside the window. When there is none, it is cut hard
   at 28 s, which is what hex does internally anyway.
3. Each piece is cut to a temporary 16 kHz mono WAV (with 0.2 s padding) under
   `logs/asr-tmp/<run>/` and transcribed. The directory is deleted on the way out, also on
   failure, because the pieces are private audio.
4. Each piece becomes one `Segment(start, end, text)`, with `start` and `end` taken from
   the speech span (not the padding). A piece answered `no-speech` is dropped.
5. `render_transcript` and `quality_flags` then run unchanged.

Granularity: Whisper's segments in today's transcripts are about 5–10 s each; pieces are
up to 28 s. Paragraph stamps fall at the same pauses (≥ 2.5 s). The 75 s cap now cuts at
a piece boundary, so a cut can fall up to about 28 s later than before.

Options considered:
- (a) Recommended: split at silences, then `hex transcribe` per piece. It uses only
  hex's documented CLI contract.
- (b) Same split, but start one `hex service --embedded` per recording and `POST` each
  piece to `/transcriptions`. This saves the ~0.6 s start-up per piece. It is a later
  optimisation if speed matters, behind the same seam.
- (c) `meetings import` / `/streams`. Rejected for the side effects and app
  requirements described in §2.
- (d) Drop the timestamps. Rejected: it changes the body and loses the trace back to a
  moment in the recording.

### 3.2 Repeat collapse (G3)

The text of each piece is split into sentences (at `.`, `!` and `?` followed by
whitespace). Consecutive identical sentences (`_norm` equal) are collapsed, also across a
piece boundary, and counted in `repeats_dropped`. The repeat share for the flag becomes
dropped ÷ (kept + dropped) sentences. Whisper's segments today are close to sentences, so
the ≥ 20 % flag keeps its meaning. `segments` in `conversion.json` keeps counting the
segments in the body, which are now pieces.

### 3.3 Speakers (G2)

hex `transcribe` gives no speakers, and neither did docling's Whisper pipeline in
practice: no brain01-v2 body has a label. Recommendation: keep `Segment.speaker` and the
`**speaker:**` rendering (other readers such as the preprocess checks know the form).
Nothing fills it. No functionality is lost. Diarization could later come from hex's
meetings surface if that is ever wanted.

## 4. Configuration and back-compatibility

| Setting | Today | With hex |
|---|---|---|
| `ARTMIND_ASR_MODEL` | `tiny\|base\|small\|medium\|large\|turbo`, default `large` | A hex model id (passed through; hex refuses an unknown one) **or** a legacy name mapped to a hex id (`turbo` → `whisper_large_v3_turbo`; the other names map to hex's Whisper ids once read from `hex model list --json`; a legacy name with no hex counterpart fails the file naming the choices). **Default: decision D1.** |
| `ARTMIND_ASR_LANGUAGE` | ISO code; unset = detect | Same. Unset → artmind passes `--language auto`, never hex's saved language. |
| `ARTMIND_HEX_BIN` (new, optional) | — | The path to `hex` when it is not on `PATH` (for example `/Applications/Hex.app/Contents/MacOS/hex`). |
| `ARTMIND_ASR_TIMEOUT_S` (new, optional) | — | Per-piece timeout, default 300 s. A timeout fails the file. |

`conversion.json` `asr_model` records the hex id that ran, not the legacy name, so
the record says what produced the text.

## 5. Detection and errors

- `audio_convert.hex_binary()` returns `ARTMIND_HEX_BIN`, else `shutil.which("hex")`,
  else the macOS app path `/Applications/Hex.app/Contents/MacOS/hex` when it exists.
- When it is missing, the file fails with: `audio transcription needs the hex CLI: brew
  install --cask anomalyco/tap/hex (or set ARTMIND_HEX_BIN); see docs/INSTALL.md`.
- `vault doctor` gets a new row `hex (audio transcription)`. It reports OK `found: <path>
  (hex <version>)` from `hex --version`. Otherwise WARN with the brew fix, as the ffmpeg
  row does (only audio needs it). The ffmpeg row stays (artmind cuts the audio); its
  docstring changes.
- `ingest sync --dryRun` adds one warning when planned audio files exist and hex or
  ffmpeg is missing. It does not change the plan.
- Error mapping (hex `code` → result):
  - `no-speech` for the whole file → empty body and the flag `no speech recognised`.
    This is a success, as today.
  - `model-unavailable` → fail with hex's message, which names `hex model install <id>`.
    artmind never downloads a model itself.
  - `unknown-model` / `invalid-value` → fail, naming `ARTMIND_ASR_MODEL` /
    `ARTMIND_ASR_LANGUAGE`.
  - `unsupported`, exit 1 or 2, a timeout, or JSON that does not parse → fail with hex's
    message.
  - `version-mismatch` or an unknown reply `version` → fail with "upgrade hex".

## 6. Gaps, options and recommendations

| Gap | Options | Recommendation |
|---|---|---|
| G1 No timestamps | §3.1 a–d | (a) silence split + per-piece calls. |
| G2 No speakers | Keep the path / drop it | Keep it, unused (no loss on today's data). |
| G3 Repeats inside a piece | Piece-level only / sentence-level | Sentence-level (§3.2). |
| G4 Default model | `large` mapped / hex's selected model / `turbo` | **D1**. |
| G5 Platforms: no Intel-Mac hex build; Linux and Windows hex exist but are untested here | Keep docling Whisper as a fallback / hex only | hex only (the user's requirement is to remove native processing). Intel Mac loses audio, with the error naming the reason. **D3.** |
| G6 Network flakiness (B7) | Trust hex / test it | Test with the network off during the build (model already downloaded). If hex hangs, wrap it with the per-piece timeout and say so in the docs. |
| G7 Hex Vocabulary biases transcripts | Accept / document | Accept and document. It is the user's own list and usually helps names. |
| G8 Speed: per-piece process start-up (~0.6 s/piece) | §3.1 (b) | Accept for now (25× realtime); (b) later if needed. |
| G9 Transcript differences from re-quantised Whisper (overlap 0.86–0.98, one 0.60) | — | Old recordings are not re-transcribed (§7); new ones use hex. The user listens to the 0.60 case before deciding D2. |

## 7. `ASR_VERSION` and already-converted recordings

- `ASR_VERSION` goes to 3 (engine changed: hex, piece-based segments, sentence-level
  repeat collapse).
- Nothing reads `asr_version` to decide whether to convert. `--reextract` of an unchanged
  recording takes `_reextract_converted_binary`: it chunks the stored markdown and keeps
  the stored `conversion` record (still `asr_version: 2`, `asr_model: turbo`). So **no
  existing recording is re-transcribed** by the switch, by `ingest sync` or by
  `--reextract`. A test pins this: a stored v2 recording plus `--reextract` → no hex call.
- A recording is transcribed by hex only when it is new, its bytes changed, its stored
  markdown is missing, or its stored body was edited (the existing rules, B15).
- Deliberate re-transcription (D2): there is no command for it today, for any binary. The
  options:
  - (a) None. To re-transcribe a recording, delete its stored markdown, then sync. This
    matches today.
  - (b) A tier-1 flag `ingest sync --reconvert [--match GLOB]` that converts unchanged
    binaries again and bumps the version only when the body changed. It works for every
    binary type, with a dry run that counts the audio minutes.
  - Recommendation: (a) for this change; (b) as its own follow-up if wanted.

## 8. Dependency and install size

- `pyproject.toml`: `docling[audio]>=2.156.0` → `docling>=2.156.0`. Core still needs
  docling for pdf, pptx, docx and html. `huggingface_hub` stays (docling uses it). Torch
  stays (docling's layout models).
- Dropped on Apple Silicon (measured in the installed tool env): `mlx` (244 MB),
  `numba` + `llvmlite` (139 MB), `mlx-whisper`, `openai-whisper`, `tiktoken` (~6 MB).
  That is about **390 MB** less. Elsewhere `whisper-s2t-reborn` (and its CTranslate2) goes
  too. The Whisper weights in the Hugging Face cache (about 1.6 GB for `large`) are no
  longer read. The docs say they can be deleted; artmind does not delete them.
- hex is an external app (117 MB plus its models). It is installed by the user and is
  not a Python dependency.
- `uv.lock` is regenerated by `uv lock`, never hand-edited.
- `test_core_install`: `test_docling_with_audio_is_core` becomes "docling is core,
  without the audio extra". A new test asserts that no `mlx-whisper` or `openai-whisper`
  is in core.

## 9. Code shape

`artmind/audio_convert.py` keeps its public surface, so `ingest`, `schema_validate`,
`preprocess` and the tests that stub `convert_audio` do not change:

- `AUDIO_SUFFIXES`, `is_audio`, `Segment`, `render_transcript`, `quality_flags`,
  `collapse_repeats` (now over sentences), `convert_audio(source, md_file, env)`.
- New, pure: `plan_pieces(duration, silences) -> list[Piece]`, `split_sentences`.
- New seams (each one function, stubbed in tests): `probe_silences(source) ->
  (duration, silences)` (ffmpeg), `cut_piece(source, piece, out_wav)` (ffmpeg),
  `run_hex(args, timeout) -> (returncode, stdout, stderr)`, `hex_binary()`,
  `hex_version()`.
- Gone: `asr_options`, `_converter`, `_converters`, `segments_of`, `_apple_silicon`,
  `_cached_model_path`, the docling imports.

`ingest._convert_audio_in_process` is unchanged apart from its docstring. Docs to update:
CLAUDE.md row, `docs/INSTALL.md`, `env.example`, the docstring mention in
`docling_models.py`, and the skills that say "Whisper transcript" (the wording becomes
"audio transcript"; it was already true of hex's Whisper models).

## 10. Test strategy

Hermetic (in `just dev-test`, no hex, no ffmpeg, no audio file):

- `plan_pieces`: packing to ≤ 28 s, a ≥ 2.5 s gap always closes a piece, a long span cut
  at its longest inner silence or hard at 28 s, no silences at all, leading and trailing
  silence, a duration of zero.
- Sentence collapse and repeat share; the flags (none, loop ≥ 20 %, 60 s gap from the
  silence map, empty).
- `convert_audio` with stubbed `probe_silences` / `cut_piece` / `run_hex`:
  - it writes the expected body with stamps and records the `conversion` keys;
  - piece-level `no-speech` drops that piece; whole-file no speech → empty body plus the
    flag;
  - each error code → the right failure text;
  - a timeout fails the file; JSON that does not parse fails the file;
  - `--language auto` is passed when the language is unset, and a legacy model name is
    mapped;
  - the temp dir is removed on success and on failure;
  - assert on the **argv sent** to `run_hex`, not on counts.
- hex missing → the friendly failure. Doctor rows (found / missing / `--version`
  failing).
- Ingest: routing unchanged (existing test); `--reextract` of a recording with a stored
  v2 `conversion` makes no `run_hex` call and keeps the stored record.
- `test_core_install` as in §8.

Slow and opt-in: marker `slow_hex`, excluded by default like `slow_docling`, recipe
`just dev-test-hex`. It skips unless `hex`, `ffmpeg` and macOS `say` are present. It
generates speech from **invented** sentences with `say` into `tmp_path`, joined with
silences of 1 s, 3 s and 65 s, and runs the real `convert_audio`. It asserts the
paragraph stamps fall at the 3 s and 65 s gaps, the 60 s flag is raised, and the
invented words come back. **No recording is ever committed**; the audio exists only in
`tmp_path`.

Manual acceptance before cutover (by the user, on a private vault, counts only in any
notes): convert brain01-v2's 12 recordings into a scratch run with hex. Compare word
counts, paragraph counts and flags with the stored v2 conversions, then listen to the
lowest-overlap case.

## 11. Decisions for the user

- **D1 Default model** when `ARTMIND_ASR_MODEL` is unset:
  - (a) hex's selected model (on this machine `whisper_large_v3_turbo`, already
    downloaded). Recommended: no surprise download, and it matches what brain01-v2 used
    (`turbo`).
  - (b) the hex counterpart of `large`, which keeps today's documented default but
    downloads a second model.
- **D2 Re-transcription**:
  - (a) no command; delete the stored markdown to redo one. Recommended for now.
  - (b) build `ingest sync --reconvert` as a follow-up.
- **D3 Platforms without hex** (Intel Mac; Linux and Windows untested): accept that audio
  ingestion needs hex there. Recommended, given "remove native processing". The
  alternative is to keep docling Whisper as a fallback, which keeps the ~390 MB.
- **D4 Splitting**: accept artmind cutting the audio at silences with ffmpeg (§3.1 a) so
  that timestamps stay. Recommended. The only alternative that keeps the body unchanged
  needs the running Hex app (`/streams`) or writes into Hex's meetings store.
