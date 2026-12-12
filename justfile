# artmind9 task runner
#
# Naming convention: recipes are prefixed by group so `just --list`'s
# alphabetical sort clusters them. Prefixes mirror `artmind`'s own CLI
# groups (domains, ingest, docs, query[-graph], update, session, serve),
# plus three repo-only groups that don't wrap a CLI subcommand group:
#   cli-    — top-level `artmind` lifecycle commands (init, setup)
#   dev-    — checkout/tooling operations, not `artmind` subcommands at all
#             (install, uninstall, daemon management, tests, skill sync,
#             docs generation scripts)
#   obsidian- — the artmind Obsidian plugin (TypeScript, under
#             obsidian/artmind-obsidian/, not an `artmind` subcommand)

# The three ports artmind daemons bind. Single source of truth: `_free-port`
# uses them to stop a daemon, the serve-* recipes to (re)start one. Only
# SERVE_PORT is configurable, matching `artmind serve`'s own default.
# NB: this reads a real environment variable — setting ARTMIND_SERVE_PORT in
# ~/.artmind/.env changes the daemon but not these recipes (they don't parse .env).
SERVE_PORT := env_var_or_default('ARTMIND_SERVE_PORT', '8377')
CHAT_UI_PORT := '8378'
ADMIN_UI_PORT := '8379'

# list available recipes
default:
    @just --list

# ── cli (artmind lifecycle commands) ────────────────────────────────────────

# Runs inside VAULT, never here: `artmind init` refuses this source checkout. Re-running it
# links skills added since the vault was made and refreshes its .gitignore block and plugin.
# make VAULT an artmind vault or bring it up to date  (usage: just cli-init ~/artmind_vaults/<name>)
cli-init vault:
    cd {{quote(vault)}} && artmind init

# Runs from ~, never from this checkout: inside a vault `setup` targets that vault's .artmind/
# instead (so ARTMIND_VAULT is unset too). Copies skills, .opencode/ and schemas from the
# installed package; seeds config.env only if absent; idempotent.
# refresh ~/.artmind and create SQLite tables + Neo4j constraints/indexes
cli-setup:
    cd ~ && env -u ARTMIND_VAULT artmind setup

# print the installed artmind version (the Obsidian plugin checks it)
cli-version:
    uv run artmind --version

# ── dev (checkout/tooling, not artmind subcommands) ─────────────────────────

# Install the global `artmind` command. Editable, so code edits are live, and
# `artmind` runs from anywhere, anchoring to whichever vault you are standing in.
# Deliberately does NOT create a vault or run `artmind init`: init means "make
# THIS directory a vault" (docs/vault.md), and at install time there is none.
# On a fresh machine run scripts/bootstrap.sh instead (it calls this), then
# `artmind vault new <name>` -- or `--join` on a second machine. See
# docs/INSTALL.md. (For a checkout-independent deploy, drop `--editable`.)
dev-install: dev-stop-daemons obsidian-plugin-build
    uv tool install --force --editable '.[ingest]' --python 3.14  # torch (via docling) has no 3.15 wheels yet
    @echo "Installed. Next: edit ~/.artmind/config.env, then  artmind vault new <name>  (add --join on a second laptop). See docs/INSTALL.md."

# uninstall the global artmind command (leaves ~/.artmind and data intact)
dev-uninstall:
    uv tool uninstall artmind9

# stop running artmind daemons (`serve`, `chat-ui`, `admin-ui`, ingestion worker).
# They load code at start, so one left running keeps serving the OLD build after
# a reinstall — and each holding its port makes the next `artmind <cmd>` fail to bind.
dev-stop-daemons: (_free-port SERVE_PORT "artmind serve" "0") (_free-port CHAT_UI_PORT "artmind chat-ui" "0") (_free-port ADMIN_UI_PORT "artmind admin-ui" "0")
    #!/usr/bin/env bash
    set -uo pipefail
    # The three listeners are handled by _free-port above. The ingestion worker
    # binds no port, so it's the one daemon that must be matched by script path
    # instead — and we must never match ourselves.
    # Only the default ports are freed above; extra instances on other ports
    # (several vaults, --port N) are found by command line instead: the
    # `artmind` entry point followed by serve / chat-ui / admin-ui.
    for pid in $(pgrep -f "artmind(\.py)? +(serve|chat-ui|admin-ui)( |$)" 2>/dev/null || true) \
               $(pgrep -f "artmind/worker\.py" 2>/dev/null || true); do
        if [ "$pid" = "$$" ] || [ "$pid" = "${PPID:-0}" ]; then
            continue
        fi
        kill -0 "$pid" 2>/dev/null || continue
        echo "stopping artmind daemon (pid $pid): $(ps -o command= -p "$pid" 2>/dev/null | cut -c1-100)"
        kill "$pid" 2>/dev/null || true
        for _ in 1 2 3 4 5 6 7 8; do
            kill -0 "$pid" 2>/dev/null || break
            sleep 0.25
        done
        kill -0 "$pid" 2>/dev/null && { echo "  forcing pid $pid"; kill -9 "$pid" 2>/dev/null || true; }
    done
    # Always confirm we ran: _free-port is silent when a port was already clear,
    # so without this a no-op looks indistinguishable from the recipe not firing.
    echo "artmind daemons stopped"
    exit 0

