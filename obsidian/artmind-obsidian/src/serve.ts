/** A warm `artmind serve` for this vault: reuse one already serving it,
 * start one when its port is free, stop only the one this plugin started.
 * `artmind query` (the plugin's and the chat agent's) proxies to whatever
 * artmind answers `/health` on `ARTMIND_SERVE_PORT`, so every step starts
 * from that probe -- and a serve of another vault is never reused.
 *
 * The port is the vault's allocation in the machine vault registry
 * (`artmind vault ports`, spec 2026-12-12-machine-vault-registry-design.md §5),
 * the same number its config.env holds; the plugin no longer picks or stores one. */
import type { Spawned } from "./admin";

/** `GET /health` from `artmind serve`. */
export interface ServeHealth {
  service: "artmind";
  version: string | null;
  vault: string | null;
  pid: number;
}

/** What is on serve's port. */
export type ServeProbe =
  | { kind: "serve"; health: ServeHealth }
  /** artmind serve, but too old to say which vault it serves. */
  | { kind: "old" }
  /** Answering, but not artmind serve. */
  | { kind: "foreign" }
  | { kind: "down" };

export interface ServeDeps {
  probe(baseUrl: string): Promise<ServeProbe>;
  /** `artmind serve --port P`, detached, from the vault root. */
  spawn(port: number): Spawned;
  /** SIGTERM; false when there was no such process. */
  kill(pid: number): boolean;
  /** The last lines of serve's log, for a start that failed. */
  logTail(): Promise<string>;
  sleep(ms: number): Promise<void>;
}

/** The registry's answer for this vault (`artmind vault ports --vault <root>`). */
export type PortLookup = { kind: "port"; port: number } | { kind: "unregistered"; message: string };

export interface ServeContext {
  enabled: () => boolean;
  /** This vault's allocated serve port, asked of the registry. */
  port: () => Promise<PortLookup>;
  vaultRoot: string;
  /** The pid of the serve this plugin started, or 0. */
  startedPid: () => number;
  saveStartedPid: (pid: number) => Promise<void>;
}

export type ServeState =
  | { kind: "off" }
  | { kind: "starting"; port: number }
  | { kind: "running"; port: number; pid: number; started: boolean }
  | { kind: "other_vault"; port: number; vault: string | null }
  | { kind: "old"; port: number }
  | { kind: "foreign"; port: number }
  | { kind: "failed"; message: string };

export type ServeStop =
  | { kind: "stopped" }
  | { kind: "not_running" }
  | { kind: "not_ours"; pid: number; vault: string | null }
  | { kind: "failed"; message: string };

export const SERVE_START_TIMEOUT_MS = 30_000;
export const SERVE_STOP_TIMEOUT_MS = 10_000;
export const SERVE_POLL_MS = 500;

const normPath = (p: string) => p.replace(/[\\/]+$/, "");

function samePath(a: string | null, b: string): boolean {
  return a !== null && normPath(a) === normPath(b);
}

const base = (port: number) => `http://127.0.0.1:${port}`;

export class ServeManager {
  private deps: ServeDeps;
  private ctx: ServeContext;
  private current: ServeState = { kind: "off" };
  private busy = false;
  /** The port the running serve was found or started on: a port moved in the
   * registry since must not strand the one this plugin started. */
  private activePort: number | null = null;
  /** The registry's port at the last lookup, for `env()` (which cannot wait). */
  private knownPort: number | null = null;
  private listener: ((state: ServeState) => void) | null = null;

  constructor(deps: ServeDeps, ctx: ServeContext) {
    this.deps = deps;
    this.ctx = ctx;
  }

  get state(): ServeState {
    return this.current;
  }

  onChange(listener: (state: ServeState) => void): void {
    this.listener = listener;
  }

  /** This vault's registered port, or the registry's reason there is none. */
  private async lookup(): Promise<PortLookup> {
    const found = await this.ctx.port();
    if (found.kind === "port") this.knownPort = found.port;
    return found;
  }

  private set(state: ServeState): ServeState {
    this.current = state;
    this.listener?.(state);
    return state;
  }

  /** What the plugin's own `artmind` runs (and the admin console it starts)
   * add to their environment: serve's port, and no proxying at all when the
   * artmind on that port is not this vault's serve. Nothing when off. */
  env(): Record<string, string> {
    if (!this.ctx.enabled()) return {};
    const port = this.activePort ?? this.knownPort;
    if (port === null) return {};
    const env: Record<string, string> = { ARTMIND_SERVE_PORT: String(port) };
    if (this.current.kind === "other_vault" || this.current.kind === "old") env.ARTMIND_NO_PROXY = "1";
    return env;
  }

  /** On load and when the setting is turned on: reuse or start. Off: nothing. */
  async ensure(): Promise<ServeState> {
    if (!this.ctx.enabled()) return this.set({ kind: "off" });
    if (this.busy) return this.current;
    this.busy = true;
    try {
      return await this.start();
    } finally {
      this.busy = false;
    }
  }

  /** Stop the one this plugin started (waiting until its port is free),
   * then reuse or start on the configured port. A serve started elsewhere
   * is never stopped, unless `force`: then any serve that reports this
   * vault is, whoever started it. */
  async restart(force = false): Promise<ServeState | ServeStop> {
    if (!this.ctx.enabled()) return this.set({ kind: "off" });
    if (this.busy) return this.current;
    this.busy = true;
    try {
      const stopped = await this.stopOurs(force);
      if (stopped.kind === "failed") return stopped;
      // Another vault's serve is not this restart's to refuse: start says so.
      if (stopped.kind === "not_ours" && samePath(stopped.vault, this.ctx.vaultRoot)) return stopped;
      if (stopped.kind === "stopped" && stopped.port != null) {
        const port = stopped.port;
        for (let waited = 0; waited < SERVE_STOP_TIMEOUT_MS; waited += SERVE_POLL_MS) {
          if ((await this.deps.probe(base(port))).kind === "down") break;
          await this.deps.sleep(SERVE_POLL_MS);
        }
      }
      return await this.start();
    } finally {
      this.busy = false;
    }
  }

