"""Suite-wide hermeticity guard: no test may reach a live Neo4j.

The test suite's own contract (docs/superpowers/plans/2026-07-23-structured-
data-ingestion-plan.md, "Tests are hermetic ... no Neo4j, no network") is
normally upheld per-test, by monkeypatching whichever module-local name a
test's code path resolves ``neo4j_session`` through. That works fine for
tests written *with* a given hook in mind, but it silently stops working the
moment a hook is added deeper in a call path some other, older test already
exercises unmocked — e.g. ``ingest_structured_file``/``refresh_table``
gained a ``project_catalogue()`` call (a real ``DETACH DELETE`` + ``MERGE``)
that dozens of pre-existing fixtures never anticipated. On a dev machine with
a real Neo4j reachable at the configured URI, that is a silent, permanent,
unrecoverable data loss (Neo4j writes have no tmp_path-style teardown).

This autouse, session-independent fixture makes that class of bug structurally
impossible by default: it intercepts the connection primitive itself before
any test body runs, for every test, regardless of whether that test's author
knew a Neo4j-touching call was reachable.

The same "make the hazard structurally impossible" stance covers the *run
folder* (``ARTMIND_HOME``). Several code paths write into it eagerly and by
side effect — ``log_llm_call`` opens ``LLM_CALLS_LOG_FILE`` directly and the
CLI's ``_setup_logger`` adds a loguru sink at ``INGEST_LOG_FILE`` — so any test
that reaches extraction or invokes a CLI command appends to the developer's
real ``~/.artmind/logs/*.log``. That both pollutes the real run folder and, in
a sandbox that denies writes outside a tmp root, fails outright with
``PermissionError``. These paths are resolved *by value* at import (and one is
a frozen default argument), so monkeypatching module globals after the fact
can't reach them. The only robust interception point is the environment
variable the paths are computed from: we repoint ``ARTMIND_HOME`` (and
``ARTMIND_DATA_DIR``) at a throwaway temp dir *before any artmind/paths import*,
so every derived log/data path lands under it. pytest imports this conftest
before any test module, and nothing here imports artmind at module scope, so
this assignment always wins the race.

The machine-wide config file (``paths.MACHINE_CONFIG_ENV``, i.e.
``~/.artmind/config.env`` — docs/vault.md, "Machine-level config") is a third
hazard in the same family: it is deliberately keyed on ``Path.home()``
directly, not ``ARTMIND_HOME``, so it stays one file shared by every vault —
which means the ``ARTMIND_HOME`` redirect above does NOT reach it.
``setup.ensure_machine_config()`` (wired into ``artmind init``) can write this
file, so the developer's real ``HOME`` gets redirected too, for the same
"before any artmind/paths import" reason.

Two separate patch targets are required, not one, because ``neo4j_session``
is captured by ``from artmind.graph_query import neo4j_session`` in multiple
modules — each such import binds its own local name in that module's
namespace, independent of ``artmind.graph_query.neo4j_session`` itself:

- ``artmind.graph_query.neo4j_session`` — patching the origin module also
  covers every caller that resolves ``neo4j_session`` via graph_query's own
  module globals at call time rather than a separate import, which includes
  ``read_session()`` and therefore ``entity_listing()`` (the read path behind
  ``resolve_key`` and the ``query entity-listing`` command).
- ``artmind.structured.catalogue.neo4j_session`` — ``catalogue.py`` imports
  the name directly, so it needs its own patch (mirrors the existing
  per-test pattern in test_structured_catalogue.py).

Individual tests that want to assert on the calls made (e.g.
test_structured_catalogue.py) still monkeypatch these same targets
themselves within the test body — that's fine and takes precedence, since it
runs after (and un-does, for that one test, via the same function-scoped
``monkeypatch`` fixture) this fixture's default stub.
"""

import atexit
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

