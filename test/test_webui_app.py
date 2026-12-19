"""Route tests for the web UI FastAPI app, with a fake agent backend."""

import json

import pytest
from fastapi.testclient import TestClient
from jinja2.exceptions import TemplateNotFound

from artmind.webui.app import create_app
from artmind.webui.sessions import SessionRegistry


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    # Chat turns are recorded in the registry DB. Without this, conversation
    # "tab-1" would leak history from one test into the next and trigger replay.
    import artmind.db as db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "reg.db")


class FakeBackend:
    """Replays a canned UI-event sequence for one turn."""

    def __init__(self, backend: str = "claude-sdk"):
        self.backend = backend
        self.connected = False
        self.prompts: list[str] = []
        self.interrupted = False

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.connected = False

    async def query(self, prompt):
        self.prompts.append(prompt)

    async def interrupt(self):
        self.interrupted = True

    async def receive_events(self):
        yield {"type": "text_delta", "text": "Hi"}
        yield {"type": "turn_done", "turns": 1, "duration_s": 1.0, "cost": 0.01}


def _client() -> tuple[TestClient, SessionRegistry]:
    registry = SessionRegistry(client_factory=FakeBackend)
    app = create_app(registry=registry)
    return TestClient(app), registry


def _parse_sse(body: str) -> list[dict]:
    return [
        json.loads(line[len("data: "):])
        for line in body.splitlines()
        if line.startswith("data: ")
    ]


def test_index_serves_html():
    client, _ = _client()
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]


@pytest.mark.parametrize("template_name", ["index.html", "admin.html"])
def test_pages_version_static_assets_by_mtime(template_name):
    """Obsidian's Web Viewer kept running a cached app.js after the server
    restarted with a newer one (source links never got rewritten) -- every
    asset URL must change when its file does, and still resolve."""
    from artmind.webui.app import WEBUI_DIR

    client = TestClient(create_app(registry=SessionRegistry(client_factory=FakeBackend), template_name=template_name))
    html = client.get("/").text
    mtime = (WEBUI_DIR / "static" / "app.js").stat().st_mtime_ns
    assert f'src="/static/app.js?v={mtime}"' in html
    assert 'src="/static/app.js"' not in html
    assert client.get(f"/static/app.js?v={mtime}").status_code == 200


@pytest.mark.parametrize("template_name", ["index.html", "admin.html", "dashboard.html"])
def test_pages_load_mermaid_renderer_lazily(template_name):
    """Every page that renders markdown carries the mermaid renderer, which names
    the vendored library for lazy loading rather than loading it up front."""
    client = TestClient(create_app(registry=SessionRegistry(client_factory=FakeBackend), template_name=template_name))
    html = client.get("/").text
    assert "/static/mermaid-render.js?v=" in html
    assert 'data-mermaid-src="/static/vendor/mermaid.min.js?v=' in html
    assert 'src="/static/vendor/mermaid.min.js' not in html.replace('data-mermaid-src="/static/vendor/mermaid.min.js', "")
    assert client.get("/static/vendor/mermaid.min.js").status_code == 200


def test_mermaid_diagram_has_expand_and_copy_source_controls():
    """A rendered diagram has expand (the shared zoom/pan viewer) and copy-source
    buttons, and the stylesheet that styles them ships with every page."""
    from artmind.webui.app import WEBUI_DIR

    script = (WEBUI_DIR / "static" / "mermaid-render.js").read_text()
    viewer = (WEBUI_DIR / "static" / "viewer.js").read_text()
    style = (WEBUI_DIR / "static" / "style.css").read_text()
    assert '"expand"' in script and '"copy source"' in script
    assert "navigator.clipboard.writeText(host._mermaidSource)" in script
    assert "ArtmindViewer.open(" in script and "window.ArtmindViewer" in viewer
    for selector in (".mermaid-toolbar", ".viewer-overlay", ".viewer-bar", ".viewer-btn"):
        assert selector in style
    assert ".mermaid-overlay" not in style and ".mermaid-btn" not in style


@pytest.mark.parametrize("template_name", ["index.html", "admin.html", "dashboard.html"])
def test_viewer_loads_before_the_renderers(template_name):
    client = TestClient(create_app(registry=SessionRegistry(client_factory=FakeBackend), template_name=template_name))
    html = client.get("/").text
    assert html.index("/static/viewer.js?v=") < html.index("/static/mermaid-render.js?v=")


