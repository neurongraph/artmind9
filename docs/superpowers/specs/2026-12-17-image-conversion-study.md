# Images and document conversion: study and design (2026-12-17)

Status: items 1, 2, 3, 4, 6 and 7 built (2026-12-18, uncommitted). Item 5 needs its own design: see "Item 5: images in notes and html" and "Known gaps" at the end.

## Why

Moving a v1 vault to v2 ingested 11 standalone `.png` diagrams. Each one took about 11.5 minutes.
The image model was not the slow part. All measurements below come from synthetic files in
`/tmp` (diagram, docx, pptx, html, a born-digital pdf and a scanned pdf), docling 2.156.0, on
the dev Mac.

## Where the time goes (one standalone png)

| Step | Time | Cause |
|---|---|---|
| docling CLI conversion | ~605 s | docling revalidates `docling-layout-heron@main` against huggingface.co on every run. On this network the request hangs about 600 s, then uses the cached snapshot. With `HF_HUB_OFFLINE=1` the same conversion takes **5 s**. |
| image description | ~80 s | The first HTTPS connect of each process tries the endpoint's IPv6 address. The machine has an IPv6 default route, but IPv6 connects never complete, so it falls back to IPv4 after about 75 s (curl: IPv4 connect 0.02 s, IPv6 fails after 75 s). With IPv4 forced, a fresh image takes **1.0–1.2 s**. |
| summary call | ~80 s | The same IPv6 stall: a new process again. |

Both stalls come from the network, not the code. But the code has no defence against either:
- Nothing loads docling's models offline. Only Whisper does, in `audio_convert._cached_model_path`.
- Nothing prefers IPv4.

The same 600 s stall hits **every pdf, standalone image and pptx conversion** that goes through
the CLI on this network. Each run fetches heron; pptx does not load heron, but the CLI process
still starts. A vault with 30 pdfs pays about 5 hours.

## What each format does today

| Format | Converter | Models | OCR | Embedded images |
|---|---|---|---|---|
| `.md` note | none | none | no | **not described**: `![[x.png]]` and `![](x.png)` stay as literal text |
| `.docx` | docling Python API, in-process (`docx_convert`, `DocumentConverter(allowed_formats=[DOCX])`) | none: a parser | no | exported, described by the image LLM, put in place of the link |
| `.doc` | **not supported** (not in `SUPPORTED_SUFFIXES`) | – | – | – |
| `.pptx` | docling CLI subprocess | none: a parser (the CLI still starts a process) | no | exported, described, put in place |
| `.pdf` | docling CLI subprocess, CLI defaults | heron layout, TableFormer (accurate), RapidOCR (onnx) | **on** (default mode: bitmap regions) | layout-model crops exported at 2x, described, put in place; **plus one whole-page render per page** (see below) |
| `.html` | docling Python API, in-process | none | no | **not described**: `<img>` becomes its alt text plus `<!-- image -->`; nothing is fetched or exported |
| `.png .jpg .jpeg .gif` standalone | docling CLI subprocess: docling treats the image as a one-page scanned pdf | heron, TableFormer, RapidOCR | **on, whole image** | see the next section |

### The standalone-image path is wrong, not just slow

The body that reaches the graph is **docling's OCR text**, plus a description of a crop only when
the layout model finds a picture region:

1. docling OCRs the image and the layout model draws regions. A boxed diagram is mostly read as
   text, so its labels come back as broken OCR text (`STEPONE INGEST`).
2. Because the command passes `--to json`, the CLI also writes `page_000001.png`, a render of the
   whole page.
3. `_describe_images` describes **every** png in the artifacts folder, the page render included.
4. `_replace_image_ref` swaps a description in only where the body links to that file. The body
   never links the page render, so **that description is made, saved as `_desc.md`, and thrown
   away**.

In the v2 ingest, 9 of the 11 diagrams had only a page render (no picture region). For those 9,
the image LLM's full description never reached the body; the body is OCR text alone. In one
measured case the description had 63 distinct content words, of which 40 also appear in the OCR
body, and not one of its sentences is in the body.

### Page renders cost image calls on every pdf

The same `--to json` effect applies to pdfs. docling writes one `page_NNNNNN.png` per page, and
each one is described and then discarded:
- the 18-page pdf made 18 discarded page calls on top of 15 figure calls;
- the 30-page pdf made 30 discarded calls on top of 45.

Neither `--to md` alone, nor `--to json` with `placeholder` export, writes them. `page_repair`
renders its own pages with pypdfium2, so nothing needs the CLI's page renders.

### Is this new?

- **Standalone images through docling:** no. That has been the path since the initial commit
  (54373e6b, 2026-05-03). There has never been a direct image → LLM path in ingest. index-lite
  has one (`index_lite/convert.py`, `kind == "image"`).