# run all tests except the slow ones that run the real docling
dev-test:
    uv run --group dev pytest test/ -v -m "not slow_docling"

# the hermetic suite, with every query the tests build also EXPLAINed on <vault>'s Neo4j (parse + plan,
# never run: the vault's data is not read or written); a Cypher syntax error fails the test that built it
dev-test-cypher vault:
    ARTMIND_TEST_CYPHER_VAULT="{{vault}}" uv run --group dev pytest test/ -q -m "not slow_docling"

# real-docling regression tests (slow): converts the pptx/pdf fixtures in test/data/docs
dev-test-docling:
    env -u ANTHROPIC_BASE_URL uv run --group dev pytest test/ -v -m slow_docling

# the knowledge catalogue and answer assets for a domain, in-process (needs Neo4j; inside a vault)
dev-catalogue domain:
    ARTMIND_NO_PROXY=1 uv run artmind query catalogue --domain {{domain}}
    ARTMIND_NO_PROXY=1 uv run artmind query assets --domain {{domain}}

# dump the real command hierarchy (trust this over any prose docs)
dev-cli-help:
    uv run python scripts/click_cli_hierarchy.py artmind.cli:cli

# B1 before/after on a DISPOSABLE Neo4j (own name + port; never touches another container):
# the old single-transaction full rebuild must hit the memory limit, the batched one must pass  (usage: just dev-rebuild-memcheck)
dev-rebuild-memcheck:
    uv run --group dev python scripts/rebuild_memory_check.py

# check every command is routed into the admin-ui CLI guide (see cli_guide.py)
dev-cli-guide-check:
    uv run --group dev pytest test/test_cli_guide.py -v

# copy (not symlink) artmind/skills into .claude/skills and .pi/skills
dev-copy-skills:
    cp -r ./artmind/skills/* ./.claude/skills
    cp -r ./artmind/skills/* ./.pi/skills

# sync artmind/skills into .claude/skills and .pi/skills as symlinks, adding new ones and removing stale/broken links
dev-refresh-skills:
    #!/usr/bin/env bash
    set -euo pipefail
    for target_dir in .claude/skills .pi/skills; do
        mkdir -p "$target_dir"
        # remove any broken symlink (e.g. links to the pre-move ./skills location)
        for link in "$target_dir"/*; do
            [ -L "$link" ] || continue
            if [ ! -e "$link" ]; then
                echo "removing stale link: $link -> $(readlink "$link")"
                rm "$link"
            fi
        done
        # add symlinks for any skill not yet linked
        for skill in artmind/skills/*/; do
            name=$(basename "$skill")
            link="$target_dir/$name"
            if [ ! -e "$link" ]; then
                echo "linking $name into $target_dir"
                ln -s "../../artmind/skills/$name" "$link"
            fi
        done
    done

# ── artmind docs ─────────────────────────────────────────────────────────────

# retire a document (assertion-time: observations move to history, out of every index, reversible)  (usage: just docs-retire <domain> <document>)
docs-retire domain document:
    uv run artmind docs retire --domain {{ domain }} --documentName {{ document }}

# restore a retired document (the exact inverse of docs-retire)  (usage: just docs-restore <domain> <document>)
docs-restore domain document:
    uv run artmind docs restore --domain {{ domain }} --documentName {{ document }}

# rebuild the registry's path <-> id cache from vault frontmatter (usage: just docs-reindex)
docs-reindex:
    uv run artmind docs reindex

# archive a document: bundle it, then remove it from the graph AND delete it from the vault (Obsidian Git commits the deletion) -- the only removal artmind has (usage: just docs-archive <domain> <document>)
docs-archive domain document:
    uv run artmind docs archive --domain {{ domain }} --documentName {{ document }}

# list archived documents, from the archive index (usage: just docs-archived)
docs-archived:
    uv run artmind docs archived

# create a ready-to-open vault (Neo4j, private GitHub repo, Obsidian plugins), or join one with --join (usage: just vault-new my_vault [--join] [--githubOwner OWNER] [--localOnly] [--yes])
vault-new name *flags:
    uv run artmind vault new {{ name }} {{ flags }}

# read-only checks that this vault is safe for Obsidian Git to auto-commit and merge (usage: just vault-doctor)
vault-doctor:
    uv run artmind vault doctor

# settle merge conflicts in artmind's generated files (.artmind/data/**): one whole side per folder/table/record, staged, never committed (usage: just vault-resolve [--dryRun])
vault-resolve *flags:
    uv run artmind vault resolve {{ flags }}

# once: move per-ingest fields out of every note's frontmatter into its document.json -- pause Obsidian Git's auto-commit first (usage: just vault-migrate-frontmatter [--dryRun])
vault-migrate-frontmatter *flags:
    uv run artmind vault migrate-frontmatter {{ flags }}

# replay an archived bundle -- lands back as history, never latest (usage: just docs-restore-from-archive <artmind_id>)
docs-restore-from-archive id:
    uv run artmind docs restore-from-archive --id {{ id }}

# ── artmind projection ───────────────────────────────────────────────────────

# recompute Entities from observations, in batches (default: every domain)  (usage: just projection-rebuild [domain])
projection-rebuild domain="":
    uv run artmind projection rebuild {{ if domain != "" { "--domain " + domain } else { "" } }}