# ── redirect the run folder before anything imports paths ────────────────────
# Must run at conftest import (module scope), before the deferred artmind
# imports inside the fixtures below — see the module docstring. Force-override
# any real ARTMIND_HOME the developer has exported: tests must never touch it.
_TEST_RUN_ROOT = tempfile.mkdtemp(prefix="artmind-test-home-")
os.environ["ARTMIND_HOME"] = _TEST_RUN_ROOT
os.environ["ARTMIND_DATA_DIR"] = os.path.join(_TEST_RUN_ROOT, "data")
# A vault selected by env (`export ARTMIND_VAULT=<vault>`, which the
# artmind-review skill has the operator run in this very checkout) would make
# `paths.resolve_vault()` point every test at the real vault. Drop it.
os.environ.pop("ARTMIND_VAULT", None)
# Shadow plans (a thread per traced turn) stay off unless a test enables them.
os.environ["ARTMIND_PLAN_SHADOW"] = "0"
# The plan catalogue cache (memory + logs/plan-catalog) is off unless a test opts in.
os.environ["ARTMIND_PLAN_CATALOG"] = "0"
# A developer's exported decision endpoint must never be called by tests.
for _name in ("ARTMIND_DECISION_URL", "ARTMIND_DECISION_MODEL", "ARTMIND_DECISION_API_KEY", "ARTMIND_DECISION_TIMEOUT"):
    os.environ.pop(_name, None)

# ``paths.MACHINE_CONFIG_DIR``/``MACHINE_CONFIG_ENV`` are computed from
# ``Path.home()`` directly, not ``ARTMIND_HOME`` (see module docstring) —
# redirect HOME (and USERPROFILE, for Windows) the same way, before paths.py
# is ever imported, so nothing here can touch the developer's real
# ~/.artmind/config.env.
_TEST_HOME_ROOT = tempfile.mkdtemp(prefix="artmind-test-realhome-")
os.environ["HOME"] = _TEST_HOME_ROOT
os.environ["USERPROFILE"] = _TEST_HOME_ROOT
atexit.register(shutil.rmtree, _TEST_RUN_ROOT, ignore_errors=True)
atexit.register(shutil.rmtree, _TEST_HOME_ROOT, ignore_errors=True)

# Seed the package's default domain schemas into the temp run folder so it
# behaves like a freshly ``init``'d one. Without this, DOMAIN_SCHEMAS_DIR is
# empty and any command that validates ``--domain`` against the available set
# (e.g. ``ingest sync --domain banking``) fails with "Unknown domain" — a
# failure that would not occur on a real seeded ~/.artmind. Plain filesystem
# copy from the checkout (repo/artmind/domains/schemas), no artmind import, so
# conftest import stays cheap and side-effect-light.
_PKG_SCHEMAS = Path(__file__).resolve().parent.parent / "artmind" / "domains" / "schemas"
if _PKG_SCHEMAS.is_dir():
    shutil.copytree(_PKG_SCHEMAS, Path(_TEST_RUN_ROOT) / "domains" / "schemas")

# Same reasoning for the meta-schema contract (domains/meta.yaml, one level
# above schemas/) -- artmind.prompt_builder/schema_validate read it via
# paths.DOMAIN_META_PATH, which resolves under this same temp ARTMIND_HOME.
_PKG_META = Path(__file__).resolve().parent.parent / "artmind" / "domains" / "meta.yaml"
if _PKG_META.is_file():
    shutil.copy2(_PKG_META, Path(_TEST_RUN_ROOT) / "domains" / "meta.yaml")

import pytest


class _NullResult:
    """Stand-in for a neo4j Result over an EMPTY graph.

    It answers the three shapes the code actually uses — ``.data()``,
    ``.single()`` and iteration — with the truthful answer for a graph
    containing nothing: no rows, and no record.

    Note what this fake deliberately does NOT do: it never returns a truthy
    row. A bare ``MagicMock()`` would, for *any* Cypher, which is how a test
    can pass identically whether a query matched the right node, the wrong
    node, or nothing at all. Tests that need to assert on what a query did
    should record the calls (see ``run_side_effect`` in test_update.py and
    test_projection_rebuild.py), not lean on a mock's default truthiness.
    """

    def data(self):
        return []

    def single(self):
        return None

    def consume(self):
        return None

    def __iter__(self):
        return iter(())


class _NullSession:
    def run(self, cypher, **params):
        from _neo4j_recorder import explain_check

        explain_check(cypher)
        return _NullResult()

    def execute_write(self, fn, *args, **kwargs):
        """Run the unit of work against this same null session.

        The commit path is transactional now (`session.execute_write(...)`),
        so a fake that only answers `run` no longer covers it. Passing `self`
        through keeps the fake's contract: every query returns nothing, which
        is what a hermetic test wants.
        """
        return fn(self, *args, **kwargs)

    execute_read = execute_write

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def _null_neo4j_session(*args, **kwargs):
    return _NullSession()


def _refuse_llm_call(model, prompt):
    raise RuntimeError(
        "A test reached artmind.extraction.call_llm. The suite is hermetic — no "
        "network, no local model. Stub the call in the test itself if the path "
        "under test needs one."
    )