- **The wasted page-render calls:** new on 2026-10-31. `fabf5d70` added `--to json` for the
  renderer, and docling writes page renders whenever JSON is exported in referenced mode.
- **The 600 s stall:** from the network, not a commit. heron is the layout default in the docling
  versions installed since 2026-10-31 (2.145, then 2.156). docling always checks the hub, and
  this network now makes that check hang.
- **8658b827 (2026-12-13, onnxruntime for RapidOCR):** fixed a different hang, a modelscope
  `.pth` download. It is in `pyproject.toml` and `uv.lock`, but **`onnxruntime` is missing from
  the installed `artmind9` tool venv**. The docling subprocess runs with `uv run` in the checkout
  venv, which has it, so the CLI is not affected today. Any in-process pdf conversion would be.
  `just dev-install` needs to run again.

## What each format needs

- **docx, pptx, html, md:** no ML model. docling's docx, pptx and html backends are parsers. Only
  pdf and image inputs load the layout, table and OCR models.
- **pdf:** the layout model is needed for reading order, headings and figure regions, and
  TableFormer for table structure. OCR is needed only for **scanned pages**. On a born-digital pdf,
  OCR on and off give the same text (measured). On a scanned page, OCR off gives empty text.
- **images, anywhere:** the image LLM. OCR text of a diagram is worse than the LLM's description,
  which already transcribes the labels.

## Proposed design

1. **Standalone images go straight to the image LLM.** `.png .jpg .jpeg .gif` (and `.webp`) skip
   docling. The body is the image's description from `_describe_image`: one call, about 1 s, with
   the same `_desc.md` reuse on re-conversion. `conversion.json` records `converter: image-llm`.
   With no `ARTMIND_IMAGE_MODEL`, or a failed call, the file fails like any other failed
   conversion; there is no silent OCR fallback.
2. **No page renders from the CLI.** Either `_describe_images` skips `page_*.png`, or the
   renderer's JSON is exported so that page images are not generated. The first is a one-line
   filter and safe; the second needs a check that `render_body` keeps its picture links. Do the
   filter now.
3. **docling's models load from the local cache once they are there.** Run the CLI with
   `HF_HUB_OFFLINE=1` when the heron and TableFormer snapshots are already cached. When they are
   missing, run online once, so a fresh machine still downloads them. Do the same in the
   in-process converters. This is the docling counterpart of `audio_convert._cached_model_path`.
   `vault doctor` reports the cached snapshots.
4. **pdf OCR only where a page has no text.** Keep the default `--ocr` mode, which OCRs bitmap
   regions only. A born-digital page with a text layer is not OCR'd anyway, and the figures inside
   it are described by the LLM. No change is needed beyond 1–3. A wholly scanned pdf keeps OCR;
   `page_repair` (opt-in) is the LLM route for pages OCR reads badly.
5. **Images inside markdown notes and html are described too.** Phase 2, a separate change: it
   changes what a note's body is in the graph, and a note's body is the user's text.
   - For a vault note's `![[x.png]]` / `![](x.png)` that resolves to a file in the vault,
     describe it into a derived block of the staged body, never the vault file.
   - For html, resolve local `<img src>` relative to the file only (never fetch remote URLs) and
     describe it.
   - Both need their own decision about re-extraction cost.
6. **IPv4 preference for the LLM clients.** It is in the network, but it costs about 75 s per
   process here, for every provider call. Either fix the network (`networksetup -setv6off Wi-Fi`,
   or a working IPv6 route), or add an opt-in `ARTMIND_PREFER_IPV4=1` that resolves the provider
   host to IPv4 only. The env switch is cheap and keeps the default unchanged.
7. **`.doc`:** out of scope. It is not supported today. Converting it would need LibreOffice
   (`soffice --convert-to docx`), which `vault doctor` already checks for EMF/WMF.

## Tests to add

- A standalone png makes **no** docling call (assert `run_command` is not called) and **one**
  `describe_image` call, and its body is the description.
- `_describe_images` is never passed a `page_*.png`.
- The docling command or env carries `HF_HUB_OFFLINE=1` when the snapshots are cached, and not
  when they are missing.
- One slow test (`slow_docling`) of a synthetic image and a synthetic pdf, end to end.

## Re-running what was already ingested

Bodies built under the old image path keep OCR text. After the change:
- `ingest sync <folder> --reextract` rebuilds them, for every standalone image.
- For pdfs, the discarded page descriptions only cost calls; the bodies are right, so there is
  nothing to redo.

## Built (2026-12-18)

