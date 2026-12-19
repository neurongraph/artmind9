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

// Deterministic timers: nothing fires until a test calls fireAll().
function fakeTimers() {
  const pending = new Map();
  let next = 1;
  return {
    setTimeout(fn, ms) { const id = next++; pending.set(id, { fn, ms }); return id; },
    clearTimeout(id) { pending.delete(id); },
    pending: () => [...pending.values()],
    fireAll() {
      const due = [...pending.entries()];
      pending.clear();
      for (const [, timer] of due) timer.fn();
    },
  };
}

// A promise that never settles on its own: it rejects only when `signal` aborts.
function untilAborted(signal) {
  return new Promise((_, reject) => {
    const fail = () => reject(new DOMException("aborted", "AbortError"));
    if (signal?.aborted) fail();
    else signal?.addEventListener("abort", fail, { once: true });
  });
}

async function transport({ chunks = [], conversation, onRead, readError, onConversationFetch, conversationJson, recovery, interrupt } = {}) {
  const calls = [];
  const timers = fakeTimers();
  const elements = new Map();
  const element = (id) => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const sandbox = {
    AbortController,
    DOMException,
    setTimeout: timers.setTimeout,
    clearTimeout: timers.clearTimeout,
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
    if (url === "/api/session/tab-1/interrupt") {
      if (interrupt) return interrupt(options);
      return { ok: true, json: async () => ({ ok: true }) };
    }
    if (url === "/api/conversations/tab-1") {
      onConversationFetch?.();
      if (recovery) return recovery(options);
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
  return { api: sandbox.__ARTMIND_APP_TEST__, calls, chat: element("chat"), timers };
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
  assert.deepEqual(page.timers.pending(), [], "the recovery deadline is cleared once recovery settles");
  assert.equal(page.api.isStreaming(), false);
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

const NOTICE = /may be incomplete/;

// Starts a turn whose SSE stream ends cleanly without turn_done and resolves
// once the recovery GET has been issued (its deadline is then armed).
async function startRecovery(options) {
  let started;
  const recoveryStarted = new Promise((resolve) => { started = resolve; });
  const page = await transport({ chunks: [], onConversationFetch: () => started(), ...options });
  const sending = page.api.send();
  await recoveryStarted;
  return { page, sending, recoveryCall: () => page.calls.find((call) => call.url === "/api/conversations/tab-1") };
}

test("a recovery GET that never answers is aborted at its deadline and releases the composer", async () => {
  const { page, sending, recoveryCall } = await startRecovery({
    recovery: (options) => untilAborted(options.signal),
  });
  assert.equal(page.api.isStreaming(), true);
  assert.equal(page.timers.pending().length, 1, "one recovery deadline is armed");
  const { ms } = page.timers.pending()[0];
  assert.ok(Number.isFinite(ms) && ms > 0 && ms <= 30000, `the deadline is finite (${ms} ms)`);
  page.timers.fireAll();
  await sending;

  assert.equal(recoveryCall().options.signal.aborted, true);
  assert.equal(page.api.isStreaming(), false);
  assert.doesNotMatch(renderedText(page.chat), /29 silver tokens/);
  assert.match(renderedText(page.chat), NOTICE, "a timed-out recovery says the answer may be incomplete");
});

test("a recovery body that stalls is aborted at its deadline", async () => {
  const { page, sending, recoveryCall } = await startRecovery({
    recovery: (options) => ({ ok: true, json: () => untilAborted(options.signal) }),
  });
  page.timers.fireAll();
  await sending;

  assert.equal(recoveryCall().options.signal.aborted, true);
  assert.equal(page.api.isStreaming(), false);
  assert.doesNotMatch(renderedText(page.chat), /29 silver tokens/);
  assert.match(renderedText(page.chat), NOTICE);
});

test("Stop during recovery aborts the GET, renders nothing and shows no notice", async () => {
  const { page, sending, recoveryCall } = await startRecovery({
    recovery: (options) => untilAborted(options.signal),
  });
  await page.api.stop();
  await sending;

  assert.equal(recoveryCall().options.signal.aborted, true);
  assert.ok(
    !page.calls.some((call) => call.url === "/api/session/tab-1/interrupt"),
    "the server turn is over: Stop during recovery sends no interrupt that could reach the next turn",
  );
  assert.equal(page.api.isStreaming(), false);
  assert.deepEqual(page.timers.pending(), []);
  assert.doesNotMatch(renderedText(page.chat), /29 silver tokens/);
  assert.doesNotMatch(renderedText(page.chat), NOTICE);
});

test("a recovery response that arrives after Stop is not rendered", async () => {
  let releaseJson;
  let bodyStarted;
  const reading = new Promise((resolve) => { bodyStarted = resolve; });
  const { page, sending } = await startRecovery({
    // This body ignores the abort signal, as a response that settled late would.
    recovery: () => ({
      ok: true,
      json: () => new Promise((resolve) => { releaseJson = resolve; bodyStarted(); }),
    }),
  });
  await reading;
  await page.api.stop();
  await sending; // released by Stop alone, before the body settles
  assert.equal(page.api.isStreaming(), false);
  releaseJson(done());
  await new Promise((resolve) => setImmediate(resolve));

  assert.equal(page.api.isStreaming(), false);
  assert.doesNotMatch(renderedText(page.chat), /29 silver tokens/);
  assert.doesNotMatch(renderedText(page.chat), NOTICE);
});

test("a failed recovery lookup shows the incomplete-answer notice", async () => {
  const page = await transport({ chunks: [], recovery: () => ({ ok: false, status: 500 }) });
  await page.api.send();

  assert.equal(page.api.isStreaming(), false);
  assert.match(renderedText(page.chat), NOTICE);
});

test("a finished recovery leaves no timer that could abort the next turn", async () => {
  const recovered = await transport({ conversation: done(), chunks: [] });
  await recovered.api.send();
  assert.deepEqual(recovered.timers.pending(), []);
  recovered.api.setPrompt("silver?");
  const second = recovered.api.send();
  await second;
  const recoveryCalls = recovered.calls.filter((call) => call.url === "/api/conversations/tab-1");
  assert.equal(recoveryCalls.length, 2);
  assert.equal(recoveryCalls[1].options.signal.aborted, false);
  const chats = recovered.calls.filter((call) => call.url === "/api/chat");
  assert.notEqual(chats[0].options.signal, chats[1].options.signal, "each turn owns its own controller");
  assert.match(renderedText(recovered.chat), /29 silver tokens/);
});

test("Stop while the chat stream is open still interrupts the server turn", async () => {
  let resumeRead;
  let readStarted;
  const reading = new Promise((resolve) => { readStarted = resolve; });
  const page = await transport({
    conversation: done(),
    chunks: [frame({ type: "text_delta", text: "partial" })],
    onRead: async (_api, index) => {
      if (index === 1) {
        readStarted();
        await new Promise((resolve) => { resumeRead = resolve; });
      }
    },
  });
  const sending = page.api.send();
  await reading;
  await page.api.stop();
  resumeRead();
  await sending;

  assert.ok(page.calls.some((call) => call.url === "/api/session/tab-1/interrupt"));
  assert.ok(!page.calls.some((call) => call.url === "/api/conversations/tab-1"), "a stopped stream is not recovered");
  assert.equal(page.api.isStreaming(), false);
});

// A turn whose first stream blocks on its second read until released; every
// later stream ends at once. `interrupt` controls when the server answers Stop.
async function stoppableTurn(interrupt) {
  let resumeRead;
  let readStarted;
  let streams = 0;
  const reading = new Promise((resolve) => { readStarted = resolve; });
  const page = await transport({
    conversation: done(),
    chunks: [frame({ type: "text_delta", text: "partial" })],
    interrupt,
    onRead: async (_api, index) => {
      if (index === 0) streams += 1;
      if (streams === 1 && index === 1) {
        readStarted();
        await new Promise((resolve) => { resumeRead = resolve; });
      }
    },
  });
  const first = page.api.send();
  await reading;
  return { page, first, resumeRead: () => resumeRead() };
}

const flush = () => new Promise((resolve) => setImmediate(resolve));
const urls = (page) => page.calls.map((call) => call.url);

test("a send after Stop waits for the server to answer the interrupt", async () => {
  let answer;
  const { page, first, resumeRead } = await stoppableTurn(
    () => new Promise((resolve) => { answer = () => resolve({ ok: true }); }),
  );
  await page.api.stop();
  resumeRead();
  await first;
  assert.equal(page.api.isStreaming(), false, "Stop releases the composer at once");

  page.api.setPrompt("silver?");
  const second = page.api.send();
  await flush();
  assert.deepEqual(urls(page), ["/api/chat", "/api/session/tab-1/interrupt"],
    "the next turn is not posted while the interrupt could still reach it");

  answer();
  await second;
  assert.deepEqual(urls(page).slice(0, 3), ["/api/chat", "/api/session/tab-1/interrupt", "/api/chat"],
    "the next turn is posted once the interrupt is answered");
});

test("an interrupt the server never answers delays the next send only until its deadline", async () => {
  const { page, first, resumeRead } = await stoppableTurn(() => new Promise(() => {}));
  await page.api.stop();
  resumeRead();
  await first;

  page.api.setPrompt("silver?");
  const second = page.api.send();
  await flush();
  assert.equal(urls(page).filter((url) => url === "/api/chat").length, 1);
  const waits = page.timers.pending();
  assert.equal(waits.length, 1, "one bounded wait for the interrupt");
  assert.ok(Number.isFinite(waits[0].ms) && waits[0].ms > 0 && waits[0].ms <= 10000);

  page.timers.fireAll();
  await second;
  assert.equal(urls(page).filter((url) => url === "/api/chat").length, 2);
  assert.deepEqual(page.timers.pending(), []);
});

test("Stop while a send waits for the interrupt cancels that send", async () => {
  const { page, first, resumeRead } = await stoppableTurn(() => new Promise(() => {}));
  await page.api.stop();
  resumeRead();
  await first;

  page.api.setPrompt("silver?");
  const second = page.api.send();
  await flush();
  await page.api.stop();
  await second;

  assert.deepEqual(urls(page), ["/api/chat", "/api/session/tab-1/interrupt"],
    "no second chat request and no second interrupt");
  assert.equal(page.api.isStreaming(), false);
  assert.deepEqual(page.timers.pending(), []);
});

test("an answered interrupt does not delay later sends", async () => {
  const { page, first, resumeRead } = await stoppableTurn();
  await page.api.stop();
  resumeRead();
  await first;
  await flush();

  page.api.setPrompt("silver?");
  await page.api.send();
  assert.equal(urls(page).filter((url) => url === "/api/chat").length, 2);
  assert.deepEqual(page.timers.pending(), [], "no wait is armed once the interrupt has settled");
});
