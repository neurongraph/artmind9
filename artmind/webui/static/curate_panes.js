"use strict";

// Curate tab, panes 2-6 (conflicts, tables, graph health, mart, vocabulary) and queue switching.
// Relies on el(), api() (dashboard.js) and curPost(), curDomainEl, curStatusEl (curate.js).
// Every graph/corpus string goes through el()/textContent.

const cpPreviewEl = document.getElementById("curate-pane-preview");
const cpLoaded = {};

function cpClear() { cpPreviewEl.replaceChildren(); }

// Low-risk write (confirming a proposal, saving text): no preview, a "Done" line afterwards.
async function cpApply(path, body, label, onDone) {
  cpClear();
  try {
    const res = await curPost(path, { ...body, dry_run: false });
    await onDone();
    cpPreviewEl.appendChild(el("p", null, `Done. ${(res.effect && res.effect.summary) || label}`));
  } catch (err) { cpPreviewEl.appendChild(el("p", "dash-note", `Failed: ${err.message}`)); }
}

// Preview (dry run) → Apply → real call, for writes that discard something.
async function cpWrite(path, body, label, onDone) {
  cpClear();
  try {
    const dry = await curPost(path, { ...body, dry_run: true });
    const effect = dry.effect || {};
    const said = `${label}: ${effect.summary || JSON.stringify(dry).slice(0, 200)}`;
    cpPreviewEl.appendChild(el("p", null, said));
    if (effect.undo) cpPreviewEl.appendChild(el("p", "dash-note", `undo: ${effect.undo}`));
    const go = el("button", "btn-primary", "Apply");
    go.type = "button";
    go.addEventListener("click", async () => {
      go.disabled = true;
      try {
        await curPost(path, { ...body, dry_run: false });
        cpClear();
        await onDone();
        cpPreviewEl.appendChild(el("p", null, `Done. ${said}`));
      } catch (err) { cpPreviewEl.appendChild(el("p", "dash-note", `Failed: ${err.message}`)); }
    });
    cpPreviewEl.appendChild(go);
  } catch (err) { cpPreviewEl.appendChild(el("p", "dash-note", `Preview failed: ${err.message}`)); }
}

function cpBtn(label, handler, secondary = true) {
  const b = el("button", secondary ? "btn-secondary" : null, label);
  b.type = "button";
  b.addEventListener("click", handler);
  return b;
}
function cpAskLink(id, text) { document.getElementById(id).href = `/?ask=${encodeURIComponent(text)}`; }
function cpNeedDomain(body, what) {
  body.replaceChildren(el("p", "dash-empty", `Pick a domain to see ${what}.`));
}

// ── conflicts ────────────────────────────────────────────────────────
async function cpLoadConflicts() {
  const body = document.getElementById("curate-conflicts-body");
  body.replaceChildren(el("p", "dash-note", "Loading…"));
  const q = new URLSearchParams({ status: document.getElementById("curate-conflict-status").value });
  if (curDomainEl.value) q.set("domain", curDomainEl.value);
  try {
    const { groups } = await api(`/api/curate/conflicts?${q}`);
    body.replaceChildren();
    const n = groups.reduce((a, g) => a + g.rows.length, 0);
    cpAskLink("curate-conflicts-ask", `Review the ${n} ${q.get("status")} conflicts${curDomainEl.value ? ` in ${curDomainEl.value}` : ""} and suggest resolve or dismiss with reasons`);
    if (!groups.length) body.appendChild(el("p", "dash-empty", "No conflicts."));
    for (const g of groups) {
      const det = el("details", "curate-group");
      det.open = true;
      det.appendChild(el("summary", null, `${g.aspect || "(no aspect)"} · ${g.rows.length}`));
      for (const r of g.rows) det.appendChild(cpConflictRow(r));
      body.appendChild(det);
    }
  } catch (err) { body.replaceChildren(el("p", "dash-note", `Failed to load: ${err.message}`)); }
}

function cpConflictRow(r) {
  const c = r.conflict;
  const wrap = el("div", "curate-row");
  wrap.appendChild(el("span", "curate-badge", c.severity || "?"));
  const main = el("div");
  main.appendChild(el("strong", null, (r.entities || []).map((e) => e.name).join(" / ")));
  main.appendChild(el("div", null, `A: ${c.claim_a || "—"}   B: ${c.claim_b || "—"}`));
  if (r.older_side_docs.length) {
    main.appendChild(el("div", "dash-note", "One side is an older version: record the supersession (plugin: “This note supersedes…”, or `artmind ingest supersede`), then dismiss."));
  }
  for (const e of r.evidence || []) {
    const docName = e.document ? (e.document.name || e.document.path) : e.doc_id;
    main.appendChild(el("div", "curate-evidence", `[${e.side || "?"}] ${docName}: ${(e.text || "").slice(0, 400)}`));
  }
  if (c.status === "open") {
    const reason = el("input");
    reason.type = "text"; reason.placeholder = "reason (required)";
    main.appendChild(reason);
    for (const status of ["resolved", "dismissed"]) {
      main.appendChild(cpBtn(status === "resolved" ? "Resolve…" : "Dismiss…", () => {
        if (!reason.value.trim()) { curStatusEl.textContent = "Give a reason."; return; }
        cpWrite(`/api/curate/conflicts/${encodeURIComponent(c.id)}/close`, { status, reason: reason.value.trim() },
          `${status} conflict`, cpLoadConflicts);
      }));
    }
  } else main.appendChild(el("div", "dash-note", `${c.status}`));
  wrap.appendChild(main);
  return wrap;
}

// ── tables ───────────────────────────────────────────────────────────
async function cpLoadTables() {
  const body = document.getElementById("curate-tables-body");
  if (!curDomainEl.value) return cpNeedDomain(body, "tables");
  body.replaceChildren(el("p", "dash-note", "Loading…"));
  try {
    const data = await api(`/api/curate/tables?domain=${encodeURIComponent(curDomainEl.value)}`);
    body.replaceChildren();
    if (!data.tables.length) body.appendChild(el("p", "dash-empty", "Every table in this domain is adjudicated."));
    for (const t of data.tables) body.appendChild(cpTableNode(t));
  } catch (err) { body.replaceChildren(el("p", "dash-note", `Failed to load: ${err.message}`)); }
}

