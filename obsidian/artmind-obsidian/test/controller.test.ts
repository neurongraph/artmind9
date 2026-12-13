import { describe, expect, it } from "vitest";
import type { GitAction } from "../src/bridge";
import type { CliResult } from "../src/cli";
import { errorText } from "../src/cli";
import { type CliLike, Controller, type Snapshot, type ViewsLike } from "../src/controller";
import type { Persisted } from "../src/persist";
import { DEFAULT_SETTINGS, type ArtmindSettings } from "../src/settings";
import type { BusyKey, PanelTarget, RowId } from "../src/state";
import { CONFIRM, NOTICE, countOf } from "../src/texts";
import type { ConfirmRequest } from "../src/views/confirmModal";
import { fixture } from "./fixtures";

function result(args: string[], exitCode: number, json: unknown, stderr = "", stdout?: string): CliResult {
  return {
    args,
    exitCode,
    ok: exitCode === 0,
    json,
    stdout: stdout ?? (json === null ? "" : JSON.stringify(json)),
    stderr,
    error: exitCode === 0 ? null : errorText(stderr),
    timedOut: false,
    startedAt: 0,
    durationMs: 10,
  };
}

/** A CliResult replayed from a captured fixture. */
function replay(name: string): CliResult {
  const f = fixture(name);
  return result(f.args, f.exit_code, f.json, f.stderr ?? "");
}

function failure(args: string[], message: string): CliResult {
  return result(args, 1, null, `╭─ Error ─╮\n│ ${message} │\n╰─╯`);
}

function dryRun(domain: string): CliResult {
  const f = fixture("projection-synthesize.dry-run");
  return result(["projection", "synthesize", "--domain", domain, "--dryRun", "--compact"], 0, { ...f.json, domain });
}

/** `vocabulary list` for a domain: the captured fixture, its summary replaced. */
function vocabularyList(domain: string, summary: Record<string, unknown> | null = {}): CliResult {
  const f = fixture("vocabulary-list.empty");
  const base = { domain, documents: 0, entries: 0, accepted: 0, pending: 0, file: false, empty: false };
  return result(["vocabulary", "list", "--domain", domain, "--compact"], 0, { ...f.json, domain, summary: summary === null ? null : { ...base, ...summary } });
}

/** The captured dry run of `vocabulary propose`, for `domain`. */
function proposeDryRun(domain: string): CliResult {
  const f = fixture("vocabulary-propose.dry-run");
  return result(["vocabulary", "propose", "--domain", domain, "--dryRun", "--compact"], 0, { ...f.json, domain });
}

const NO_REVIEW = { query_type: "structured", command: "db review", pending_count: 0, tables: [] };
const MODEL: string = fixture("projection-synthesize.dry-run").json.model;
const REBUILT: number = fixture("projection-rebuild.sweep").json.rebuilt;

/** A scripted answer: a result, or a function of the call's detail (the
 * job id, table, domain…). */
type Script = Partial<Record<keyof CliLike, CliResult | ((detail: string) => CliResult)>>;

/** A CliLike answering from `script`, recording every call. Unscripted
 * reads answer "every row done". */
class FakeCli implements CliLike {
  path = "artmind";
  calls: string[] = [];
  script: Script;

  constructor(script: Script = {}) {
    this.script = script;
  }

  private answer(name: keyof CliLike, fallback: () => CliResult, detail = ""): Promise<CliResult> {
    this.calls.push(detail ? `${name} ${detail}` : name);
    const scripted = this.script[name];
    return Promise.resolve(typeof scripted === "function" ? scripted(detail) : (scripted ?? fallback()));
  }

  setPath(path: string) {
    this.path = path;
  }
  version() {
    return this.answer("version", () => result(["--version"], 0, null, "", "artmind 0.9.0\n"));
  }
  status() {
    return this.answer("status", () => replay("vault-status.in-sync"));
  }
  sync() {
    return this.answer("sync", () => replay("vault-sync.success"));
  }
  resolve(dryRun: boolean) {
    return this.answer("resolve", () => replay("vault-resolve.dry-run"), dryRun ? "--dryRun" : "");
  }
  doctor() {
    return this.answer("doctor", () => replay("vault-doctor"));
  }
  ingestPending() {
    return this.answer("ingestPending", () => result(["ingest", "pending", "--compact"], 0, { notes: [], binaries: [], tables: [], errors: [] }));
  }
  ingestAsyncPending() {
    return this.answer("ingestAsyncPending", () => replay("ingest-async.pending"));
  }
  jobStatus(jobId: string) {
    return this.answer("jobStatus", () => replay("ingest-job-status.done"), jobId);
  }
  jobResults(jobId: string) {
    return this.answer("jobResults", () => replay("ingest-job-results.done"), jobId);
  }
  retryJob(jobId: string) {
    return this.answer("retryJob", () => replay("ingest-retry-job.failed"), jobId);
  }
  jobsActive() {
    return this.answer("jobsActive", () => result(["ingest", "jobs-active", "--compact"], 0, []));
  }
  tablesPending() {
    return this.answer("tablesPending", () => result(["ingest", "table2graph", "--pending", "--compact"], 0, []));
  }
  tableDryRun(table: string) {
    return this.answer("tableDryRun", () => replay("table2graph.dry-run"), table);
  }
  tableProject(table: string) {
    return this.answer("tableProject", () => replay("table2graph.dry-run"), table);
  }
  projectionStatus() {
    return this.answer("projectionStatus", () => replay("projection-status.ready"));
  }
  projectionRebuildSweep() {
    return this.answer("projectionRebuildSweep", () => replay("projection-rebuild.sweep"));
  }
  synthesizeDryRun(domain: string) {
    return this.answer("synthesizeDryRun", () => dryRun(domain), domain);
  }
  synthesize(domain: string, limit: number | null) {
    const args = ["projection", "synthesize", "--domain", domain, ...(limit === null ? [] : ["--limit", String(limit)]), "--compact"];
    return this.answer(
      "synthesize",
      () => result(args, 0, { domain, command: "projection_synthesize", model: MODEL, dry_run: false, examined: 3, synthesized: 1, counts: {}, results: [] }),
      limit === null ? domain : `${domain} --limit ${limit}`,
    );
  }
  dbReview() {
    return this.answer("dbReview", () => result(["db", "review", "--compact"], 0, NO_REVIEW));
  }
  sameasList() {
    return this.answer("sameasList", () => replay("sameas-list.empty"));
  }
  openConflicts(domains: string[]) {
    return this.answer("openConflicts", () => replay("query-graph-conflicts.none"), domains.join(","));
  }
  sameasPropose(domain: string, maxPairs: number) {
    return this.answer(
      "sameasPropose",
      () => result(["sameas", "propose", "--domain", domain, "--maxPairs", String(maxPairs), "--compact"], 0, DETECTED),
      `${domain} --maxPairs ${maxPairs}`,
    );
  }
  vocabularyStatus(domain: string) {
    return this.answer("vocabularyStatus", () => vocabularyList(domain), domain);
  }
  vocabularyProposeDryRun(domain: string) {
    return this.answer("vocabularyProposeDryRun", () => proposeDryRun(domain), domain);
  }
  vocabularyPropose(domain: string) {
    return this.answer(
      "vocabularyPropose",
      () => result(["vocabulary", "propose", "--domain", domain, "--compact"], 0, { domain, documents: 3, stats: { added: 5, updated: 0, previously_rejected: 0, document_scoped: 1 } }),
      domain,
    );
  }
  detectConflicts(domains: string[], maxPairs: number) {
    return this.answer(
      "detectConflicts",
      () => result(["ingest", "detect-conflicts", ...domains.flatMap((d) => ["--domain", d]), "--maxPairs", String(maxPairs), "--compact"], 0, DETECTED),
      `${domains.join(",")} --maxPairs ${maxPairs}`,
    );
  }
}

const DETECTED = { domains: ["general"], candidates: 12, llm_calls: 12, conflicts: ["c-1"], same_as_proposals: ["sp-1", "sp-2"] };