@pytest.mark.parametrize("script", ["app.js", "conversations.js", "views.js"])
def test_markdown_renderers_call_render_mermaid(script):
    """Each place that injects sanitized markdown must hand it to renderMermaid."""
    from artmind.webui.app import WEBUI_DIR

    source = (WEBUI_DIR / "static" / script).read_text()
    assert source.count("marked.parse(") == source.count("renderMermaid(")


def test_index_uses_custom_template_name():
    """create_app's `/` route must actually render whatever template_name
    it was given, not a hardcoded "index.html" — proven here by pointing it
    at a template that doesn't exist and observing Jinja2 look for that
    exact name instead of silently falling back to the default."""
    registry = SessionRegistry(client_factory=FakeBackend)
    app = create_app(registry=registry, template_name="does-not-exist.html")
    client = TestClient(app)
    with pytest.raises(TemplateNotFound) as exc_info:
        client.get("/")
    assert exc_info.value.name == "does-not-exist.html"


def test_admin_template_serves_html_with_admin_chrome():
    """admin.html must render (Task 1.3) and carry the admin-specific chrome:
    retitled brand, and a nav link to the Lane B dashboard — while keeping
    the same element IDs app.js relies on (#chat, #prompt, #composer, etc.)."""
    registry = SessionRegistry(client_factory=FakeBackend)
    app = create_app(registry=registry, template_name="admin.html")
    client = TestClient(app)
    response = client.get("/")
    assert response.status_code == 200
    body = response.text
    assert "text/html" in response.headers["content-type"]
    assert "artmind admin" in body
    assert 'href="/dashboard"' in body
    for element_id in ("chat", "prompt", "composer", "send", "drawer", "trace-list"):
        assert f'id="{element_id}"' in body


def test_index_accepts_page_title_without_breaking_default_template():
    registry = SessionRegistry(client_factory=FakeBackend)
    app = create_app(registry=registry, page_title="Admin Console")
    client = TestClient(app)
    response = client.get("/")
    assert response.status_code == 200