// ── staged changes (shared by the vocabulary, tables and mart panes) ─────────────────────
// Decisions are staged, not sent. The panel lists them (each can be taken back); one
// "Preview and apply" asks the server for a dry run of the whole set, shows what it would do and
// what it would skip, and only then writes it, as one batch.
//   cfg.path    batch endpoint            cfg.body()   request fields besides ops/dry_run
//   cfg.done    async (res) -> message, reloads the list after a write
//   cfg.result  () -> element that shows the message after the reload (looked up late)
function cpChangeSet(cfg) {
  const items = new Map();           // key -> {op, text}
  const listeners = [];
  const node = el("div", "curate-changes");
  node.hidden = true;
  const cs = {
    node, items,
    has: (k) => items.has(k),
    get: (k) => items.get(k),
    onChange: (fn) => listeners.push(fn),
    stage(key, op, text) { items.set(key, { op, text }); changed(); },
    unstage(key) { items.delete(key); changed(); },
    clear() { items.clear(); changed(); },
  };
  const kindOf = (op) => (op.kind ? `${op.kind} ${op.action || ""}`.trim() : op.action);
  function changed() { render(); for (const fn of listeners) fn(); }
  function render() {
    node.replaceChildren();
    if (!items.size) { node.hidden = true; return; }
    node.hidden = false;
    const counts = {};
    for (const { op } of items.values()) counts[kindOf(op)] = (counts[kindOf(op)] || 0) + 1;
    node.appendChild(el("strong", null, `${items.size} staged change${items.size === 1 ? "" : "s"}: ` +
      Object.entries(counts).map(([k, n]) => `${n} ${k}`).join(", ")));
    const list = el("ul", "curate-change-list");
    for (const [key, { text }] of items) {
      const li = el("li");
      li.append(el("span", null, `${text} `), cpBtn("Undo", () => cs.unstage(key)));
      list.appendChild(li);
    }
    node.appendChild(list);
    const row = el("div", "curate-bar");
    const status = el("span", "dash-note");
    const apply = el("button", "btn-primary", "Preview and apply…");
    apply.type = "button";
    apply.addEventListener("click", () => applyAll(apply, status));
    row.append(apply, cpBtn("Discard all", () => cs.clear()), status);
    node.appendChild(row);
  }
  async function applyAll(apply, status) {
    const ops = [...items.values()].map((x) => x.op);
    apply.disabled = true; status.textContent = "Checking…";
    try {
      const dry = await curPost(cfg.path, { ...cfg.body(), ops, dry_run: true });
      const refused = dry.refused || [];
      const okCount = ops.length - refused.length;
      const box = el("div", "curate-confirm");
      box.appendChild(el("p", null, `${(dry.effect && dry.effect.summary) || `${okCount} change(s)`}.` +
        (refused.length ? ` ${refused.length} will be skipped:` : "")));
      if (refused.length) {
        const ul = el("ul");
        for (const f of refused) ul.appendChild(el("li", "dash-note", `${f.action || ""} ${f.id || ""}: ${f.error}`));
        box.appendChild(ul);
      }
      const go = el("button", "btn-primary", `Apply ${okCount}`);
      go.type = "button";
      go.addEventListener("click", async () => {
        go.disabled = true; status.textContent = "Applying…";
        try {
          const res = await curPost(cfg.path, { ...cfg.body(), ops, dry_run: false });
          items.clear();
          const said = await cfg.done(res);
          const failed = [...(res.refused || []), ...(res.results || []).filter((r) => r.ok === false)];
          const m = cfg.result && cfg.result();
          if (m) m.textContent = `${said || "Done."}` + (failed.length ? ` ${failed.length} failed: ${failed[0].error || ""}` : "");
          changed();
        } catch (err) { status.textContent = `Failed: ${err.message}`; go.disabled = false; }
      });
      box.append(go, cpBtn("Cancel", () => { box.remove(); apply.disabled = false; status.textContent = ""; }));
      node.appendChild(box);
      status.textContent = "";
    } catch (err) { status.textContent = `Preview failed: ${err.message}`; apply.disabled = false; }
  }
  return cs;
}

// One table per structured table: a row per column with its proposed mapping, bridge role and
// description. Rows are selectable; one bulk action = one preview, one Confirm, one batch call.
function cpTd(content, cls) {
  const td = el("td", cls || null);
  if (content instanceof Node) td.appendChild(content); else td.textContent = content == null ? "" : String(content);
  return td;
}