  /** On unload and when the setting is turned off. */
  async stop(): Promise<ServeStop> {
    const outcome = await this.stopOurs();
    if (outcome.kind === "stopped" || outcome.kind === "not_running") this.set({ kind: "off" });
    // The port is restart's to wait on, not the caller's.
    return outcome.kind === "stopped" ? { kind: "stopped" } : outcome;
  }

  private async stopOurs(force = false): Promise<ServeStop & { port?: number | null }> {
    const ours = this.ctx.startedPid();
    const { port, found } = await this.locate();
    if (found.kind !== "serve") {
      if (ours) await this.ctx.saveStartedPid(0);
      return { kind: "not_running" };
    }
    const mine = force && samePath(found.health.vault, this.ctx.vaultRoot);
    if (!mine && (!ours || found.health.pid !== ours)) return { kind: "not_ours", pid: found.health.pid, vault: found.health.vault };
    const pid = found.health.pid;
    if (!this.deps.kill(pid)) return { kind: "failed", message: `Could not stop artmind serve (process ${pid}).` };
    await this.ctx.saveStartedPid(0);
    this.activePort = null;
    return { kind: "stopped", port };
  }

  /** What is on the port this vault's serve is on: where it was found or
   * started, else its registered port; nothing when it has none. */
  private async locate(): Promise<{ port: number | null; found: ServeProbe }> {
    if (this.activePort !== null) return { port: this.activePort, found: await this.deps.probe(base(this.activePort)) };
    const registered = await this.lookup();
    if (registered.kind !== "port") return { port: null, found: { kind: "down" } };
    return { port: registered.port, found: await this.deps.probe(base(registered.port)) };
  }

  private async start(): Promise<ServeState> {
    // The registry's port, never a guess: an unregistered vault says so and how
    // to fix it, rather than falling back to a default another vault may own.
    const registered = await this.lookup();
    if (registered.kind !== "port") return this.set({ kind: "failed", message: registered.message });
    return this.startOn(registered.port);
  }

  private async startOn(port: number, probed?: ServeProbe): Promise<ServeState> {
    const found = probed ?? (await this.deps.probe(base(port)));
    if (found.kind === "serve") {
      if (!samePath(found.health.vault, this.ctx.vaultRoot)) return this.set({ kind: "other_vault", port, vault: found.health.vault });
      const ours = this.ctx.startedPid();
      if (ours && ours !== found.health.pid) await this.ctx.saveStartedPid(0);
      this.activePort = port;
      return this.set({ kind: "running", port, pid: found.health.pid, started: false });
    }
    if (found.kind === "old") return this.set({ kind: "old", port });
    if (found.kind === "foreign") return this.set({ kind: "foreign", port });

    this.set({ kind: "starting", port });
    const spawned = this.deps.spawn(port);
    let exited = false;
    void spawned.exited.then(() => (exited = true));
    for (let waited = 0; waited < SERVE_START_TIMEOUT_MS; waited += SERVE_POLL_MS) {
      await this.deps.sleep(SERVE_POLL_MS);
      const up = await this.deps.probe(base(port));
      if (up.kind === "serve") {
        // Another vault's serve took the port while ours was starting.
        if (!samePath(up.health.vault, this.ctx.vaultRoot)) return this.set({ kind: "other_vault", port, vault: up.health.vault });
        await this.ctx.saveStartedPid(up.health.pid);
        this.activePort = port;
        return this.set({ kind: "running", port, pid: up.health.pid, started: true });
      }
      if (exited) break;
    }
    const tail = (await this.deps.logTail()).trim();
    const why = exited ? "it exited while starting" : `it did not answer within ${SERVE_START_TIMEOUT_MS / 1000} s`;
    return this.set({ kind: "failed", message: `artmind serve did not start on port ${port}: ${why}.${tail ? `\n${tail}` : ""}` });
  }
}

/** The words for a state or a stop; null when nothing needs saying. */
export function serveText(outcome: ServeState | ServeStop): string | null {
  switch (outcome.kind) {
    case "off":
      return null;
    case "starting":
      return "artmind serve is still starting.";
    case "running":
      return outcome.started ? `Started artmind serve on port ${outcome.port}.` : null;
    case "other_vault":
      return `Port ${outcome.port} is held by another vault's artmind serve${outcome.vault ? ` (${outcome.vault})` : ""}. Stop it, or move this vault with \`artmind vault register --port N\`; until then its queries run without serve.`;
    case "old":
      return `The artmind serve on port ${outcome.port} is too old to say which vault it serves, so it is not used. Restart it from its vault, or move this vault with \`artmind vault register --port N\`.`;
    case "foreign":
      return `Something other than artmind serve is on port ${outcome.port}. Free the port, or move this vault with \`artmind vault register --port N\`.`;
    case "failed":
      return outcome.message;
    case "stopped":
      return "Stopped artmind serve.";
    case "not_running":
      return "artmind serve is not running.";
    case "not_ours":
      return `artmind serve (process ${outcome.pid}) was not started from Obsidian: restart it where it was started.`;
  }
}

/** The status bar's words: empty while off (the item is hidden). */
export function serveStatusText(state: ServeState): string {
  switch (state.kind) {
    case "off":
      return "";
    case "starting":
      return "serve …";
    case "running":
      return `serve :${state.port}`;
    default:
      return "serve ✕";
  }
}