import artmind.audio_convert as _audio_convert  # noqa: E402

REAL_RUN_HEX = _audio_convert.run_hex
REAL_HEX_BINARY = _audio_convert.hex_binary


def _refuse_hex(argv, timeout):
    raise AssertionError(
        "a test reached the real hex CLI (artmind.audio_convert.run_hex): stub run_hex in the "
        "test itself, or mark it slow_hex"
    )


@pytest.fixture(autouse=True)
def _no_live_hex(request, monkeypatch):
    """The hex CLI transcribes audio on this machine's model; a hermetic test must never
    run it, and must not depend on whether this machine has it: no hex is found
    (`hex_binary` is None) and `run_hex` refuses, unless the test stubs them.
    `slow_hex` tests opt out (`just dev-test-hex`). `REAL_RUN_HEX` is the real seam."""
    if request.node.get_closest_marker("slow_hex"):
        yield
        return
    import artmind.audio_convert as ac

    monkeypatch.setattr(ac, "run_hex", _refuse_hex)
    monkeypatch.setattr(ac, "hex_binary", lambda env=None: None)
    yield


@pytest.fixture(autouse=True)
def _no_live_index_soffice(monkeypatch):
    """index-lite reads old Office files only when LibreOffice is found; a hermetic test must
    not depend on whether this machine has it, so none is found unless the test stubs
    `convert.soffice`."""
    from artmind.index_lite import convert

    monkeypatch.setattr(convert, "soffice", lambda: None)
    yield


@pytest.fixture(autouse=True)
def _no_live_llm(monkeypatch):
    """Third instance of the hazard ``_no_live_neo4j`` guards, for the LLM.

    The structured ingest pipeline was LLM-free until ``pipeline.py`` gained a
    ``propose_semantics()`` hook. Every pre-existing fixture that ingests a CSV
    (test_db_cli.py, test_structured_*.py) suddenly reached a real ollama call
    and blocked on ARTMIND_OLLAMA_TIMEOUT — the suite went from ~6s to hanging.
    Exactly the drift this file's opening docstring describes: a hook added deep
    in a call path that older tests already exercise unmocked.

    Raising rather than returning a canned string is deliberate: an accidental
    LLM dependency should be loud where nothing catches it, and the ingest hook's
    own try/except already treats an unreachable model as a non-fatal warning,
    which is the behaviour we want to exercise anyway.

    Only ``artmind.extraction.call_llm`` is patched. Modules that bind the name
    at import (``from artmind.extraction import call_llm``, as text2sql does)
    keep their own reference and their existing per-test stubs still apply;
    callers that resolve it at call time — semantics.py — get this guard.
    """
    import artmind.extraction as extraction

    monkeypatch.setattr(extraction, "call_llm", _refuse_llm_call)
    yield


@pytest.fixture(autouse=True)
def _quiet_domain_guard(request, monkeypatch):
    """Keep the unknown-``--domain`` warning out of tests that did not ask for it.

    ``artmind.domain_guard`` flags a domain no schema, table or graph data sits
    under, on stderr and in the command's JSON. Tests routinely invent a domain
    (``journal``, ``fiction``-style fixtures) and then parse ``result.output``,
    which CliRunner interleaves with stderr; whether such a name is "known" would
    depend on which schemas the developer's packaged copy happens to ship. So the
    guard says nothing here, except in a module marked ``real_domain_guard``
    (test_domain_guard.py), which exercises it against stubbed sources.
    """
    if request.node.get_closest_marker("real_domain_guard"):
        yield
        return
    import artmind.domain_guard as domain_guard

    monkeypatch.setattr(domain_guard, "unknown_domain_warnings", lambda domains: [])
    yield


@pytest.fixture(autouse=True)
def _no_live_insights_llm(monkeypatch):
    """Same hazard as ``_no_live_llm``, for insights narration.

    ``artmind.insights.narrate.default_llm`` builds a provider-backed callable;
    ``runner.refresh`` falls back to it when no ``llm`` is injected, and a test
    that forgot to inject one would send its (synthetic, but still) prompts to
    whatever provider the developer has configured. Raising makes the runner's
    "no provider: run without narration" path the default for every test.
    """
    import artmind.insights.narrate as narrate

    def _refuse():
        raise RuntimeError("LLM disabled in tests")

    monkeypatch.setattr(narrate, "default_llm", _refuse)
    yield