def test_chat_streams_events_as_sse():
    client, _ = _client()
    response = client.post(
        "/api/chat", json={"conversation_id": "tab-1", "prompt": "hello"}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse(response.text)
    assert events[0] == {"type": "text_delta", "text": "Hi"}
    assert events[-1]["type"] == "turn_done"


def test_completed_turn_is_available_from_the_conversation_api():
    """A clean SSE can be reconciled from the durable completed turn."""
    client, _ = _client()
    client.post("/api/chat", json={"conversation_id": "tab-1", "prompt": "hello"})

    turns = client.get("/api/conversations/tab-1").json()["turns"]
    assert (turns[-1]["user_text"], turns[-1]["status"]) == ("hello", "done")
    assert turns[-1]["blocks"] == [{"type": "text", "md": "Hi"}]


def test_incomplete_stream_recovery_uses_the_conversation_renderer_boundary():
    """The transport has one bounded lookup; conversations owns stored-turn rendering."""
    from artmind.webui.app import WEBUI_DIR

    app = (WEBUI_DIR / "static" / "app.js").read_text()
    conversations = (WEBUI_DIR / "static" / "conversations.js").read_text()

    assert "recoverIncompleteTurn(_conversationId, _prompt, _data) {}" in app
    assert "let sawTurnDone = false;" in app
    assert "let sawError = false;" in app
    assert 'if (event.type === "turn_done") sawTurnDone = true;' in app
    assert 'if (event.type === "error") sawError = true;' in app
    assert "return { sawTurnDone, sawError };" in app
    assert "if (!sawTurnDone && !sawError) await recoverIncompleteTurn(sentConversationId, prompt);" in app
    assert app.count("/api/conversations/${encodeURIComponent(id)}") == 1
    assert app.count('fetch("/api/chat"') == 1
    assert "renderTurns(" not in app

    hook = conversations[conversations.index("chatHooks.recoverIncompleteTurn"):]
    for condition in (
        "id !== conversationId",
        'latest?.status !== "done"',
        "latest?.user_text !== prompt",
    ):
        assert condition in hook
    assert "resetView();\n    renderTurns(data.turns);" in hook


def test_chat_reuses_session_client():
    client, registry = _client()
    client.post("/api/chat", json={"conversation_id": "tab-1", "prompt": "one"})
    client.post("/api/chat", json={"conversation_id": "tab-1", "prompt": "two"})
    assert registry.peek("tab-1").prompts == ["one", "two"]


def test_chat_backend_reaches_factory():
    client, registry = _client()
    client.post(
        "/api/chat",
        json={"conversation_id": "tab-1", "prompt": "hello", "backend": "acp"},
    )
    assert registry.peek("tab-1").backend == "acp"


def test_chat_rejects_unknown_backend():
    client, _ = _client()
    response = client.post(
        "/api/chat",
        json={"conversation_id": "tab-1", "prompt": "hello", "backend": "nope"},
    )
    assert response.status_code == 422


def test_interrupt_reaches_session_client():
    client, registry = _client()
    client.post("/api/chat", json={"conversation_id": "tab-1", "prompt": "hello"})
    response = client.post("/api/session/tab-1/interrupt")
    assert response.status_code == 200
    assert registry.peek("tab-1").interrupted


def test_interrupt_unknown_session_is_ok():
    client, _ = _client()
    assert client.post("/api/session/nope/interrupt").status_code == 200


def test_delete_session_disconnects():
    client, registry = _client()
    client.post("/api/chat", json={"conversation_id": "tab-1", "prompt": "hello"})
    backend = registry.peek("tab-1")
    response = client.delete("/api/session/tab-1")
    assert response.status_code == 200
    assert not backend.connected
    assert registry.peek("tab-1") is None


def test_chat_turns_exception_into_error_event():
    class ExplodingBackend(FakeBackend):
        async def query(self, prompt):
            raise RuntimeError("boom")

    registry = SessionRegistry(client_factory=ExplodingBackend)
    app = create_app(registry=registry)
    client = TestClient(app)
    response = client.post(
        "/api/chat", json={"conversation_id": "tab-1", "prompt": "hello"}
    )
    events = _parse_sse(response.text)
    assert events == [{"type": "error", "message": "boom"}]


def test_chat_connect_failure_streams_error_not_500():
    class UnconnectableBackend(FakeBackend):
        async def connect(self):
            raise RuntimeError("connect failed")

    registry = SessionRegistry(client_factory=UnconnectableBackend)
    app = create_app(registry=registry)
    client = TestClient(app)
    response = client.post(
        "/api/chat", json={"conversation_id": "tab-1", "prompt": "hello"}
    )
    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert events == [{"type": "error", "message": "connect failed"}]


# ── B7: deep link into the admin console's agent chat ───────────────────────

REVIEW = "Review the proposed classifications for table <team> (domain general)"


def _admin_client() -> TestClient:
    return TestClient(create_app(
        registry=SessionRegistry(client_factory=FakeBackend), template_name="admin.html", admin_routes=True,
    ))


def test_admin_console_prefills_the_chat_from_a_prompt_query():
    body = _admin_client().get("/", params={"prompt": REVIEW}).text
    assert (
        ">Review the proposed classifications for table &lt;team&gt; (domain general)</textarea>" in body
    ), "prefilled, and HTML-escaped"


def test_admin_console_without_a_prompt_has_an_empty_composer():
    body = _admin_client().get("/").text
    assert 'autofocus></textarea>' in body


def test_an_overlong_prompt_is_capped():
    from artmind.webui.app import PREFILL_MAX_CHARS

    body = _admin_client().get("/", params={"prompt": "x" * (PREFILL_MAX_CHARS + 500)}).text
    assert "x" * PREFILL_MAX_CHARS + "</textarea>" in body
    assert "x" * (PREFILL_MAX_CHARS + 1) not in body


def test_the_chat_ui_ignores_a_prompt_query():
    client, _ = _client()
    assert "Review the proposed" not in client.get("/", params={"prompt": REVIEW}).text


def test_a_prefilled_page_starts_no_agent_turn():
    registry = SessionRegistry(client_factory=FakeBackend)
    client = TestClient(create_app(registry=registry, template_name="admin.html", admin_routes=True))
    client.get("/", params={"prompt": REVIEW})
    assert registry._sessions == {}, "rendering the page must never reach the agent"


GRAPH_LIBS = ("cytoscape.min.js", "layout-base.js", "cose-base.js", "cytoscape-fcose.js")


def test_graph_libraries_are_vendored_with_their_licences():
    from artmind.webui.app import WEBUI_DIR

    vendor = WEBUI_DIR / "static" / "vendor"
    record = (vendor / "VENDORED.md").read_text()
    for name in GRAPH_LIBS:
        assert (vendor / name).stat().st_size > 10_000, name
        assert name in record
    for pinned in ("cytoscape 3.35.0", "cytoscape-fcose 2.2.0", "cose-base 2.2.0", "layout-base 2.0.1"):
        assert pinned in record
    assert record.count("MIT License") >= 4

@pytest.mark.parametrize("template_name", ["admin.html", "dashboard.html"])
def test_admin_pages_load_the_graph_renderer_lazily(template_name):
    client = TestClient(create_app(registry=SessionRegistry(client_factory=FakeBackend),
                                   template_name=template_name, admin_routes=True))
    html = client.get("/" if template_name == "admin.html" else "/dashboard").text
    assert "/static/graph-render.js?v=" in html
    libs = html.split('data-graph-libs="', 1)[1].split('"', 1)[0].split()
    assert [lib.split("?")[0] for lib in libs] == [f"/static/vendor/{name}" for name in GRAPH_LIBS]
    assert '<script src="/static/vendor/cytoscape' not in html
    assert html.index("/static/viewer.js?v=") < html.index("/static/graph-render.js?v=")


@pytest.mark.parametrize("script", ["app.js", "conversations.js", "views.js"])
def test_markdown_renderers_call_render_artmind_graph(script):
    """Wherever a mermaid block can appear, an artmind-graph block is drawn too."""
    from artmind.webui.app import WEBUI_DIR

    source = (WEBUI_DIR / "static" / script).read_text()
    assert source.count("renderMermaid(") == source.count("renderArtmindGraph(")


@pytest.mark.parametrize("script", ["graph-render.js", "viewer.js"])
def test_graph_scripts_never_use_innerhtml(script):
    """Conversations hold private corpus content: graph text goes through textContent only."""
    from artmind.webui.app import WEBUI_DIR

    assert "innerHTML" not in (WEBUI_DIR / "static" / script).read_text()


def test_graph_renderer_targets_the_fence_and_the_endpoint():
    from artmind.webui.app import WEBUI_DIR

    source = (WEBUI_DIR / "static" / "graph-render.js").read_text()
    assert "pre > code.language-artmind-graph" in source
    assert '"/api/graph/run"' in source
    assert "JSON.parse(" in source
    style = (WEBUI_DIR / "static" / "style.css").read_text()
    for selector in (".agraph", ".agraph-canvas", ".agraph-toolbar", ".agraph-inspector"):
        assert selector in style


def test_graph_renderer_frees_instances_and_caps_exports():
    from artmind.webui.app import WEBUI_DIR

    source = (WEBUI_DIR / "static" / "graph-render.js").read_text()
    for needle in ("onClose", "isConnected", "maxWidth: 4096", "maxHeight: 4096"):
        assert needle in source
    assert ".agraph-head" in (WEBUI_DIR / "static" / "style.css").read_text()


def test_graph_renderer_expands_neighbours_through_the_endpoint():
    from artmind.webui.app import WEBUI_DIR

    source = (WEBUI_DIR / "static" / "graph-render.js").read_text()
    assert '"dbltap"' in source and 'expand: rawId' in source and 'const rawId = node.data("raw").id' in source and '"Neighbours"' in source


def test_graph_expand_has_the_mermaid_viewer_controls():
    """The full-window graph has the same zoom out / in / fit / 100% buttons and
    + = - 0 keys as the mermaid viewer, and frees its Cytoscape copy on close."""
    from artmind.webui.app import WEBUI_DIR

    source = (WEBUI_DIR / "static" / "graph-render.js").read_text()
    body = source.split("function expandGraph", 1)[1].split("\n  function ", 1)[0]
    for label in ('"−"', '"+"', '"fit"', '"100%"'):
        assert f"[{label}," in body, label
    for key in ('"+":', '"=":', '"-":', '"0":'):
        assert key in body, key
    assert "onClose" in body and "big.destroy()" in body
