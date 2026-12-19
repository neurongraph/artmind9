# Installing artmind

artmind installs as a global `artmind` command and anchors to whichever **vault**
you are standing in. Two commands take a clean Mac to a ready Obsidian vault:
`scripts/bootstrap.sh` once per machine, then `artmind vault new` once per vault.

## Quick start (macOS)

1. **Install [Homebrew](https://brew.sh).** It also installs Apple's command-line
   tools, which provide `git`.

   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```

2. **Clone artmind.** The repo is public, so this needs no GitHub login.

   ```bash
   git clone https://github.com/neurongraph/artmind9.git ~/projects/artmind9
   ```

3. **Bootstrap the machine** from inside the checkout:

   ```bash
   cd ~/projects/artmind9 && bash scripts/bootstrap.sh
   ```

   Run it with `bash`, whatever your login shell is. It's written for the
   `/bin/bash` that ships with macOS. See [What `bootstrap.sh` does](#what-bootstrapsh-does).

4. **Open a new terminal**, so that `PATH` includes Homebrew and
   `~/.local/bin`. Then edit the machine config, which sets the LLM provider,
   model, API key and embeddings for every vault on this machine:

   ```bash
   $EDITOR ~/.artmind/config.env
   ```

5. **Install Ollama** from [ollama.com](https://ollama.com), which
   `bootstrap.sh` does not do. Embeddings always run on it, whatever the LLM
   provider is. Pull the model named in `config.env`:

   ```bash
   ollama pull nomic-embed-text
   ```

6. **Create a vault:**

   ```bash
   artmind vault new my_vault
   ```

   On a second machine, join the same vault instead (the repo must already
   exist, and the active `gh` account must be able to see it):

   ```bash
   artmind vault new my_vault --join
   ```

   If the repo belongs to a different GitHub account than the one `gh` is
   using, add `--githubOwner <owner>` and see
   [`USER_GUIDE_TWO_LAPTOPS.md`](./USER_GUIDE_TWO_LAPTOPS.md), §2.3 and §2.4,
   for the whole procedure: switching `gh` accounts, and letting Obsidian Git
   push as the right one.

7. **Finish in Obsidian.** Obsidian opens at the end. Choose **Open folder as
   vault**, pick `~/artmind_vaults/my_vault`, and click **Turn on community
   plugins**. Obsidian keeps that consent to itself, so it's the one step
   artmind can't do for you.

### What `bootstrap.sh` does

It's safe to re-run: every step checks first and skips what is already done.

- `brew install uv just gh node colima docker`, plus Obsidian (`brew install
  --cask obsidian`) if it isn't in `/Applications`.
- `gh auth login` if you aren't logged in, and `gh auth setup-git`, so `git
  push` over https uses gh's credentials (the *active* `gh` account's; see the
  two-laptops guide, §2.4, if you use several). It warns if `git config user.name`
  or `user.email` is unset; `vault new`'s first commit needs both.
- `colima start`. colima is the Docker runtime neo4j-manager runs Neo4j in.
- Installs **this checkout** of artmind (`just dev-install`). It clones
  [neo4j-manager](https://github.com/neurongraph/neo4j-manager) next to the
  checkout and installs it (`just install`). Run on its own, outside a
  checkout, the script clones both repos into `$ARTMIND_SRC` (default
  `~/projects`).
- Puts Homebrew (`brew shellenv` in `~/.zprofile`) and `~/.local/bin` (`uv
  tool update-shell`) on your shell's `PATH`. Both changes are skipped if
  they're already there.
- Creates `~/.artmind/config.env` from the shipped defaults, if it doesn't exist.

### What `artmind vault new` does

`NAME` is the vault's folder name, its **private** GitHub repo
`<your gh account>/NAME`, and its neo4j-manager instance name, all at once.
It never changes the name, so the three always match. In order, it:

1. creates the Neo4j instance (`neo4j-manager create NAME --json --wait`) and
   writes its bolt URL and password into the vault's own `.artmind/config.env`;
2. creates `$ARTMIND_VAULTS_DIR/NAME` (`~/artmind_vaults/NAME` by default), runs `git init`, and creates `.obsidian/`;
3. runs the same scaffold as `artmind init`, which installs and enables the
   artmind Obsidian plugin;
4. registers the vault in the machine vault registry, which gives it its own
   `serve` and `admin-ui` ports (see "Ports: the machine vault registry");
5. installs and enables the community plugins (Obsidian Git, Unhide, VSCode
   Editor, Termy) and switches on Obsidian's core Web Viewer;
6. runs `artmind setup` (graph constraints and indexes);
7. makes the first commit, creates the private GitHub repo, and pushes;
8. records the first sync bookmark (`vault sync --bootstrapSynced`).

With `--join`, it clones `<owner>/NAME` instead of steps 2 and 7, and rebuilds
this machine's graph from the commits (`vault sync --bootstrapEmpty`). `<owner>`
is the active `gh` account unless you pass `--githubOwner`. The clone and the
repo lookup run as the active `gh` account, so a private repo owned by another
account looks like "does not exist" until you `gh auth switch -u <owner>`.
The rebuild makes no LLM calls but embeds every chunk on this machine's Ollama.
Only what is pushed to GitHub is joined, so push pending commits from the
first machine before you join.

**Checks first, resumes after a failure.** Nothing is created until every
check passes:
- the GitHub repo, the folder and the Neo4j instance must not exist yet (with
  `--join`, the repo must exist and be visible to the active `gh` account);
- the tools must be on `PATH`;
- `~/.artmind/config.env` must have the credential its LLM provider needs.

Every problem is reported at once. If a step fails, fix the cause and re-run
the same command: finished steps are skipped (progress is kept in
`~/.artmind/vault_new/NAME.json`).

| Option | Use it for |
|---|---|
| `--join` | A second machine: clone the existing vault and rebuild its graph locally. Needs `--githubOwner` when the repo isn't under the active `gh` account |
| `--dir PATH` | Put the vault somewhere other than `$ARTMIND_VAULTS_DIR/NAME` (default `~/artmind_vaults/NAME`) |
| `--githubOwner OWNER` | The GitHub user or organisation that owns the repo, instead of the active `gh` account: where a new repo is created, or where `--join` looks for it |
| `--localOnly` | No GitHub at all: commit locally only (throwaway and test vaults) |
| `--neo4jUri URI --neo4jUser U --neo4jPassword P [--neo4jDatabase D]` | Use an existing Neo4j, for example AuraDB, instead of creating a neo4j-manager instance |
| `--noPlugins` | Skip the Obsidian plugins |
| `--noOpen` | Don't open Obsidian at the end |
| `--yes` | Don't ask for confirmation |
| `--dryRun` | Run the checks and print the steps and the planned registry entry; create nothing |

### `vault new`, `init`, `setup` and `vault sync`: which one when

| Command | Job |
|---|---|
| `artmind vault new NAME [--join]` | Create a vault from nothing, or join an existing one |
| `artmind init` | Bring an existing folder or vault up to date: the `.gitignore` block, skills and Obsidian plugin, and its entry in the machine vault registry. Re-run it inside each vault after upgrading artmind. It never prompts and never overwrites a schema or config you have edited. `--dryRun` lists what it would do |
| `artmind setup` | (Re)apply the graph's constraints and indexes, for example after pointing a vault at a different Neo4j |
| `artmind vault sync` | Replay committed changes into this machine's graph and structured store. `--bootstrapEmpty`/`--bootstrapSynced` set a store's first bookmark |

To make an existing folder a vault by hand, without neo4j-manager or GitHub:

```bash
cd ~/MyVault && artmind init
$EDITOR ~/MyVault/.artmind/config.env  # this vault's Neo4j connection
artmind setup                          # Neo4j constraints/indexes + SQLite tables (never overwrites vault schemas)
```

## The vault

A vault is a directory containing `.artmind/`. It's your Obsidian vault, your
git repo and your artmind knowledge base at once. Commands find it by walking
up from the current directory, the same way git finds `.git/`:

```bash
cd ~/Notes         && artmind query …     # this vault
cd ~/work-research && artmind admin-ui    # that vault
```

So you can work in two vaults at once from two terminals. There is no "current
vault" setting to get wrong. Outside any vault, commands that need one fail
with guidance rather than guessing.

| Inside the vault | Holds | In git |
|---|---|---|
| `.artmind/vault.yaml` | the ingest manifest: folder→domain mapping, and the `vault_id` every clone shares | yes |
| `.artmind/domains/schemas/`, `meta.yaml` | domain schemas + meta-schema | yes |
| `.artmind/domains/table_mappings/` | `ingest table2graph` mappings | yes |
| `.artmind/domains/views/` | saved graph views (`artmind views save`); never seeded or overwritten by `setup` | yes |
| `.artmind/same_as.yaml` | same-as curation | yes |
| `.artmind/config.env` | this vault's Neo4j connection (holds a password) | no |
| `.artmind/data/documents/markdowns/` | converted markdown, extracted images | yes |
| `.artmind/data/kg/` | KG extraction staging (JSON) | yes, except `embeddings.json` |
| `.artmind/data/structured_text/` | the structured store as text (CSV + manifest) | yes |
| `.artmind/data/curation/` | conflict, supersession, retirement and synthesis records | yes |
| `.artmind/data/document_registry.db` | path↔id registry (rebuildable via `docs reindex`), plus ingestion jobs, query traces and chat-ui / admin-ui conversation history (machine-local; not rebuildable) | no |
| `.artmind/data/graph_snapshot/`, `structured_snapshot/` | snapshots (`*.tar.gz`) | no |
| `.artmind/reviews/` | review dossiers (`artmind review`): diagnosed query failures, which hold private corpus data | yes (private repo only) |
| `.artmind/.claude-sdk-auth/` | the chat/admin agent's auth config and conversation transcripts | no |
| `.artmind/logs/`, `state.json`, `serve.json`, `worker.pid` | machine-local runtime state | no |
| `.claude/skills/`, `.opencode/agent/` | artmind's skills and agent modes (symlinked) + your own | only yours |
| `.obsidian/` | Obsidian settings and community plugins | yes, except `workspace*.json`, `plugins/artmind/` and `plugins/termy/agent-context/` |
| `_external_docs/` | copies of sources ingested from outside the vault | yes |
| `_Inbox/` | drafts; never ingested (an ordinary directory, no gitignore treatment) | yes |

The chunk embedding sidecar (`.artmind/data/kg/**/embeddings.json`) is never
committed. See `docs/vault.md`, "Embeddings".

**Machine config.** One file is global: `~/.artmind/config.env`, holding the
LLM provider, API keys and models. Secrets must not live in a vault you may
push. Config loads most-specific-first, so a vault's `config.env` overrides
the machine's, and real environment variables beat both.

**Resolution precedence.** `ARTMIND_VAULT` comes first (for cron and anything
with no meaningful working directory), then the walk up from the current
directory. A `--vault` CLI flag is planned (see `docs/vault.md`) but isn't
wired into any command yet.

### Moving a v1 vault to a v2 vault

Data model 2 (the schema-led extraction pipeline) has no in-place migration. A vault built
before it (`data_model.yaml` `version: 1`, or no file) keeps answering queries, but refuses
writes until it is replaced. To replace it (spec
`docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §12):

