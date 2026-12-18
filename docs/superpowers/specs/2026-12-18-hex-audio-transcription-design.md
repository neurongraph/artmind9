# Audio transcription through the hex CLI — design

Status: design, revised after review (2026-12-18). Nothing is built yet.

## Goal

Replace artmind's in-process audio transcription (docling's ASR pipeline: Whisper,
MLX on Apple Silicon) with the external `hex` CLI
(<https://github.com/anomalyco/hex/blob/dev/docs/cli.md>).

The requirement is **no change in how a transcript is triggered and how its result
reaches the vault**. Everything below stays the same:

- The same suffixes are ingested.
- The same `ingest sync` / `async` / worker paths run.
- The output is the same markdown document under `.artmind`.
- The same preprocess binding and path-3 note output apply.
- The same `--reextract` rules apply.
- The audio never leaves the machine.

The transcript itself **does change**, by decision of the user (2026-12-18). It becomes
**plain text, with no timestamps and no speaker labels**. The `[HH:MM:SS]` stamps got in
the way of preprocessing, and hex gives plain text natively. That removes artmind's
transcript layout code instead of rebuilding it on top of hex.

## 1. What exists today

`artmind/audio_convert.py`, called from `ingest._convert_audio_in_process` inside
`_convert_binary_via_docling` (`suffix in AUDIO_SUFFIXES`).

| # | Behaviour | Fate |
|---|---|---|
| T1 | `.wav .mp3 .m4a .aac .ogg .flac` (`AUDIO_SUFFIXES`) are ingested as binaries, routed to `_convert_audio_in_process`. `schema_validate.domain_preprocess_binding` (`audio` group) and `preprocess.model` (`applies_to: [audio]`) read the set; `index_lite` keeps its own copy (audio is never transcribed for an index). | **Kept** |
| T2 | The transcript is written to `_markdown_path(key)`, registered and versioned like any converted binary; `raw.md`, preprocess and path-3 note output follow from that. | **Kept** |
| T3 | `--reextract` of an unchanged recording chunks the stored markdown (`_reextract_converted_binary`): never re-transcribed, version unchanged, stored `conversion` record carried. Re-transcribed only when the source changed, the markdown is missing, or the stored body is not the one last extracted. | **Kept** |
| T4 | A failed transcription fails the file (`Docling conversion failed`, detail in the log). | **Kept**, with a clearer error (§4) |
| T5 | `conversion.json` `conversion`: `asr_version`, `asr_model`, `asr_language` (`auto` when unset), `flagged`, `page_check: skipped`, `why: audio has no pages`, plus `segments`, `repeats_dropped`, `duration_s`. | **Kept**, apart from the three segment-derived keys (§3) |
| T6 | `ARTMIND_ASR_MODEL` (`tiny…turbo`, default `large`), `ARTMIND_ASR_LANGUAGE` (unset = detect). | **Kept**, mapped to hex (§5) |
| T7 | On-device: audio never leaves the machine; the transcript goes to the extraction provider. | **Kept** |
| E1 | docling `AsrPipeline` in-process, MLX on Apple Silicon, per-(model, language) converter cache. | **Removed**, now hex |
| E2 | `condition_on_previous_text=False` (repeat-loop fix). | **Removed**, now hex (§6 G2) |
| E3 | `_cached_model_path` (offline loading of a downloaded model). | **Removed**, now hex (§6 G3) |
| L1 | Segments from docling's `TrackSource`; `[HH:MM:SS]` paragraphs (2.5 s pause / 75 s cap); `**speaker:**` labels. | **Removed** (user decision) |
| L2 | Consecutive identical segments collapsed (`repeats_dropped`). | Replaced by a sentence-level check (§3) |
| L3 | `flagged`: no speech, ≥ 20 % repeats, 60 s silent stretch. | No speech and repeats **kept**; the silence flag is **dropped** (no timing) |
| D1 | `vault doctor` row `ffmpeg (audio transcription)`. | **Replaced** by a `hex` row; hex decodes audio itself |
| D2 | `docling[audio]>=2.156.0` core dependency. | **Changed** to `docling` (§7) |

Readers of the timestamp layout, which become simpler or inert:

- `preprocess/llm_step.py`:
  - `split_paragraphs` holds a leading `[HH:MM:SS] ` apart in `per_paragraph` mode. With
    no stamp, `_STAMP_RE` matches nothing and the paragraph body is the whole paragraph.
  - The checks' `_SCAFFOLD_RE` masks the stamps and labels. On plain text it masks
    nothing.
  - Both keep working unchanged on old stamped transcripts.
- `recipe_format.md`: the sentences about stamps get a "(older transcripts only)" note.
  The code is not removed, because already-converted v2 transcripts still carry stamps
  (§8).

No other code reads `segments`, `repeats_dropped` or `duration_s`: `git grep` finds them
only in `audio_convert.py`. `job-status`' `page_check` block counts `conversion.flagged`
for any binary. For audio, that block keeps the same meaning as today.

## 2. What hex offers

Measured with hex 3.9.0 (installed here as `/Applications/Hex.app`; the CLI is linked
into `/opt/homebrew/bin/hex`) and taken from `docs/cli.md` on the `dev` branch.

- `hex transcribe <file> [--model <id>] [--language L] [--json]`.
  - It works with the Hex app stopped (it starts its own `hex service --embedded` and
    stops it on exit) or running (it uses the app's engine).
  - It reads WAV, AIFF, CAF, FLAC, MP3, Ogg, WebM, MP4/M4A/MOV. It decodes in-process
    with no ffmpeg. Raw `.aac` worked when tried.
- With `--json` it replies `{"version":6,"status":"transcript","text":"…"}`. The text is
  plain, punctuated and capitalised. The file is decoded in pieces of at most 30 s and
  the pieces' text is joined with single spaces, so there are no paragraph breaks.
- Errors with `--json`: `{"status":"error","code":…,"message":…}`.
  - `no-speech`: exit 4.
  - `unknown-model`, `model-unavailable` (not downloaded; the message names
    `hex model install <id>`), `invalid-value` (a language the model does not take), and
    `unsupported` (a file it cannot read): exit 1.
  - Exit 2 is a usage error. Exit 130 is Ctrl-C.
  - A model download prompt appears only on a terminal without `--json`. artmind always
    passes `--json` and `stdin=DEVNULL`, so it never prompts.
- Defaults: the model selected in Hex, and the language saved in Hex. `--language auto`
  asks for detection.
  - On this machine the selected model is `whisper_large_v3_turbo` (GGUF Q8_0, 845 MB,
    already downloaded), and every measurement here used it.
  - `hex model list --json` needs the running app (exit 3 otherwise).
- On-device: the first run downloads a model from Hugging Face; after that nothing leaves
  the machine. `transcribe` never pastes, writes History, runs output processing or logs
  the transcript. Hex's own Vocabulary list biases Whisper's spelling of names.
- Platforms: macOS arm64, Windows, Linux. There is no Intel Mac build.
- Install on macOS: `brew install --cask anomalyco/tap/hex`. The cask links the CLI.

### Measured on brain01-v2 (counts only; no transcript text was kept)

The 12 recordings (39–406 s) were each run as one `hex transcribe <file> --json
--language auto` call, with the Hex app stopped:

- **Speed:** 1.2–6.2 s each, about 60× realtime.
- **Agreement:** word counts are within 4 % of the stored Whisper transcripts. The 3-word
  overlap with them is 0.86–0.98, except one 39 s recording at 0.62. Both engines are
  Whisper large-v3-turbo, with different quantisation and decoding. Overlap measures
  agreement, not accuracy, so listen to the 0.62 case before switching over.

## 3. The new conversion

`convert_audio(source, md_file, env)` keeps its name and signature, so `ingest`, the
preprocess stage and the tests that stub it do not change:

1. Resolve the model and language (§5) and the hex binary (§4).
2. Run `hex transcribe <source> --json --language <L|auto> [--model <id>]` with
   `stdin=DEVNULL`, `capture_output` and a timeout (§5).
3. Parse the reply:
   - `transcript`: body = the text, laid out as below.
   - `no-speech`: body = empty, and the flag `no speech recognised`. This is a success,
     as today.
   - Any other error: raise with hex's message (§4).
4. **Layout:** the text is written as one line per sentence group, with paragraphs of up
   to `PARAGRAPH_SENTENCES` (5) sentences separated by blank lines. The split is at `.`,
   `!` or `?` followed by whitespace. There are no stamps and no labels; the words are
   hex's, byte for byte.
   - Reason: hex gives one unbroken line. Blank-line paragraphs give the chunker and the
     preprocess `per_paragraph` mode natural break points.
   - Decision **D1**: paragraphs of N sentences, or hex's single line as is.
5. **Repeat check:** split into sentences as in step 4 and collapse consecutive identical
   sentences (`_norm` equal), counting them. When the dropped share is ≥ 20 %, add the
   flag `N of M sentences were repeats (possible hallucination loop)`.
   - This keeps today's protection against Whisper's repetition loop, which hex's 30 s
     pieces can still show inside a piece.
6. Write the body; log a warning for each flag.
7. Return the record:
   - `asr_version: 3`, `asr_engine: "hex"`, `hex_version` (from `hex --version`, cached
     per process);
   - `asr_model` (the id passed, or `"hex default"` when none), `asr_language`
     (`auto` when unset);
   - `sentences`, `repeats_dropped`, `flagged`.

   `ingest` adds `page_check: skipped` and `why`, as now.

Removed from `audio_convert.py`: `Segment`, `segments_of`, `render_transcript`,
`_stamp`, `PAUSE_S`, `MAX_PARAGRAPH_S`, `LONG_GAP_S`, `asr_options`, `_converter(s)`,
`_apple_silicon`, `_cached_model_path`, and every docling import. What remains is
stdlib-only: `AUDIO_SUFFIXES`, `is_audio`, `convert_audio`, `asr_settings`,
`hex_binary`, `hex_version`, `run_hex` (the subprocess seam), `split_sentences`,
`collapse_repeats`, `layout`, `quality_flags`.

## 4. Detection and errors

- `hex_binary()` returns `ARTMIND_HEX_BIN` if set, else `shutil.which("hex")`, else
  `/Applications/Hex.app/Contents/MacOS/hex` when that file exists, else None.
- If hex is missing, the file fails with `audio transcription needs the hex CLI: brew
  install --cask anomalyco/tap/hex (or set ARTMIND_HEX_BIN)`.
- Error mapping, all as file failures that carry hex's `message`:

  | hex code | Failure text adds |
  |---|---|
  | `model-unavailable` | hex's own fix (`hex model install <id>`); artmind never downloads |
  | `unknown-model` | the name `ARTMIND_ASR_MODEL` |
  | `invalid-value` | the name `ARTMIND_ASR_LANGUAGE` |
  | `unsupported`, any other non-zero exit, JSON that does not parse, a timeout | hex's message as it is |
  | a reply `version` other than 6 | "upgrade hex" |

  Today a failed transcription is logged and the file result says `Docling conversion
  failed`. `_convert_audio_in_process` already returns the exception text as stderr.
  The new design also puts it in the file result (`error: "Audio transcription failed:
  <reason>"`), so the plugin and `job-status` show the fix. This is the one visible
  change to ingest output.
- `vault doctor` gets the row `hex (audio transcription)`:
  - OK: `found: <path> (hex <version>)`.
  - WARN when hex is missing, with the brew fix. It is a warning, as the ffmpeg row is,
    because only audio needs hex.
- The `ffmpeg (audio transcription)` row is removed. Nothing else in artmind runs ffmpeg
  (`git grep` confirms).
- `ingest sync --dryRun` adds one warning when the plan includes audio and hex is
  missing.

## 5. Configuration and back-compatibility

| Setting | With hex |
|---|---|
| `ARTMIND_ASR_MODEL` | Unset → no `--model`, so hex uses its selected model (**D2**). A hex id (contains `_`, such as `whisper_large_v3_turbo`) is passed through. A legacy name (`tiny base small medium large turbo`) is mapped through a small table to hex ids. `turbo` → `whisper_large_v3_turbo` is confirmed. The rest are filled in from `hex model list --json` during the build; a legacy name without a hex counterpart fails the file naming the choices. |
| `ARTMIND_ASR_LANGUAGE` | Unchanged meaning. Unset → `--language auto`, never hex's saved language, so detection stays the default as today. |
| `ARTMIND_HEX_BIN` (new) | Path to `hex` when it is not on `PATH`. |
| `ARTMIND_ASR_TIMEOUT_S` (new) | Whole-call timeout, default `max(300, 2 × duration)`. The duration is unknown without decoding, so in practice the default is 1800 s (hex's own long-wait cap is 31 min), overridable. |

`asr_settings` no longer imports docling to validate. `env.example` and
`docs/INSTALL.md` describe the hex settings and say that Hex's Vocabulary applies.

## 6. Gaps and recommendations

| Gap | Recommendation |
|---|---|
| G1 No silence flag (the 60 s gap rule needs timings) | Drop it. It was a hint about long silences in a recording, not a failure, and it never fired on brain01-v2. hex already skips silent pieces. |
| G2 The repeat-loop fix (E2) is now hex's decoding, not artmind's setting | Keep the sentence-level repeat flag (§3.5) so a loop is still recorded. The slow test (§9) checks a normal recording passes clean. |
| G3 Offline loading (E3): does hex hang on an unreachable network with the model cached? | Test it during the build with the network off. The timeout (§5) bounds it either way. |
| G4 Platforms: no Intel-Mac hex; Linux and Windows untested here | **D3**: audio needs hex; the error names it. |
| G5 Text differs from the old engine (overlap 0.86–0.98, one 0.62) | Old recordings are not re-transcribed (§8); listen to the low case before cutover. |

## 7. Dependency and install size

- `pyproject.toml`: `docling[audio]>=2.156.0` → `docling>=2.156.0`. docling stays core for
  pdf, pptx, docx and html. torch stays, because docling's layout models need it.
- On Apple Silicon this drops (measured in the installed tool env): `mlx` (244 MB),
  `numba` + `llvmlite` (139 MB), `mlx-whisper`, `openai-whisper`, `tiktoken`. That is
  about **390 MB** less. Elsewhere `whisper-s2t-reborn` goes too.
- The old Whisper weights in the Hugging Face cache are no longer read. The docs say they
  can be removed; artmind does not delete them.
- hex is an app the user installs (117 MB plus its models), not a Python dependency.
- `uv lock` regenerates the lock file.
- `test_core_install`: "docling is core without the audio extra", plus a check that no
  `mlx-whisper` / `openai-whisper` package is in core.

## 8. `ASR_VERSION` 3 and existing recordings

- Nothing decides whether to convert from `asr_version`. `--reextract` of an unchanged
  recording reuses the stored body and record (T3). So **no existing recording is
  re-transcribed**, and its stamped v2 transcript stays as it is. A test pins this: a
  stored v2 recording plus `--reextract` → no hex call, the record is unchanged.
- New, changed or never-converted recordings get hex's plain transcript.
- **D4 Existing stamped transcripts.** You found the stamps a problem in preprocessing,
  so you may want the old ones plain too. Options:
  - (a) Leave them. preprocess still copes with stamps.
  - (b) A one-off, no-hex, no-LLM rewrite. It strips `^\[\d\d:\d\d:\d\d\] ` and
    `**name:** ` from the stored body and `raw.md` (bumping the version, since the body
    changed). It would be a tier-1 `ingest restamp-audio --dryRun`-style command, or a
    script run once per vault.
  - (c) Re-transcribe them with hex. There is no command for this today. The way to do it
    is to delete each recording's stored markdown and sync. It costs about 3 s per
    recording.

  Recommendation: (c) for brain01-v2 (12 recordings, under a minute). It gives one engine
  and one layout everywhere, with no new command. Do it as an explicit step after
  cutover, not automatically.

## 9. Test strategy

Hermetic tests run in `just dev-test`, with no hex, no ffmpeg and no audio file. A
stubbed `run_hex` returns canned `(returncode, stdout, stderr)`:

- The reply maps to the body:
  - paragraphs of N sentences with no stamps;
  - hex's words unchanged;
  - `no-speech` gives an empty body and the flag.
- Repeats:
  - consecutive identical sentences are collapsed and counted;
  - the flag appears at ≥ 20 % and not below.
- Every error code maps to its failure text. A timeout, JSON that does not parse and an
  unknown `version` each fail the file.
- Arguments: **assert on the argv sent**:
  - `--language auto` when the language is unset;
  - no `--model` when the model is unset;
  - a legacy name mapped;
  - a hex id passed through;
  - `stdin` is DEVNULL.
- `hex_binary()` resolution order, the missing-hex failure, and the doctor rows (found /
  missing / `--version` failing).
- Ingest:
  - routing is unchanged (existing test, adapted);
  - the failure reason reaches the file result;
  - `--reextract` of a stored v2 recording makes no `run_hex` call.
- preprocess `per_paragraph` and the checks on a plain transcript: there is no stamp and
  the text round-trips byte for byte. Stamped inputs keep passing (old transcripts).
- `test_core_install` as in §7.

A slow, opt-in test uses the marker `slow_hex` (excluded by default, like
`slow_docling`) and the recipe `just dev-test-hex`. It skips unless `hex` and macOS `say`
exist. It generates speech from **invented** sentences with `say` into `tmp_path`, runs
the real `convert_audio`, and asserts:

- the invented words come back, as a plain body with no stamps;
- the record is right;
- a silent file gives `no speech recognised`.

**No recording is committed**; audio exists only in `tmp_path`.

## 10. Decisions for the user

- **D1 Layout of hex's text.** Recommended: blank-line paragraphs of 5 sentences, so
  chunking and `per_paragraph` have break points. The alternative is hex's single line as
  it is.
- **D2 Default model** when `ARTMIND_ASR_MODEL` is unset. Recommended: hex's selected
  model (on this machine `whisper_large_v3_turbo`, already downloaded, the same family
  brain01-v2 used). The alternative is the hex counterpart of `large`, which means a
  second download.
- **D3 Machines without hex** (Intel Mac; Linux and Windows untested). Recommended:
  audio needs hex, with the error naming it. The alternative is to keep docling Whisper
  as a fallback, which keeps the ~390 MB.
- **D4 Existing stamped transcripts.** Recommended: re-transcribe brain01-v2's 12
  recordings with hex once, after cutover. The alternatives are to leave them, or to
  strip the stamps with a one-off command.