interface Shown {
  kind: string;
  text: string;
  target: PanelTarget | null;
}

function setup(options: {
  script?: Script;
  settings?: Partial<ArtmindSettings>;
  gitCommands?: GitAction[];
  pullIsOld?: boolean;
  /** Obsidian Git's autoPullInterval; 0 (its default) unless a test turns it on. */
  autoPull?: number;
  changes?: string[];
  ahead?: number | null;
  domains?: string[];
  persisted?: Persisted;
  detected?: { path: string | null; looked: string[] };
} = {}) {
  const cli = new FakeCli(options.script);
  const shown: Shown[] = [];
  const views = { renders: [] as Snapshot[], opened: [] as string[], confirms: [] as ConfirmRequest[] };
  const ran: GitAction[] = [];
  const tracked: number[] = [];
  const saved: Persisted[] = [];
  const available = options.gitCommands ?? ["pull", "commitAndSync", "commit"];
  let clock = 1_000_000;
  const viewsLike: ViewsLike = {
    render: (snapshot) => views.renders.push(snapshot),
    openPanel: (target) => views.opened.push(`panel:${target}`),
    openResolve: () => views.opened.push("resolve"),
    openTableReview: (table) => views.opened.push(`table:${table}`),
    confirm: (request) => views.confirms.push(request),
    openSynthesize: () => views.opened.push("synthesize"),
    openCurate: (kind) => views.opened.push(`curate:${kind}`),
    openAdmin: (path) => views.opened.push(`admin:${path}`),
  };
  const controller = new Controller({
    cli,
    git: { ahead: async () => (options.ahead === undefined ? 0 : options.ahead), artmindChanges: async () => options.changes ?? [] },
    bridge: {
      has: (action) => available.includes(action),
      run: (action) => {
        if (!available.includes(action)) return false;
        ran.push(action);
        return true;
      },
      instruction: (action) => `Run Obsidian Git: ${action}`,
      warning: () => null,
    },
    notifier: { show: (kind, text, target = null) => shown.push({ kind, text, target }) },
    views: viewsLike,
    settings: () => ({ ...DEFAULT_SETTINGS, ...options.settings }),
    detect: async () => options.detected ?? { path: "/Users/me/.local/bin/artmind", looked: ["/Users/me/.local/bin/artmind"] },
    domains: () => options.domains ?? ["general"],
    readObsidianGit: async () => ({ autoPullMinutes: options.autoPull ?? 0 }),
    persisted: options.persisted,
    persist: (p) => saved.push(p),
    now: () => clock,
    schedule: (fn) => fn(),
  });
  controller.attachWatchers({
    trackJob: () => tracked.push(clock),
    trackSynthesis: () => undefined,
    pullIsOld: () => options.pullIsOld ?? false,
    waitForPull: async () => "head",
  });
  const choose = (text: string, label: string) => {
    const request = views.confirms.find((r) => r.text === text);
    if (!request) throw new Error(`no confirm "${text}" in ${JSON.stringify(views.confirms.map((r) => r.text))}`);
    const choice = request.choices.find((c) => c.label === label);
    if (!choice) throw new Error(`no choice "${label}" on "${text}"`);
    choice.run();
  };
  const flush = async () => {
    for (let i = 0; i < 10; i++) await new Promise((resolve) => setTimeout(resolve, 0));
  };
  const rowOf = (id: RowId) => controller.checklist.rows.find((r) => r.id === id)!;
  return { cli, controller, shown, views, ran, tracked, saved, choose, flush, rowOf, advance: (ms: number) => (clock += ms) };
}

const WRITES = ["sync", "ingestAsyncPending", "tableProject", "resolve", "projectionRebuildSweep", "synthesize", "retryJob", "sameasPropose", "detectConflicts"];

describe("reading state (checklist spec §5.1)", () => {
  it("the first refresh runs every read, heavy ones included, and writes nothing", async () => {
    const t = setup({ domains: ["general", "habits", "general"] });

    await t.controller.refresh();

    expect(t.cli.calls.sort()).toEqual([
      "dbReview",
      "ingestPending",
      "jobsActive",
      "openConflicts general,habits",
      "projectionStatus",
      "sameasList",
      "status",
      "synthesizeDryRun general",
      "synthesizeDryRun habits",
      "tablesPending",
      "vocabularyStatus general",
      "vocabularyStatus habits",
    ]);
    expect(t.cli.calls.some((c) => WRITES.includes(c.split(" ")[0]))).toBe(false);
    const last = t.views.renders.at(-1)!;
    expect(last.checklist.ready).toBe(true);
    expect(last.inputs.synthesis).toEqual([
      { domain: "general", count: 1, model: MODEL },
      { domain: "habits", count: 1, model: MODEL },
    ]);
  });

  it("later refreshes skip the heavy reads unless asked", async () => {
    const t = setup();
    await t.controller.refresh();
    t.cli.calls.length = 0;

    await t.controller.refresh();
    expect(t.cli.calls).not.toContain("projectionStatus");

    await t.controller.refresh({ heavy: true });
    expect(t.cli.calls).toEqual(expect.arrayContaining(["projectionStatus", "dbReview", "synthesizeDryRun general"]));
  });

  it("on focus, the heavy reads run at most once a minute", async () => {
    const t = setup();
    await t.controller.refresh();
    t.cli.calls.length = 0;

    t.advance(30_000);
    t.controller.scheduleRefresh("focus");
    await t.flush();
    expect(t.cli.calls).toContain("status");
    expect(t.cli.calls).not.toContain("projectionStatus");

    t.advance(30_000);
    t.controller.scheduleRefresh("focus");
    await t.flush();
    expect(t.cli.calls).toContain("projectionStatus");
  });

  it("keeps a failed heavy read visible, and still counts the other domains", async () => {
    const t = setup({
      domains: ["general", "habits"],
      script: {
        synthesizeDryRun: (domain) =>
          domain === "habits" ? failure(["projection", "synthesize", "--domain", "habits", "--dryRun", "--compact"], "graph unreachable") : dryRun(domain),
      },
    });

    await t.controller.refresh();

    expect(t.controller.inputs.synthesis).toEqual([{ domain: "general", count: 1, model: MODEL }]);
    expect(t.controller.snapshot().readErrors).toEqual(["artmind projection synthesize --domain habits --dryRun --compact: graph unreachable"]);
  });

  it("keeps a failed background read visible, not silent", async () => {
    const t = setup({ script: { tablesPending: failure(["ingest", "table2graph", "--pending", "--compact"], "bad.yaml: invalid YAML") } });

    await t.controller.refresh();

    expect(t.controller.readErrors).toEqual(["artmind ingest table2graph --pending --compact: bad.yaml: invalid YAML"]);
  });

  it("a failing vault status is a problem, shown in row 1", async () => {
    const t = setup({ script: { status: failure(["vault", "status", "--compact"], "Not inside an artmind vault.") } });

    await t.controller.refresh();

    expect(t.controller.inputs.problem).toEqual({ kind: "failed", command: "vault status", message: "Not inside an artmind vault." });
    expect(t.rowOf("remote").summary).toBe("artmind can't run");
  });

  it("picks up a job started elsewhere and follows it", async () => {
    const t = setup({ script: { jobsActive: replay("ingest-jobs-active") } });

    await t.controller.refresh();

    expect(t.controller.inputs.activeJob?.job_id).toBe(fixture("ingest-jobs-active").json[0].job_id);
    expect(t.tracked.length).toBe(1);
  });

  it("the footer counts every artmind change, the plugin's own included (decision 6)", async () => {
    const t = setup({ changes: [".artmind/data/kg/general/doc/document.json"] });

    await t.controller.refresh();

    expect(t.rowOf("vault").summary).toBe("✎ 1 artmind file to commit · ↑ 0");
  });
});

