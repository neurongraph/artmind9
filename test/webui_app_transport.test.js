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
  // Enough of querySelector for the drawer: `[data-tool-id="X"]` and `.cls`
  // return a real descendant when one matches. Anything else, or no match,
  // keeps the old free-standing stand-in, so page setup still finds its icons.
  // `[data-tool-id]` with no match is null, as a real DOM's would be.
  querySelector(selector) {
    const byTool = /^\[data-tool-id="(.*)"\]$/.exec(selector);
    const byClass = /^\.([\w-]+)$/.exec(selector);
    if (!byTool && !byClass) return new Element();
    const match = (node) => byTool
      ? node.dataset.toolId === byTool[1]
      : String(node.className || "").split(" ").includes(byClass[1]);
    const walk = (node) => {
      for (const child of node.children) {
        if (match(child)) return child;
        const found = walk(child);
        if (found) return found;
      }
      return null;
    };
    const found = walk(this);
    if (found) return found;
    return byTool ? null : new Element();
  }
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
  const intervals = new Map();
  let next = 1;
  return {
    setTimeout(fn, ms) { const id = next++; pending.set(id, { fn, ms }); return id; },
    clearTimeout(id) { pending.delete(id); },
    setInterval(fn, ms) { const id = next++; intervals.set(id, { fn, ms }); return id; },
    clearInterval(id) { intervals.delete(id); },
    intervals: () => [...intervals.values()],
    tick() { for (const timer of [...intervals.values()]) timer.fn(); },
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
  const clock = { now: 1_000_000 };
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
    setInterval: timers.setInterval,
    clearInterval: timers.clearInterval,
    // A real Date whose now() is the test's clock.
    Date: class extends Date { static now() { return clock.now; } },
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
    querySelector: () => null,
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
  return {
    api: sandbox.__ARTMIND_APP_TEST__, calls, chat: element("chat"), timers, clock,
    strip: element("subagent-strip"), traceList: element("trace-list"), liveRegion: element("subagent-live"),
  };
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

// ── subagent activity strip (spec 2026-12-19 subagent activity §7, §8) ───────
const sub = (fields) => frame({ type: "subagent", tool_id: null, label: null, status: null,
  activity: null, tool_uses: null, ...fields });

// A turn whose stream pauses at chosen chunk indices until the test releases it.
async function pausingTurn(chunks, pauseAt) {
  const gates = new Map();
  const reached = new Map();
  for (const index of pauseAt) {
    let open;
    gates.set(index, new Promise((resolve) => { open = resolve; }));
    gates.get(index).open = open;
    let hit;
    reached.set(index, new Promise((resolve) => { hit = resolve; }));
    reached.get(index).hit = hit;
  }
  const page = await transport({
    conversation: done(),
    chunks,
    onRead: async (_api, index) => {
      if (gates.has(index)) { reached.get(index).hit(); await gates.get(index); }
    },
  });
  const sending = page.api.send();
  return {
    page, sending,
    at: (index) => reached.get(index),
    release: (index) => gates.get(index).open(),
  };
}

test("a running subagent shows in the strip with its label, tool and count", async () => {
  const turn = await pausingTurn([
    sub({ id: "a1", tool_id: "a1", label: "Read vault brain01", status: "running" }),
    sub({ id: "a1", status: "running", activity: "Bash", tool_uses: 3 }),
    frame({ type: "turn_done", turns: 1 }),
  ], [2]);
  await turn.at(2);
  const text = renderedText(turn.page.strip);
  assert.equal(turn.page.strip.hidden, false);
  assert.match(text, /1 of 1 subagent running/);
  assert.match(text, /Read vault brain01/);
  assert.match(text, /Bash · 3 tools/);
  assert.equal(turn.page.timers.intervals().length, 1, "one ticker while a row runs");
  turn.release(2);
  await turn.sending;
  assert.equal(turn.page.strip.hidden, true, "the strip goes when the turn ends");
  assert.deepEqual(turn.page.timers.intervals(), [], "no ticker outlives a turn");
});

test("a quiet subagent is flagged after the quiet threshold", async () => {
  const turn = await pausingTurn([
    sub({ id: "a1", tool_id: "a1", label: "Reader", status: "running" }),
    frame({ type: "turn_done", turns: 1 }),
  ], [1]);
  await turn.at(1);
  assert.doesNotMatch(renderedText(turn.page.strip), /no activity/);
  turn.page.clock.now += 121_000;
  turn.page.timers.tick();
  assert.match(renderedText(turn.page.strip), /no activity for 2m 1s/);
  turn.release(1);
  await turn.sending;
});

test("finished rows say so and the turn gets one summary line", async () => {
  const page = await transport({
    conversation: done(),
    chunks: [
      sub({ id: "a1", tool_id: "a1", label: "One", status: "running" }),
      sub({ id: "a2", tool_id: "a2", label: "Two", status: "running" }),
      sub({ id: "a1", status: "completed" }),
      sub({ id: "a2", status: "failed" }),
      frame({ type: "text_delta", text: "answer" }),
      frame({ type: "turn_done", turns: 1 }),
    ],
  });
  await page.api.send();
  const text = renderedText(page.chat);
  assert.match(text, /2 subagents · 1 done, 1 failed/);
  assert.equal((text.match(/subagents ·/g) || []).length, 1);
  assert.equal(page.strip.hidden, true);
});

test("a turn without subagents shows no strip and no summary", async () => {
  const page = await transport({ conversation: done(), chunks: [frame({ type: "text_delta", text: "hi" }), frame({ type: "turn_done", turns: 1 })] });
  await page.api.send();
  assert.equal(page.strip.hidden, true);
  assert.doesNotMatch(renderedText(page.chat), /subagent/);
  assert.deepEqual(page.timers.intervals(), []);
});

test("an end-only event for a row this turn never started is ignored", async () => {
  const page = await transport({
    conversation: done(),
    chunks: [sub({ id: "old", status: "completed" }), frame({ type: "turn_done", turns: 1 })],
  });
  await page.api.send();
  assert.doesNotMatch(renderedText(page.chat), /subagent/);
});

test("labels are rendered as text, never as HTML", async () => {
  const turn = await pausingTurn([
    sub({ id: "a1", tool_id: "a1", label: "<img src=x onerror=alert(1)>", status: "running" }),
    frame({ type: "turn_done", turns: 1 }),
  ], [1]);
  await turn.at(1);
  const nodes = [];
  const walk = (node) => { nodes.push(node); node.children.forEach(walk); };
  walk(turn.page.strip);
  assert.ok(nodes.some((node) => node.textContent === "<img src=x onerror=alert(1)>"));
  assert.ok(nodes.every((node) => !node.innerHTML), "nothing in the strip is set through innerHTML");
  turn.release(1);
  await turn.sending;
});

test("the Agent card stays running until its subagent ends", async () => {
  const turn = await pausingTurn([
    frame({ type: "tool_call", id: "a1", name: "Agent", input: "{}" }),
    frame({ type: "tool_result", tool_id: "a1", content: "launched" }),
    sub({ id: "a1", tool_id: "a1", label: "Reader", status: "running" }),
    sub({ id: "a1", status: "completed" }),
    frame({ type: "text_delta", text: "answer" }),
    frame({ type: "turn_done", turns: 1 }),
  ], [3, 5]);
  const card = () => turn.page.traceList.children.find((node) => node.dataset.toolId === "a1");
  const dot = () => card().children[0].children[0];
  await turn.at(3);
  assert.equal(dot().className, "dot running", "a subagent event sets a done dot back to running");
  turn.release(3);
  await turn.at(5); // chunk 5 is read only after chunk 4 (the end) was handled
  assert.equal(dot().className, "dot done");
  turn.release(5);
  await turn.sending;
});

test("Stop and recovery both clear the strip and its ticker", async () => {
  const stopped = await pausingTurn([
    sub({ id: "a1", tool_id: "a1", label: "Reader", status: "running" }),
    frame({ type: "text_delta", text: "x" }),
  ], [1]);
  await stopped.at(1);
  await stopped.page.api.stop();
  stopped.release(1);
  await stopped.sending;
  assert.equal(stopped.page.strip.hidden, true);
  assert.deepEqual(stopped.page.timers.intervals(), []);

  const recovered = await transport({
    conversation: done(),
    chunks: [sub({ id: "a1", tool_id: "a1", label: "Reader", status: "running" })],
  });
  await recovered.api.send();
  assert.match(renderedText(recovered.chat), /29 silver tokens/);
  assert.equal(recovered.strip.hidden, true);
  assert.deepEqual(recovered.timers.intervals(), []);
});

test("after Stop an unfinished subagent's card stops spinning", async () => {
  const turn = await pausingTurn([
    frame({ type: "tool_call", id: "a1", name: "Agent", input: "{}" }),
    frame({ type: "tool_result", tool_id: "a1", content: "launched" }),
    sub({ id: "a1", tool_id: "a1", label: "Reader", status: "running" }),
    frame({ type: "text_delta", text: "x" }),
  ], [3]);
  await turn.at(3);
  const dot = () => turn.page.traceList.children.find((node) => node.dataset.toolId === "a1").children[0].children[0];
  assert.equal(dot().className, "dot running");
  await turn.page.api.stop();
  turn.release(3);
  await turn.sending;
  assert.equal(dot().className, "dot error", "a stopped turn leaves no card running");
});

test("a turn with only subagent activity still gets its summary line", async () => {
  const page = await transport({
    conversation: done(),
    chunks: [sub({ id: "a1", tool_id: "a1", label: "Reader", status: "running" }),
             sub({ id: "a1", status: "completed" }),
             frame({ type: "turn_done", turns: 1 })],
  });
  await page.api.send();
  assert.match(renderedText(page.chat), /1 subagent · 1 done/);
});

test("any event from a subagent keeps its row from going quiet", async () => {
  const turn = await pausingTurn([
    sub({ id: "s1", tool_id: "launch-1", label: "Reader", status: "running" }),
    frame({ type: "tool_call", id: "s1:c1", name: "bash", input: "{}", subagent_id: "s1" }),
    frame({ type: "tool_call_update", id: "s1:c1", name: "bash", input: "{}", subagent_id: "s1" }),
    frame({ type: "turn_done", turns: 1 }),
  ], [2, 3]);
  await turn.at(2);
  turn.page.clock.now += 100_000;
  turn.release(2);
  await turn.at(3);
  turn.page.clock.now += 100_000;
  turn.page.timers.tick();
  assert.doesNotMatch(renderedText(turn.page.strip), /no activity/,
    "the tool_call_update 100 s ago refreshed the row");
  turn.release(3);
  await turn.sending;
});

test("only the running count is announced, through its own live region", async () => {
  const turn = await pausingTurn([
    sub({ id: "a1", tool_id: "a1", label: "Reader", status: "running" }),
    frame({ type: "turn_done", turns: 1 }),
  ], [1]);
  await turn.at(1);
  const live = turn.page.liveRegion;
  assert.equal(live.textContent, "1 of 1 subagent running");
  turn.page.clock.now += 5_000;
  turn.page.timers.tick();
  assert.equal(live.textContent, "1 of 1 subagent running", "ticks do not change what is announced");
  turn.release(1);
  await turn.sending;
  assert.equal(live.textContent, "");
});