| Item | Where | Notes |
|---|---|---|
| 1. standalone image → image model | `ingest._convert_image_direct`, `STANDALONE_IMAGE_SUFFIXES` (adds `.webp`) | The image is copied into the document's artifacts folder as `image.<ext>`, so its description is stored as `image.<ext>_desc.md` and reused on a re-conversion. A changed image drops the stored description. `conversion.converter: image-model`. `--reextract` converts an image again when its stored conversion was not by the image model (`_stored_converter`), so bodies made by docling's OCR are replaced. |
| 2. no page renders described | `ingest._describable_artifacts` (`page_<n>_<hash>.<ext>` skipped) | Cuts one image call per pdf page. |
| 3. docling models offline once cached | `artmind/docling_models.py`, `offline_env()`; the CLI run gets `HF_HUB_OFFLINE=1`; `conversion.models_offline` | Repos and revisions read from docling's own options. A docling whose model names cannot be read stays online. `ARTMIND_DOCLING_OFFLINE=auto\|on\|off`. `vault doctor` row `docling models (pdf)`. |
| 4. pdf OCR unchanged | test pins that `_docling_command` keeps OCR | A born-digital page is unaffected (measured), and a scanned page needs it. |
| 6. IPv4 preference | `artmind/net_prefs.py`, applied by `paths` after the config loads | `ARTMIND_PREFER_IPV4=1\|<host,host>`: IPv4 addresses first, IPv6 kept. Off by default. |
| 7. `.doc` | `ingest._convert_doc_via_libreoffice` | `soffice --headless --convert-to docx` in a scratch folder with its own profile, then the `.docx` path (images described, comments, tables). No LibreOffice: the file fails, naming `brew install --cask libreoffice`. |

Verified on synthetic files:
- **standalone png:** no docling run, one description;
- **born-digital and scanned pdf:** docling with `HF_HUB_OFFLINE=1` in 4–7 s (was ~605 s);
- **`.doc` with a picture:** LibreOffice then the docx path in 4 s, picture described in place;
- **IPv4 preference:** the first image call went from 77 s to 1–2 s. On 2026-12-18 the network's IPv6 also answered (0.02 s), so this one is not a clean before-and-after.

## Item 5: images in notes and html (design, not built)

The problem: an image can reach the graph twice.
- A vault note embeds `![[diagram.png]]`, and `diagram.png` sits in a mapped folder, so it is
  also ingested as a document of its own (path 2, now described by the image model).
- If the note's embed were described too, the same picture would be one description in the
  note's body and a second, separate document: two image calls, and a duplicate the graph and
  retrieval would count twice.

The other formats avoid this because docling *exports* their embedded images into the
document's own artifacts folder. The picture exists only as part of that document, and its
description is put in place of the link.

A design has to choose, per embedded image, one owner:
- **A. The image is its own document when it is ingested as one.** The note keeps a link, and
  its derived body gets a short reference ("see image: diagram.png", resolving to that
  document), not a second description. An embedded image that is not itself ingested (outside
  the mappings, under `_Inbox`, an attachments folder) is described into the note's derived
  body, as pptx/docx images are.
- **B. The note owns its images.** Embedded images are described into the note's body, and a
  standalone image that some note embeds is skipped as a document. The skip needs a vault-wide
  "embedded by" index, and a change to which notes embed an image can retire or revive it.
- **Shared cost control either way:** one description per image *content* (sha256), cached
  vault-wide, so even a picture embedded in two notes, or both embedded and ingested, makes one
  call. Today `_desc.md` is per document; this would be a content-addressed cache like
  `logs/vocabulary-cache/`.

A vault note's body is the user's text and is never rewritten: a description goes into the
*staged* body only, as preprocess does. A change to the image (new sha) re-describes it, and
the notes embedding it need a new version, which needs a rule.

For html: describe only an `<img src>` that resolves to a local file next to the page (or a
`data:` URI). Never fetch a remote URL.

## Known gaps

- ~~**Images embedded in markdown notes are not described.**~~ Built 2026-12-18 (spec
  `2026-12-18-note-and-html-images-design.md`).
- ~~**Images in html are not described.**~~ Built 2026-12-18 (spec
  `2026-12-18-note-and-html-images-design.md`): local images at or below the page's folder and
  `data:` images are described; remote ones are not fetched (see below).
- **Remote images are never fetched or described:** an `<img src="https://…">` in html, a
  remote image link in a note, an image a docx links to by URL. Ingesting a local file makes no
  network request for its content (html_convert, `fetch_images` off). This is deliberate:
  fetching would send requests to arbitrary hosts and make ingestion depend on them. A future
  opt-in would need an allow-list.
- **`.ppt` and `.xls` (legacy PowerPoint and Excel) are not ingested.** The `.doc` route could
  take them (LibreOffice to `.pptx` / `.xlsx`) when needed.
- **Bodies already built from docling's OCR of a standalone image keep it** until the image's
  folder runs `ingest sync <folder> --reextract`.
