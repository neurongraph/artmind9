import { describe, expect, it } from "vitest";
import {
  AUTO_PULL_HINT,
  COMMANDS,
  CONFIRM,
  LABELS,
  NOTICE,
  ROW_TITLES,
  applyDoneText,
  count,
  failedText,
  ingestDoneText,
  ingestLabel,
  newFilesText,
  nextStepText,
  projectedText,
  pulledText,
  readinessText,
  rebuiltText,
  resolvedText,
  stalledText,
  synthesizedText,
  withNext,
} from "../src/texts";
import { checklist } from "../src/checklist";
import { EMPTY_INPUTS } from "../src/state";
import { fixture } from "./fixtures";

describe("notice texts (checklist spec §5)", () => {
  it("a pull that left changes to apply", () => {
    expect(pulledText(fixture("vault-status.behind").json)).toBe("Pulled: 2 docs, 1 table to apply to graph.");
  });

  it("new files, named by their folder", () => {
    expect(newFilesText(["Team_performance_management/a.pdf", "Team_performance_management/b.xlsx"])).toBe(
      "2 new files in Team_performance_management, ready to ingest.",
    );
    expect(newFilesText(["A/x.pdf", "B/y.pdf"])).toBe("2 new files in 2 folders, ready to ingest.");
    expect(newFilesText(["deep/er/x.csv"])).toBe("1 new file in er, ready to ingest.");
  });

  it("an ingest job that finished", () => {
    expect(ingestDoneText(fixture("ingest-job-status.done").json)).toBe("Ingested 4 files, 1 failed.");
    const allGood = { ...fixture("ingest-job-status.done").json, files: [{ filename: "a", status: "completed", current_step: null }] };
    expect(ingestDoneText(allGood)).toBe("Ingested 1 file.");
    expect(ingestDoneText(fixture("ingest-job-status.finalize-failed").json)).toBe("Ingested 2 files, but building the graph failed — details in the artmind panel.");
  });

  it("a stalled job: one line, details in the panel", () => {
    expect(stalledText(fixture("ingest-job-status.stalled").json)).toBe("Ingest stalled at 2 of 5 files — details in the artmind panel.");
  });

  it("a table projected", () => {
    expect(projectedText(fixture("table2graph.dry-run").json.tables[0])).toBe("team projected: 7 entities.");
  });

  it("resolve, with and without files left for the user", () => {
    expect(resolvedText(0)).toBe("Artmind files resolved.");
    expect(resolvedText(2)).toBe(
      'Artmind files resolved. Resolve the 2 files listed under "Reported" in Obsidian, then complete the merge.',
    );
  });
});

describe("labels (checklist spec D6)", () => {
  it("never say sync", () => {
    const all = [...Object.values(LABELS), ...Object.values(COMMANDS), ...Object.values(ROW_TITLES), ...Object.values(CONFIRM), ingestLabel(3)];
    expect(all.filter((label) => /sync/i.test(label))).toEqual([]);
  });

  it("name the three git-facing actions as the spec does", () => {
    expect([LABELS.pull, LABELS.apply, LABELS.commitPush]).toEqual(["Pull", "Apply to graph", "Commit & push"]);
    expect(ingestLabel(1)).toBe("Ingest 1 file");
    expect(ingestLabel(7)).toBe("Ingest 7 files");
  });
});

