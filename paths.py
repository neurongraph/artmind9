"""Runtime paths for artmind, rooted at a config-driven run folder.

Two independent roots decouple artmind from the source checkout:

- ``ARTMIND_HOME`` (default ``~/.artmind``) — the *run folder*: config (.env),
  skills, domain schemas, and logs. Needed by every command (query/serve/web-ui).
- ``ARTMIND_DATA_DIR`` (default ``~/artmind_data``) — *ingestion-only* data
  (originals, markdowns, registry db, jobs, kg staging, snapshots). A pure
  query/serve host never touches it and may omit it entirely.

``ARTMIND_HOME`` cannot itself live in ``.env`` (it is how we *find* ``.env``),
so it comes from the real environment or the default. The run-folder ``.env``
is loaded here at import so ``ARTMIND_DATA_DIR`` and other config are visible
when the constants below are computed; already-set environment variables win.
"""

import os
import sys
from collections.abc import Iterable
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

# ── run folder root ────────────────────────────────────────────────────────────
_SELF_DIR = Path(__file__).resolve().parent  # repo root (dev) or site-packages (wheel)

from artmind.vault import CONFIG_KEYS_ENV, VaultLayout, drop_inherited_config, resolve_vault

# ── config keys inherited from a parent artmind process ───────────────────────
# Config files are loaded into os.environ (below), so a child process inherits
# their values looking exactly like real environment variables -- and a real
# environment variable beats every config file. A child that runs in ANOTHER
# vault (an agent's Bash after `cd`) would then use the parent vault's graph.
# So a parent names the keys that came from config files (`child_env()`), and a
# child drops them here, before anything reads the environment, and loads its
# own vault's files. The values stay in the environment for the programs in
# between (the agent runtimes read API keys from it).
drop_inherited_config()
_REAL_ENV_KEYS = frozenset(os.environ)

# ── vault discovery ───────────────────────────────────────────────────────────
# A vault is a directory containing `.artmind/` (docs/vault.md). When we are
# inside one, every path below is a position inside it. When we are not, we fall
# back to the pre-vault layout unchanged, so existing installs and the test
# suite keep working while the migration proceeds file by file.
ARTMIND_VAULT_DIR = resolve_vault()

# ARTMIND_VAULT_DIR used to SELECT the vault; it is now an output of discovery.
# Existing .env files still set it, where it is read by nobody -- a silent no-op
# is the worst shape for a config change, so say so once, on stderr (stdout
# carries --compact JSON that callers parse).
if os.environ.get("ARTMIND_VAULT_DIR"):
    print(
        "artmind: ARTMIND_VAULT_DIR is no longer read -- the vault is found by "
        "walking up from the current directory for .artmind/vault.yaml. "
        "Use ARTMIND_VAULT (or --vault) to point elsewhere, and remove "
        "ARTMIND_VAULT_DIR from your config.",
        file=sys.stderr,
    )
_LAYOUT = VaultLayout(ARTMIND_VAULT_DIR) if ARTMIND_VAULT_DIR else None

# ARTMIND_HOME remains the raw escape hatch, above vault discovery: CLAUDE.md
# documents it and test/conftest.py repoints it at a temp dir for the whole
# suite, which must keep working whether or not a vault is in play.
if os.environ.get("ARTMIND_HOME"):
    ARTMIND_HOME = Path(os.environ["ARTMIND_HOME"]).expanduser().resolve()
elif _LAYOUT is not None:
    ARTMIND_HOME = _LAYOUT.artmind_dir
else:
    ARTMIND_HOME = (Path.home() / ".artmind").resolve()