function cpTableNode(t) {
  const det = el("details", "curate-group");
  det.open = true;
  det.appendChild(el("summary", null, `${t.table} · ${t.domain} · grain ${t.grain || "?"}${t.grain_confirmed ? " (confirmed)" : ""}`));
  const base = `/api/curate/tables/${encodeURIComponent(t.table)}`;
  const common = { domain: t.domain };
  const d = t.descriptions || { description: "", columns: {} };
  const maps = new Map();
  for (const m of t.mappings) { if (!maps.has(m.column)) maps.set(m.column, []); maps.get(m.column).push(m); }
  const bridges = new Map((t.bridge_columns || []).map((b) => [b.column, b]));
  const names = [...new Set([...(t.column_names || []), ...maps.keys(), ...bridges.keys()])];
  const rows = names.map((c) => ({
    column: c, maps: maps.get(c) || [], bridge: bridges.get(c) || null,
    sample: (t.samples[c] || []).slice(0, 6).join(", "), described: d.columns[c] || "",
  }));
  const rowOf = new Map(rows.map((r) => [r.column, r]));
  const picked = new Set();
  const state = { filter: "pending" };
  const status = el("span", "dash-note");
  const note = el("div", "dash-note");
  const boxes = [];
  const descInputs = new Map();

  // Staged changes (cpChangeSet): a mapping / bridge decision and a description edit per column.
  const cs = cpChangeSet({
    path: `${base}/batch`,
    body: () => ({ ...common }),
    done: async () => { await cpLoadTables(); return `Applied to ${t.table}.`; },
    result: () => null,
  });
  const keyMap = (c) => `${c}|mapping`, keyBridge = (c) => `${c}|bridge`, keyDesc = (c) => `${c}|describe`;
  const stageMap = (r, action, cls) => {
    if (action === "confirm") {
      // confirming a column confirms each class proposed for it, and its bridge role
      for (const m of r.maps) cs.stage(`${keyMap(r.column)}|${m.entity_class}`, { kind: "mapping", action: "confirm", column: r.column, entity_class: m.entity_class }, `Confirm “${r.column}” as ${m.entity_class}`);
      if (r.bridge) cs.stage(keyBridge(r.column), { kind: "bridge", action: "confirm", column: r.column }, `Confirm “${r.column}” as a bridge column`);
    } else if (action === "clear") {
      for (const k of [...cs.items.keys()]) if (k.startsWith(`${keyMap(r.column)}|`)) cs.unstage(k);
      if (r.maps.length) cs.stage(keyMap(r.column), { kind: "mapping", action: "clear", column: r.column }, `Clear the proposed class of “${r.column}”`);
      if (r.bridge) cs.stage(keyBridge(r.column), { kind: "bridge", action: "clear", column: r.column }, `Clear the bridge role of “${r.column}”`);
    } else if (action === "set") {
      for (const k of [...cs.items.keys()]) if (k.startsWith(`${keyMap(r.column)}|`)) cs.unstage(k);
      cs.stage(keyMap(r.column), { kind: "mapping", action: "set", column: r.column, entity_class: cls }, `Set “${r.column}” to ${cls}`);
    }
  };
  const stageBulk = (action, cls) => {
    const sel = rows.filter((r) => picked.has(r.column));
    if (!sel.length) { status.textContent = "Select some rows first."; return; }
    for (const r of sel) stageMap(r, action, cls);
    picked.clear(); refresh();
  };

  const refresh = () => {
    status.textContent = `${picked.size} selected`;
    for (const b of boxes) b.box.checked = picked.has(b.column);
    master.checked = boxes.length > 0 && picked.size > 0 && boxes.every((b) => b.tr.hidden || picked.has(b.column));
  };
  const master = el("input"); master.type = "checkbox"; master.title = "select every row shown";
  master.addEventListener("change", () => {
    for (const b of boxes) if (!b.tr.hidden) { if (master.checked) picked.add(b.column); else picked.delete(b.column); }
    refresh();
  });

  const table = el("table", "dash-table curate-table");
  const head = el("thead"); const hr = el("tr");
  hr.appendChild(cpTd(master));
  for (const h of ["Column", "Proposed class", "Conf.", "Bridge", "Sample values", "Description for text2sql"]) hr.appendChild(el("th", null, h));
  head.appendChild(hr);
  const tbody = el("tbody");
  for (const r of rows) {
    const tr = el("tr");
    const box = el("input"); box.type = "checkbox";
    box.addEventListener("change", () => { if (box.checked) picked.add(r.column); else picked.delete(r.column); refresh(); });
    tr.appendChild(cpTd(box));
    const badge = el("span", "curate-badge"); badge.hidden = true;
    const colCell = cpTd(r.column, "curate-col"); colCell.append(document.createTextNode(" "), badge);
    tr.appendChild(colCell);
    tr.appendChild(cpTd(r.maps.map((m) => m.entity_class).join(", ") || "—"));
    tr.appendChild(cpTd(r.maps.map((m) => (m.confidence != null ? Number(m.confidence).toFixed(1) : "")).join(", ")));
    tr.appendChild(cpTd(r.bridge ? `proposed${r.bridge.confidence != null ? " " + Number(r.bridge.confidence).toFixed(2) : ""}` : "—"));
    const sampleTd = cpTd(r.sample || "no sample", "curate-sample");
    sampleTd.title = (t.samples[r.column] || []).join(", ");
    tr.appendChild(sampleTd);
    const inp = el("input"); inp.type = "text"; inp.value = r.described; inp.placeholder = "what this column means";
    // an edited description is staged as you type; putting the old text back takes it out again
    inp.addEventListener("input", () => {
      if (inp.value.trim() !== r.described) cs.stage(keyDesc(r.column), { kind: "describe", column: r.column, text: inp.value }, `Describe “${r.column}”: ${inp.value.trim().slice(0, 60)}${inp.value.trim().length > 60 ? "…" : ""}`);
      else cs.unstage(keyDesc(r.column));
    });
    descInputs.set(r.column, inp);
    tr.appendChild(cpTd(inp));
    tr.dataset.pending = r.maps.length || r.bridge ? "1" : "";
    tbody.appendChild(tr);
    boxes.push({ column: r.column, box, tr, badge });
  }
  table.append(head, tbody);
  cs.onChange(() => {
    for (const b of boxes) {
      const kinds = [...cs.items.keys()].filter((k) => k.startsWith(`${b.column}|`)).map((k) => cs.get(k).op.action || cs.get(k).op.kind);
      b.tr.classList.toggle("curate-dirty", kinds.length > 0);
      b.badge.hidden = kinds.length === 0;
      b.badge.textContent = [...new Set(kinds)].join(", ");
    }
  });

  const applyFilter = () => {
    for (const b of boxes) b.tr.hidden = state.filter === "pending" && !b.tr.dataset.pending;
    refresh();
  };
  const filter = el("select");
  for (const [v, l] of [["pending", "columns with a proposal"], ["all", "all columns"]]) { const o = el("option", null, l); o.value = v; filter.appendChild(o); }
  filter.addEventListener("change", () => { state.filter = filter.value; applyFilter(); });

  const bar = el("div", "dash-form curate-bar");
  const sel = (label, pred) => cpBtn(label, () => { for (const b of boxes) if (!b.tr.hidden && pred(b)) picked.add(b.column); refresh(); });
  bar.append(
    el("label", null, "Show "), filter,
    sel("Select all shown", () => true),
    sel("Select high confidence (≥ 0.8)", (b) => rowOf.get(b.column).maps.some((m) => (m.confidence || 0) >= 0.8)),
    cpBtn("Clear selection", () => { picked.clear(); refresh(); }),
    cpBtn("Confirm selected", () => stageBulk("confirm")),
    cpBtn("Clear selected", () => stageBulk("clear")),
    status,
  );

  const classes = el("input"); classes.type = "text"; classes.placeholder = "entity class"; classes.size = 14;
  const setBar = el("div", "dash-form curate-bar");
  setBar.append(
    el("span", "dash-note", "Set a class on the selected columns:"), classes,
    cpBtn("Set class on selected", () => {
      const c = classes.value.trim();
      if (!c) { status.textContent = "Type an entity class first."; return; }
      stageBulk("set", c);
    }),
  );

  // the table's own description is a describe op without a column, staged like the rest
  const tableDesc = el("input"); tableDesc.type = "text"; tableDesc.size = 60; tableDesc.value = d.description || "";
  tableDesc.placeholder = "what this table is: one row per what";
  tableDesc.addEventListener("input", () => {
    if (tableDesc.value.trim() !== (d.description || "")) cs.stage("__table|describe", { kind: "describe", column: null, text: tableDesc.value }, `Describe the table: ${tableDesc.value.trim().slice(0, 60)}`);
    else cs.unstage("__table|describe");
  });
  const tableRow = el("div", "dash-form curate-bar");
  tableRow.append(el("span", "dash-note", "Table description:"), tableDesc);

  const scroll = el("div", "curate-scroll");
  scroll.appendChild(table);
  det.append(bar, setBar, note, cs.node, scroll, tableRow);
  if (!t.grain_confirmed) {
    const foot = el("div", "dash-form curate-bar");
    const grain = el("select");
    for (const g of ["instance", "lookup", "normative"]) grain.appendChild(el("option", null, g));
    if (t.grain) grain.value = t.grain;
    foot.append(el("span", "dash-note", "Grain:"), grain, cpBtn("Confirm grain", () => cpApply(`${base}/grain`, { ...common, grain: grain.value }, `Confirmed the grain of ${t.table} as ${grain.value}.`, cpLoadTables)));
    det.appendChild(foot);
  }
  applyFilter();
  return det;
}