# the repair: batched full rebuild of every domain, then both embed sweeps per domain  (usage: just projection-rebuild-sweep)
projection-rebuild-sweep:
    uv run artmind projection rebuild --sweep

# report drift and unembedded entities / unprojected keys / unembedded chunks, per domain  (usage: just projection-status)
projection-status:
    uv run artmind projection status

# rewrite entity descriptions as one coherent passage drawn from all their observations  (usage: just projection-synthesize <domain> [flags])
projection-synthesize domain flags="":
    uv run artmind projection synthesize --domain {{ domain }} {{ flags }}

# ── artmind sameas ───────────────────────────────────────────────────────────

# generate same-as (and conflict) candidates via the cross-domain adjudicator  (usage: just sameas-propose <domain> [flags])
sameas-propose domain flags="":
    uv run artmind sameas propose --domain {{ domain }} {{ flags }}

# list same-as proposals in the review queue  (usage: just sameas-list [status])
sameas-list status="open":
    uv run artmind sameas list --status {{ status }}

# approve a proposal: append its group to same_as.yaml and rebuild  (usage: just sameas-approve <proposal_id> [canonical])
sameas-approve proposal_id canonical="":
    uv run artmind sameas approve {{ proposal_id }} {{ if canonical != "" { "--canonical " + canonical } else { "" } }}

# reject a proposal  (usage: just sameas-reject <proposal_id> [reason])
sameas-reject proposal_id reason="":
    uv run artmind sameas reject {{ proposal_id }} {{ if reason != "" { "--reason '" + reason + "'" } else { "" } }}

# ── artmind domains ──────────────────────────────────────────────────────────

# list all available domain schemas
domains-list:
    uv run artmind domains list

# add a domain schema from a YAML file  (usage: just domains-add path/to/schema.yaml)
domains-add file:
    uv run artmind domains add '{{ file }}'

# delete a domain schema  (usage: just domains-delete <domain>)
domains-delete domain:
    uv run artmind domains delete {{ domain }}

# show entities extraction prompt for a domain  (usage: just domains-entities-prompt <domain>)
domains-entities-prompt domain:
    uv run artmind domains entities-prompt {{ domain }}

# show properties extraction prompt for a domain  (usage: just domains-properties-prompt <domain>)
domains-properties-prompt domain:
    uv run artmind domains properties-prompt {{ domain }}

# show relationships extraction prompt for a domain  (usage: just domains-relationships-prompt <domain>)
domains-relationships-prompt domain:
    uv run artmind domains relationships-prompt {{ domain }}

# propose keep/drop/required per property key from a domain's staging, read-only, no LLM  (usage: just domains-property-audit <domain> [--graph])
domains-property-audit domain *args:
    uv run artmind domains property-audit --domain {{ domain }} --compact {{ args }}

# sync child domain schemas against their parent  (usage: just domains-harmonize [domain] [--dryRun])
domains-harmonize domain="" dry_run="":
    uv run artmind domains harmonize {{ if domain != "" { "--domain " + domain } else { "" } }} {{ if dry_run == "true" { "--dryRun" } else { "" } }}

# ── artmind ingest ───────────────────────────────────────────────────────────

# ingest a file or directory synchronously  (usage: just ingest-sync path/to/file [domain])
ingest-sync file domain="general":
    uv run artmind ingest sync '{{ file }}' --domain {{ domain }}

# submit a file or directory for background ingestion  (usage: just ingest-async path/to/file [domain])
ingest-async file domain="general":
    uv run artmind ingest async '{{ file }}' --domain {{ domain }}

# list the mapped files an ingest would do work on (new/changed), read-only  (usage: just ingest-pending)
ingest-pending:
    uv run artmind ingest pending

# submit exactly the pending files as one background job  (usage: just ingest-async-pending)
ingest-async-pending:
    uv run artmind ingest async --pending

# list recent ingestion jobs  (usage: just ingest-jobs [status])
ingest-jobs status="":
    uv run artmind ingest jobs {{ if status != "" { "--status " + status } else { "" } }}

# show status for a job  (usage: just ingest-job-status <job_id>)
ingest-job-status job_id:
    uv run artmind ingest job-status {{ job_id }}

# show detailed per-file results for a job  (usage: just ingest-job-results <job_id>)
ingest-job-results job_id:
    uv run artmind ingest job-results {{ job_id }}

# re-queue failed files in a job for reprocessing  (usage: just ingest-retry-job <job_id> [--includeSkipped])
ingest-retry-job job_id flags="":
    uv run artmind ingest retry-job {{ job_id }} {{ flags }}

# re-run KG extraction for a document  (usage: just ingest-extract-kg <document> --domain <domain>)
ingest-extract-kg document domain:
    uv run artmind ingest extract-kg {{ document }} --domain {{ domain }}

# write already-extracted KG JSON to Neo4j  (usage: just ingest-write-to-graph <document> --domain <domain>)
ingest-write-to-graph document domain:
    uv run artmind ingest write-to-graph {{ document }} --domain {{ domain }}

# re-derive staged documents' dates from the current schema, no LLM  (usage: just ingest-retime <domain> [--dryRun|--redoProperties|--limit N])
ingest-retime domain *args:
    uv run artmind ingest retime --domain {{ domain }} {{ args }}