# ARTMIND_AGENT_CWD: the directory an agent process (claude-sdk, ACP) should be
# run in so it resolves `.claude/skills/` and `.opencode/agent/` correctly.
# NOT the same as ARTMIND_HOME once a vault is in play: `.claude/skills/` and
# `.opencode/agent/` are symlinked into the *vault root* (VaultLayout.skills_dir,
# VaultLayout.opencode_agents_dir), one level above `ARTMIND_HOME` (the vault's
# `.artmind/`) -- see docs/vault.md, "Skills and agent modes". Outside a vault,
# both live directly under the machine home, so ARTMIND_HOME is already correct.
ARTMIND_AGENT_CWD = _LAYOUT.root if _LAYOUT is not None else ARTMIND_HOME

# ── config, loaded MOST SPECIFIC FIRST ────────────────────────────────────────
# `override=False` means an already-set key wins, so reading the vault's own
# config before the machine's is what makes the vault override the machine
# rather than the reverse. Real environment variables were set before either and
# therefore beat both.
#
# Secrets stay machine-wide because a vault is a repo you may push: the line is
# "secrets and models belong to the machine; knowledge belongs to the vault"
# (docs/vault.md).
#
# There is deliberately NO implicit fallback to a checkout-local .env: it
# silently loaded another knowledge base's config -- credentials and graph
# included -- whenever a run folder had none of its own.
MACHINE_CONFIG_DIR = (Path.home() / ".artmind").resolve()
MACHINE_CONFIG_ENV = MACHINE_CONFIG_DIR / "config.env"

# Keys that belong to a VAULT's own config.env, never the machine-wide one
# (docs/vault.md, "Machine-level config") -- once a real vault is in play,
# these "disappear as concepts... every one of them is now a position inside
# the vault." The load-order comment above promises the vault's config.env
# overrides the machine's, but that only holds for a key BOTH files set; a
# vault's own config.env leaves ARTMIND_DATA_DIR/VAULT_DIR/ARCHIVE_DIR
# commented out by default (correctly deferring to the vault-relative
# default), so a machine config.env carrying one anyway -- e.g. copied
# wholesale from an old pre-vault .env, exactly what `just dev-install`
# seeded before this file existed -- silently wins with no vault-side value
# to beat it: ingestion writes outside the vault, `git add` then fails
# because the file landed outside the repo, with no diagnostic pointing at
# the actual cause. Filtered out when loading MACHINE_CONFIG_ENV specifically
# (never the vault's own config.env, which is exactly where these belong).
_VAULT_ONLY_ENV_KEYS = (
    "ARTMIND_KG_NEO4J_URI", "ARTMIND_KG_NEO4J_USERNAME",
    "ARTMIND_KG_NEO4J_PASSWORD", "ARTMIND_KG_NEO4J_DATABASE",
    "ARTMIND_DATA_DIR", "ARTMIND_VAULT_DIR", "ARTMIND_ARCHIVE_DIR",
)

LOADED_ENV_FILES: "list[Path]" = []
_candidates = [
    ARTMIND_HOME / "config.env",   # this vault
    ARTMIND_HOME / ".env",         # legacy run folder, still honoured
    MACHINE_CONFIG_ENV,            # machine-wide identity
]
if os.environ.get("ARTMIND_ALLOW_REPO_ENV", "").strip().lower() in ("1", "true", "yes"):
    _candidates.append(_SELF_DIR / ".env")
for _candidate in _candidates:
    if not _candidate.is_file() or _candidate in LOADED_ENV_FILES:
        continue
    if _LAYOUT is not None and _candidate == MACHINE_CONFIG_ENV:
        _values = dotenv_values(_candidate)
        _leaked = sorted(
            k for k in _VAULT_ONLY_ENV_KEYS if _values.get(k) and k not in os.environ
        )
        if _leaked:
            print(
                f"artmind: ignoring vault-scoped key(s) in machine-wide {_candidate} "
                f"while inside a vault: {', '.join(_leaked)} -- these belong in this "
                f"vault's own .artmind/config.env instead (docs/vault.md, "
                f"\"Machine-level config\").",
                file=sys.stderr,
            )
        for _k, _v in _values.items():
            if _k not in _VAULT_ONLY_ENV_KEYS and _v is not None and _k not in os.environ:
                os.environ[_k] = _v
    else:
        load_dotenv(_candidate, override=False)
    LOADED_ENV_FILES.append(_candidate)