// ── graph health: the actions on what Insights found (findings are read in Explore → Insights) ──
const CP_SAMEAS = ["same_as_candidates", "split_signal"];
const CP_REEXTRACT = ["fragments", "attribution_suspects"];

async function cpLoadHealth() {
  const body = document.getElementById("curate-health-body");
  if (!curDomainEl.value) return cpNeedDomain(body, "actions");
  body.replaceChildren(el("p", "dash-note", "Loading…"));
  const domain = curDomainEl.value;
  try {
    const d = await api(`/api/insights?domain=${encodeURIComponent(domain)}`);
    const health = d.findings.filter((f) => f.kind === "health");
    body.replaceChildren(el("p", "dash-note", `snapshot ${d.created_at} · ${health.length} health finding(s). Read them in Explore → Insights; act on them here.`));
    const byDetector = new Map();
    for (const f of health) { if (!byDetector.has(f.detector)) byDetector.set(f.detector, []); byDetector.get(f.detector).push(f); }
    if (!health.length) body.appendChild(el("p", "dash-empty", "No health findings."));
    for (const [detector, list] of byDetector) body.appendChild(cpHealthGroup(domain, detector, list));
  } catch (err) { body.replaceChildren(el("p", "dash-note", `${err.message}`)); }
}

function cpHealthGroup(domain, detector, list) {
  const row = el("div", "curate-row");
  row.appendChild(el("span", "curate-badge", `${list.length}`));
  const main = el("div");
  main.appendChild(el("strong", null, detector));
  const open = cpBtn("Read in Insights", () => { document.querySelector('.tab[data-tab="insights"]').click(); });
  if (CP_SAMEAS.includes(detector)) {
    main.appendChild(el("div", "dash-note", "Proposes same-as groups for the Same-as queue (LLM calls; nothing is merged until you approve there)."));
    const send = cpBtn(`Send ${list.length} to the same-as queue…`, async () => {
      if (!window.confirm(`Propose same-as groups from ${list.length} finding(s)? This calls the LLM; nothing is merged yet.`)) return;
      send.disabled = true;
      try {
        const res = await curPost("/api/insights/same-as/propose", { domain, keys: list.map((f) => f.key) });
        cpPreviewEl.replaceChildren(el("p", null, `Proposed: ${JSON.stringify(res.stats)}; skipped ${(res.skipped || []).length}. Open the Same-as pane to review.`));
      } catch (err) { cpPreviewEl.replaceChildren(el("p", "dash-note", `Failed: ${err.message}`)); }
      finally { send.disabled = false; }
    });
    main.appendChild(send);
  } else if (CP_REEXTRACT.includes(detector)) {
    main.appendChild(el("div", "curate-evidence", `Evidence is in Insights. To redo a source note: artmind ingest sync "<path>" --reextract`));
  } else {
    main.appendChild(el("div", "dash-note", "A schema-level finding: edit the schema (Reference → Schemas shows it), then re-extract."));
  }
  main.appendChild(open);
  row.appendChild(main);
  return row;
}

// Insights cards call this: open Curate on the health pane for a domain.
window.cpOpenHealth = function (domain) {
  curDomainEl.value = domain;
  document.querySelector('.tab[data-tab="curate"]').click();
  cpShowQueue("health");
};

// ── mart ─────────────────────────────────────────────────────────────
// The review queue can hold hundreds of proposals: the server filters, orders and pages it; the pane
// keeps its filters and page across reloads, and works a page at a time (select, accept, reject).
const cpMart = { dimension: "", match: "", maxConf: "", sort: "confidence", limit: 50, offset: 0, domain: "" };
const CP_MART_LEVELS = {
  place: ["venue", "locality", "city", "region", "country"],
  person: ["group", "relation", "side"],
  type: ["family"],
};

function cpMartQuery(withStatus) {
  const q = new URLSearchParams({ domain: curDomainEl.value, sort: cpMart.sort, limit: cpMart.limit, offset: cpMart.offset });
  if (cpMart.dimension) q.set("dimension", cpMart.dimension);
  if (cpMart.match.trim()) q.set("match", cpMart.match.trim());
  if (cpMart.maxConf !== "") q.set("max_confidence", cpMart.maxConf);
  if (!withStatus) q.set("status", "false");
  return q;
}

function cpMartName(key) {
  if (key.startsWith("type:")) return { name: key.slice(5), cls: "type" };
  const [name, cls] = key.split("|");
  return { name, cls: (cls || "").toLowerCase() };
}