describe("after a pull (spec P2)", () => {
  it("says what there is to apply, with no button, and applies nothing", async () => {
    const t = setup({ script: { status: replay("vault-status.behind") } });

    await t.controller.onHeadSettled();

    expect(t.shown).toEqual([{ kind: "pulled", text: "Pulled: 2 docs, 1 table to apply to graph.", target: "remote" }]);
    expect(t.cli.calls).not.toContain("sync");
  });

  it("says nothing when nothing is left to apply, or the notice is off", async () => {
    const quiet = setup();
    await quiet.controller.onHeadSettled();
    expect(quiet.shown).toEqual([]);

    const off = setup({ script: { status: replay("vault-status.behind") }, settings: { notices: { ...DEFAULT_SETTINGS.notices, pulled: false } } });
    await off.controller.onHeadSettled();
    expect(off.shown).toEqual([]);
  });

  it("new files: a text-only notice that opens row 2", () => {
    const t = setup();
    t.controller.onNewFiles(["Team/a.pdf"]);
    expect(t.shown).toEqual([{ kind: "newFiles", text: "1 new file in Team, ready to ingest.", target: "documents" }]);
  });
});

describe("Apply to graph (checklist spec §3.3)", () => {
  async function behind(options: Parameters<typeof setup>[0] = {}) {
    const t = setup({ ...options, script: { status: replay("vault-status.behind"), ...options.script } });
    await t.controller.refresh();
    return t;
  }

  it("asks to pull first when auto pull is off and the last pull is old, in the confirm modal", async () => {
    const t = await behind({ pullIsOld: true });

    await t.controller.apply();

    expect(t.views.confirms.map((r) => [r.text, r.choices.map((c) => c.label)])).toEqual([
      [CONFIRM.pullFirst, ["Pull, then apply", "Apply without pulling"]],
    ]);
    expect(t.cli.calls).not.toContain("sync");
    expect(t.shown).toEqual([]);

    t.choose(CONFIRM.pullFirst, "Pull, then apply");
    await t.flush();
    expect(t.ran).toEqual(["pull"]);
    expect(t.cli.calls).toContain("sync");
  });

  it("never asks to pull when Obsidian Git's auto pull is on (D10)", async () => {
    const t = await behind({ pullIsOld: true, autoPull: 10 });
    t.cli.calls.length = 0;

    await t.controller.apply();

    expect(t.views.confirms).toEqual([]);
    expect(t.cli.calls[0]).toBe("sync");
    expect(t.controller.inputs.obsidianGit).toEqual({ autoPullMinutes: 10 });
  });

  it("with auto pull off, row 1 says to turn it on", async () => {
    const t = await behind();
    expect(t.rowOf("remote").detail).toContain("Turn on Obsidian Git's auto pull to see commits pushed from another laptop");
  });

  it("applies straight away when Obsidian Git has no Pull command", async () => {
    const t = await behind({ pullIsOld: true, gitCommands: ["commit"] });
    t.cli.calls.length = 0;
    await t.controller.apply();
    expect(t.cli.calls[0]).toBe("sync");
  });

  it("says what it applied and names the next step; remembers it", async () => {
    const t = await behind({ script: { ingestPending: replay("ingest-pending") } });
    t.cli.script.status = replay("vault-status.in-sync");

    await t.controller.apply();

    expect(t.shown).toEqual([{ kind: "applyDone", text: "Applied to graph: 2 docs, 1 table. Next: ingest 4 files.", target: "remote" }]);
    expect(t.controller.inputs.lastApply).toMatchObject({ ok: true, summary: "Applied to graph: 2 docs, 1 table." });
    expect(t.saved.at(-1)!.lastApply?.summary).toBe("Applied to graph: 2 docs, 1 table.");
    expect(t.cli.calls).toEqual(expect.arrayContaining(["projectionStatus"]));
  });

  it("shows row 1 as applying while it runs", async () => {
    const t = await behind();
    await t.controller.apply();
    expect(t.views.renders.some((s) => s.checklist.rows[0].summary === "applying to graph…")).toBe(true);
  });

  it.each([
    ["vault-sync.refusal-merge-in-progress", NOTICE.resolveFirst],
    ["vault-sync.refusal-artmind-conflicts", NOTICE.resolveFirst],
    ["vault-sync.refusal-bookmark-unpulled", NOTICE.pullFirst],
    ["vault-sync.refusal-bookmark-not-ancestor", NOTICE.pullFirst],
    ["vault-sync.refusal-no-bookmark", NOTICE.noBookmark],
  ])("turns %s into a text-only notice", async (name, text) => {
    const t = await behind({ script: { sync: replay(name) } });

    await t.controller.apply();

    expect(t.shown).toEqual([{ kind: "prompt", text, target: "remote" }]);
  });

  it("an unknown failure is one friendly line; the raw error goes to row 1", async () => {
    const t = await behind({ script: { sync: failure(["vault", "sync", "--compact"], "git diff failed: fatal: bad object") } });

    await t.controller.apply();

    expect(t.shown).toEqual([{ kind: "error", text: "Couldn't apply to graph — details in the artmind panel.", target: "remote" }]);
    expect(t.rowOf("remote").detail).toContain("git diff failed: fatal: bad object");
    expect(t.controller.inputs.lastApply?.ok).toBe(false);
  });

  it("queues behind a job it didn't start, and applies when that job finishes", async () => {
    const t = await behind({ script: { sync: replay("vault-sync.refusal-worker-running") } });

    await t.controller.apply();
    expect(t.shown.map((s) => s.text)).toEqual([NOTICE.applyQueued]);

    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.running").json };
    t.cli.script.sync = replay("vault-sync.success");
    await t.controller.pollJob();
    await t.flush();
    expect(t.cli.calls.filter((c) => c === "sync")).toHaveLength(2);
    expect(t.shown.map((s) => s.kind)).toEqual(["prompt", "ingestDone", "applyDone"]);
  });

  it("is blocked while the plugin follows a job: says why, runs nothing", async () => {
    const t = await behind();
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.running").json };

    await t.controller.apply();

    expect(t.shown).toEqual([{ kind: "blocked", text: "An ingest job is running — apply after it finishes", target: "remote" }]);
    expect(t.cli.calls).not.toContain("sync");
  });
});

describe("Ingest what changed (checklist spec §3.3)", () => {
  it("asks to apply first when the other laptop has changes", async () => {
    const t = setup({ script: { status: replay("vault-status.behind"), ingestPending: replay("ingest-pending") } });
    await t.controller.refresh();

    await t.controller.ingestWhatChanged();

    expect(t.views.confirms.map((r) => [r.text, r.choices.map((c) => c.label)])).toEqual([[CONFIRM.applyFirst, ["Apply first", "Ingest anyway"]]]);
    expect(t.cli.calls).not.toContain("ingestAsyncPending");
  });

  it("[Apply first] applies, then submits exactly the pending files", async () => {
    const t = setup({ script: { status: replay("vault-status.behind"), ingestPending: replay("ingest-pending") } });
    await t.controller.refresh();
    await t.controller.ingestWhatChanged();
    t.cli.script.status = replay("vault-status.in-sync");

    t.choose(CONFIRM.applyFirst, "Apply first");
    await t.flush();

    expect(t.cli.calls.filter((c) => c === "sync" || c === "ingestAsyncPending")).toEqual(["sync", "ingestAsyncPending"]);
    expect(t.controller.inputs.activeJob?.job_id).toBe(fixture("ingest-async.pending").json.job_id);
    expect(t.tracked.length).toBeGreaterThan(0);
  });

  it("[Ingest anyway] ingests without applying", async () => {
    const t = setup({ script: { status: replay("vault-status.behind"), ingestPending: replay("ingest-pending") } });
    await t.controller.refresh();
    await t.controller.ingestWhatChanged();

    t.choose(CONFIRM.applyFirst, "Ingest anyway");
    await t.flush();

    expect(t.cli.calls).toContain("ingestAsyncPending");
    expect(t.cli.calls).not.toContain("sync");
  });

  it("following the current step never asks, and never asks about pulling (decision 4)", async () => {
    const t = setup({ pullIsOld: true, script: { ingestPending: replay("ingest-pending") } });
    await t.controller.refresh();

    await t.controller.ingestWhatChanged();

    expect(t.views.confirms).toEqual([]);
    expect(t.cli.calls).toContain("ingestAsyncPending");
  });

  it("says so when nothing is pending, and starts no job", async () => {
    const t = setup({ script: { ingestAsyncPending: replay("ingest-async.nothing-pending") } });

    await t.controller.ingestWhatChanged();

    expect(t.shown).toEqual([{ kind: "prompt", text: NOTICE.nothingToIngest, target: "documents" }]);
    expect(t.controller.inputs.activeJob).toBeNull();
    expect(t.tracked).toEqual([]);
  });

  it("warns, and still ingests, when Neo4j is unreachable", async () => {
    const t = setup({ script: { status: replay("vault-status.neo4j-unreachable"), ingestPending: replay("ingest-pending") } });
    await t.controller.refresh();

    await t.controller.ingestWhatChanged();

    expect(t.shown[0]).toEqual({ kind: "prompt", text: NOTICE.neo4jIngest, target: "documents" });
    expect(t.cli.calls).toContain("ingestAsyncPending");
  });

  it("is blocked while a job already runs", async () => {
    const t = setup();
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.running").json };

    await t.controller.ingestWhatChanged();

    expect(t.shown).toEqual([{ kind: "blocked", text: "An ingest job is already running", target: "documents" }]);
    expect(t.cli.calls).not.toContain("ingestAsyncPending");
  });

  it("a failure to start is one friendly line", async () => {
    const t = setup({ script: { ingestAsyncPending: failure(["ingest", "async", "--pending", "--compact"], "registry locked") } });

    await t.controller.ingestWhatChanged();

    expect(t.shown).toEqual([{ kind: "error", text: "Couldn't start the ingest — details in the artmind panel.", target: "documents" }]);
    expect(t.rowOf("documents").detail).toContain("registry locked");
  });
});