# Retained for backward compatibility. Prefer LOADED_ENV_FILES, which reports
# every file read rather than just the first.
ENV_FILE = LOADED_ENV_FILES[0] if LOADED_ENV_FILES else ARTMIND_HOME / ".env"

#: What the config files put into os.environ: key -> value as loaded.
CONFIG_ENV_VALUES: "dict[str, str]" = {
    k: v for k, v in os.environ.items() if k not in _REAL_ENV_KEYS
}

# `ARTMIND_PREFER_IPV4` (artmind/net_prefs.py): applied once the config files
# are in os.environ, so every artmind process (CLI, worker, serve, web UIs)
# takes it from config.env. Off unless set.
if os.environ.get("ARTMIND_PREFER_IPV4"):
    from artmind.net_prefs import apply as _apply_ipv4_preference

    _apply_ipv4_preference()


def config_keys_marker(exclude: "Iterable[str]" = ()) -> "dict[str, str]":
    """The variable telling an artmind child which inherited keys are config-file
    values rather than the user's environment (see CONFIG_KEYS_ENV), as a
    one-item dict to merge into a child's env; empty when there are none.

    Left out, because someone set them on purpose and the child should see
    them as set: a key this process changed since loading, and every key in
    ``exclude`` (the explicit values a caller passes the child)."""
    skip = set(exclude)
    keys = sorted(
        k for k, v in CONFIG_ENV_VALUES.items() if k not in skip and os.environ.get(k) == v
    )
    return {CONFIG_KEYS_ENV: ",".join(keys)} if keys else {}


def child_env() -> "dict[str, str]":
    """os.environ for a child process that may run artmind, possibly in
    another vault: everything, plus the marker naming the config-file keys."""
    return {**os.environ, **config_keys_marker()}

# ── ingestion data root (query never touches this) ─────────────────────────────
if os.environ.get("ARTMIND_DATA_DIR"):
    ARTMIND_DATA_DIR = Path(os.environ["ARTMIND_DATA_DIR"]).expanduser().resolve()
elif _LAYOUT is not None:
    ARTMIND_DATA_DIR = _LAYOUT.data_dir
else:
    ARTMIND_DATA_DIR = (Path.home() / "artmind_data").resolve()

# ── archive root (docs archive's ONLY output; the only copy of archived content) ─
# One layout for every mode (vault, env overrides, bare `~/.artmind`): the
# constants below are projections of it, so a path is spelled out once, in
# artmind/vault.py. Outside a vault `root` is a placeholder and only the
# run-folder and data-dir properties are read.
_RUN = VaultLayout(ARTMIND_VAULT_DIR or ARTMIND_HOME, home=ARTMIND_HOME, data=ARTMIND_DATA_DIR)

# Deliberately its own root, NOT under ARTMIND_DATA_DIR: a data-dir wipe (a
# routine, low-stakes reset per docs/stores-and-repos.md) must not destroy
# archived documents, which have no other copy anywhere. Excluded from
# `artmind snapshot` on the same principle (see unified_snapshot.py).
ARTMIND_ARCHIVE_DIR = Path(
    os.environ.get("ARTMIND_ARCHIVE_DIR") or (Path.home() / "artmind_archive")
).expanduser().resolve()

# ── default vaults root (`artmind vault new` places vaults here) ───────────────
# `vault new NAME` puts vaults at ARTMIND_VAULTS_DIR/NAME unless --dir is given.
# Set this (env var or ~/.artmind/config.env) to move all new vaults somewhere
# other than ~/artmind_vaults. Existing vaults are not moved; each is found by
# walking up from the current directory (or ARTMIND_VAULT) regardless of this
# setting.
ARTMIND_VAULTS_DIR = Path(
    os.environ.get("ARTMIND_VAULTS_DIR") or (Path.home() / "artmind_vaults")
).expanduser().resolve()