function cpMartSummary(status) {
  const cov = (status && status.coverage) || {};
  const strip = el("div", "curate-strip");
  const count = (n, label) => { const c = el("div", "curate-count"); c.appendChild(el("b", null, String(n))); c.appendChild(document.createTextNode(label)); return c; };
  strip.appendChild(count((status && status.proposed) ?? 0, "proposals waiting"));
  for (const [dim, c] of Object.entries(cov)) {
    const by = Object.entries(c.by_source || {}).map(([k, v]) => `${v} ${k}`).join(", ");
    const lvl = Object.entries(c).filter(([k]) => k.startsWith("with_")).map(([k, v]) => `${v} ${k.slice(5)}`).join(", ");
    strip.appendChild(count(c.members, ` ${dim}s${lvl ? ` · ${lvl}` : ""}${by ? ` · ${by}` : ""}`));
  }
  return strip;
}

function cpMartToolbar(d, reload) {
  const bar = el("div", "curate-bar");
  const field = (node, title) => { node.title = title; bar.appendChild(node); return node; };
  const dim = el("select");
  for (const [v, label] of [["", `All (${Object.values(d.by_dimension || {}).reduce((a, b) => a + b, 0)})`],
                            ...["place", "person", "type"].map((x) => [x, `${x} (${(d.by_dimension || {})[x] || 0})`])]) {
    const o = el("option", null, label); o.value = v; dim.appendChild(o);
  }
  dim.value = cpMart.dimension;
  dim.addEventListener("change", () => { cpMart.dimension = dim.value; cpMart.offset = 0; reload(); });
  field(dim, "dimension");
  const find = el("input"); find.type = "search"; find.placeholder = "Search name or level…"; find.value = cpMart.match; find.size = 24;
  let timer = null;
  find.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => { cpMart.match = find.value; cpMart.offset = 0; reload(); }, 300);
  });
  field(find, "substring of the member or any level value");
  const conf = el("select");
  for (const [v, label] of [["", "Any confidence"], ["0.5", "≤ 0.5 (weakest)"], ["0.7", "≤ 0.7"], ["0.8", "≤ 0.8"]]) {
    const o = el("option", null, label); o.value = v; conf.appendChild(o);
  }
  conf.value = cpMart.maxConf;
  conf.addEventListener("change", () => { cpMart.maxConf = conf.value; cpMart.offset = 0; reload(); });
  field(conf, "show proposals at or below this confidence");
  const sort = el("select");
  for (const [v, label] of [["confidence", "Weakest first"], ["name", "A–Z"]]) {
    const o = el("option", null, label); o.value = v; sort.appendChild(o);
  }
  sort.value = cpMart.sort;
  sort.addEventListener("change", () => { cpMart.sort = sort.value; cpMart.offset = 0; reload(); });
  field(sort, "order");
  const size = el("select");
  for (const n of [25, 50, 100, 200]) { const o = el("option", null, `${n} / page`); o.value = n; size.appendChild(o); }
  size.value = String(cpMart.limit);
  size.addEventListener("change", () => { cpMart.limit = Number(size.value); cpMart.offset = 0; reload(); });
  field(size, "rows per page");
  return bar;
}

function cpMartPager(d, reload) {
  const bar = el("div", "curate-bar");
  const from = d.rows_total ? cpMart.offset + 1 : 0;
  const to = cpMart.offset + d.rows.length;
  const prev = cpBtn("‹ Prev", () => { cpMart.offset = Math.max(0, cpMart.offset - cpMart.limit); reload(); });
  const next = cpBtn("Next ›", () => { cpMart.offset += cpMart.limit; reload(); });
  prev.disabled = cpMart.offset <= 0;
  next.disabled = to >= d.rows_total;
  bar.append(prev, el("span", "dash-note", `${from}–${to} of ${d.rows_total}`), next);
  return bar;
}

let cpMartVocab = {};
let cpMartCs = null;               // staged decisions; outlives paging and filters, not a domain change
let cpMartRows = new Map();        // proposal id -> row, for every page seen (names in the staged list)
let cpMartPaint = () => {};        // repaints the badges of the rows on screen

// Whole pane: coverage strip (mart status, reads the graph), toolbar, list.
async function cpLoadMart() {
  const body = document.getElementById("curate-mart-body");
  if (!curDomainEl.value) return cpNeedDomain(body, "the mart");
  if (cpMart.domain !== curDomainEl.value) Object.assign(cpMart, { dimension: "", match: "", maxConf: "", offset: 0, domain: curDomainEl.value });
  body.replaceChildren(el("p", "dash-note", "Loading…"));
  try {
    const d = await api(`/api/curate/mart?${cpMartQuery(true)}`);
    cpMartVocab = (d.vocabulary && d.vocabulary.values) || {};
    const holder = el("div");
    holder.id = "curate-mart-list";
    const msg = el("p", "dash-note");
    msg.id = "curate-mart-msg";
    cpMartRows = new Map();
    cpMartCs = cpChangeSet({
      path: "/api/curate/mart/batch",
      body: () => ({ domain: curDomainEl.value }),
      done: async (res) => { await cpReloadMartList(); return `Applied ${(res.done || []).length}. Rebuild the mart to see it in the tables.`; },
      result: () => document.getElementById("curate-mart-msg"),
    });
    cpMartCs.onChange(() => cpMartPaint());
    body.replaceChildren(cpMartSummary(d.status), cpMartToolbar(d, cpReloadMartList), msg, cpMartCs.node, holder,
      cpBtn("Rebuild mart…", () => cpWrite("/api/curate/mart/build", { domain: curDomainEl.value }, "rebuild", cpLoadMart)));
    if (d.rows.length === 0 && cpMart.offset > 0) { cpMart.offset = 0; return cpReloadMartList(); }
    cpMartRender(holder, d);
  } catch (err) { body.replaceChildren(el("p", "dash-note", `${err.message}`)); }
}