describe("a job finishing (checklist spec §5)", () => {
  const cleanStatus = {
    ...fixture("ingest-job-status.done").json,
    status: "completed",
    file_count: 2,
    processed_count: 2,
    files: [
      { filename: "/vault/Notes/a.md", status: "completed", current_step: null, entities: 3, relationships: 1 },
      { filename: "/vault/Notes/b.md", status: "completed", current_step: null, entities: 2, relationships: 1 },
    ],
  };
  const cleanResults = {
    ...fixture("ingest-job-results.done").json,
    status: "completed",
    files: (cleanStatus.files as Array<{ filename: string; status: string; entities: number; relationships: number }>).map((f) => ({ filename: f.filename, status: f.status, error_message: null, entities: f.entities, relationships: f.relationships })),
  };

  it("names the next step, keeps the job for the panel and saves it", async () => {
    const t = setup({ script: { projectionStatus: replay("projection-status.needs-rebuild") } });
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.running").json };

    expect(await t.controller.pollJob()).toBe(false);

    expect(t.shown).toEqual([{ kind: "ingestDone", text: "Ingested 4 files, 1 failed. Next: retry failed.", target: "documents" }]);
    expect(t.cli.calls).toContain("jobResults 00000000-0000-4000-8000-000000000001");
    expect(t.controller.inputs.lastJob?.results?.files[0].entities).toBe(12);
    expect(t.saved.at(-1)!.lastJob?.status.job_id).toBe("00000000-0000-4000-8000-000000000001");
    expect(t.views.opened).toEqual([]);
  });

  it("a clean job's next step is the rebuild", async () => {
    const t = setup({
      script: {
        jobStatus: result(["ingest", "job-status", "j", "--compact"], 0, cleanStatus),
        jobResults: result(["ingest", "job-results", "j", "--compact"], 0, cleanResults),
        projectionStatus: replay("projection-status.needs-rebuild"),
      },
    });
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.running").json };

    await t.controller.pollJob();

    expect(t.shown.map((s) => s.text)).toEqual(["Ingested 2 files. Next: rebuild graph."]);
  });

  it("keeps polling while the deferred rebuild runs", async () => {
    const t = setup({ script: { jobStatus: replay("ingest-job-status.finishing") } });
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.running").json };

    expect(await t.controller.pollJob()).toBe(true);

    expect(t.shown).toEqual([]);
    expect(t.rowOf("documents").summary).toBe("finishing: building the graph");
    expect(t.rowOf("graph").summary).toBe("after ingest finishes");
  });

  it("a job whose rebuild failed says so, and row 4 names the error", async () => {
    const failed = fixture("ingest-job-status.finalize-failed").json;
    const t = setup({
      script: {
        jobStatus: replay("ingest-job-status.finalize-failed"),
        jobResults: result(["ingest", "job-results", failed.job_id, "--compact"], 0, cleanResults),
      },
    });
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.running").json };

    await t.controller.pollJob();

    expect(t.shown).toEqual([
      { kind: "error", text: "Ingested 2 files, but building the graph failed — details in the artmind panel.", target: "graph" },
    ]);
    expect(t.rowOf("graph").detail).toContain(`last job's rebuild failed: ${failed.finalize.error}`);
  });

  it("stops polling a stalled job and says so once, with no button", async () => {
    const t = setup({ script: { jobStatus: replay("ingest-job-status.stalled"), retryJob: replay("ingest-retry-job.stalled") } });
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.running").json };

    expect(await t.controller.pollJob()).toBe(false);
    expect(t.shown).toEqual([{ kind: "error", text: "Ingest stalled at 2 of 5 files — details in the artmind panel.", target: "documents" }]);
    await t.controller.pollJob();
    expect(t.shown).toHaveLength(1);

    t.controller.run({ type: "retryJob", jobId: "00000000-0000-4000-8000-000000000001" });
    await t.flush();
    expect(t.cli.calls).toContain("retryJob 00000000-0000-4000-8000-000000000001");
    expect(t.controller.inputs.activeJob).toMatchObject({ job_id: "00000000-0000-4000-8000-000000000001", status: "queued" });
    expect(t.shown.at(-1)!.text).toBe("Restarted the stalled job: retrying 1 file.");
  });

  it("a refresh re-reads a stalled job: finished after all, it becomes the last job", async () => {
    const t = setup({ script: { projectionStatus: replay("projection-status.needs-rebuild") } });
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.stalled").json };

    await t.controller.refresh();

    expect(t.cli.calls).toContain("jobStatus 00000000-0000-4000-8000-000000000001");
    expect(t.controller.inputs.activeJob).toBeNull();
    expect(t.controller.inputs.lastJob?.status.stalled).toBe(false);
    expect(t.rowOf("documents").summary).not.toMatch(/stalled/);
  });

  it("a refresh re-reads a stalled job: running again, polling resumes", async () => {
    const t = setup({ script: { jobStatus: replay("ingest-job-status.running") } });
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.stalled").json };

    await t.controller.refresh();

    expect(t.controller.inputs.activeJob?.stalled).toBeFalsy();
    expect(t.tracked).toHaveLength(1);
    expect(t.shown).toEqual([]);
  });

  it("a refresh of a still-stalled job keeps it, without a second notice", async () => {
    const t = setup({ script: { jobStatus: replay("ingest-job-status.stalled") } });
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.stalled").json };

    await t.controller.refresh();

    expect(t.controller.inputs.activeJob?.stalled).toBe(true);
    expect(t.tracked).toEqual([]);
    expect(t.shown).toEqual([]);
  });

  it("retries a finished job's failed files and follows it again", async () => {
    const t = setup();
    t.controller.inputs = {
      ...t.controller.inputs,
      lastJob: { status: fixture("ingest-job-status.done").json, results: fixture("ingest-job-results.done").json, at: 1 },
    };

    await t.controller.retryJob("00000000-0000-4000-8000-000000000001");

    expect(t.controller.inputs.lastJob).toBeNull();
    expect(t.controller.inputs.activeJob).toMatchObject({ status: "queued", file_count: 2, processed_count: 1 });
    expect(t.shown.at(-1)).toEqual({ kind: "prompt", text: "Retrying 1 failed file.", target: "documents" });
  });

  it("a refused retry is one friendly line; the reason goes to row 2", async () => {
    const t = setup({ script: { retryJob: failure(["ingest", "retry-job", "x", "--compact"], "Job 'x' is still running; retry it once it finishes") } });

    await t.controller.retryJob("x");

    expect(t.shown.at(-1)).toEqual({ kind: "error", text: "Couldn't retry the job — details in the artmind panel.", target: "documents" });
    expect(t.controller.inputs.actionErrors.documents).toBe("Job 'x' is still running; retry it once it finishes");
    expect(t.controller.inputs.activeJob).toBeNull();
  });
});