@pytest.fixture(autouse=True)
def _data_model_current(request, tmp_path_factory, monkeypatch):
    """The data-model gate (spec 2026-11-15 §8.1) sees a vault that is current.

    ``artmind.data_model.MODEL_FILE`` would otherwise be the developer's real run
    folder. ``test_data_model.py`` opts out and builds its own states.
    """
    if request.module.__name__.endswith("test_data_model"):
        return
    import artmind.data_model as dm

    model_file = tmp_path_factory.mktemp("data_model") / "data_model.yaml"
    model_file.write_text(f"version: {dm.CURRENT}\n")
    monkeypatch.setattr(dm, "MODEL_FILE", model_file)
    monkeypatch.setattr(dm, "_warned", False)
    # The graph marker: hermetic tests have no Neo4j, and a graph is "current" here.
    monkeypatch.setattr(dm, "read_graph_version", lambda stamp_fresh=False: dm.CURRENT)


@pytest.fixture(autouse=True)
def _no_live_registry_db(tmp_path, monkeypatch):
    """Same hazard as ``_no_live_neo4j`` below, for the SQLite registry.

    ``artmind.db`` resolves ``DB_PATH`` from ``paths`` at import, defaulting to
    ``$ARTMIND_DATA_DIR/document_registry.db`` — a real user's data. Most tests
    monkeypatch ``db.DB_PATH`` themselves, but that is per-test discipline, and
    a test that merely imports ``_get_db`` and calls it (test_db_update.py did
    exactly this) silently reads and WRITES the developer's live registry.
    Observed on this machine: 5 bogus update_sessions and 465 update_drafts
    rows ("Alice is the CEO", alice@example.com), three more appended per run
    since 2026-07-16.

    Redirecting the module global for every test makes the whole class
    impossible. Tests that set ``db.DB_PATH`` themselves still win: the same
    function-scoped ``monkeypatch`` applies their value after this fixture's.
    """
    import artmind.db as db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_registry.db")
    yield


@pytest.fixture(autouse=True)
def _no_live_structured_text_export(tmp_path, monkeypatch):
    """Same hazard as ``_no_live_registry_db`` above, for the structured
    store's text export: ``pipeline.py``'s ``ingest_structured_file``/
    ``refresh_table`` now write CSV + ``manifest.json`` to
    ``paths.STRUCTURED_TEXT_DIR`` on every call (best-effort, but still a
    real filesystem write). Left unpatched, every structured-store test in
    the session would share and mutate one directory instead of each getting
    its own isolated ``tmp_path``.
    """
    import paths

    monkeypatch.setattr(paths, "STRUCTURED_TEXT_DIR", tmp_path / "test_structured_text")
    yield


@pytest.fixture(autouse=True)
def _no_staleness_cache(monkeypatch):
    """The query staleness line is cached for a short TTL; most tests change
    the graph or git between calls, so off by default (`test_staleness_cache.py`
    sets the TTL itself)."""
    import artmind.vault_sync as vs

    monkeypatch.setattr(vs, "STALENESS_CACHE_TTL_S", 0.0)
    yield


@pytest.fixture(autouse=True)
def _no_live_neo4j(monkeypatch):
    import artmind.graph_query as graph_query

    monkeypatch.setattr(graph_query, "neo4j_session", _null_neo4j_session)

    try:
        import artmind.structured.catalogue as catalogue
    except ImportError:
        # openpyxl (or another structured-store dependency) may be absent in
        # a minimal test environment; the structured suite already skips
        # itself via pytest.importorskip in that case.
        catalogue = None
    if catalogue is not None:
        monkeypatch.setattr(catalogue, "neo4j_session", _null_neo4j_session)

    yield


# ── shared ingest fixtures (artmind.ingest) ───────────────────────────────────
# Originally local to test_ingest_binary_derived.py; moved here so
# test_external_docs.py can reuse them without a second definition.


def _init_git_repo(path):
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)


