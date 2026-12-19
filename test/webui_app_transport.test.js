"use strict";

// Dependency-free browser transport contract. It evaluates app.js with a small
// DOM and fetch/SSE stub, so these checks exercise the recovery branch rather
// than merely inspecting its source.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const vm = require("node:vm");
const { webcrypto } = require("node:crypto");

const APP = readFileSync("artmind/webui/static/app.js", "utf8");
const CONVERSATIONS = readFileSync("artmind/webui/static/conversations.js", "utf8");

class ClassList {
  add() {}
  remove() {}
  toggle() {}
  contains() { return false; }
}

class Element {
  constructor() {
    this.children = [];
    this.classList = new ClassList();
    this.dataset = {};
    this.style = {};
    this.value = "";
    this.textContent = "";
    this.scrollHeight = 0;
    this.parentNode = null;
  }

  addEventListener() {}
  appendChild(node) {
    node.parentNode = this;
    this.children.push(node);
    return node;
  }
  replaceChildren(...nodes) {
    this.children = [];
    for (const node of nodes) this.appendChild(node);
  }
  remove() {
    if (!this.parentNode) return;
    this.parentNode.children = this.parentNode.children.filter((node) => node !== this);
    this.parentNode = null;
  }
  querySelector() { return new Element(); }
  querySelectorAll() { return []; }
  setAttribute() {}
  removeAttribute() {}
  toggleAttribute() {}
  focus() {}
  setSelectionRange() {}
  closest() { return null; }
}

function responseForReader(chunks, onRead, readError) {
  let index = 0;
  const encode = new TextEncoder();
  return {
    ok: true,
    body: {
      getReader() {
        return {
          async read() {
            if (readError) throw readError;
            if (onRead) await onRead(index);
            if (index >= chunks.length) return { done: true };
            return { done: false, value: encode.encode(chunks[index++]) };
          },
        };
      },
    },
  };
}

async function transport({ chunks = [], conversation, onRead, readError, onConversationFetch, conversationJson } = {}) {
  const calls = [];
  const elements = new Map();
  const element = (id) => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const sandbox = {
    AbortController,
    CSS: { escape: (value) => value },
    DOMPurify: { sanitize: (value) => value },
    TextDecoder,
    TextEncoder,
    URLSearchParams,
    console,
    crypto: webcrypto,
    marked: { use() {}, parse: (value) => value },
    navigator: { clipboard: { writeText: async () => {} } },
    localStorage: { getItem() { return null; }, setItem() {} },
    history: { replaceState() {} },
    location: {},
    renderMermaid() {},
    renderArtmindGraph() {},
    window: {
      addEventListener() {},
      innerHeight: 1000,
      scrollY: 0,
      scrollTo() {},
      location: {},
      matchMedia() { return { matches: true }; },
    },
    document: {
      body: Object.assign(new Element(), { scrollHeight: 0 }),
      documentElement: { dataset: {} },
      addEventListener() {},
      getElementById: element,
      querySelectorAll() { return []; },
      createElement() { return new Element(); },
    },
    __ARTMIND_APP_TEST__: {},
  };
  sandbox.globalThis = sandbox;
  sandbox.fetch = async (url, options = {}) => {
    calls.push({ url, options });
    if (url === "/api/health") return { ok: true, json: async () => ({ vault: "/vault" }) };
    if (url === "/api/chat") {
      return responseForReader(chunks, onRead?.bind(null, sandbox.__ARTMIND_APP_TEST__), readError);
    }
    if (url === "/api/conversations?limit=30") {
      return { ok: true, json: async () => ({ conversations: [], next_cursor: null }) };
    }
    if (url === "/api/conversations/tab-1") {
      onConversationFetch?.();
      return { ok: true, json: async () => conversationJson ? conversationJson() : conversation };
    }
    throw new Error(`unexpected fetch: ${url}`);
  };
  vm.runInNewContext(APP, sandbox, { filename: "app.js" });
  vm.runInNewContext(CONVERSATIONS, sandbox, { filename: "conversations.js" });
  await Promise.resolve(); // settle initial health and conversation-list requests
  await Promise.resolve();
  calls.length = 0;
  sandbox.__ARTMIND_APP_TEST__.setConversationId("tab-1");
  sandbox.__ARTMIND_APP_TEST__.setPrompt("silver?");
  return { api: sandbox.__ARTMIND_APP_TEST__, calls, chat: element("chat") };
}