describe("Rebuild graph (checklist spec §3.2 row 4, B4)", () => {
  async function needsRebuild(script: Script = {}) {
    const t = setup({ script: { projectionStatus: replay("projection-status.needs-rebuild"), ...script } });
    await t.controller.refresh();
    t.cli.script.projectionStatus = replay("projection-status.ready");
    t.cli.calls.length = 0;
    return t;
  }

  it("runs projection rebuild --sweep, re-reads the graph, and says it is all embedded", async () => {
    const t = await needsRebuild();

    await t.controller.rebuild();

    expect(t.cli.calls[0]).toBe("projectionRebuildSweep");
    expect(t.cli.calls).toContain("projectionStatus");
    expect(t.shown).toEqual([{ kind: "rebuildDone", text: `Graph rebuilt: ${countOf(REBUILT, "entity", "entities")}, all embedded.`, target: "graph" }]);
    expect(t.rowOf("graph").state).toBe("done");
    expect(t.saved.at(-1)!.lastRebuild).toMatchObject({ ok: true, errors: [] });
  });

  it("shows row 4 as rebuilding while it runs", async () => {
    const t = await needsRebuild();
    await t.controller.rebuild();
    expect(t.views.renders.some((s) => s.checklist.rows[3].summary === "rebuilding…")).toBe(true);
  });

  it("sweep errors keep row 4 at needs rebuild, each a reason, and the notice is an error", async () => {
    const sweep = fixture("projection-rebuild.sweep");
    const t = await needsRebuild({
      projectionRebuildSweep: result(sweep.args, 0, { ...sweep.json, sweep_errors: ["general: chunk embed sweep skipped (Connection refused)"] }),
    });

    await t.controller.rebuild();

    expect(t.shown).toEqual([
      { kind: "error", text: `Graph rebuilt: ${countOf(REBUILT, "entity", "entities")}, but 1 embed sweep failed — details in the artmind panel.`, target: "graph" },
    ]);
    expect(t.rowOf("graph").state).toBe("attention");
    expect(t.rowOf("graph").detail).toEqual(["sweep failed: general: chunk embed sweep skipped (Connection refused)"]);
  });

  it("a failed rebuild is one friendly line; the raw error is row 4's reason", async () => {
    const t = await needsRebuild({
      projectionRebuildSweep: result(["projection", "rebuild", "--sweep", "--compact"], 1, null, "Neo.TransientError.General.MemoryPoolOutOfMemoryError\n"),
    });

    await t.controller.rebuild();

    expect(t.shown).toEqual([{ kind: "error", text: "Couldn't rebuild the graph: Neo4j ran out of memory — details in the artmind panel.", target: "graph" }]);
    expect(t.rowOf("graph").detail).toEqual(["last rebuild failed: Neo.TransientError.General.MemoryPoolOutOfMemoryError"]);
  });

  it("is blocked when the graph is up to date", async () => {
    const t = setup();
    await t.controller.refresh();

    await t.controller.rebuild();

    expect(t.shown).toEqual([{ kind: "blocked", text: "The graph is up to date", target: "graph" }]);
    expect(t.cli.calls).not.toContain("projectionRebuildSweep");
  });
});

describe("Synthesize… (checklist spec §3.4)", () => {
  it("opens the modal with each mapped domain's count", async () => {
    const t = setup({ domains: ["general", "habits"] });
    await t.controller.refresh();

    t.controller.openSynthesize();

    expect(t.views.opened).toEqual(["synthesize"]);
    expect(t.controller.synthesisPlan()).toEqual([
      { domain: "general", count: 1, model: MODEL },
      { domain: "habits", count: 1, model: MODEL },
    ]);
  });

  it("runs each chosen domain in turn, with the cap, then names the next step", async () => {
    const t = setup({ domains: ["general", "habits"], changes: [".artmind/data/curation/syntheses/e1.json"] });
    await t.controller.refresh();

    await t.controller.synthesize(["general", "habits"], 20);

    expect(t.cli.calls.filter((c) => c.startsWith("synthesize "))).toEqual(["synthesize general --limit 20", "synthesize habits --limit 20"]);
    expect(t.shown).toEqual([{ kind: "synthesizeDone", text: "Synthesized 2 descriptions. Next: commit & push.", target: "descriptions" }]);
  });

  it("counts only this run's syntheses, of the chosen domains' candidates capped by the limit", async () => {
    const older = ".artmind/data/curation/syntheses/old.json";
    const changes = [older];
    let finish: (r: CliResult) => void = () => undefined;
    const t = setup({
      domains: ["general", "habits"],
      changes,
      script: {
        synthesizeDryRun: (domain) => {
          const r = dryRun(domain);
          return { ...r, json: { ...(r.json as object), counts: { synthesize: domain === "general" ? 30 : 4 } } };
        },
        synthesize: ((detail: string) =>
          new Promise<CliResult>((resolve) => {
            finish = resolve;
          })) as unknown as (detail: string) => CliResult,
      },
    });
    await t.controller.refresh();

    const run = t.controller.synthesize(["general"], 20);
    expect(t.controller.inputs.synthRun).toEqual({ total: 20, written: 0 });
    expect(t.controller.checklist.rows.find((r) => r.id === "descriptions")?.summary).toBe("synthesizing… 0/20");

    changes.push(".artmind/data/curation/syntheses/a.json", ".artmind/data/curation/syntheses/b.json");
    expect(await t.controller.pollSynthesis()).toBe(true);
    expect(t.controller.checklist.rows.find((r) => r.id === "descriptions")?.summary).toBe("synthesizing… 2/20");

    // An auto-commit mid-run empties the changes: the count does not fall back.
    changes.length = 0;
    await t.controller.pollSynthesis();
    expect(t.controller.inputs.synthRun?.written).toBe(2);

    finish(result(["projection", "synthesize", "--domain", "general", "--compact"], 0, { domain: "general", model: MODEL, dry_run: false, examined: 30, synthesized: 3, counts: {}, results: [] }));
    await run;
    expect(t.controller.inputs.synthRun).toBeNull();
    expect(await t.controller.pollSynthesis()).toBe(false);
  });

  it("a failed domain is one friendly line; the others still count", async () => {
    const t = setup({
      domains: ["general", "habits"],
      script: {
        synthesize: (detail) =>
          detail === "habits"
            ? failure(["projection", "synthesize", "--domain", "habits", "--compact"], "boom")
            : result(["projection", "synthesize", "--domain", detail, "--compact"], 0, { domain: detail, model: MODEL, dry_run: false, examined: 1, synthesized: 1, counts: {}, results: [] }),
      },
    });
    await t.controller.refresh();

    await t.controller.synthesize(["general", "habits"], null);

    expect(t.shown.map((s) => [s.kind, s.text])).toEqual([
      ["error", "Couldn't synthesize 1 domain — details in the artmind panel."],
      ["synthesizeDone", "Synthesized 1 description."],
    ]);
    expect(t.rowOf("descriptions").detail).toContain("habits: boom");
  });
});

describe("Commit & push (checklist spec D5)", () => {
  it("runs Obsidian Git's commit-and-sync", async () => {
    const t = setup({ changes: [".artmind/data/kg/general/doc/document.json"] });
    await t.controller.refresh();

    t.controller.commitPush();

    expect(t.ran).toEqual(["commitAndSync"]);
  });

  it("is blocked while a job is still writing files", async () => {
    const t = setup({ changes: [".artmind/data/kg/general/doc/document.json"] });
    await t.controller.refresh();
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.running").json };

    t.controller.commitPush();

    expect(t.shown).toEqual([{ kind: "blocked", text: "Files are still being written — commit after the ingest finishes", target: "vault" }]);
    expect(t.ran).toEqual([]);
  });

  it("says what to run when Obsidian Git lacks the command", async () => {
    const t = setup({ gitCommands: ["pull"], ahead: 1 });
    await t.controller.refresh();

    t.controller.commitPush();

    expect(t.shown).toEqual([{ kind: "error", text: "Run Obsidian Git: commitAndSync", target: "vault" }]);
  });
});