@pytest.fixture()
def ingest_env(tmp_path, monkeypatch):
    """A temp vault + git repo + registry, with artmind.ingest's module
    globals (`ARTMIND_VAULT_DIR`, `ORIGINALS_DIR`, `MARKDOWNS_DIR`) pointed at
    it. `source` is deliberately OUTSIDE the vault dir this fixture creates —
    tests that want a vault-resident source build one inside `vault` instead.

    `ORIGINALS_DIR`/`MARKDOWNS_DIR` are nested under `vault/.artmind/data/...`,
    matching production (`paths.py`: `ARTMIND_DATA_DIR` is `VaultLayout.data_dir`
    when a vault is configured) — a binary's converted markdown is committed
    into the vault repo, so it must actually live inside it.
    """
    import artmind.ingest as ing

    vault = tmp_path / "vault"
    vault.mkdir()
    _init_git_repo(vault)

    monkeypatch.setattr(ing, "ARTMIND_VAULT_DIR", vault)
    import artmind.document_identity as di
    import artmind.vault_git as vg

    monkeypatch.setattr(di, "ARTMIND_VAULT_DIR", vault)
    monkeypatch.setattr(vg, "ARTMIND_VAULT_DIR", vault)

    import artmind.db as db

    monkeypatch.setattr(db, "DB_PATH", vault / ".artmind" / "data" / "document_registry.db")

    originals = vault / ".artmind" / "data" / "documents" / "originals"
    markdowns = vault / ".artmind" / "data" / "documents" / "markdowns"
    originals.mkdir(parents=True)
    markdowns.mkdir(parents=True)
    monkeypatch.setattr(ing, "ORIGINALS_DIR", originals)
    monkeypatch.setattr(ing, "MARKDOWNS_DIR", markdowns)
    monkeypatch.setattr(ing, "KG_DIR", vault / ".artmind" / "data" / "kg")

    source = tmp_path / "incoming" / "deck.pptx"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"fake binary v1")

    return vault, source


def stage_as_extracted(kg_dir, file_result, domain="general"):
    """Write the `document.json` `extract_kg` stages for `file_result` --
    identity, version and the ingest's `provenance` -- without running an
    extraction. Since spec 2026-09-26 R6 that file, not the note, is the
    baseline the next ingest versions against."""
    import json
    from pathlib import Path

    import artmind.ingest as ing

    folder = ing._document_staging_dir(domain, Path(file_result["registered_path"]), file_result.get("artmind_id") or "")
    folder.mkdir(parents=True, exist_ok=True)
    document = {"id": file_result["artmind_id"], "version": file_result["version"], **file_result["provenance"]}
    (folder / "document.json").write_text(json.dumps(document, indent=2), encoding="utf-8")
    return folder


def _fake_docling(body_by_call):
    """Return a `_convert_binary_via_docling` stand-in yielding successive
    bodies from `body_by_call` (a list), one per call."""
    calls = iter(body_by_call)

    def _convert(dest_path, image_model, **kwargs):
        return next(calls), {}

    return _convert


@pytest.fixture(autouse=True)
def _no_background_catalogue_health():
    """A test that starts a server lifespan enables the catalogue's background health
    refresh; it must not stay on for the next test (a stray thread would read its fakes)."""
    from artmind.catalogue import refresh

    refresh.reset()
    yield
    refresh.reset()


def strip_document_context(text: str) -> str:
    """`text` without a leading document-context block (`ingest.with_document_context`):
    the passage a chunk step was given."""
    from artmind import document_context as dc

    head, sep, passage = text.partition(dc.PASSAGE_LINE + "\n\n")
    return passage if sep and head.startswith(dc.CONTEXT_HEADING) else text


@pytest.fixture(autouse=True)
def _no_live_port_probes(tmp_path, monkeypatch):
    """The vault registry (spec 2026-12-12) probes 127.0.0.1 when it allocates a port
    (`port_in_use`) and asks `/health` (`probe_health`); `init` and `vault new` now
    register. No test may depend on what this machine happens to have listening, so both
    seams answer "nothing there", and the registry file is per test (HOME is already a
    temp dir, but one shared by every test, so allocations would leak between tests)."""
    from artmind import vault_registry

    path = tmp_path / "machine-home" / "vaults.yaml"
    monkeypatch.setattr(vault_registry, "registry_file", lambda: path)
    monkeypatch.setattr(vault_registry, "port_in_use", lambda port: False)
    monkeypatch.setattr(vault_registry, "probe_health", lambda port: None)


@pytest.fixture(autouse=True)
def _no_preprocess_provider(monkeypatch):
    """Spec 2026-12-05 §6: a preprocess LLM step never reaches a provider in tests. The seam
    answers None (the step keeps its input); a test that needs answers patches it."""
    import artmind.preprocess.llm_step as llm_step

    monkeypatch.setattr(llm_step, "_preprocess_llm", lambda model, prompt: None)


@pytest.fixture(autouse=True)
def _stub_summary_llm(request, monkeypatch):
    """Spec 2026-11-01 §1.2: every extract_kg now asks the LLM for summaries. Tests
    never reach a provider: the seam answers 'summary of <step>'. A test that needs
    the real seam takes `real_summary_llm`."""
    if "real_summary_llm" in request.fixturenames:
        return
    import artmind.ingest as ing

    monkeypatch.setattr(ing, "_summary_llm", lambda step, model, prompt, debug_dir: {"summary": f"summary of {step}"})


