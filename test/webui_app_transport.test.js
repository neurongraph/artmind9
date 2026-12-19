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

class ClassList {
  add() {}
  remove() {}
  toggle() {}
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
  }

  addEventListener() {}
  appendChild(node) { this.children.push(node); return node; }
  querySelector() { return new Element(); }
  querySelectorAll() { return []; }
  setAttribute() {}
  removeAttribute() {}
  toggleAttribute() {}
  focus() {}
  setSelectionRange() {}
  closest() { return null; }
}

function responseForReader(chunks, onRead) {
  let index = 0;
  const encode = new TextEncoder();
  return {
    ok: true,
    body: {
      getReader() {
        return {
          async read() {
            if (onRead) await onRead(index);
            if (index >= chunks.length) return { done: true };
            return { done: false, value: encode.encode(chunks[index++]) };
          },
        };
      },
    },
  };
}

async function transport({ chunks = [], conversation, onRead } = {}) {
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
    },
    document: {
      body: Object.assign(new Element(), { scrollHeight: 0 }),
      documentElement: { dataset: {} },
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
    if (url === "/api/chat") return responseForReader(chunks, onRead?.bind(null, sandbox.__ARTMIND_APP_TEST__));
    if (url === "/api/conversations/tab-1") return { ok: true, json: async () => conversation };
    throw new Error(`unexpected fetch: ${url}`);
  };
  vm.runInNewContext(APP, sandbox, { filename: "app.js" });
  await Promise.resolve(); // settle the initial /api/health request
  calls.length = 0;
  const recovered = [];
  sandbox.__ARTMIND_APP_TEST__.chatHooks.recoverIncompleteTurn = (...args) => recovered.push(args);
  sandbox.__ARTMIND_APP_TEST__.setConversationId("tab-1");
  sandbox.__ARTMIND_APP_TEST__.setPrompt("silver?");
  return { api: sandbox.__ARTMIND_APP_TEST__, calls, recovered };
}

const done = (prompt = "silver?") => ({ turns: [{ status: "done", user_text: prompt, blocks: [] }] });
const incomplete = (status = "running", prompt = "silver?") => ({ turns: [{ status, user_text: prompt, blocks: [] }] });
const frame = (event) => `data: ${JSON.stringify(event)}\n\n`;

test("a clean incomplete stream performs one matching persisted-turn recovery", async () => {
  const page = await transport({ conversation: done(), chunks: [frame({ type: "text_delta", text: "partial" })] });
  await page.api.send();

  assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat", "/api/conversations/tab-1"]);
  assert.equal(page.recovered.length, 1);
  assert.deepEqual(page.recovered[0].slice(0, 2), ["tab-1", "silver?"]);
});

test("a delivered final event or stream error does not look up the conversation", async () => {
  for (const event of [
    { type: "turn_done", turns: 1 },
    { type: "error", message: "lost" },
  ]) {
    const page = await transport({ conversation: done(), chunks: [frame(event)] });
    await page.api.send();
    assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat"]);
    assert.equal(page.recovered.length, 0);
  }
});

test("an aborted reader that ends cleanly does not look up the conversation", async () => {
  const page = await transport({
    conversation: done(),
    onRead: async (api, index) => { if (index === 0) api.abortTurn(); },
  });
  await page.api.send();

  assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat"]);
  assert.equal(page.recovered.length, 0);
});

test("a changed conversation skips recovery before issuing its GET", async () => {
  const page = await transport({
    conversation: done(),
    onRead: async (api, index) => { if (index === 0) api.setConversationId("tab-2"); },
  });
  await page.api.send();

  assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat"]);
  assert.equal(page.recovered.length, 0);
});

test("non-done and mismatched stored turns do not invoke rendering", async () => {
  for (const conversation of [incomplete(), done("other prompt")]) {
    const page = await transport({ conversation, chunks: [] });
    await page.api.send();
    assert.deepEqual(page.calls.map((call) => call.url), ["/api/chat", "/api/conversations/tab-1"]);
    assert.equal(page.recovered.length, 0);
  }
});