describe("review screens", () => {
  it("projects a table only on the click, and offers no commit after it", async () => {
    const t = setup();

    const preview = await t.controller.tableDryRun("team");
    expect(preview.report?.table).toBe("team");
    expect(t.cli.calls).toEqual(["tableDryRun team"]);

    await t.controller.tableProject("team");
    expect(t.shown).toEqual([{ kind: "table2graphDone", text: "team projected: 7 entities.", target: "tables" }]);
    expect(t.ran).toEqual([]);
  });

  it("never suggests Commit & push after projecting a table, even when it is the next step", async () => {
    const t = setup({ changes: [".artmind/data/kg/general/doc/observations.json"] });
    await t.controller.refresh();
    expect(t.controller.checklist.current).toBe("vault");

    await t.controller.tableProject("team");

    expect(t.shown).toEqual([{ kind: "table2graphDone", text: "team projected: 7 entities.", target: "tables" }]);
  });

  it("reports a table with no mapping", async () => {
    const t = setup({ script: { tableDryRun: replay("table2graph.dry-run-no-mapping") } });

    const preview = await t.controller.tableDryRun("budget");

    expect(preview.report).toBeNull();
    expect(preview.error).toMatch(/^no table mapping matches 'budget'/);
  });

  it("after resolve, names Complete the merge as the next step", async () => {
    const merging = structuredClone(fixture("vault-status.merge-conflict").json);
    merging.sync.unresolved_conflicts = [];
    const clean = { ...fixture("vault-resolve.dry-run").json, pending: [], reported: [], remaining: 0, dry_run: false };
    const t = setup({ script: { status: result(["vault", "status", "--compact"], 0, merging), resolve: result(["vault", "resolve", "--compact"], 0, clean) } });

    await t.controller.resolveApply();

    expect(t.shown).toEqual([{ kind: "resolveDone", text: "Artmind files resolved. Next: complete the merge.", target: "remote" }]);
    t.controller.run({ type: "completeMerge" });
    expect(t.ran).toEqual(["commit"]);

    const left = setup();
    await left.controller.resolveApply();
    expect(left.shown[0].text).toMatch(/Resolve the 3 files listed under "Reported"/);
  });

  it("keeps the doctor's report even though it exits 1", async () => {
    const t = setup();

    await t.controller.runDoctor();

    expect(t.controller.doctor?.ok).toBe(false);
    expect(t.views.opened).toEqual(["panel:doctor"]);
    expect(t.shown).toEqual([]);
  });

  it("Review tables for graph is blocked with nothing waiting", async () => {
    const t = setup();
    await t.controller.refresh();

    t.controller.reviewTables();

    expect(t.shown).toEqual([{ kind: "blocked", text: "No tables waiting", target: "tables" }]);
    expect(t.views.opened).toEqual([]);
  });
});

describe("row buttons (run)", () => {
  it("each action does what its button says", async () => {
    const t = setup({
      script: {
        status: replay("vault-status.behind"),
        projectionStatus: replay("projection-status.needs-rebuild"),
        tablesPending: replay("table2graph.pending"),
      },
    });
    await t.controller.refresh();

    t.controller.run({ type: "pull" });
    t.controller.run({ type: "completeMerge" });
    t.controller.run({ type: "adminPrompt", prompt: "Review x" });
    t.controller.run({ type: "reviewTable", table: "team" });
    t.controller.run({ type: "synthesize" });
    t.controller.run({ type: "resolve" });
    t.controller.run({ type: "rebuild" });
    await t.flush();

    expect(t.ran).toEqual(["pull", "commit"]);
    expect(t.views.opened).toEqual(["admin:/?prompt=Review%20x", "table:team", "synthesize"]);
    expect(t.shown).toContainEqual({ kind: "blocked", text: "No merge in progress", target: "remote" });
    expect(t.cli.calls).toContain("projectionRebuildSweep");
  });
});

describe("palette and status bar gates (checklist spec §4)", () => {
  it("Pull is blocked during a merge, with the reason as a notice", async () => {
    const t = setup({ script: { status: replay("vault-status.merge-conflict") } });
    await t.controller.refresh();

    expect(t.controller.pull()).toBe(false);

    expect(t.ran).toEqual([]);
    expect(t.shown.at(-1)).toMatchObject({ kind: "blocked", target: "remote" });
  });

  it("the status bar and ribbon open the panel at the current row", async () => {
    const t = setup({ script: { projectionStatus: replay("projection-status.needs-rebuild") } });
    await t.controller.refresh();

    t.controller.openPanelAtCurrent();

    expect(t.views.opened).toEqual(["panel:graph"]);
  });

  it("opens at row 1 when nothing is left to do", async () => {
    const t = setup();
    await t.controller.refresh();

    t.controller.openPanelAtCurrent();

    expect(t.views.opened).toEqual(["panel:remote"]);
  });
});

describe("persistence (checklist spec §4)", () => {
  it("starts from what was saved", () => {
    const persisted: Persisted = {
      lastJob: { status: fixture("ingest-job-status.done").json, results: fixture("ingest-job-results.done").json, at: 1 },
      lastApply: { at: 2, ok: true, summary: "Applied to graph: 2 docs, 1 table." },
      lastRebuild: null,
    };
    const t = setup({ persisted });

    expect(t.controller.persisted()).toEqual(persisted);
    expect(t.controller.inputs.lastJob?.results?.job_id).toBe("00000000-0000-4000-8000-000000000001");
  });
});

describe("artmind itself (spec §8)", () => {
  it("is missing when no path is found", async () => {
    const t = setup({ detected: { path: null, looked: ["/Users/me/.local/bin/artmind"] } });

    const problem = await t.controller.checkArtmind();

    expect(problem).toEqual({ kind: "missing", looked: ["/Users/me/.local/bin/artmind"] });
    expect(t.rowOf("remote").summary).toBe("artmind can't run");
  });

  it("is too old below the minimum, or without --version", async () => {
    const old = setup({ script: { version: result(["--version"], 0, null, "", "artmind 0.8.5\n") } });
    expect(await old.controller.checkArtmind()).toEqual({ kind: "too_old", found: "0.8.5", need: "0.9.0" });

    const ancient = setup({ script: { version: failure(["--version"], "No such option: --version") } });
    expect((await ancient.controller.checkArtmind())?.kind).toBe("too_old");
  });

  it("uses the path it found", async () => {
    const t = setup();
    expect(await t.controller.checkArtmind()).toBeNull();
    expect(t.cli.path).toBe("/Users/me/.local/bin/artmind");
  });

  it("does not run commands while artmind is missing", async () => {
    const t = setup({ detected: { path: null, looked: [] } });
    await t.controller.checkArtmind();
    t.cli.calls.length = 0;

    await t.controller.refresh();

    expect(t.cli.calls).toEqual([]);
  });
});

describe("activity", () => {
  it("keeps the last 20 runs, newest first", async () => {
    const t = setup();
    for (let i = 0; i < 25; i++) await t.controller.tableDryRun(`t${i}`);
    expect(t.controller.activity).toHaveLength(20);
    expect(t.controller.activity[0].command).toBe("artmind ingest table2graph team --dryRun --compact");
  });
});

const PROPOSALS = replay("sameas-list.open");
const CONFLICTS = replay("query-graph-conflicts.open");