@pytest.fixture()
def real_summary_llm():
    return None


@pytest.fixture(autouse=True)
def _builtin_text2sql(monkeypatch):
    """Hermetic text2sql: never delegate to an installed sql-browser (artmind/sql_browser.py).
    Tests that exercise the delegation set ARTMIND_TEXT2SQL_ENGINE themselves."""
    monkeypatch.setenv("ARTMIND_TEXT2SQL_ENGINE", "builtin")


@pytest.fixture(autouse=True)
def _docling_models_online(monkeypatch):
    """A docling run's environment must not depend on this machine's Hugging Face cache
    (artmind/docling_models.py): offline mode off unless a test asks for it."""
    monkeypatch.setenv("ARTMIND_DOCLING_OFFLINE", "off")


@pytest.fixture(autouse=True)
def _cypher_explain_check(monkeypatch):
    """Opt-in (`ARTMIND_TEST_CYPHER_VAULT=<vault>`, `just dev-test-cypher <vault>`): every query a test
    hands to a fake session (the recorders, `_NullSession`, a `MagicMock` session's `run`) is also
    EXPLAINed on that vault's Neo4j, and a syntax error fails the test. EXPLAIN plans without running, so
    the vault's data is never read or written. Off by default: the suite stays hermetic."""
    import _neo4j_recorder as rec

    if not os.environ.get(rec.EXPLAIN_VAULT_ENV):
        yield
        return
    from unittest import mock

    original = mock.NonCallableMock.__getattr__

    def getattr_(self, name):
        attr = original(self, name)
        if name == "run" and isinstance(attr, mock.Mock) and not getattr(attr, "_explain_wrapped", False):
            inner = attr.side_effect

            def side_effect(*args, **kwargs):
                if args:
                    rec.explain_check(args[0])
                if inner is None:
                    return mock.DEFAULT
                return inner(*args, **kwargs) if callable(inner) else next(iter([inner]))

            if inner is None or callable(inner):
                attr.side_effect = side_effect
                attr._explain_wrapped = True
        return attr

    monkeypatch.setattr(mock.NonCallableMock, "__getattr__", getattr_)

    # Many tests replace `graph_query._run_read_query` itself, so their Cypher never reaches a session.
    # Wrap whatever replaces it (setattr on the module) so that seam is checked too.
    import artmind.graph_query as gq

    original_setattr = monkeypatch.setattr

    def _checked(fake):
        def checked(cypher, *args, **kwargs):
            rec.explain_check(cypher)
            return fake(cypher, *args, **kwargs)
        return checked

    def setattr_(*args, **kwargs):
        args = list(args)
        if len(args) >= 3 and args[0] is gq and args[1] == "_run_read_query" and callable(args[2]):
            args[2] = _checked(args[2])  # setattr(module, "name", fake)
        elif len(args) == 2 and args[0] == "artmind.graph_query._run_read_query" and callable(args[1]):
            args[1] = _checked(args[1])  # setattr("module.name", fake)
        return original_setattr(*args, **kwargs)

    monkeypatch.setattr = setattr_
    start = len(rec.EXPLAIN_FAILURES)
    yield
    failures = rec.EXPLAIN_FAILURES[start:]
    if failures:
        pytest.fail("Cypher that Neo4j rejects:\n" + "\n\n".join(
            f"{msg}\n--- query ---\n{q.strip()[:1500]}" for q, msg in failures), pytrace=False)


def pytest_terminal_summary(terminalreporter):
    """With the opt-in EXPLAIN check on, say how many distinct queries Neo4j parsed, so a run that
    quietly checked nothing cannot pass for a clean one."""
    import _neo4j_recorder as rec

    if os.environ.get(rec.EXPLAIN_VAULT_ENV):
        bad = sum(1 for e in rec._explained.values() if e)
        terminalreporter.write_line(f"cypher explain check: {len(rec._explained)} distinct queries, {bad} rejected")


@pytest.fixture(autouse=True)
def _image_description_cache(tmp_path, monkeypatch):
    """The image description cache (artmind/image_descriptions.py) per test, never the real data dir."""
    import artmind.image_descriptions as idesc

    from artmind import note_images

    note_images._reset_index()
    folder = tmp_path / "_image_descriptions"
    monkeypatch.setattr(idesc, "cache_dir", lambda: folder)