# ── package-shipped seed defaults (read-only; copied into the run folder) ──────
PACKAGE_SKILLS_DIR = _SELF_DIR / "artmind" / "skills"
PACKAGE_SCHEMAS_DIR = _SELF_DIR / "artmind" / "domains" / "schemas"
# One level ABOVE domains/schemas/ -- deliberately outside every `*_schema.yaml`
# glob (cli.py's `_get_available_domains`, harmonizer.py's `harmonize_all`,
# schema_reference.py's `list_schema_families`/`find_family_schemas`), so it is
# never enumerated as if it were a domain named "_meta".
PACKAGE_META_YAML = _SELF_DIR / "artmind" / "domains" / "meta.yaml"
PACKAGE_ENV_EXAMPLE = _SELF_DIR / "artmind" / "env.example"
# opencode/ACP persona; opencode reads .opencode/agent/ (and .claude/skills/)
# relative to its cwd, i.e. ARTMIND_AGENT_CWD -- the run folder outside a
# vault, the vault root (symlinked in by scaffold_vault) inside one.
PACKAGE_OPENCODE_DIR = _SELF_DIR / "artmind" / "opencode"
# The built Obsidian plugin (main.js, manifest.json, styles.css), staged here by
# `just obsidian-plugin-build` -- a build output, gitignored, never edited.
# `artmind init` installs it into the vault's .obsidian/plugins/artmind/.
PACKAGE_OBSIDIAN_PLUGIN_DIR = _SELF_DIR / "artmind" / "obsidian_plugin"

# ``PROJECT_ROOT`` retained for backward compatibility (worker.py, ingest.py).
PROJECT_ROOT = _SELF_DIR

# ── config / query side (under ARTMIND_HOME) ───────────────────────────────────
DOMAIN_SCHEMAS_DIR = _RUN.schemas_dir
DOMAIN_META_PATH = _RUN.meta_yaml
# Declarative table -> graph mappings (`ingest table2graph`). A sibling of
# schemas/, not inside it: every `*_schema.yaml` glob (and the snapshot's
# `*.yaml` curation glob) would otherwise have to learn to skip them. Never
# seeded by `init` -- a mapping names a specific table, so it is user data.
TABLE_MAPPINGS_DIR = _RUN.table_mappings_dir
# kg_views: saved queries, one folder each. User-authored and committed; never
# seeded or overwritten by `init`/`setup`.
DOMAIN_VIEWS_DIR = _RUN.views_dir
# Topic plans (spec 2026-11-10 §5.1): one folder each, {plan.yaml, SKILL.md},
# shaped like a saved view. Committed with the vault; never seeded.
DOMAIN_TOPIC_PLANS_DIR = _RUN.topic_plans_dir
# Preprocess recipes (spec 2026-12-05 §4.1): one folder each, {preprocess.yaml, <step>.md},
# shaped like a saved view. Committed with the vault; never seeded.
DOMAIN_PREPROCESS_DIR = _RUN.preprocess_dir
# text2sql metadata (spec 2026-11-07 Feature 2), in sql-browser's sidecar format: one
# <domain>.meta.yaml per domain, user-authored and committed; never seeded. Generated
# files (e.g. the mart's <domain>.mart.meta.yaml) sit beside it and are merged per call.
DOMAIN_METADATA_DIR = _RUN.metadata_dir
# The mart (spec 2026-11-10-mart-design §5): one <domain>.yaml declaration per domain,
# versioned like views. Committed with the vault; never seeded.
DOMAIN_MART_DIR = _RUN.mart_dir