describe("the checklist's notice texts (checklist spec §5)", () => {
  it("formats counts with thousands separators", () => {
    expect(count(4332)).toBe("4,332");
  });

  it("an apply, naming only what it applied", () => {
    expect(applyDoneText(fixture("vault-sync.success").json)).toBe("Applied to graph: 2 docs, 1 table.");
    expect(applyDoneText({ replayed: 3, regenerated_tables: 1, curation: { conflict: { apply: 2 } } })).toBe(
      "Applied to graph: 3 docs, 1 table, 2 curation records.",
    );
  });

  it("a rebuild: all embedded, some still not, or sweeps that failed", () => {
    const sweep = fixture("projection-rebuild.sweep").json;
    const ready = fixture("projection-status.ready").json;
    const gaps = fixture("projection-status.needs-rebuild").json;
    expect(rebuiltText({ ...sweep, rebuilt: 4332 }, ready)).toBe("Graph rebuilt: 4,332 entities, all embedded.");
    expect(rebuiltText({ ...sweep, rebuilt: 1 }, gaps)).toBe("Graph rebuilt: 1 entity, 2,813 entities still not embedded.");
    expect(rebuiltText({ ...sweep, rebuilt: 10, sweep_errors: ["general: refused", "habits: refused"] }, ready)).toBe(
      "Graph rebuilt: 10 entities, but 2 embed sweeps failed — details in the artmind panel.",
    );
    expect(rebuiltText({ ...sweep, rebuilt: 10 }, null)).toBe("Graph rebuilt: 10 entities.");
  });

  it("a synthesis", () => {
    expect(synthesizedText(41)).toBe("Synthesized 41 descriptions.");
    expect(synthesizedText(1)).toBe("Synthesized 1 description.");
  });

  it("a failure: one friendly line, never the raw error", () => {
    expect(failedText("apply to graph", "git diff failed: fatal: bad object 1234")).toBe(
      "Couldn't apply to graph — details in the artmind panel.",
    );
    expect(failedText("rebuild the graph", "graph unreachable: Couldn't connect to 127.0.0.1:7687")).toBe(
      "Couldn't rebuild the graph: Neo4j is unreachable — details in the artmind panel.",
    );
    expect(failedText("apply to graph", "timed out after 3600 s")).toBe("Couldn't apply to graph: it timed out — details in the artmind panel.");
    expect(failedText("rebuild the graph", "Neo.TransientError.General.MemoryPoolOutOfMemoryError")).toBe(
      "Couldn't rebuild the graph: Neo4j ran out of memory — details in the artmind panel.",
    );
    expect(failedText("start the ingest", null)).toBe("Couldn't start the ingest — details in the artmind panel.");
  });

  it("refusals and prompts", () => {
    expect(NOTICE.applyQueued).toBe("Ingest in progress — will apply to graph when it finishes.");
    expect(CONFIRM.applyFirst).toBe("Some committed changes are not applied to your graph yet.");
    expect(CONFIRM.pullFirst).toBe("Pull from GitHub first?");
    expect(AUTO_PULL_HINT).toBe("Turn on Obsidian Git's auto pull to see commits pushed from another laptop");
  });
});

describe("next steps and readiness (checklist spec §3.1, §5)", () => {
  const done = {
    ...EMPTY_INPUTS,
    status: fixture("vault-status.in-sync").json,
    pending: { notes: [], binaries: [], tables: [], errors: [] },
    tablesPending: [],
    tablesReview: { query_type: "structured", command: "db review", pending_count: 0, tables: [] },
    projection: fixture("projection-status.ready").json,
    synthesis: [],
    git: { ahead: 0, artmindChanges: [] },
  };

  it("names the current step's action", () => {
    expect(nextStepText(checklist({ ...done, projection: fixture("projection-status.needs-rebuild").json }))).toBe("Next: rebuild graph.");
    expect(nextStepText(checklist({ ...done, git: { ahead: 1, artmindChanges: [] } }))).toBe("Next: commit & push.");
    expect(nextStepText(checklist({ ...done, pending: fixture("ingest-pending").json }))).toBe("Next: ingest 4 files.");
    expect(nextStepText(checklist({ ...done, tablesPending: fixture("table2graph.pending").json }))).toBe("Next: review & project.");
    expect(nextStepText(checklist(done))).toBe("");
  });

  it("appends it to a notice, or leaves the notice alone", () => {
    expect(withNext("Applied to graph: 2 docs, 1 table.", checklist({ ...done, pending: fixture("ingest-pending").json }))).toBe(
      "Applied to graph: 2 docs, 1 table. Next: ingest 4 files.",
    );
    expect(withNext("Applied to graph: 2 docs, 1 table.", checklist(done))).toBe("Applied to graph: 2 docs, 1 table.");
  });

  it("says how far the graph is from ready", () => {
    expect(readinessText(checklist(done))).toBe("Graph ready ✓");
    expect(readinessText(checklist({ ...done, pending: fixture("ingest-pending").json }))).toBe("1 step to a ready graph");
    expect(readinessText(checklist({ ...done, pending: fixture("ingest-pending").json, status: fixture("vault-status.behind").json }))).toBe(
      "2 steps to a ready graph",
    );
  });
});

describe("Index folders", () => {
  it("says per root what was indexed, deferred and skipped", async () => {
    const { indexedText } = await import("../src/texts");
    const text = indexedText({
      roots: [
        { root: "docs", files: 12, changed: 2, new: 1, llm_calls: 3, deferred: 0 },
        { root: "work", files: 4, changed: 0, new: 0, llm_calls: 0, deferred: 0 },
        { root: "big", files: 100, changed: 0, new: 100, llm_calls: 100, deferred: 37 },
      ],
      skipped: [{ root: "box", reason: "/Users/me/Box is not on this machine" }],
      warnings: [],
    });
    expect(text).toBe(
      "Indexed folders.\ndocs: 12 indexed, 3 changed\nwork: 4 indexed, nothing changed\n" +
        "big: 100 indexed, 100 changed; 37 more wait for the next run\nbox: skipped (/Users/me/Box is not on this machine)",
    );
  });

  it("points at the config when no root is configured", async () => {
    const { indexedText } = await import("../src/texts");
    expect(indexedText({ roots: [], skipped: [], warnings: [] })).toContain(".artmind/index_lite.yaml");
  });
});