const done = (prompt = "silver?") => ({
  turns: [{ status: "done", user_text: prompt, blocks: [{ type: "text", md: "29 silver tokens" }] }],
});
const incomplete = (status = "running", prompt = "silver?") => ({ turns: [{ status, user_text: prompt, blocks: [] }] });
const frame = (event) => `data: ${JSON.stringify(event)}\n\n`;

function renderedText(node) {
  return [node.textContent, node.innerHTML, ...node.children.map(renderedText)].filter(Boolean).join(" ");
}

test("a clean incomplete stream performs one matching persisted-turn recovery", async () => {
  const page = await transport({ conversation: done(), chunks: [frame({ type: "text_delta", text: "partial" })] });
  await page.api.send();

  assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat", "/api/conversations/tab-1"]);
  assert.equal(page.chat.children.length, 2, "resetView removes the live user and assistant nodes before stored rendering");
  assert.equal(page.chat.children[0].className, "msg-user");
  assert.equal(page.chat.children[1].className, "turn");
  assert.match(renderedText(page.chat), /29 silver tokens/);
  assert.doesNotMatch(renderedText(page.chat), /partial/);
});

test("a delivered final event or stream error does not look up the conversation", async () => {
  for (const event of [
    { type: "turn_done", turns: 1 },
    { type: "error", message: "lost" },
  ]) {
    const page = await transport({ conversation: done(), chunks: [frame(event)] });
    await page.api.send();
    assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat"]);
  }
});

test("an aborted reader that ends cleanly does not look up the conversation", async () => {
  const page = await transport({
    conversation: done(),
    onRead: async (api, index) => { if (index === 0) api.abortTurn(); },
  });
  await page.api.send();

  assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat"]);
});

test("rejected AbortError and connection reads do not recover stored turns", async () => {
  for (const error of [
    new DOMException("stream stopped", "AbortError"),
    new Error("connection reset"),
  ]) {
    const page = await transport({ conversation: done(), readError: error });
    await page.api.send();

    assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat"]);
    assert.doesNotMatch(renderedText(page.chat), /29 silver tokens/);
  }
});

test("a changed conversation skips recovery before issuing its GET", async () => {
  const page = await transport({
    conversation: done(),
    onRead: async (api, index) => { if (index === 0) api.setConversationId("tab-2"); },
  });
  await page.api.send();

  assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat"]);
});

test("non-done and mismatched stored turns do not invoke rendering", async () => {
  for (const conversation of [incomplete(), done("other prompt")]) {
    const page = await transport({ conversation, chunks: [] });
    await page.api.send();
    assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat", "/api/conversations/tab-1"]);
    assert.doesNotMatch(renderedText(page.chat), /29 silver tokens/);
  }
});

test("a conversation change while the recovery JSON is in flight does not render stored turns", async () => {
  let releaseJson;
  let signalJson;
  const jsonStarted = new Promise((resolve) => { signalJson = resolve; });
  const page = await transport({
    conversation: done(),
    chunks: [],
    conversationJson: () => {
      signalJson();
      return new Promise((resolve) => { releaseJson = resolve; });
    },
  });
  const sending = page.api.send();
  await jsonStarted;
  page.api.setConversationId("tab-2");
  releaseJson(done());
  await sending;

  assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat", "/api/conversations/tab-1"]);
  assert.doesNotMatch(renderedText(page.chat), /29 silver tokens/);
});