# how each class of a domain is dated: share by property, precision, ranges, unparsed (read-only)  (usage: just ingest-date-audit <domain>)
ingest-date-audit domain:
    uv run artmind ingest date-audit --domain {{ domain }}

# every dated happening matching a term, by year  (usage: just query-happenings <domain> "<term>" [--with <id>])
query-happenings domain term *args:
    uv run artmind query happenings --domain {{ domain }} --match "{{ term }}" --by year {{ args }}

# fill a class's newly declared properties from staged chunks (LLM; --dryRun first)  (usage: just ingest-backfill-properties <domain> <CLASS> <prop[,prop]> [--dryRun|--match GLOB])
ingest-backfill-properties domain cls props *args:
    uv run artmind ingest backfill-properties --domain {{ domain }} --entityClass {{ cls }} --property {{ props }} {{ args }}

# batch write all document KG JSON in a folder to Neo4j  (usage: just ingest-write-to-graph-folder <folder> [domain])
ingest-write-to-graph-folder folder domain="":
    uv run artmind ingest write-to-graph --folder '{{ folder }}' {{ if domain != "" { "--domain " + domain } else { "" } }}

# build graph entities from a structured table via its table mapping  (usage: just ingest-table2graph <table> [--dryRun|--noEmbed|--asOf DATE|--mapping FILE])
ingest-table2graph table flags="":
    uv run artmind ingest table2graph {{ table }} {{ flags }}

# list registered tables whose graph projection is missing or out of date, read-only  (usage: just ingest-table2graph-pending)
ingest-table2graph-pending:
    uv run artmind ingest table2graph --pending

# pull KG JSON from an external GitHub repo  (usage: just ingest-pull-kg <repo_url> <repo_path> <domain>)
ingest-pull-kg repo repo_path domain:
    uv run artmind ingest pull-kg --repo '{{ repo }}' --repoPath '{{ repo_path }}' --domain {{ domain }}

# dry-run intra-class name clustering: compute same-as proposals and write to file  (usage: just ingest-refine-graph-dry [domain])
ingest-refine-graph-dry domain="":
    uv run artmind ingest refine-graph --dryRun {{ if domain != "" { "--domain " + domain } else { "" } }}

# write same-as proposals (the review queue -- see sameas-list/approve) from a dry-run file  (usage: just ingest-refine-graph-propose <file> [domain])
ingest-refine-graph-propose file domain="":
    uv run artmind ingest refine-graph --fromFile '{{ file }}' {{ if domain != "" { "--domain " + domain } else { "" } }}

# backfill vector embeddings for entities missing one  (usage: just ingest-embed-entities <domain>)
ingest-embed-entities domain:
    uv run artmind ingest embed-entities --domain {{ domain }}

# build and embed passages missing or stale, resumable  (usage: just ingest-embed-passages)
ingest-embed-passages:
    uv run artmind ingest embed-passages

# detect non-destructive conflicts between entities, intra- or cross-domain  (usage: just ingest-detect-conflicts <domain> [flags])
ingest-detect-conflicts domain flags="":
    uv run artmind ingest detect-conflicts --domain {{ domain }} {{ flags }}

# manually assert that one document supersedes another  (usage: just ingest-supersede <domain> <newer> <older> [flags])
ingest-supersede domain newer older flags="":
    uv run artmind ingest supersede --domain {{ domain }} --newer "{{ newer }}" --older "{{ older }}" {{ flags }}

# scan documents for explicit Supersession Notice sections and apply SUPERSEDES edges  (usage: just ingest-detect-supersession <domain> [--dryRun])
ingest-detect-supersession domain dry_run="":
    uv run artmind ingest detect-supersession --domain {{ domain }} {{ if dry_run == "true" { "--dryRun" } else { "" } }}

# Backfill chunk and document summaries for staged documents (LLM calls; --dryRun first)  (usage: just ingest-summarise [--domain D] [--match GLOB] [--dryRun])
ingest-summarise *ARGS:
    uv run artmind ingest summarise {{ARGS}}

# Build a cited topic page into <vault>/_Topics (LLM calls)  (usage: just topic-build "<topic>" <domain> [--dryRun|--maxDocs N])
topic-build TOPIC DOMAIN *ARGS:
    uv run artmind topic build "{{TOPIC}}" --domain {{DOMAIN}} {{ARGS}}

# ── artmind db (structured store) ───────────────────────────────────────────

# read the structured-to-graph bridge: class scope, bridge columns, grain  (usage: just db-bridge [domain] [entityClass])
db-bridge domain="" entity_class="":
    uv run artmind db bridge {{ if domain != "" { "--domain " + domain } else { "" } }} {{ if entity_class != "" { "--entityClass " + entity_class } else { "" } }}

# confirm a proposed bridge column  (usage: just db-bridge-confirm <table> <column> [domain])
db-bridge-confirm table column domain="":
    uv run artmind db bridge confirm --table {{ table }} --column {{ column }} {{ if domain != "" { "--domain " + domain } else { "" } }}

# remove a bridge column's role  (usage: just db-bridge-clear <table> <column> [domain])
db-bridge-clear table column domain="":
    uv run artmind db bridge clear --table {{ table }} --column {{ column }} {{ if domain != "" { "--domain " + domain } else { "" } }}

