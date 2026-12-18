# Images in notes and html pages: design

Date: 2026-12-18. Status: design approved section by section, spec under review.
Follows item 5 of `2026-12-17-image-conversion-study.md`.

## Problem

Images reach the image model from three paths today: a standalone image is converted to its own
description (`ingest._convert_image_direct`), and docling's exported pictures in pdf, pptx and
docx bodies are described (`ingest._describe_images`, writing `<image>_desc.md`). Two places
describe nothing:

- an image embedded in a vault markdown note (`![[diagram.png]]`, `![alt](img/diagram.png)`):
  the note is indexed with the embed as written, so the picture's content is invisible to search
  and extraction;
- an `<img>` in an html page: it becomes its alt text and `<!-- image -->`
  (`html_convert`, `fetch_images` off).

The obvious fix risks describing one picture twice: an image in the vault may be ingested as its
own document *and* embedded in one or more notes. The design gives every image content one
description, shared by every place it appears.

## Decisions (user, 2026-12-18)

1. A note's embedded image that is not ingested on its own: its description goes **into the
   note's indexed text**.
2. An image that is also ingested as its own document: the note **also carries the description,
   reused**, never a second call.
3. html: **local files inside the vault and `data:` URIs** are described. Remote images are never
   fetched (known gap, kept).
4. **On by default**, with a schema switch to turn it off per domain.

Approach A (one content-addressed description cache that every image path goes through) was
chosen over per-path caches and over describing note images only when they are not separately
ingested.

## 1. Architecture

### `artmind/image_descriptions.py` (new)

The one owner of image descriptions.

- Cache at `<data dir>/image_descriptions/<sha256 of the image bytes>.json`:
  `{description, model, prompt_version, described_at}`.
- `describe(image_path, model) -> str | None`: hash the bytes; return the cached description when
  `model` and `prompt_version` match; otherwise call the existing `ingest._describe_image` (moved
  here or wrapped; prompts and retries unchanged), store the answer, return it. A failed call
  stores nothing and returns `None`.
- `IMAGE_PROMPT_VERSION` (int, starts at 1): bumped when `_DESCRIBE_PROMPTS` change; a bump
  invalidates every cached entry.
- Every image path calls it: `_convert_image_direct`, `_describe_images` (docling exports), note
  embeds, html images. `<image>_desc.md` files stay as they are, filled from the cache, so
  existing readers of them do not change.

### `artmind/note_images.py` (new, pure)

No I/O beyond `Path.exists`/reads passed in; no LLM.

- `find_embeds(body) -> list[Embed]`: Obsidian `![[x.png]]`, `![[x.png|300]]`,
  `![[sub/x.png]]`, and markdown `![alt](x.png)` / `![alt](x%20y.png)`. Suffixes are
  `ingest.STANDALONE_IMAGE_SUFFIXES` only (png jpg jpeg gif webp). Skipped: `http(s):` links,
  `.svg`, `.pdf`, audio and any other embed.
- `resolve(embed, note_path, vault_root) -> Path | None`: the path relative to the note, then
  relative to the vault root, then a vault-wide basename **only when it is unique**. A path that
  resolves outside the vault, a missing file, or an ambiguous basename gives `None`. Images under
  `_Inbox/` resolve like any other.
- `indexed_body(body, resolved, describe) -> str`: each resolved embed is replaced by

  ```
  > [!image] diagram.png
  > <description lines>
  ```

  placed where the embed was. The same image embedded twice is described once (one `describe`
  call per sha). Idempotent; a body with no resolvable embed is returned byte-identical.

### html