1. `artmind vault new <name>-v2 [--localOnly] [--narrator "Full Name"]`. `--narrator` is for a
   first-person domain such as `personal_journal`: ingest refuses one with no narrator.
2. Inside the new vault: `artmind vault carry-over --from <v1 vault> --dryRun`, then without
   `--dryRun`. It copies documents, config, schemas and tables, seeds the vocabulary from v1's
   same-as decisions, and writes `successor:` into v1's `data_model.yaml`. While no `cutover:`
   is set, v1 stays writable, so both vaults can run side by side.
3. `artmind vocabulary propose --domain D --dryRun`, then for real. Review the pending names
   (`vocabulary list --status pending`, or the admin console's Curate → Vocabulary pane).
   Binaries are proposed from only after their first conversion, so for pdf/pptx/docx run
   step 4 once before proposing, then `--reextract`.
4. Run `artmind ingest sync <folder>` for each mapped folder (with `--reextract` after a
   vocabulary change). Then run `ingest embed-passages`, `catalogue refresh`,
   `insights refresh` and `mart build`.
5. Check: `artmind extraction drops`, `artmind extraction check --sample 30`, and
   `artmind benchmark run --runs 3` against `traces compare --baselineVault <v1>`.
6. Cutover: `vault sync` the v1 notes that changed since the copy, point Obsidian and `serve` at
   v2, and record `cutover:` in v1's `data_model.yaml`. v1's writes then name v2, and it is
   read-only for 30 days.

Run real ingests from a Claude Code shell with `env -u ANTHROPIC_BASE_URL` (see CLAUDE.md,
"Testing implications" §5).

## Manual install (without `bootstrap.sh`)

Prerequisites:

- Python (see `.python-version`) and [`uv`](https://docs.astral.sh/uv/).
  `uv` fetches the right Python itself.
- A **Neo4j** with vector-index support and the APOC plugin.
  [neo4j-manager](https://github.com/neurongraph/neo4j-manager) runs one in
  Docker/colima per vault, or you can use your own, or AuraDB.
- **Ollama**, always: embeddings only run on Ollama (OpenRouter has no
  embeddings support here), so `ollama pull nomic-embed-text` is required. The
  extraction LLM can be local Ollama too, or an **OpenRouter** API key.
- `git`, because a vault is a git repo. Also `gh`, if `vault new` should
  create (or `--join` clone) the GitHub repo.
- Node.js + npm. `just dev-install` builds the Obsidian plugin (`just
  obsidian-plugin-build`) and stages it in the package for `artmind init` to
  install. A wheel built outside the justfile ships without the plugin.

Then, from the checkout:

```bash
just dev-install
```

This is the single install path for both development and running. It's
editable, so code edits are live, and the `artmind` command runs from any
directory. It doesn't create anything: installing the CLI and creating a vault
are separate steps. It also doesn't restart the daemons it stops (see
[Daemons](#daemons)).

## Run

```bash
cd ~/artmind_vaults/my_vault
artmind query graph metadata --domain <domain> --compact
artmind serve          # warm query daemon (port 8377)
artmind chat-ui        # end-user chat UI (port 8378)
artmind admin-ui       # operator console: agent chat, ingest dashboard, CLI guide (port 8379)
```

The chat agent's working directory is the vault, so it can read your documents
and find artmind's skills at `.claude/skills/`.

### Catalogue settings

`orient`, `query catalogue`, `query assets` and the UIs read a per-domain catalogue
(classes, relation types, document and entity names), cached in memory and under
`<ARTMIND_HOME>/logs/plan-catalog/` (private files) and rebuilt when the graph
changes or after an hour (each part is checked on its own; the graph carries a per-domain
generation, `:DomainState`, that `artmind setup` makes room for); `ARTMIND_PLAN_CATALOG=0` disables the cache
(the name predates the planner's removal in 0.13).
The catalogue's `health` part (twins, same-as, isolated entities, missing summaries) is never built on a query's
path: `serve`, `chat-ui` and `admin-ui` refresh it in the background, `artmind catalogue refresh --domain D` builds
it on demand, and `ARTMIND_CATALOGUE_HEALTH_TTL_S` (default 3600) sets how long a built one stays fresh. `artmind
setup` also drops the old `:TopicPage` graph copy of topic pages (nodes, constraint, indexes) if a graph still has it.

The deterministic planner (`artmind query plan`, the `plan` group, the decision model and shadow plans) was removed
in 0.13; its code is at the tags `archive/p3-bundle` and `archive/master-pre-0.12`. `ARTMIND_DECISION_*` and
`ARTMIND_PLAN_SHADOW*` are no longer read.

### Exposure of the web UIs

`chat-ui` and `admin-ui` have **no authentication** and can read stored
conversation history, so they bind `127.0.0.1` by default and, on a loopback
bind, answer `400` to any request whose `Host` header is not `127.0.0.1`,
`localhost` or `[::1]` (port ignored). That stops DNS-rebinding: a web page
you visit cannot re-point its own hostname at the UI and read it. `/api/health`
and `/?prompt=` (what the Obsidian plugin uses, at `http://127.0.0.1:<port>`)
pass the check like everything else. If you set the plugin's admin-UI URL to
another hostname, a loopback-bound server will refuse it; use `127.0.0.1` or `localhost`.

`--host 0.0.0.0` (or any non-loopback address) is allowed but turns the check
off and prints a startup warning: anyone who can reach the port can use the UI
and read the history. Put your own authenticating proxy or firewall in front
before doing that. (`artmind serve` is a separate daemon and is not covered.)

### Neo4j memory

Give Neo4j a bounded heap and a transaction-memory cap. With a cap, a
transaction that is too large fails cleanly with
`MemoryPoolOutOfMemoryError`. Without one, it grows until the JVM, or the
Docker VM it runs in, is killed.

| Setting | Recommended | Docker env var |
|---|---|---|
| `server.memory.heap.max_size` (and `initial_size`) | `1G` | `NEO4J_server_memory_heap_max__size=1G` |
| `server.memory.pagecache.size` | `512M` | `NEO4J_server_memory_pagecache_size=512M` |
| `db.memory.transaction.total.max` | `512M` (must stay below the heap) | `NEO4J_db_memory_transaction_total_max=512M` |

**colima / Docker VM: at least 4 GiB** (`colima stop && colima start --memory 4`).
On 2026-10-03, a 2 GiB VM was run out of memory by one 4,332-key rebuild
transaction, and Neo4j was killed.

artmind keeps its own transactions small. A full projection rebuild commits
400 keys per transaction (`projection.REBUILD_BATCH`), and `table2graph` uses
the same batches. To see the cap and the batching work, run
`just dev-rebuild-memcheck` from the checkout. It uses a disposable Neo4j
container on its own port and never touches yours.

### Core vs the `[ingest]` extra

Document ingestion (`artmind ingest sync`/`async`/`extract-kg`) needs a heavy ML
stack: `docling` alone brings torch and transformers, well over a GB. `docling`
is part of **core**, because document conversion is core artmind. Audio is
transcribed by the external `hex` app (below), not by a Python package.
The chunking and xlsx libraries stay in the **optional `[ingest]` extra**.
artmind isn't published on PyPI, so install it from git (or from a checkout with
`uv tool install .`):

| Install | Command | Gets you |
|---|---|---|
| **Core** | `uv tool install git+https://github.com/neurongraph/artmind9` | query, `serve`, `chat-ui`, `admin-ui`, SQL querying (`db *`, `query text2sql`), docling conversion, audio transcription (with `hex` installed) |
| **Full** | `uv tool install 'artmind9[ingest] @ git+https://github.com/neurongraph/artmind9'` | core **plus** document ingestion (chunking, xlsx) |

`just dev-install` installs the full variant, so a dev machine has everything.
A core-only install still lists the ingest commands in `--help`, but running
one prints a hint to add the extra rather than an import error. `docling`
must also be on `PATH` for non-markdown conversion. Query-only and pure-client
hosts want core; the machine that ingests wants the
extra. Neither git install includes the Obsidian plugin, which is a build
output (see the prerequisites).

**Audio transcription.** `.wav .mp3 .m4a .aac .ogg .flac` files are transcribed
by the [hex](https://github.com/anomalyco/hex) CLI (`artmind/audio_convert.py` runs
`hex transcribe <file> --json`). hex transcribes on the device: after its first model
download nothing leaves the machine, and only the transcript text goes to the
extraction provider like any other document. hex decodes the audio itself (no
`ffmpeg`), and starts its own engine when the Hex app is not running. Install it on
the machine that ingests audio (macOS arm64; hex also ships for Linux and Windows,
not yet tried with artmind; there is no Intel Mac build):

```bash
brew install --cask anomalyco/tap/hex
```

The cask links the CLI into your `PATH`. Without Homebrew, install Hex.app and either
link `/Applications/Hex.app/Contents/MacOS/hex` onto your `PATH` or leave it there:
artmind finds the app's binary itself. Set `ARTMIND_HEX_BIN` for any other location.
Open Hex once and download a speech model (or run `hex model install <id>`); artmind
never downloads one, and a missing model fails the file with hex's own fix.
`artmind vault doctor` reports whether hex is found (a warning, never a failure), and
`ingest sync --dryRun` warns when it plans to transcribe audio without it.

The transcript is plain text, with no timestamps or speaker labels, in blank-line
paragraphs of five sentences. Settings in `config.env`:

- `ARTMIND_ASR_MODEL`: a hex model id (`hex model list`). Unset uses the model
  selected in Hex. The old Whisper name `turbo` maps to `whisper_large_v3_turbo`; the
  other old names (`tiny ... large`) are refused.
- `ARTMIND_ASR_LANGUAGE`: an ISO code. Unset lets hex detect the language.
- `ARTMIND_ASR_TIMEOUT_S`: how long one recording may take, default 1800.

Hex's own Vocabulary list (names it should know) applies to these transcripts too.
Repeated sentences (Whisper's repetition loop) are collapsed. `conversion.json`
records the engine, hex version, model and language, and `flagged` names a recording
with no speech or one that is mostly repetition.

Recordings transcribed before hex (by Whisper through docling, `asr_version` 2) keep
their stored, timestamped transcripts. `--reextract` reuses them and never runs hex. To
transcribe one again with hex, delete its stored markdown (the `.md` under
`.artmind/data/documents/markdowns/` named for the recording) and run `ingest sync` on
it. The Whisper weights that docling downloaded to the Hugging Face cache
(`~/.cache/huggingface/hub/models--mlx-community--whisper-*`, `models--openai--whisper-*`)
are no longer read; you can delete them.

**Optional: LibreOffice.** docling (not artmind) shells out to a headless
`soffice` while converting Office files, to rasterize what it cannot read
natively: DrawingML shapes and SmartArt, and EMF/WMF/VML pictures, in `.docx`;
EMF/WMF pictures in `.pptx` and `.xlsx`. artmind itself runs it to convert a legacy
Word `.doc` to `.docx` (a scratch copy under `logs/`; the `.doc` is never changed), which
then converts like any `.docx`: without LibreOffice a `.doc` fails with a message naming
the fix. `.ppt` and `.xls` are not ingested. You will see `soffice` processes start
during `ingest`. pdf conversion never uses it.

Without it ingestion still works, but those images are skipped: docling logs one
"Found DrawingML elements… no DOCX to PDF converters" warning, and a diagram or
SmartArt in a document is neither extracted nor described. Install it on the
machine that ingests:

```bash
brew install --cask libreoffice
```

docling looks for `DOCLING_LIBREOFFICE_CMD`, then `libreoffice`/`soffice` on
`PATH`, then `/Applications/LibreOffice.app/Contents/MacOS/soffice`, so a
standard macOS install is found even though `which soffice` prints nothing. Set
`DOCLING_LIBREOFFICE_CMD` for any other location. `artmind vault doctor` reports
whether it is found (a warning, never a failure).

**OCR for scanned pages.** docling OCRs a page with no text layer through
RapidOCR. artmind depends on `onnxruntime` so RapidOCR runs the `.onnx` models
it ships with. Without it, RapidOCR falls back to torch and downloads `.pth`
weights from `modelscope.cn` on first use; a timed-out download leaves a file
that fails its checksum, so every later conversion downloads it again. torch
itself stays: docling's layout and table models need it.

**Images.** A standalone image (`.png .jpg .jpeg .gif .webp`) is never run through
docling: its body is one description by `ARTMIND_IMAGE_MODEL`, which reads the words in
the picture itself (no OCR). A failed description fails the file. Images inside a pdf,
pptx, docx or `.doc` are exported by docling and described the same way, in place. docling's
whole-page renders of a pdf are not described (spec `docs/superpowers/specs/2026-12-17-image-conversion-study.md`).

**Images in notes and html pages.** An image embedded in a vault note (`![[x.png]]` or
`![alt](x.png)`) is described by the same image model and the description is spliced into the
text the note is extracted from as an image callout. The note file itself is never rewritten.
Each picture is described once, and its description is cached by its content under
`.artmind/data/image_descriptions/` (private, gitignored, rebuilt by describing again). An
embed resolves next to the note, then from the vault root, then by a unique file name, and never
outside the vault or inside a hidden folder. An html page loads local images only from its own
folder or below, plus `data:` images; remote images are never fetched. index-lite never loads html
images. A schema with `describe_note_images: false` turns this off for its domain. Without an
image model, notes are ingested as plain text. A failed image keeps its embed and is retried by the
next sync.

**docling's models load offline once cached.** pdf conversion loads docling's layout
(`docling-layout-heron`) and table (`docling-models`) models from the Hugging Face hub,
which otherwise asks huggingface.co whether the cache is current on every conversion
(about 600 s each on a network where that request hangs). Once both are in
`~/.cache/huggingface/hub/` at the revision docling asks for, artmind runs docling with
`HF_HUB_OFFLINE=1`; the first conversion on a fresh machine downloads them as before.
`ARTMIND_DOCLING_OFFLINE=auto|on|off` in `config.env` (default `auto`): `on` always
offline, `off` never. `artmind vault doctor` reports whether they are cached.

**A network with broken IPv6.** Where IPv6 has a default route but never answers,
every new HTTPS connection to a dual-stack host (the LLM gateway, huggingface.co) waits
about 75 s for the IPv6 connect to time out first, once per process. Set
`ARTMIND_PREFER_IPV4=1` in `~/.artmind/config.env` to try IPv4 addresses first for every
host (IPv6 stays as a fallback), or a comma-separated list of hosts
(`ARTMIND_PREFER_IPV4=gateway.example.com,huggingface.co`) for those hosts and their
subdomains only. Off by default. Check with
`curl -6 -s -o /dev/null -m 15 -w '%{time_connect}\n' https://huggingface.co/`.

**Page check after conversion.** docling can lose text from a pdf or pptx page
without failing. Every conversion therefore compares each page with the file's own
text (`pypdfium2` and `python-pptx`; artmind does not declare them, docling brings
them in, and if either is missing the check is skipped rather than failing the
conversion) and flags a page that lacks it; `ARTMIND_PAGE_REPAIR` in `config.env`
chooses `detect` (default: flag only, no model call), `repair` (also sends the flagged
pdf pages as images to `ARTMIND_IMAGE_MODEL`, so page images reach the configured
provider) or `off`. docling is run once per file for both the markdown and a JSON
file; the JSON is read and deleted, never kept in the vault. Findings are in the
document's `conversion.json` and in `ingest job-status`; repair answers are cached in
`<data dir>/page_repair_cache/`.

Both installs ship every `artmind` subpackage plus the web UI assets
(`webui/static/`, `webui/templates/`), skills, schemas and the opencode persona.
`pyproject.toml` discovers subpackages (`[tool.setuptools.packages.find]`) rather
than listing them, and `test/test_packaging.py` guards that. The editable dev
install reads the checkout, so it cannot reveal a package missing from the wheel:
to check one, `git archive HEAD | tar -x -C <scratch>`, run `uv build --wheel` there,
and list the wheel.

## Output, dry runs and exit codes

Every `artmind` command except the servers (`serve`, `chat-ui`, `admin-ui`) and `db connect`
prints one JSON result on stdout with `command`, `warnings` and `next` first; human text goes
to stderr. Commands that write take `--dryRun`, which changes nothing and reports an `effect`
block (what would change, stale topics and views, LLM calls, reversibility); the real run
prints the same block. Exit codes: 0 ok, 1 bad input, 2 usage error, 3 the store (Neo4j or
the registry) is unreachable or failed. Options are camelCase; an old kebab-case spelling
still works, prints one `artmind:` line on stderr, and is removed in a later release.

## Ports: the machine vault registry

Each vault on a machine gets its own `serve` and `admin-ui` ports, so two
vaults' daemons never fight over 8377. The allocation lives in
`~/.artmind/vaults.yaml` (machine-local, never committed). It records which
port belongs to which vault, not whether anything is running.

- **Writers.** `artmind setup` (outside a vault) creates the empty file;
  `artmind init` and `artmind vault new` register the vault they make;
  `artmind vault register` / `vault deregister` change it by hand
  (`--dryRun` on both).
- **Allocation.** The first free pair from 8380 upward, skipping ports in the
  registry and ports something listens on. 8377, 8378 and 8379 stay the
  defaults for a run outside any vault and are never allocated.
- **The vault's `config.env`.** Registration writes `ARTMIND_SERVE_PORT` and
  `ARTMIND_ADMIN_UI_PORT` there, so `artmind serve` and `artmind admin-ui`
  started inside the vault bind its ports with no `--port`. A port you set
  there by hand is adopted into the registry, never overwritten.
- **Reading it.** `artmind vault list` shows every entry with its ports and
  whether its serve is `up`, `down`, held by another vault, or its folder is
  missing; `artmind vault ports` prints one vault's ports (the Obsidian plugin
  reads this).
- **Moving a vault to other ports:** `artmind vault register --port N`.
  A renamed or moved vault folder is recognised by its `vault_id`; re-run
  `artmind init` in it to update the entry.

**Asking several vaults at once.** The admin console's agent asks every
vault in the registry with `federation: true`: once per conversation it runs
`artmind vault list`, sends one read-only sub-agent per other vault, and
answers side by side, citing (vault, document). A query naming another vault
(`ARTMIND_VAULT=<path> artmind query …`) uses that vault's serve on its own
port. Set `federation: false` on an entry in `vaults.yaml` to leave a vault
out. The end-user chat UI asks only its own vault.

**Indexing folders that are not vaults.** List folders in
`<vault>/.artmind/index_lite.yaml` and run `artmind index-lite run` (or the
plugin's "Index folders"): each becomes `Index/<name>/index.md` in the vault,
searchable once ingested into a chunks-only domain. A `files` root with pdf,
pptx, docx or xlsx files needs the `[ingest]` extra; `readme` roots do not.
File samples go to the vault's LLM provider unless `~/.artmind/config.env` gives
index-lite its own: `ARTMIND_INDEX_LLM_PROVIDER=ollama` keeps text and images on
the machine (models `ARTMIND_INDEX_LLM_MODEL`, `ARTMIND_INDEX_IMAGE_MODEL`; see
`artmind/env.example`). `index-lite run|status` report `models` and warn when
content would leave. The packaged `index` schema has `summaries: false`, so
ingesting `Index/` makes no LLM call; a vault made before 2026-12-19 gets it with
`artmind init --force --schema index` inside the vault, then
`artmind ingest sync Index --reextract` to retire the summaries already made.

**Skills for a project folder.** A project folder outside every vault gets
`artmind-search` (ask the vaults from there) and `artmind-baseline` (record a
finished project's deliverable and research notes for the vault) with:

```bash
cd <project folder> && artmind skills install
```

It copies them into `.claude/skills/`, which Claude Code and opencode both read;
it refuses inside a vault and never overwrites a skill folder already there.

`artmind serve` in a vault that is not registered warns and points at
`artmind init`; one whose port is already held fails and names
`vault register --port`.

## Daemons

`artmind serve` and the background ingestion worker load code at **start**
time. One left running after a reinstall keeps serving the *old* build. A
lingering `serve` also holds its port, so the next `artmind serve` fails to
bind with `[Errno 48] address already in use`.

The Obsidian plugin can keep a `serve` running for the vault it has open
(setting "Start artmind serve with this vault", off by default). It serves on
the vault's registered port (`artmind vault ports`); a vault that is not
registered starts nothing and says to run `artmind init`. Its command **Restart serve** restarts the one it started.
`artmind query` uses a serve only when its `/health` names the vault the
command runs in; another vault's serve on the port means a cold, in-process
run and a one-line `artmind:` note on stderr.

That's why `just dev-install` stops them first. To do it on its own:

```bash
just dev-stop-daemons
```

It finds `serve`, `chat-ui` and `admin-ui` by the ports they actually hold
(`$ARTMIND_SERVE_PORT`, default 8377; 8378; `$ARTMIND_ADMIN_UI_PORT`, default 8379), and confirms each process
is artmind before killing it, so an unrelated process on those ports is left
alone.

A running daemon can also mask whether your changes took effect at all, since
`artmind query` proxies to it. To force in-process execution:

```bash
ARTMIND_NO_PROXY=1 artmind query ...
```

## Upgrade / uninstall

```bash
cd ~/projects/artmind9 && git pull
just dev-install                 # stops daemons, re-installs artmind; touches no vault
cd ~/artmind_vaults/my_vault && artmind init   # in each vault: .gitignore block, Obsidian plugin
just dev-uninstall               # removes the `artmind` command (leaves every vault intact)
```

After upgrading:
- **Code** is live immediately, because the install is editable.
- **Skills** reach every vault through the symlinked `.claude/skills/`, with no
  per-vault step.
- **Each vault** needs `artmind init` re-run inside it, for the `.gitignore`
  block and the Obsidian plugin. Then restart `serve` / `admin-ui` from inside
  the vault, and reload Obsidian.
- **Schemas** are the exception. `artmind init` and `artmind setup` only seed
  ones that are missing, so a newer schema in the package never overwrites
  one you have edited. There's no `domains update` command yet (`docs/vault.md`
  describes it as planned). To take the packaged versions, commit the vault, run
  `artmind init --force` (or `--force --schema NAME` for just one), then review
  with `git diff .artmind/domains`. It overwrites local edits to those schemas,
  and refuses if they have uncommitted changes. Notes already ingested keep
  their old extraction until you re-run it: `artmind ingest async <folder>
  --reextract` (optionally `--match 'Journal/2026-*.md'`) re-extracts unchanged
  notes under the new schema without editing them.