# list table classifications still awaiting confirm/reject  (usage: just db-review [domain])
db-review domain="":
    uv run artmind db review {{ if domain != "" { "--domain " + domain } else { "" } }}

# list registered structured tables  (usage: just db-list [domain])
db-list domain="":
    uv run artmind db list {{ if domain != "" { "--domain " + domain } else { "" } }}

# show or confirm what a table's rows denote: instance | lookup | normative  (usage: just db-grain <table> [grain])
db-grain table grain="":
    uv run artmind db grain {{ table }} {{ if grain != "" { "--set " + grain } else { "" } }}

# re-run structured classification (grain, bridge columns, mappings) for a table  (usage: just db-propose <table> ["--step mapping --redo"])
db-propose table flags="":
    uv run artmind db propose {{ table }} {{ flags }}

# show columns/types (+profiles/mappings) for a table  (usage: just db-schema [table])
db-schema table="":
    uv run artmind db schema {{ table }}

# run raw read-only SQL against the structured store  (usage: just db-sql "SELECT ...")
db-sql sql:
    uv run artmind db sql "{{ sql }}"

# list proposed vs confirmed column-to-entityClass mappings for a table  (usage: just db-mappings <table> [--acceptProposed])
db-mappings table flags="":
    uv run artmind db mappings {{ table }} {{ flags }}

# upsert a confirmed column-to-entityClass mapping  (usage: just db-mappings-set <table> <column> <entityClass> [confidence])
db-mappings-set table column entity_class confidence="1.0":
    uv run artmind db mappings {{ table }} set --column {{ column }} --entityClass {{ entity_class }} --confidence {{ confidence }}

# confirm an existing proposed mapping  (usage: just db-mappings-confirm <table> <column> <entityClass>)
db-mappings-confirm table column entity_class:
    uv run artmind db mappings {{ table }} confirm --column {{ column }} --entityClass {{ entity_class }}

# remove mapping(s) for a table  (usage: just db-mappings-clear <table> [column])
db-mappings-clear table column="":
    uv run artmind db mappings {{ table }} clear {{ if column != "" { "--column " + column } else { "" } }}

# rebuild the Neo4j catalogue subgraph for a domain on demand  (usage: just db-catalogue <domain>)
db-catalogue domain:
    uv run artmind db catalogue --domain {{ domain }}

# re-ingest a table from its recorded source file (replace or SCD-2 temporal merge)  (usage: just db-refresh <table> [domain])
db-refresh table domain="":
    uv run artmind db refresh {{ table }} {{ if domain != "" { "--domain " + domain } else { "" } }}

# snapshot the structured store (parquet + registry) to a tar.gz  (usage: just db-backup)
db-backup:
    uv run artmind db backup

# wipe and restore the structured store from a snapshot  (usage: just db-restore [path])
db-restore path="":
    uv run artmind db restore {{ path }} --confirm

# ── artmind query ────────────────────────────────────────────────────────────

# graph metadata for a domain  (usage: just query-graph-metadata <domain>)
query-graph-metadata domain:
    uv run artmind query graph metadata --domain {{ domain }}

# entity listing for a domain  (usage: just query-graph-entities <domain>)
query-graph-entities domain:
    uv run artmind query graph entity-listing --domain {{ domain }}

# list entities of a class  (usage: just query-graph-list <domain> <entity_class>)
query-graph-list domain entity_class:
    uv run artmind query graph pattern1 --domain {{ domain }} --entityClass {{ entity_class }}

# info on a named entity  (usage: just query-graph-info <domain> <entity_name>)
query-graph-info domain entity_name:
    uv run artmind query graph pattern2 --domain {{ domain }} --entityNameList "{{ entity_name }}"

# entity + lightweight relationship summary  (usage: just query-graph-summary <domain> <entity_name>)
query-graph-summary domain entity_name:
    uv run artmind query graph pattern3 --domain {{ domain }} --entityNameList "{{ entity_name }}"

# entity + full neighborhood  (usage: just query-graph-neighborhood <domain> <entity_class> <entity_name>)
query-graph-neighborhood domain entity_class entity_name:
    uv run artmind query graph pattern4 --domain {{ domain }} --entityClass {{ entity_class }} --entityName "{{ entity_name }}"

# paths between two entities  (usage: just query-graph-paths <domain> <class1> <class2> <name1> <name2> [mode])
query-graph-paths domain class1 class2 name1 name2 mode="shortest":
    uv run artmind query graph pattern5 --domain {{ domain }} --entityClass1 {{ class1 }} --entityClass2 {{ class2 }} --entityName1 "{{ name1 }}" --entityName2 "{{ name2 }}" --mode {{ mode }}

# direct relationships between two entities  (usage: just query-graph-rel <domain> <entity1> <entity2>)
query-graph-rel domain entity1 entity2:
    uv run artmind query graph pattern6 --domain {{ domain }} --entityName1 "{{ entity1 }}" --entityName2 "{{ entity2 }}"

# search entities by name or description fragment  (usage: just query-graph-search <domain> <search_term> [limit])
query-graph-search domain search_term limit="10":
    uv run artmind query graph pattern7 --domain {{ domain }} --searchTerm "{{ search_term }}" --limit {{ limit }}