`html_convert` exports, to `<key>_artifacts/`, each `<img src>` that is a local file inside the
vault (resolved against the page's folder) and each `data:` URI. These are described through the
existing `_describe_images` path, so through the cache. A remote `src` is never fetched and keeps
its alt text and `<!-- image -->`.

### Note ingest

`plan_vault_native` computes `indexed_body` and `images` (sorted list of image sha256s) and adds
both to `NotePlan`. `decide_version` hashes the body plus the sorted image shas. Chunking,
summaries and extraction read `indexed_body`. **The vault `.md` is never written.**

## 2. Data flow and edge cases

- A note with no resolvable image hashes exactly as today (plain body), so no existing note
  re-versions when this ships.
- The dry run (`ingest sync --dryRun`) counts uncached images in `effect.llm.calls`, change kind
  `image_description`; cached ones cost nothing. No call is made.

| Case | Result |
|---|---|
| Image edited (same name) | new sha, note gets a new version |
| Image deleted | embed stays as written, note gets a new version |
| Same image embedded twice in one note | one call |
| Image shared by several notes, or also its own document | one call in total (cache) |
| svg, pdf, audio, remote embeds | untouched |
| Oversized image | `llm_providers._fit_image`, as today |
| Image under `_Inbox/` | resolves |
| `describe_note_images: false` | no splice, plain hash |

Rollout: notes with resolvable embeds re-version and re-extract on the next sync (4 notes in
brain01-v2, 0 in my_writings-v2 at the time of writing). html pages pick up images with
`--reextract`.

## 3. Errors, privacy and settings

- **A note image fails**: its embed stays as written; staging records `images_failed: [sha, ...]`.
  The next sync treats that note as `content` and retries only the missing images (cached ones
  cost nothing). The note is not failed.
- **A standalone image fails**: the file still fails (unchanged; its body *is* the description).
- **An html image fails**: it keeps its placeholder.
- **No `ARTMIND_IMAGE_MODEL`**: embeds stay as written, one warning per run.
- **Schema switch**: `describe_note_images: true|false` (default true), read only through
  `schema_validate.describe_note_images`; `domains validate` errors on a non-boolean; a dotted
  child does not inherit it. It governs notes and html.
- **Privacy**: image bytes go to the configured image model (as for every image path today). The
  cache holds descriptions of private content: it lives under the data dir, is gitignored, and
  `vault doctor` checks it is not tracked.
- **Reporting**: `ingest sync` JSON gains an `images` block
  `{embeds, described, cached, failed, unresolved}`, counts only, never names or text.

## 4. Testing

All hermetic: no provider, no Neo4j, synthetic PNGs made with PIL.

- `test_image_descriptions.py`: the same bytes under two names make one call; a model or
  `IMAGE_PROMPT_VERSION` change makes a new call; a failure stores nothing; cache files land under
  the data dir.
- `test_note_images.py`: every embed form found; remote, `.svg`, `![[x.pdf]]` and `../` outside
  the vault not described; resolution order (relative, vault root, unique basename); an ambiguous
  basename unresolved; splicing idempotent; a note with no embeds byte-identical.
- Note ingest: a note with no images keeps its previous `content_sha256`; a changed image with the
  same text gives a new version; `chunks.json` holds the description while the vault `.md` is
  byte-identical; a failure records `images_failed` and the next sync retries only that image;
  `describe_note_images: false` gives no splice and the plain hash; an image in two notes and as
  its own document makes one call in total.
- html: local `src` and `data:` URI exported and described; remote `src` never fetched (assert no
  socket/HTTP call) and its placeholder kept; a `src` resolving outside the vault refused.
- Dry run (`test_dry_run_ingest_sync.py`): uncached images counted in `effect.llm.calls`, cached
  ones not, no call made.
- Contract: `domains validate` rejects a non-boolean `describe_note_images`; the `images` block in
  `ingest sync` JSON; plugin fixtures regenerated.
- Manual check: `ingest sync --dryRun` then a real sync of brain01-v2's notes with embeds,
  reported as counts only.

## Out of scope

- Fetching remote images (known gap).
- Writing descriptions back into vault notes.
- `.svg` and images inside embedded pdfs (`![[x.pdf]]`).