describe("curate (the artmind-curate skill's commands)", () => {
  it("counts the open same-as proposals and conflicts with the heavy reads", async () => {
    const t = setup({ domains: ["general", "habits"], script: { sameasList: PROPOSALS, openConflicts: CONFLICTS } });

    await t.controller.refresh();

    expect(t.controller.inputs.curate).toEqual({
      domains: ["general", "habits"],
      sameAsOpen: 1,
      conflictsOpen: 1,
      vocabulary: [
        { domain: "general", documents: 0, entries: 0, accepted: 0, pending: 0, file: false, empty: false },
        { domain: "habits", documents: 0, entries: 0, accepted: 0, pending: 0, file: false, empty: false },
      ],
    });
    const row = t.rowOf("curate");
    expect(row.summary).toBe("1 same-as proposal to review · 1 open conflict");
    expect(row.buttons.map((b) => b.label)).toEqual([
      "Review in admin console ↗",
      "Adjudicate in admin console ↗",
      "Find duplicates…",
      "Detect conflicts…",
    ]);
    expect(t.controller.checklist.ready).toBe(true);
  });

  it("a failed curate read leaves the row uncounted, not zero", async () => {
    const t = setup({ script: { sameasList: failure(["sameas", "list", "--compact"], "boom") } });
    await t.controller.refresh();
    expect(t.controller.inputs.curate).toBeNull();
    expect(t.rowOf("curate").summary).toBe("not counted yet");
  });

  it("the review buttons open the Curate tab at their queue", async () => {
    const t = setup({ script: { sameasList: PROPOSALS } });
    await t.controller.refresh();
    const review = t.rowOf("curate").buttons[0];
    t.controller.run(review.action);
    expect(t.views.opened.at(-1)).toBe("admin:/dashboard?tab=curate&queue=sameas");
  });

  it("Detect conflicts needs two mapped domains; Find duplicates needs one", async () => {
    const t = setup({ domains: ["general"] });
    await t.controller.refresh();
    expect(t.controller.checklist.blocked.findDuplicates).toBeNull();
    expect(t.controller.checklist.blocked.detectConflicts).toBe("Needs two or more mapped domains: conflicts are found across domains");
    t.controller.openCurate("conflicts");
    expect(t.views.opened).not.toContain("curate:conflicts");
    expect(t.shown.at(-1)?.kind).toBe("blocked");
  });

  it("Find duplicates runs each domain with the cap, shows busy meanwhile, and says what it found", async () => {
    const t = setup({ domains: ["general", "habits"] });
    await t.controller.refresh();

    await t.controller.findDuplicates(["general", "habits"], 40);

    expect(t.cli.calls.filter((c) => c.startsWith("sameasPropose"))).toEqual([
      "sameasPropose general --maxPairs 40",
      "sameasPropose habits --maxPairs 40",
    ]);
    expect(t.views.renders.some((s) => s.checklist.rows.find((r) => r.id === "curate")!.state === "running")).toBe(true);
    expect(t.controller.inputs.busy.findDuplicates).toBe(false);
    expect(t.shown.at(-1)).toEqual({ kind: "curateDone", text: "Compared 24 pairs: 2 same-as proposals to review.", target: "curate" });
  });

  it("Detect conflicts is one run across the chosen domains", async () => {
    const t = setup({ domains: ["general", "habits"] });
    await t.controller.refresh();

    await t.controller.detectConflicts(["general", "habits"], 30);

    expect(t.cli.calls.filter((c) => c.startsWith("detectConflicts"))).toEqual(["detectConflicts general,habits --maxPairs 30"]);
    expect(t.shown.at(-1)).toEqual({ kind: "curateDone", text: "Compared 12 pairs: 1 conflict, 2 same-as proposals.", target: "curate" });
  });

  it("a failed run is one friendly line; the raw error is the row's detail", async () => {
    const t = setup({
      domains: ["general", "habits"],
      script: { detectConflicts: failure(["ingest", "detect-conflicts"], "LLM down") },
    });
    await t.controller.refresh();

    await t.controller.detectConflicts(["general", "habits"], 30);

    expect(t.shown.at(-1)).toEqual({ kind: "error", text: "Couldn't detect conflicts — details in the artmind panel.", target: "curate" });
    expect(t.rowOf("curate").detail).toContain("LLM down");
    expect(t.controller.inputs.busy.detectConflicts).toBe(false);
  });
});

describe("a click is answered at once (the button shows busy before the CLI answers)", () => {
  /** A CliLike call that stays pending until released. */
  function gate() {
    let release!: (r: CliResult) => void;
    const promise = new Promise<CliResult>((resolve) => (release = resolve));
    return { promise, release };
  }

  it("Ingest: busy is set synchronously by the click, before the CLI answers, and ends with the job", async () => {
    const g = gate();
    const t = setup({ script: { ingestPending: result(["ingest", "pending", "--compact"], 0, fixture("ingest-pending").json) } });
    t.cli.ingestAsyncPending = () => g.promise;
    await t.controller.refresh();

    t.controller.run({ type: "ingest" });

    expect(t.controller.inputs.busy.ingest).toBe(true);
    expect(t.controller.checklist.blocked.ingest).toBe("Already starting an ingest");
    g.release(replay("ingest-async.pending"));
    await t.flush();
    expect(t.controller.inputs.busy.ingest).toBe(false);
    expect(t.controller.inputs.activeJob).not.toBeNull();
  });

  it("Ingest: busy ends when the CLI refuses", async () => {
    const t = setup({
      script: {
        ingestPending: result(["ingest", "pending", "--compact"], 0, fixture("ingest-pending").json),
        ingestAsyncPending: failure(["ingest", "async"], "boom"),
      },
    });
    await t.controller.refresh();
    await t.controller.ingestWhatChanged();
    expect(t.controller.inputs.busy.ingest).toBe(false);
  });

  it("Pull: busy until HEAD settles, then refreshes", async () => {
    const t = setup();
    await t.controller.refresh();
    t.cli.calls.length = 0;

    expect(t.controller.pull()).toBe(true);
    expect(t.controller.inputs.busy.pull).toBe(true);
    expect(t.controller.checklist.blocked.pull).toBe("Already pulling");
    await t.flush();
    expect(t.controller.inputs.busy.pull).toBe(false);
    expect(t.cli.calls).toContain("status");
  });

  it("Commit & push: busy while Obsidian Git works, blocked meanwhile", async () => {
    const t = setup({ ahead: 2 });
    await t.controller.refresh();

    t.controller.run({ type: "commitPush" });

    expect(t.controller.inputs.busy.commitPush).toBe(true);
    expect(t.ran).toEqual(["commitAndSync"]);
    await t.flush();
    expect(t.controller.inputs.busy.commitPush).toBe(false);
  });

  it("Retry: busy until retry-job answers", async () => {
    const g = gate();
    const t = setup();
    t.cli.retryJob = () => g.promise;
    const pending = t.controller.retryJob("job-1");
    expect(t.controller.inputs.busy.retry).toBe(true);
    g.release(replay("ingest-retry-job.failed"));
    await pending;
    expect(t.controller.inputs.busy.retry).toBe(false);
  });

  it("Apply, Rebuild and Resolve stay busy until the refresh after them lands: no render of the panel as it was", async () => {
    const flows: [BusyKey, (t: ReturnType<typeof setup>) => Promise<unknown>][] = [
      ["apply", (t) => t.controller.apply({ skipPull: true })],
      ["rebuild", (t) => t.controller.rebuild()],
      ["resolve", (t) => t.controller.resolveApply()],
    ];
    for (const [key, click] of flows) {
      const g = gate();
      const t = setup({ script: { status: replay("vault-status.behind"), projectionStatus: replay("projection-status.needs-rebuild") } });
      await t.controller.refresh();
      const status = t.cli.status.bind(t.cli);
      t.cli.status = () => g.promise;
      t.cli.calls.length = 0;

      const pending = click(t);
      await t.flush();
      // The action is done; the refresh after it is still reading.
      expect(t.cli.calls.some((c) => WRITES.includes(c.split(" ")[0])), key).toBe(true);
      expect(t.controller.inputs.busy[key], key).toBe(true);
      expect(t.views.renders.at(-1)!.inputs.busy[key], key).toBe(true);
      g.release(await status());
      await pending;
      expect(t.controller.inputs.busy[key], key).toBe(false);
    }
  });

  it("Find duplicates stays busy until the refresh after it lands", async () => {
    const g = gate();
    const t = setup({ domains: ["general"] });
    await t.controller.refresh();
    const status = t.cli.status.bind(t.cli);
    t.cli.status = () => g.promise;

    const pending = t.controller.findDuplicates(["general"], 40);
    await t.flush();
    expect(t.controller.inputs.busy.findDuplicates).toBe(true);
    g.release(await status());
    await pending;
    expect(t.controller.inputs.busy.findDuplicates).toBe(false);
  });

  it("Retry: the requeued job and the end of busy land in one render", async () => {
    const t = setup();
    await t.controller.retryJob("job-1");
    const ended = t.views.renders.findIndex((s) => !s.inputs.busy.retry && s.inputs.activeJob?.job_id === "job-1");
    const firstIdle = t.views.renders.findIndex((s, i) => i > 0 && !s.inputs.busy.retry && t.views.renders[i - 1].inputs.busy.retry);
    expect(ended).toBe(firstIdle);
  });

  it("Apply and Rebuild end their busy flag even when the CLI throws", async () => {
    const t = setup({ script: { status: replay("vault-status.behind") } });
    await t.controller.refresh();
    t.cli.sync = () => Promise.reject(new Error("spawn failed"));
    await expect(t.controller.apply({ skipPull: true })).rejects.toThrow("spawn failed");
    expect(t.controller.inputs.busy.apply).toBe(false);
  });
});

