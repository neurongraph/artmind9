# test/_neo4j_recorder.py
"""A fake Neo4j session/transaction that records every query.

Tests assert on `calls` (cypher, params): which query ran and what it was sent.
`respond(cypher, params)` returns the rows for one call (default: none).
"""


import os
from pathlib import Path

#: Opt-in (`just dev-test-cypher <vault>`): every query a Recorder sees is also sent to that vault's
#: Neo4j as `EXPLAIN`, which parses and plans it but never runs it. A syntax error fails the test that
#: built the query (`conftest._cypher_explain_check`). Only syntax counts: a missing parameter, label or
#: procedure is the fake's doing, not the query's.
EXPLAIN_VAULT_ENV = "ARTMIND_TEST_CYPHER_VAULT"
EXPLAIN_FAILURES: list[tuple[str, str]] = []
_explained: dict[str, str | None] = {}
_driver = None


def _vault_settings(vault: str) -> dict[str, str]:
    settings = {}
    for line in (Path(vault).expanduser() / ".artmind" / "config.env").read_text().splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.startswith("ARTMIND_KG_NEO4J_"):
            settings[key.removeprefix("ARTMIND_KG_NEO4J_")] = value.strip().strip("'\"")
    return settings


def explain_check(cypher: str) -> None:
    global _driver
    vault = os.environ.get(EXPLAIN_VAULT_ENV)
    if not vault or not isinstance(cypher, str) or not cypher.strip():
        return
    if cypher not in _explained:
        from neo4j import GraphDatabase
        from neo4j.exceptions import CypherSyntaxError, Neo4jError

        settings = _vault_settings(vault)
        if _driver is None:
            _driver = GraphDatabase.driver(settings["URI"], auth=(settings.get("USERNAME", "neo4j"),
                                                                  settings["PASSWORD"]))
        error = None
        try:
            with _driver.session(database=settings.get("DATABASE") or "neo4j") as session:
                session.run("EXPLAIN " + cypher).consume()
        except CypherSyntaxError as exc:
            error = str(exc.message or exc)[:300]
        except Neo4jError as exc:
            if (exc.code or "").endswith("Statement.SyntaxError"):
                error = str(exc.message or exc)[:300]
        _explained[cypher] = error
    if _explained[cypher]:
        EXPLAIN_FAILURES.append((cypher, _explained[cypher]))


class FakeResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def data(self):
        return list(self._rows)

    def single(self):
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)

    def consume(self):
        return None


class Recorder:
    def __init__(self, respond=None):
        self.calls: list[tuple[str, dict]] = []
        self._respond = respond or (lambda cypher, params: [])

    def run(self, cypher, **params):
        self.calls.append((cypher, params))
        explain_check(cypher)
        return FakeResult(self._respond(cypher, params))

    def queries_containing(self, fragment: str) -> list[tuple[str, dict]]:
        return [(c, p) for c, p in self.calls if fragment in c]

    # context-manager form so it can stand in for `neo4j_session()` / `read_session()`
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False
