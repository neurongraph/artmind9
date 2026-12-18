# Plan: audio transcription through the hex CLI

Spec: `docs/superpowers/specs/2026-12-18-hex-audio-transcription-design.md`, approved
2026-12-18 with the recommended answers to D1–D4:

- **D1** paragraphs of 5 sentences;
- **D2** hex's selected model by default;
- **D3** hex only;
- **D4** re-transcribe brain01-v2's recordings once, after cutover. This is the user's
  step, not part of this branch.

Each task is test-first: write the failing test, make it pass, then run the touched test
files.

## Tasks

1. **`artmind/audio_convert.py` rewrite** (`test/test_audio_convert.py` replaced).
   - Keep: `AUDIO_SUFFIXES`, `is_audio`, `convert_audio(source, md_file, env)`.
   - Add the seams and helpers:
     - `run_hex(argv, timeout)`, the only place that runs a subprocess;
     - `hex_binary(env)`: `ARTMIND_HEX_BIN` → `which("hex")` → the macOS app path;
     - `hex_version(binary)`, cached;
     - `asr_settings(env)` → `(model | None, language | None)`, with the legacy map
       `turbo` → `whisper_large_v3_turbo`;
     - `split_sentences`, `collapse_repeats`, `layout(sentences, 5)`, `quality_flags`.
   - Error mapping as in spec §4. Each failure raises `TranscriptionError(message)`.
   - Record as in spec §3.7.
   - Tests assert on the argv sent and on the body, record and error text.
2. **Ingest.** `_convert_audio_in_process` puts the failure reason into the result.
   `_convert_binary_via_docling` returns `{"status": "failed", "error": "Audio
   transcription failed: <reason>"}` for audio. Adapt the two tests in
   `test/test_ingest_conversion.py`.
3. **`vault doctor`.** Replace `check_ffmpeg` with `check_hex` (WARN when missing, fix
   `brew install --cask anomalyco/tap/hex`). Adapt `test/test_vault_doctor.py`.
4. **`ingest sync --dryRun`.** Add one warning when planned (new or changed) audio files
   exist and no hex binary is found. Add a test.
5. **Dependency.** `pyproject.toml`: `docling[audio]` → `docling`; run `uv lock`. Adapt
   `test/test_core_install.py`.
6. **Docs.** Update the CLAUDE.md row, `docs/INSTALL.md`, `artmind/env.example`, the
   `docling_models.py` docstring, the skills' "Whisper transcript" wording, and the note
   in `recipe_format.md` that stamps appear in older transcripts only.
7. **Slow test.** `test/test_audio_hex_slow.py`, marker `slow_hex`, excluded by default
   (`addopts`), recipe `just dev-test-hex`. It uses invented speech from `say` in
   `tmp_path`.
8. **Verify.** Run `just dev-test` and `just dev-test-hex`. Then run one real
   `convert_audio` on a brain01-v2 recording into a scratch file outside the repo,
   recording counts only. Plugin fixtures do not change: no CLI JSON shape changes
   (the doctor row name changes, so check `test_plugin_fixtures`).