describe("curate: the vocabulary part (P9 task 8)", () => {
  const EMPTY = { documents: 24, empty: true };
  const PENDING = { documents: 24, entries: 12, accepted: 3, pending: 12, file: true };
  const script = (summary: Record<string, unknown> | null) => ({ vocabularyStatus: vocabularyList("general", summary) });

  it("neither: no vocabulary line and no vocabulary button", async () => {
    const t = setup({ script: script({}) });
    await t.controller.refresh();
    const row = t.rowOf("curate");
    expect(row.summary).toBe("nothing to review");
    expect(row.detail).toEqual([]);
    expect(row.buttons.map((b) => b.label)).toEqual(["Find duplicates…", "Detect conflicts…"]);
  });

  it("empty: says not built with the document count and offers Propose names", async () => {
    const t = setup({ script: script(EMPTY) });
    await t.controller.refresh();
    const row = t.rowOf("curate");
    expect(row.summary).toBe("vocabulary not built (1 domain)");
    expect(row.detail).toEqual(["Vocabulary: not built (24 documents)"]);
    expect(row.buttons.map((b) => b.label)).toEqual(["Propose names…", "Find duplicates…", "Detect conflicts…"]);
  });

  it("pending: says how many names wait and opens the Vocabulary pane", async () => {
    const t = setup({ script: script(PENDING) });
    await t.controller.refresh();
    const row = t.rowOf("curate");
    expect(row.summary).toBe("12 names to review");
    expect(row.detail).toEqual(["Vocabulary: 12 names to review"]);
    expect(row.buttons[0].label).toBe("Review names ↗");
    t.controller.run(row.buttons[0].action);
    expect(t.views.opened.at(-1)).toBe("admin:/dashboard?tab=curate&queue=vocabulary");
  });

  it("both: one line, both buttons", async () => {
    const t = setup({ script: script({ ...EMPTY, pending: 2 }) });
    await t.controller.refresh();
    const row = t.rowOf("curate");
    expect(row.detail).toEqual(["Vocabulary: not built (24 documents) · 2 names to review"]);
    expect(row.buttons.map((b) => b.label)).toEqual(["Review names ↗", "Propose names…", "Find duplicates…", "Detect conflicts…"]);
  });

  it("a domain whose vocabulary read failed is left out; the row still counts", async () => {
    const t = setup({ script: { vocabularyStatus: failure(["vocabulary", "list"], "boom") } });
    await t.controller.refresh();
    expect(t.controller.inputs.curate?.vocabulary).toEqual([]);
    expect(t.rowOf("curate").summary).toBe("nothing to review");
  });

  it("Propose names runs the dry run, asks, and writes nothing before the confirm", async () => {
    const t = setup({ script: script(EMPTY) });
    await t.controller.refresh();
    t.cli.calls.length = 0;

    await t.controller.proposeNames();

    expect(t.cli.calls).toEqual(["vocabularyProposeDryRun general"]);
    expect(t.controller.inputs.busy.proposeNames).toBe(false);
    const request = t.views.confirms.at(-1)!;
    expect(request.text).toContain("1 LLM call");
    expect(request.text).toContain("about $0.01");
    expect(request.text).toContain("sent to the configured provider (ministral-3:14b)");
    expect(request.choices.map((c) => c.label)).toEqual(["Propose names", "Cancel"]);
    await t.flush();
    expect(t.cli.calls).toEqual(["vocabularyProposeDryRun general"]);
  });

  it("Cancel runs nothing", async () => {
    const t = setup({ script: script(EMPTY) });
    await t.controller.refresh();
    await t.controller.proposeNames();
    t.cli.calls.length = 0;
    t.choose(t.views.confirms.at(-1)!.text, "Cancel");
    await t.flush();
    expect(t.cli.calls).toEqual([]);
  });

  it("confirming runs the real command, refreshes and says what was proposed", async () => {
    const t = setup({ script: script(EMPTY) });
    await t.controller.refresh();
    await t.controller.proposeNames();
    t.cli.calls.length = 0;
    t.choose(t.views.confirms.at(-1)!.text, "Propose names");
    await t.flush();
    expect(t.cli.calls[0]).toBe("vocabularyPropose general");
    expect(t.shown.at(-1)).toEqual({ kind: "curateDone", text: "Proposed 5 names in 1 domain: review them in the admin console.", target: "curate" });
    expect(t.controller.inputs.busy.proposeNames).toBe(false);
  });

  it("is blocked, with the reason, when no domain is empty", async () => {
    const t = setup({ script: script({}) });
    await t.controller.refresh();
    await t.controller.proposeNames();
    expect(t.views.confirms).toEqual([]);
    expect(t.shown.at(-1)).toMatchObject({ kind: "blocked", text: "Every domain with documents already has a vocabulary" });
  });

  it("a failed dry run is an error notice and no confirm", async () => {
    const t = setup({ script: { ...script(EMPTY), vocabularyProposeDryRun: failure(["vocabulary", "propose"], "no schema") } });
    await t.controller.refresh();
    await t.controller.proposeNames();
    expect(t.views.confirms).toEqual([]);
    expect(t.shown.at(-1)?.kind).toBe("error");
  });

  it("after an ingest, one notice names the empty domain and points to Propose names", async () => {
    const t = setup({ script: script(EMPTY) });
    await t.controller.refresh();
    t.controller.inputs = { ...t.controller.inputs, activeJob: fixture("ingest-job-status.running").json };
    await t.controller.pollJob();
    const notice = t.shown.find((s) => s.kind === "vocabularyEmpty");
    expect(notice?.text).toBe('No vocabulary yet for general (24 documents): names written differently stay separate. Use "Propose names" in the Curate row.');
    expect(t.shown.filter((s) => s.kind === "vocabularyEmpty")).toHaveLength(1);
  });

  it("no notice after an ingest when no domain is empty, or when the notice is turned off", async () => {
    const quiet = setup({ script: script(PENDING) });
    await quiet.controller.refresh();
    quiet.controller.inputs = { ...quiet.controller.inputs, activeJob: fixture("ingest-job-status.running").json };
    await quiet.controller.pollJob();
    expect(quiet.shown.some((s) => s.kind === "vocabularyEmpty")).toBe(false);

    const off = setup({ script: script(EMPTY), settings: { notices: { ...DEFAULT_SETTINGS.notices, vocabularyEmpty: false } } });
    await off.controller.refresh();
    off.controller.inputs = { ...off.controller.inputs, activeJob: fixture("ingest-job-status.running").json };
    await off.controller.pollJob();
    expect(off.shown.some((s) => s.kind === "vocabularyEmpty")).toBe(false);
  });
});