# entities of class X connected to entity Y  (usage: just query-graph-connected <domain> <entity_class> <entity_name>)
query-graph-connected domain entity_class entity_name:
    uv run artmind query graph pattern8 --domain {{ domain }} --entityClass {{ entity_class }} --entityName "{{ entity_name }}"

# top-N entities of a class  (usage: just query-graph-top <domain> <entity_class> [topN])
query-graph-top domain entity_class top_n="5":
    uv run artmind query graph pattern9 --domain {{ domain }} --entityClass {{ entity_class }} --topN {{ top_n }}

# retrieve all text chunks for a document  (usage: just query-graph-doc-chunks <domain> "document_name")
query-graph-doc-chunks domain document_name:
    uv run artmind query graph pattern10 --domain {{ domain }} --documentName "{{ document_name }}"

# structural metadata for a domain  (usage: just query-graph-structural <domain>)
query-graph-structural domain:
    uv run artmind query graph structural-metadata --domain {{ domain }}

# LLM-generated Cypher from natural language  (usage: just query-graph-text2cypher <domain> "question" [--dryRun])
query-graph-text2cypher domain question dry_run="":
    uv run artmind query graph text2cypher --domain {{ domain }} {{ if dry_run == "true" { "--dryRun" } else { "" } }} "{{ question }}"

# list materialized Conflict nodes for a domain  (usage: just query-graph-conflicts <domain> [flags])
query-graph-conflicts domain flags="":
    uv run artmind query graph conflicts --domain {{ domain }} {{ flags }}

# every entity of a kind:occurrent class in a domain, ordered by valid_from -- domain-scoped, not entity-scoped  (usage: just query-graph-timeline <domain> [from] [to])
query-graph-timeline domain from="" to="":
    uv run artmind query graph timeline --domain {{ domain }} {{ if from != "" { "--from " + from } else { "" } }} {{ if to != "" { "--to " + to } else { "" } }}

# bounded transitive walk (descendants/ancestors) along chosen rel types; no --childOf/--parentOf = discovery mode  (usage: just query-graph-hierarchy <domain> <entity_id> [flags])
query-graph-hierarchy domain entity_id flags="":
    uv run artmind query graph hierarchy --domain {{ domain }} --entityId {{ entity_id }} {{ flags }}

# every observation behind ONE entity, ordered by fact-level valid time -- spans current and retired sources  (usage: just query-entity-history <domain> <entity_id> [property] [as_of])
query-entity-history domain entity_id property="" as_of="":
    uv run artmind query entity-history --domain {{ domain }} --entityId {{ entity_id }} {{ if property != "" { "--property " + property } else { "" } }} {{ if as_of != "" { "--asOf " + as_of } else { "" } }}

# per-domain routing summary: doc names/counts, entity counts, top classes
query-domains-overview:
    uv run artmind query domains-overview

# search chunks by vector + text (RRF combined)  (usage: just query-text <domain> "question")
query-text domain question top_k="5":
    uv run artmind query vector-text --domain {{ domain }} --topK {{ top_k }} "{{ question }}"

# resolve a name fragment or description to canonical graph entities  (usage: just query-entity-resolve <domain> "reference")
query-entity-resolve domain reference top_k="5":
    uv run artmind query entity-resolve --domain {{ domain }} --topK {{ top_k }} "{{ reference }}"

# fetch chunk text by exact id(s)  (usage: just query-chunks <domain> <chunk_id> [expand])
query-chunks domain chunk_id expand="0":
    uv run artmind query chunks --domain {{ domain }} --idList {{ chunk_id }} --expand {{ expand }}

# entity properties + one-hop relationships + source chunk text in one call  (usage: just query-entity-context <domain> <entity_id>)
query-entity-context domain entity_id:
    uv run artmind query entity-context --domain {{ domain }} --entityId {{ entity_id }}

# natural language to read-only DuckDB SQL against the structured store  (usage: just query-text2sql <domain> "question" [dry_run])
query-text2sql domain question dry_run="":
    uv run artmind query text2sql --domain {{ domain }} {{ if dry_run == "true" { "--dryRun" } else { "" } }} "{{ question }}"

# resolve a free-text value to a canonical column value and/or graph entity  (usage: just query-resolve-key <domain> "phrase" [column] [table])
query-resolve-key domain phrase column="" table="":
    uv run artmind query resolve-key --domain {{ domain }} {{ if column != "" { "--column " + column } else { "" } }} {{ if table != "" { "--table " + table } else { "" } }} "{{ phrase }}"

# saved graph views: catalogue for a domain  (usage: just query-views-list <domain>)
query-views-list domain:
    uv run artmind query views list --domain {{ domain }}

# run a saved view  (usage: just query-views-run <domain> <name> "<k=v> <k=v>"; values cannot contain spaces -- pass an entity as k=@<_id>)
query-views-run domain name params="":
    uv run artmind query views run {{ name }} --domain {{ domain }} --render markdown $(for p in {{ params }}; do printf -- '--param %s ' "$p"; done)

# validate a draft view folder, no Neo4j  (usage: just views-validate <path>)
views-validate path:
    uv run artmind views validate --path {{ path }}

# run a draft view live, with rendering and EXPLAIN  (usage: just views-test <path> <domain> "<k=v> <k=v>"; values cannot contain spaces)
views-test path domain params="":
    uv run artmind views test --path {{ path }} --domain {{ domain }} $(for p in {{ params }}; do printf -- '--param %s ' "$p"; done)