# Insights tuning (spec 2026-10-17 §4.3): one <domain>.yaml per domain. User
# data like views -- never seeded -- and outside schemas/ so tuning a detector
# never changes projection.schema_set_hash().
DOMAIN_INSIGHTS_DIR = _RUN.insights_config_dir
# `query plan` per-domain config (spec 2026-10-22 §4.5): one <domain>.yaml each.
# User data like views and insights tuning -- never seeded -- and outside
# schemas/ so it never changes projection.schema_set_hash().
DOMAIN_PLAN_DIR = _RUN.plan_dir
# Domain vocabularies (spec 2026-12-10 §10.1): one <domain>.yaml per domain, the reviewed list
# of named things a domain knows. User data like views -- never seeded -- and outside schemas/
# so a review decision never changes projection.schema_set_hash().
DOMAIN_VOCABULARY_DIR = _RUN.vocabulary_dir
LOGS_DIR = _RUN.logs_dir
# Human curation and the data-model marker sit in the run folder, beside the
# schemas (a vault's `.artmind/`). Same file either way; the layout names it.
SAME_AS_FILE = _RUN.same_as
DATA_MODEL_FILE = _RUN.data_model
# Review dossiers (docs/superpowers/specs/2026-10-11-query-review-loop-design.md
# §8.1): <vault>/.artmind/reviews/ in a vault -- committed with the vault's
# private repo, never ingested (the note walk skips dot-dirs) -- else
# ~/.artmind/reviews/. They hold private corpus evidence.
REVIEWS_DIR = _RUN.reviews_dir

# Insights snapshots (spec 2026-10-17 §9.1): <vault>/.artmind/insights/<domain>/
# in a vault, committed with its private repo; private corpus content.
INSIGHTS_DIR = _RUN.insights_dir

# Topic pages (spec 2026-11-01 §3.5): <vault>/_Topics/<slug>.md, visible in
# Obsidian, committed with the vault, never ingested (ingest.NEVER_INGESTED).
# None outside a vault: `artmind topic build` then needs --out.
TOPICS_DIR = _RUN.topics_dir if ARTMIND_VAULT_DIR else None
INGEST_LOG_FILE = LOGS_DIR / "artmind_ingestion.log"
QUERY_LOG_FILE = LOGS_DIR / "artmind_query.log"
LLM_CALLS_LOG_FILE = LOGS_DIR / "llm_calls.log"
WORKER_LOG = LOGS_DIR / "artmind_worker.log"

# ── ingestion side (under ARTMIND_DATA_DIR) ────────────────────────────────────
DATA_DIR = ARTMIND_DATA_DIR
DOCUMENTS_DIR = _RUN.documents_dir
ORIGINALS_DIR = _RUN.originals_dir
MARKDOWNS_DIR = _RUN.markdowns_dir
DB_PATH = _RUN.registry_db
JOBS_DIR = _RUN.jobs_dir
KG_DIR = _RUN.kg_dir
REFINE_DIR = _RUN.refine_dir
GRAPH_SNAPSHOT_DIR = _RUN.graph_snapshot_dir
# Beside state.json under ARTMIND_HOME (a vault's `.artmind/`), not under
# DATA_DIR (a vault's `.artmind/data/`): the gitignore block covers
# `.artmind/worker.pid` but not `.artmind/data/worker.pid`, and since the
# worker never unlinks this file (item 1, vault-sync-completion review), an
# untracked path here would be committed by Obsidian Git, conflict between
# machines, and have its inode swapped out from under the flock liveness
# check on every pull.
WORKER_PID_FILE = _RUN.worker_pid
STRUCTURED_DIR = _RUN.structured_dir   # DuckDB catalog + <domain>/<table>.parquet
STRUCTURED_SNAPSHOT_DIR = _RUN.structured_snapshot_dir   # db backup/restore .tar.gz files
STRUCTURED_TEXT_DIR = _RUN.structured_text_dir   # db export-text/reindex CSV + manifest.json
# Graph-only curation made to travel (spec 2026-09-26 §7, D6): one JSON file
# per record, `curation/<kind>/<id>.json` -- committed, so a machine with its
# own Neo4j rebuilds the same curation from the vault (`artmind.curation_records`).
CURATION_DIR = _RUN.curation_dir
