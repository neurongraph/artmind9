/** The plugin's settings (spec §7), stored by Obsidian in
 * `.obsidian/plugins/artmind/data.json`. */

export type NoticeKind =
  | "pulled"
  | "newFiles"
  | "ingestDone"
  | "applyDone"
  | "table2graphDone"
  | "resolveDone"
  | "rebuildDone"
  | "synthesizeDone"
  | "curateDone"
  | "vocabularyEmpty";

export interface ArtmindSettings {
  /** Path to the `artmind` executable; empty means auto-detect. */
  artmindPath: string;
  headPollSeconds: number;
  jobPollSeconds: number;
  newFileGroupSeconds: number;
  notices: Record<NoticeKind, boolean>;
  /** Where the admin console (`artmind admin-ui`) is found or started; its default port. */
  adminUiUrl: string;
  /** The admin console this plugin started (0: none), so Stop never stops
   * one started elsewhere. Per machine, like the rest of this file. */
  adminUiPid: number;
  /** Open the admin console in an Obsidian tab (the Web viewer core
   * plugin) rather than the browser; the browser whenever it's off. */
  adminInObsidianTab: boolean;
  /** Keep a warm `artmind serve` for this vault while the plugin runs, so
   * `artmind query` calls (the plugin's and the chat agent's) skip a cold start. */
  serveEnabled: boolean;
  /** Its port, passed as `ARTMIND_SERVE_PORT`; each open vault needs its own.
   * 0 (the default): the plugin picks a free one per vault, outside 83xx. */
  servePort: number;
  /** The serve this plugin started (0: none); unload stops only that one. */
  servePid: number;
}

export const DEFAULT_SETTINGS: ArtmindSettings = {
  artmindPath: "",
  headPollSeconds: 15,
  jobPollSeconds: 3,
  newFileGroupSeconds: 10,
  notices: {
    pulled: true,
    newFiles: true,
    ingestDone: true,
    applyDone: true,
    table2graphDone: true,
    resolveDone: true,
    rebuildDone: true,
    synthesizeDone: true,
    curateDone: true,
    vocabularyEmpty: true,
  },
  adminUiUrl: "http://127.0.0.1:8379",
  adminUiPid: 0,
  adminInObsidianTab: true,
  serveEnabled: false,
  servePort: 0,
  servePid: 0,
};

export const NOTICE_LABELS: Record<NoticeKind, string> = {
  pulled: "A pull leaves changes to apply to graph",
  newFiles: "A binary or table lands in a mapped folder",
  ingestDone: "An ingest job finishes",
  applyDone: "Apply to graph finishes",
  table2graphDone: "A table is projected to the graph",
  resolveDone: "Resolving artmind conflicts finishes",
  rebuildDone: "Rebuild graph finishes",
  synthesizeDone: "Synthesize finishes",
  curateDone: "Find duplicates or Detect conflicts finishes",
  vocabularyEmpty: "An ingest leaves a domain with documents and no vocabulary",
};

/** Saved data over the defaults; a missing or malformed field keeps its default. */
export function mergeSettings(saved: unknown): ArtmindSettings {
  const data = (saved && typeof saved === "object" ? saved : {}) as Partial<ArtmindSettings>;
  const pick = <K extends keyof ArtmindSettings>(key: K): ArtmindSettings[K] =>
    typeof data[key] === typeof DEFAULT_SETTINGS[key] ? (data[key] as ArtmindSettings[K]) : DEFAULT_SETTINGS[key];
  const notices = { ...DEFAULT_SETTINGS.notices };
  for (const kind of Object.keys(notices) as NoticeKind[]) {
    const value = (data.notices as Partial<Record<NoticeKind, unknown>> | undefined)?.[kind];
    if (typeof value === "boolean") notices[kind] = value;
  }
  return {
    artmindPath: pick("artmindPath"),
    headPollSeconds: Math.max(5, pick("headPollSeconds")),
    jobPollSeconds: Math.max(1, pick("jobPollSeconds")),
    newFileGroupSeconds: Math.max(1, pick("newFileGroupSeconds")),
    notices,
    adminUiUrl: pick("adminUiUrl"),
    adminUiPid: Math.max(0, Math.trunc(pick("adminUiPid"))),
    adminInObsidianTab: pick("adminInObsidianTab"),
    serveEnabled: pick("serveEnabled"),
    servePort: serveSetting(pick("servePort")),
    servePid: Math.max(0, Math.trunc(pick("servePid"))),
  };
}

/** A saved serve port: 0 is automatic. 8377 was the old default, saved into every
 * vault's data.json whether anyone chose it or not, so it counts as automatic. */
function serveSetting(port: number): number {
  return validPort(port) && port !== LEGACY_SERVE_PORT ? port : 0;
}

const LEGACY_SERVE_PORT = 8377;

export function validPort(port: number): boolean {
  return Number.isInteger(port) && port >= 1024 && port <= 65535;
}