# ── artmind insights ─────────────────────────────────────────────────────────

# profile the graph, run detectors, write a snapshot  (usage: just insights-refresh <domain> [--force])
insights-refresh domain *flags:
    uv run artmind insights refresh --domain {{ domain }} {{ flags }}

# findings from the latest snapshot  (usage: just insights-list <domain>)
insights-list domain:
    uv run artmind insights list --domain {{ domain }}

# probable duplicates as same-as review-queue input  (usage: just insights-same-as <domain> <path>; then: artmind ingest refine-graph --domain <domain> --fromFile <path>)
insights-same-as domain path:
    uv run artmind insights same-as --domain {{ domain }} --export {{ path }}

# check domains/insights/<domain>.yaml against the live graph  (usage: just insights-config-check <domain>)
insights-config-check domain:
    uv run artmind insights config check --domain {{ domain }}

# Retrieval eval against the current vault (labels in <vault>/benchmarking/)
retrieval-eval *args:
    uv run artmind retrieval eval {{args}}

extraction-drops domain *args:
    uv run artmind extraction drops --domain {{domain}} {{args}}

extraction-check domain *args:
    uv run artmind extraction check --domain {{domain}} {{args}}

# ── artmind traces ───────────────────────────────────────────────────────────

# recorded admin-console/benchmark turns, newest first  (usage: just traces-list [rating])
traces-list rating="":
    uv run artmind traces list {{ if rating != "" { "--rating " + rating } else { "" } }}

# one turn's full evidence chain  (usage: just traces-show <trace_id>)
traces-show trace_id:
    uv run artmind traces show {{ trace_id }}

# turns worth reviewing, ranked  (usage: just traces-triage [since], e.g. 7d)
traces-triage since="":
    uv run artmind traces triage {{ if since != "" { "--since " + since } else { "" } }}

# graph-to-vector fall-through per domain and week  (usage: just traces-stats [domain])
traces-stats domain="":
    uv run artmind traces stats {{ if domain != "" { "--domain " + domain } else { "" } }}

# ── artmind review ───────────────────────────────────────────────────────────

# review dossiers in the vault  (usage: just review-list [status])
review-list status="":
    uv run artmind review list {{ if status != "" { "--status " + status } else { "" } }}

# check a dossier is complete for its stage  (usage: just review-validate <review_id>)
review-validate review_id:
    uv run artmind review validate {{ review_id }}

# scan this checkout's changes for a dossier's private evidence  (usage: just review-leakcheck <review_id> [base])
review-leakcheck review_id base="master":
    uv run artmind review leakcheck {{ review_id }} --base {{ base }}

# shape-audit bundle for a trace's evidence chunks  (usage: just review-shape <trace_id>)
review-shape trace_id:
    uv run artmind review shape {{ trace_id }}

# dry-run re-extraction under a proposed schema, writes nothing  (usage: just review-reextract <trace_id> <proposed_schema.yaml>)
review-reextract trace_id schema:
    uv run artmind review reextract {{ trace_id }} --schema {{ schema }}

# findings by schema element across open dossiers  (usage: just review-shape-report [domain])
review-shape-report domain="":
    uv run artmind review shape-report {{ if domain != "" { "--domain " + domain } else { "" } }}

# re-run a dossier's regression question and compare traces  (usage: just review-verify <review_id>)
review-verify review_id:
    uv run artmind review verify {{ review_id }}

# the coding-session handoff prompt for a dossier  (usage: just review-prompt <review_id>)
review-prompt review_id:
    uv run artmind review prompt {{ review_id }}

# ── artmind serve & web UIs ──────────────────────────────────────────────────

# start the warm query daemon in the background if not already up (logs to logs/serve.log)
serve-start:
    #!/usr/bin/env bash
    set -euo pipefail
    if curl -s -m 1 "http://127.0.0.1:{{SERVE_PORT}}/health" >/dev/null 2>&1; then
        echo "artmind serve already running on port {{SERVE_PORT}}"
    else
        mkdir -p logs
        nohup uv run artmind serve >> logs/serve.log 2>&1 &
        echo "artmind serve starting on port {{SERVE_PORT}} (pid $!) — logs/serve.log"
    fi

# stop the query daemon
serve-stop: (_free-port SERVE_PORT "artmind serve")

# restart the query daemon. Every daemon imports the code once at start, so a
# long-lived one keeps answering from the build it booted with — see CLAUDE.md
# "A running daemon serves stale code". This is why the UI recipes below restart
# rather than reuse it.
serve-restart: serve-stop serve-start

# start the query daemon plus the chat web UI (foreground; Ctrl-C stops the UI only)
serve-ui: serve-restart (_free-port CHAT_UI_PORT "artmind chat-ui")
    uv run artmind chat-ui

# start the query daemon plus the admin web UI (foreground; Ctrl-C stops the UI only)
serve-admin-ui: serve-restart (_free-port ADMIN_UI_PORT "artmind admin-ui")
    uv run artmind admin-ui

# ── obsidian (the artmind Obsidian plugin, obsidian/artmind-obsidian/) ───────
#
# A TypeScript plugin that runs the `artmind` CLI with --compact (spec
# docs/superpowers/specs/2026-09-30-obsidian-plugin-design.md). Its toolchain
# is pinned in package-lock.json; its tests run in plain Node (vitest), with
# the CLI's JSON fixtures regenerated by test/test_plugin_fixtures.py.