// Filters, paging and after a write: only the list (the toolbar keeps focus and typing).
async function cpReloadMartList() {
  const holder = document.getElementById("curate-mart-list");
  if (!holder) return cpLoadMart();
  holder.style.opacity = "0.5";
  try {
    const d = await api(`/api/curate/mart?${cpMartQuery(false)}`);
    if (d.rows.length === 0 && cpMart.offset > 0) { cpMart.offset = Math.max(0, d.rows_total - cpMart.limit); return cpReloadMartList(); }
    cpMartRender(holder, d);
    const all = document.querySelector("#curate-mart-body select[title=dimension]");
    if (all) {
      const n = d.by_dimension || {};
      all.options[0].textContent = `All (${Object.values(n).reduce((a, b) => a + b, 0)})`;
      for (const o of [...all.options].slice(1)) o.textContent = `${o.value} (${n[o.value] || 0})`;
    }
  } catch (err) { holder.replaceChildren(el("p", "dash-note", `${err.message}`)); }
  finally { holder.style.opacity = ""; }
}

function cpMartRender(holder, d) {
  holder.replaceChildren();
  d.vocabulary = { values: cpMartVocab };
  if (!d.rows.length) {
    const any = Object.values(d.by_dimension || {}).some((n) => n > 0);
    holder.appendChild(el("p", "dash-empty", any ? "No proposals match these filters." : "No unreviewed proposals."));
    return;
  }
  const vocab = (d.vocabulary && d.vocabulary.values) || {};
  const picked = new Set();          // ticked on this page; cleared on a page change, staged changes are not
  const edits = new Map();           // proposal id -> {level: value} for rows the user changed
  for (const r of d.rows) cpMartRows.set(r.id, r);
  const boxes = [];
  const status = el("span", "dash-note");
  const master = el("input"); master.type = "checkbox"; master.title = "select every row on this page";

  const nameOf = (r) => `${cpMartName(r.member_key || "").name} (${r.dimension})`;
  // Staging one row: accepting carries the levels the user corrected; rejecting keeps the record.
  const stageRow = (action, r) => {
    const op = { action, id: r.id };
    let text = `${action === "accept" ? "Accept" : "Reject"} “${nameOf(r)}”`;
    if (action === "accept" && edits.has(r.id)) {
      op.levels = { ...r.levels, ...edits.get(r.id) };
      text += ` with ${Object.entries(edits.get(r.id)).map(([k, v]) => `${k}=${v || "—"}`).join(", ")}`;
    }
    cpMartCs.stage(r.id, op, text);
  };
  const refresh = () => {
    status.textContent = `${picked.size} selected`;
    for (const b of boxes) b.box.checked = picked.has(b.id);
    master.checked = picked.size > 0 && picked.size === boxes.length;
    accept.disabled = reject.disabled = picked.size === 0;
  };
  const stageSelected = (action) => {
    for (const id of picked) stageRow(action, cpMartRows.get(id));
    picked.clear(); refresh();
  };
  cpMartPaint = () => {
    for (const b of boxes) {
      const it = cpMartCs.get(b.id);
      b.tr.classList.toggle("curate-dirty", !!it);
      b.badge.hidden = !it;
      b.badge.textContent = it ? it.op.action : "";
      b.tr.classList.toggle("curate-staged-reject", !!it && it.op.action === "reject");
    }
  };
  const accept = cpBtn("Accept selected", () => stageSelected("accept"));
  const reject = cpBtn("Reject selected", () => stageSelected("reject"));
  master.addEventListener("change", () => {
    for (const b of boxes) { if (master.checked) picked.add(b.id); else picked.delete(b.id); }
    refresh();
  });

  const actions = el("div", "curate-bar");
  actions.append(accept, reject, status);
  holder.appendChild(actions);

  const table = el("table", "dash-table curate-table");
  const head = el("thead"); const hr = el("tr");
  hr.appendChild(cpTd(master));
  for (const h of ["Member", "Kind", "Proposed levels (edit to correct)", "Conf.", ""]) hr.appendChild(el("th", null, h));
  head.appendChild(hr);
  table.appendChild(head);
  const tbody = el("tbody");
  for (const r of d.rows) {
    const tr = el("tr");
    const box = el("input"); box.type = "checkbox";
    box.addEventListener("change", () => { if (box.checked) picked.add(r.id); else picked.delete(r.id); refresh(); });
    const badge = el("span", "curate-badge"); badge.hidden = true;
    boxes.push({ id: r.id, box, tr, badge });
    const who = cpMartName(r.member_key || "");
    const name = cpTd(el("span", null, who.name), "curate-col");
    name.title = r.member_key;
    name.append(document.createTextNode(" "), badge);
    tr.append(cpTd(box), name, cpTd(el("span", "curate-badge", r.dimension)));
    const levels = el("div", "curate-levels");
    for (const lv of CP_MART_LEVELS[r.dimension] || Object.keys(r.levels || {})) {
      const closed = (vocab[r.dimension] || {})[lv];
      let input;
      if (closed && closed.length) {
        input = el("select");
        for (const v of ["", ...closed]) { const o = el("option", null, v || "—"); o.value = v; input.appendChild(o); }
      } else { input = el("input"); input.type = "text"; input.placeholder = lv; }
      input.value = (r.levels || {})[lv] ?? "";
      input.title = lv;
      input.setAttribute("aria-label", lv);
      input.dataset.level = lv;
      input.addEventListener("input", () => {
        const e = edits.get(r.id) || {};
        e[lv] = input.value;
        edits.set(r.id, e);
        stageRow("accept", r);
      });
      const cell = el("label", "curate-level");
      cell.appendChild(el("span", null, lv));
      cell.appendChild(input);
      levels.appendChild(cell);
    }
    tr.appendChild(cpTd(levels));
    tr.appendChild(cpTd(Number(r.confidence || 0).toFixed(2), "curate-conf"));
    const one = el("div", "curate-bar");
    one.append(cpBtn("Accept", () => stageRow("accept", r)), cpBtn("Reject", () => stageRow("reject", r)));
    tr.appendChild(cpTd(one));
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  const scroll = el("div", "curate-scroll");
  scroll.appendChild(table);
  holder.appendChild(scroll);
  holder.appendChild(cpMartPager(d, cpReloadMartList));
  refresh();
  cpMartPaint();
}

// ── vocabulary ───────────────────────────────────────────────────────
let cpVocabPoll = null;

function cpVocabStatusLine(st) {
  if (!st) return "Status could not be read for this domain.";
  const base = `${st.documents} documents, ${st.accepted} accepted, ${st.pending} pending names.`;
  return st.empty ? `${base} Not built yet: names written differently stay separate until it is.` : base;
}

// Propose: the dry run first (calls, cost, what leaves the machine), the real run only after a confirm.
async function cpVocabPropose(domain, msg) {
  msg.textContent = "Counting…";
  try {
    const dry = await curPost("/api/curate/vocabulary/propose", { domain, dry_run: true });
    const effect = dry.effect || {};
    const llm = effect.llm || {};
    const cost = llm.est_cost_usd == null ? "" : `, about $${Number(llm.est_cost_usd).toFixed(2)}`;
    msg.replaceChildren(
      el("p", null, effect.summary || "Propose names."),
      el("p", "dash-note", `${llm.calls == null ? "?" : llm.calls} LLM calls${cost}. The text of ${dry.documents} documents is sent to the configured provider.`));
    const go = cpBtn("Send text and propose", async () => {
      go.disabled = true;
      try {
        await curPost("/api/curate/vocabulary/propose", { domain, dry_run: false });
        msg.replaceChildren(el("p", "dash-note", "Running… this can take several minutes."));
        clearInterval(cpVocabPoll);
        cpVocabPoll = setInterval(async () => {
          const s = await api("/api/curate/vocabulary/propose");
          if (s.state === "running") return;
          clearInterval(cpVocabPoll);
          if (s.state === "failed") { msg.replaceChildren(el("p", "dash-note", `Failed: ${s.error}`)); return; }
          const added = s.result && s.result.stats ? s.result.stats.added : 0;
          msg.replaceChildren(el("p", null, `Done. ${added} names added as pending.`));
          cpLoadVocabulary();
        }, 3000);
      } catch (err) { msg.replaceChildren(el("p", "dash-note", `Failed: ${err.message}`)); }
    }, false);
    msg.appendChild(go);
  } catch (err) { msg.textContent = `Preview failed: ${err.message}`; }
}

let cpVocabFilter = { cls: "", text: "" };

async function cpLoadVocabulary() {
  const body = document.getElementById("curate-vocabulary-body");
  const domain = curDomainEl.value;
  if (!domain) return cpNeedDomain(body, "its vocabulary");
  body.replaceChildren(el("p", "dash-note", "Loading…"));
  try {
    const d = await api(`/api/curate/vocabulary?domain=${encodeURIComponent(domain)}`);
    const msg = el("div", "dash-note");
    const bar = el("div", "curate-bar");
    bar.append(cpBtn("Propose names…", () => cpVocabPropose(domain, msg)));

    // Decisions are staged (see cpChangeSet): the row gets a badge, the panel lists the change.
    const rowsById = new Map(d.rows.map((r) => [r.id, r]));
    const picked = new Set();
    const rowEls = [];
    const nameOf = (id) => (rowsById.get(id) || {}).name || id;
    const cs = cpChangeSet({
      path: "/api/curate/vocabulary/batch",
      body: () => ({ domain }),
      done: async (res) => { await cpLoadVocabulary(); return `Done. ${(res.effect && res.effect.summary) || ""}`; },
      result: () => document.getElementById("curate-vocabulary-msg"),
    });
    const changes = cs.node;
    const stage = (op) => {
      // one change per entry; a merge also claims the entry it folds away
      const key = op.action === "merge" ? op.drop_id : op.id;
      const text = op.action === "accept" ? `Accept “${nameOf(op.id)}”` + (op.aliases && op.aliases.length ? ` (+ ${op.aliases.join(", ")})` : "")
        : op.action === "reject" ? `Reject “${nameOf(op.id)}”`
        : op.action === "rename" ? `Rename “${nameOf(op.id)}” → “${op.name}”`
        : op.action === "merge" ? `Merge “${nameOf(op.drop_id)}” into “${nameOf(op.id)}”` + (rowsById.has(op.id) ? "" : " (resolved when you apply)")
        : op.action === "retype" ? `Set type of “${nameOf(op.id)}” to ${op.type}`
        : op.action === "reclass" ? `Move “${nameOf(op.id)}” to ${op.class}` + (op.type ? ` (type ${op.type})` : "")
        : `Split alias “${op.alias}” off “${nameOf(op.id)}”`;
      if (op.action === "merge") cs.unstage(op.id);
      cs.stage(key, op, text);
    };
    cs.onChange(() => {
      for (const x of rowEls) {
        const it = cs.get(x.r.id);
        x.tr.classList.toggle("curate-dirty", !!it);
        x.badge.textContent = it ? it.op.action : "";
        x.badge.hidden = !it;
        x.tr.classList.toggle("curate-staged-reject", !!it && it.op.action === "reject");
      }
    });

    // ── selection (bulk accept / reject of the ticked rows) ──
    const master = el("input"); master.type = "checkbox"; master.title = "select every row shown";
    const pickedCount = el("span", "dash-note");
    const acceptSel = cpBtn("Accept selected", () => { for (const id of picked) stage({ action: "accept", id, aliases: (rowsById.get(id).proposed_aliases || []) }); picked.clear(); syncBoxes(); });
    const rejectSel = cpBtn("Reject selected", () => { for (const id of picked) stage({ action: "reject", id }); picked.clear(); syncBoxes(); });
    const syncBoxes = () => { for (const x of rowEls) x.box.checked = picked.has(x.r.id); refreshPicked(); };
    function refreshPicked() {
      pickedCount.textContent = `${picked.size} selected`;
      acceptSel.disabled = rejectSel.disabled = picked.size === 0;
      const shown = rowEls.filter((x) => !x.tr.hidden);
      master.checked = shown.length > 0 && shown.every((x) => picked.has(x.r.id));
    }
    master.addEventListener("change", () => {
      for (const x of rowEls) if (!x.tr.hidden) { if (master.checked) picked.add(x.r.id); else picked.delete(x.r.id); }
      syncBoxes();
    });

    const table = el("table", "dash-table curate-table");
    const head = el("thead"); const hr = el("tr");
    hr.appendChild(cpTd(master));
    for (const h of ["Name", "Class", "Type", "Documents", "Aliases", ""]) hr.appendChild(el("th", null, h));
    head.appendChild(hr);
    table.appendChild(head);
    const tbody = el("tbody");
    for (const r of d.rows) {
      const tr = el("tr");
      const aliases = [...(r.aliases || []), ...(r.proposed_aliases || [])].join(", ");
      const box = el("input"); box.type = "checkbox";
      box.addEventListener("change", () => { if (box.checked) picked.add(r.id); else picked.delete(r.id); refreshPicked(); });
      const badge = el("span", "curate-badge"); badge.hidden = true;
      const nameCell = cpTd(r.name); nameCell.appendChild(document.createTextNode(" ")); nameCell.appendChild(badge);
      const acts = el("div", "curate-bar");
      acts.append(
        cpBtn("Accept", () => stage({ action: "accept", id: r.id, aliases: r.proposed_aliases || [] })),
        cpBtn("Reject", () => stage({ action: "reject", id: r.id })),
        cpBtn("Rename…", () => { const n = window.prompt("New name", r.name); if (n && n.trim()) stage({ action: "rename", id: r.id, name: n.trim() }); }),
        cpBtn("Merge into…", () => { const k = window.prompt(`Fold “${r.name}” into which entry? Type its name or id (accepted entries count too).`); if (k && k.trim()) stage({ action: "merge", id: k.trim(), drop_id: r.id }); }),
        cpBtn("Set type…", () => { const t = window.prompt(`Type of “${r.name}” (${r.class}${r.type ? `, now ${r.type}` : ""})`, r.type || ""); if (t && t.trim()) stage({ action: "retype", id: r.id, type: t.trim() }); }),
        cpBtn("Split alias…", () => { const a = window.prompt("Which alias names someone else?"); if (a && a.trim()) stage({ action: "split", id: r.id, alias: a.trim() }); }));
      tr.append(cpTd(box), nameCell, cpTd(r.class), cpTd(r.type || ""), cpTd(r.documents), cpTd(aliases), cpTd(acts));
      tr.title = r.id;
      tbody.appendChild(tr);
      rowEls.push({ tr, r, box, badge, cls: r.class || "", text: `${r.name} ${aliases} ${r.type || ""}`.toLowerCase() });
    }
    table.appendChild(tbody);
    // Client-side filter: class dropdown + free text over name and aliases. Kept across reloads.
    const classes = [...new Set(d.rows.map((r) => r.class).filter(Boolean))].sort();
    const clsSel = el("select");
    clsSel.appendChild(new Option("All classes", ""));
    for (const c of classes) clsSel.appendChild(new Option(`${c} (${d.rows.filter((r) => r.class === c).length})`, c));
    const txt = el("input"); txt.type = "search"; txt.placeholder = "Filter name or alias";
    const count = el("span", "dash-note");
    const applyFilter = () => {
      cpVocabFilter = { cls: clsSel.value, text: txt.value };
      const q = txt.value.trim().toLowerCase();
      let shown = 0;
      for (const x of rowEls) {
        const ok = (!clsSel.value || x.cls === clsSel.value) && (!q || x.text.includes(q));
        x.tr.hidden = !ok;
        if (ok) shown++;
      }
      count.textContent = `${shown} of ${rowEls.length} shown` +
        (d.rows_total > rowEls.length ? ` (list cut: ${d.rows_total} pending in total)` : "");
      refreshPicked();
    };
    if (classes.includes(cpVocabFilter.cls)) clsSel.value = cpVocabFilter.cls;
    txt.value = cpVocabFilter.text;
    clsSel.addEventListener("change", applyFilter);
    txt.addEventListener("input", applyFilter);
    const filterBar = el("div", "curate-bar");
    filterBar.append(clsSel, txt, count, acceptSel, rejectSel, pickedCount);
    applyFilter();
    changes.hidden = true;
    const note = el("div", "dash-note"); note.id = "curate-vocabulary-msg";
    const list = d.rows.length ? el("div", "curate-scroll") : el("p", "dash-empty", "No pending names.");
    if (d.rows.length) list.appendChild(table);
    body.replaceChildren(el("p", null, cpVocabStatusLine(d.status)), bar, ...(d.rows.length ? [filterBar] : []), note, msg, changes, list);
  } catch (err) { body.replaceChildren(el("p", "dash-note", `${err.message}`)); }
}

// ── queue switching + deep link ──────────────────────────────────────
const CP_LOADERS = { conflicts: cpLoadConflicts, tables: cpLoadTables, health: cpLoadHealth, mart: cpLoadMart, vocabulary: cpLoadVocabulary, sameas: () => curLoadSameAs() };

function cpShowQueue(queue) {
  if (!CP_LOADERS[queue]) queue = "sameas";
  for (const b of document.querySelectorAll("#curate-queues .tab")) b.classList.toggle("active", b.dataset.queue === queue);
  for (const p of document.querySelectorAll("[data-queue-pane]")) p.hidden = p.dataset.queuePane !== queue;
  cpClear();
  CP_LOADERS[queue]();
}
function cpCurrentQueue() {
  const a = document.querySelector("#curate-queues .tab.active");
  return a ? a.dataset.queue : "sameas";
}

document.getElementById("curate-queues").addEventListener("click", (e) => {
  const b = e.target.closest(".tab[data-queue]");
  if (b) cpShowQueue(b.dataset.queue);
});
document.getElementById("curate-conflict-status").addEventListener("change", cpLoadConflicts);
document.getElementById("curate-push-catalogue").addEventListener("click", () => {
  if (!curDomainEl.value) { curStatusEl.textContent = "Pick a domain first."; return; }
  cpWrite("/api/curate/catalogue", { domain: curDomainEl.value }, "push the catalogue to the graph", cpLoadTables);
});
curDomainEl.addEventListener("change", () => { if (cpCurrentQueue() !== "sameas") cpShowQueue(cpCurrentQueue()); });
document.getElementById("curate-reload").addEventListener("click", () => { if (cpCurrentQueue() !== "sameas") cpShowQueue(cpCurrentQueue()); });

// ?queue= : open that queue once the tab has loaded its domains.
window.addEventListener("DOMContentLoaded", () => {
  const q = new URLSearchParams(window.location.search).get("queue");
  if (!q) return;
  setTimeout(() => cpShowQueue(q), 900);
});