# install the plugin's pinned dev dependencies, once (npm ci from package-lock.json)
obsidian-plugin-deps:
    cd obsidian/artmind-obsidian && (test -d node_modules || npm ci)

# run the plugin's tests (vitest) and its type check
obsidian-plugin-test: obsidian-plugin-deps
    cd obsidian/artmind-obsidian && npm test && npm run typecheck

# build the plugin's main.js (type check, then esbuild), and stage it in the package (artmind/obsidian_plugin/) for `artmind init` to install
obsidian-plugin-build: obsidian-plugin-deps
    cd obsidian/artmind-obsidian && npm run build
    mkdir -p artmind/obsidian_plugin
    cp obsidian/artmind-obsidian/main.js obsidian/artmind-obsidian/manifest.json obsidian/artmind-obsidian/styles.css artmind/obsidian_plugin/

# build, then copy main.js, manifest.json and styles.css into <vault>/.obsidian/plugins/artmind/  (usage: just obsidian-plugin-install ~/artmind_vaults/my_vault)
obsidian-plugin-install vault: obsidian-plugin-build
    #!/usr/bin/env bash
    set -euo pipefail
    vault="{{ vault }}"
    vault="${vault/#\~/$HOME}"
    if [ ! -d "$vault/.obsidian" ]; then
        echo "$vault is not an Obsidian vault (no .obsidian/ folder)" >&2
        exit 1
    fi
    dest="$vault/.obsidian/plugins/artmind"
    mkdir -p "$dest"
    cp obsidian/artmind-obsidian/main.js obsidian/artmind-obsidian/manifest.json obsidian/artmind-obsidian/styles.css "$dest/"
    echo "Installed into $dest"
    echo "In Obsidian: Settings -> Community plugins -> enable 'artmind'."
    echo "Obsidian Git commits these files; the other laptop gets the plugin with its next pull."

# ── shared primitive ─────────────────────────────────────────────────────────

# Stop the artmind daemon listening on {{port}} so a recipe can rebind it, then
# wait for the socket to clear. The one place this repo kills a daemon.
#
# Identifies the process by the port it holds (that's the actual conflict) and
# then confirms it really is artmind -- never string-matches a command line,
# which would also hit a shell or editor that merely mentions "artmind serve".
#
# strict="1" (default): a foreign process on the port is a hard error, because
#   the caller is about to bind that port and would otherwise fail confusingly.
# strict="0": warn and carry on, for callers that only want artmind's daemons
#   gone (dev-stop-daemons) and don't care who else is on the port.
_free-port port label strict="1":
    #!/usr/bin/env bash
    set -uo pipefail
    for pid in $(lsof -ti ":{{port}}" -sTCP:LISTEN 2>/dev/null || true); do
        case "$(ps -o command= -p "$pid" 2>/dev/null || true)" in
            *artmind*)
                echo "stopping {{label}} on port {{port}} (pid $pid)"
                kill "$pid" 2>/dev/null || true
                for _ in 1 2 3 4 5 6 7 8; do
                    kill -0 "$pid" 2>/dev/null || break
                    sleep 0.25
                done
                kill -0 "$pid" 2>/dev/null && { echo "  forcing pid $pid"; kill -9 "$pid" 2>/dev/null || true; }
                ;;
            *)
                if [ "{{strict}}" = "1" ]; then
                    echo "port {{port}} is held by a non-artmind process (pid $pid) — refusing to kill it" >&2
                    exit 1
                fi
                echo "port {{port}} held by a non-artmind process (pid $pid) — leaving it alone"
                ;;
        esac
    done
    # the socket can linger a moment after the process goes
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        lsof -ti ":{{port}}" -sTCP:LISTEN >/dev/null 2>&1 || exit 0
        sleep 0.2
    done
    exit 0

# ── artmind session ──────────────────────────────────────────────────────────

# export Neo4j graph to a snapshot (end of session)
session-close:
    uv run artmind session close

# wipe Neo4j and restore from latest snapshot (start of session)
session-initiate:
    uv run artmind session initiate --yes

# ── artmind update ───────────────────────────────────────────────────────────

# extract facts and find graph candidates  (usage: just update-draft <domain> "text" [session])
update-draft domain text session="":
    uv run artmind update draft --domain {{ domain }} --text "{{ text }}" {{ if session != "" { "--session " + session } else { "" } }}

# write confirmed facts to Neo4j  (usage: just update-confirm <session> '<resolutions_json>')
update-confirm session resolutions:
    uv run artmind update confirm --session {{ session }} --resolutions '{{ resolutions }}'

# list recent update sessions  (usage: just update-history [domain] [user] [limit])
update-history domain="" user="" limit="20":
    uv run artmind update history {{ if domain != "" { "--domain " + domain } else { "" } }} {{ if user != "" { "--user " + user } else { "" } }} --limit {{ limit }}

# export UserChat nodes to markdown files  (usage: just update-export [domain] [format] [output])
update-export domain="" fmt="sequential" output="data/chats":
    uv run artmind update export {{ if domain != "" { "--domain " + domain } else { "" } }} --format {{ fmt }} --output {{ output }}
