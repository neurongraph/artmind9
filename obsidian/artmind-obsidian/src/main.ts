import { FileSystemAdapter, Plugin, parseYaml } from "obsidian";
import { AdminConsole, adminOutcomeText, hostPort, stopOutcomeText } from "./admin";
import { openInBrowser, realAdminDeps } from "./adminDeps";
import { ObsidianGitBridge, type CommandsLike, autoPullMinutes, obsidianGitDataPath } from "./bridge";
import { ArtmindCli, defaultDetectDeps, detectArtmind } from "./cli";
import { Controller, type CurateKind, type Snapshot } from "./controller";
import { GitReader } from "./git";
import { type Mapping, VAULT_YAML, mappingFor, promptsOnArrival, readMappings } from "./manifest";
import { NOTHING_PERSISTED, type Persisted, readPersisted, withPersisted } from "./persist";
import { ServeManager, type ServeState, type ServeStop, serveStatusText, serveText } from "./serve";
import { realServeDeps, registeredServePort } from "./serveDeps";
import { type ArtmindSettings, mergeSettings } from "./settings";
import type { PanelTarget } from "./state";
import { COMMANDS, type IndexLiteRun, LABELS, NOTE_COMMANDS, failedText, indexedText } from "./texts";
import { NoteCommands } from "./noteCommands";
import { HistoryModal, OlderPickerModal } from "./views/noteModals";
import { Watchers } from "./watchers";
import { type WebViewerApp, openInWebViewer, webViewerAvailable } from "./webviewer";
import { ConfirmModal } from "./views/confirmModal";
import { ObsidianNotifier } from "./views/notices";
import { ArtmindView, type PanelHandlers, VIEW_TYPE } from "./views/panel";
import { ResolveModal } from "./views/resolveModal";
import { RibbonIcon } from "./views/ribbon";
import { ArtmindSettingTab } from "./views/settingsTab";
import { StatusBarItem } from "./views/statusBar";
import { CurateModal } from "./views/curateModal";
import { SynthesizeModal } from "./views/synthesizeModal";
import { TableReviewModal } from "./views/tableReview";

/** Obsidian's private `app.commands` and `app.setting`, typed as far as used. */
interface AppInternals {
  commands?: CommandsLike;
  setting?: { open(): void; openTabById(id: string): void };
}

export default class ArtmindPlugin extends Plugin {
  artmindSettings!: ArtmindSettings;
  private persisted: Persisted = NOTHING_PERSISTED;
  private controller: Controller | null = null;
  private watchers: Watchers | null = null;
  private statusBar: StatusBarItem | null = null;
  private ribbon: RibbonIcon | null = null;
  private admin: AdminConsole | null = null;
  private serve: ServeManager | null = null;
  private serveStatus: HTMLElement | null = null;
  private cli: ArtmindCli | null = null;
  private notifier = new ObsidianNotifier((target) => void this.openPanel(target));
  private mappings: Mapping[] = [];
  private last: Snapshot | null = null;
  private notes: NoteCommands | null = null;

  override async onload(): Promise<void> {
    const data = await this.loadData();
    this.artmindSettings = mergeSettings(data);
    this.persisted = readPersisted(data);
    // Dormant outside an artmind vault (spec §7): no status bar, no polls.
    if (!(await this.app.vault.adapter.exists(VAULT_YAML))) return;
    const adapter = this.app.vault.adapter;
    if (!(adapter instanceof FileSystemAdapter)) return;
    const root = adapter.getBasePath();
    await this.loadMappings();

    const internals = this.app as unknown as AppInternals;
    const cli = new ArtmindCli({ path: this.artmindSettings.artmindPath || "artmind", cwd: root, extraEnv: () => this.serve?.env() ?? {} });
    this.cli = cli;
    this.serve = new ServeManager(realServeDeps(root, () => cli.path), {
      enabled: () => this.artmindSettings.serveEnabled,
      port: () => registeredServePort(cli, root),
      vaultRoot: root,
      startedPid: () => this.artmindSettings.servePid,
      saveStartedPid: (pid) => this.saveServePid(pid),
    });
    const bridge = new ObsidianGitBridge(() => internals.commands);
    const controller = new Controller({
      cli,
      git: new GitReader(root),
      bridge,
      notifier: this.notifier,
      views: {
        render: (snapshot) => this.render(snapshot),
        openPanel: (target) => void this.openPanel(target),
        openResolve: () => this.openResolve(),
        openTableReview: (table) => this.openTableReview(table),
        confirm: (request) => new ConfirmModal(this.app, request).open(),
        openSynthesize: () => this.openSynthesize(),
        openCurate: (kind) => this.openCurate(kind),
        openAdmin: (path) => void this.openAdmin(path),
      },
      settings: () => this.artmindSettings,
      detect: () => detectArtmind(this.artmindSettings.artmindPath, defaultDetectDeps()),
      domains: () => this.mappings.map((m) => m.domain),
      readObsidianGit: () => this.readObsidianGit(),
      persisted: this.persisted,
      persist: (p) => {
        this.persisted = p;
        void this.saveAll();
      },
    });
    this.controller = controller;
    this.notes = new NoteCommands(
      {
        run: (args) => cli.run(args),
        record: (result) => controller.record(result),
        ask: (request) =>
          new Promise<boolean>((resolve) =>
            new ConfirmModal(this.app, {
              text: request.text,
              choices: [
                { label: request.confirm, run: () => resolve(true) },
                { label: LABELS.cancel, run: () => resolve(false) },
              ],
            }).open(),
          ),
        pickOlder: (candidates, withEffective) =>
          new Promise((resolve) => new OlderPickerModal(this.app, candidates, withEffective, resolve).open()),
        showHistory: (title, json) => new HistoryModal(this.app, title, json).open(),
        notify: (kind, text) => this.notifier.show(kind, text),
        refresh: () => controller.refresh({ heavy: true }),
        candidates: (domain, exclude) =>
          this.app.vault
            .getFiles()
            .filter((f) => mappingFor(this.mappings, f.path)?.domain === domain && f.name !== exclude)
            .map((f) => f.name),
      },
      () => this.mappings,
    );
    cli.onWriteQueue((queue) => controller.onWriteQueue(queue));
    const watchers = new Watchers(
      {
        readHead: () => new GitReader(root).head(),
        onHeadSettled: () => void controller.onHeadSettled(),
        onNewFiles: (paths) => controller.onNewFiles(paths),
        promptsOnArrival: (path) => promptsOnArrival(this.mappings, path),
        refresh: (reason) => {
          // Obsidian does not index `.artmind/`, so no event says the
          // manifest changed: re-read it whenever state is refreshed.
          void this.loadMappings();
          controller.scheduleRefresh(reason);
        },
        pollJob: () => controller.pollJob(),
        pollSynthesis: () => controller.pollSynthesis(),
      },
      {
        headPollMs: this.artmindSettings.headPollSeconds * 1000,
        newFileGroupMs: this.artmindSettings.newFileGroupSeconds * 1000,
        jobPollMs: this.artmindSettings.jobPollSeconds * 1000,
      },
    );
    this.watchers = watchers;
    controller.attachWatchers(watchers);

    this.admin = new AdminConsole(realAdminDeps(root, () => cli.path, (url) => void this.openAdminPage(url), () => this.serve?.env() ?? {}), {
      url: () => this.artmindSettings.adminUiUrl,
      vaultRoot: root,
      startedPid: () => this.artmindSettings.adminUiPid,
      saveStartedPid: (pid) => this.saveStartedPid(pid),
    });
    this.ribbon = new RibbonIcon(this.addRibbonIcon("brain-circuit", "artmind", () => controller.openPanelAtCurrent()), {
      openPanel: () => void this.openPanel(),
      openAdmin: () => void this.openAdmin(),
      doctor: () => void controller.runDoctor(),
    });
    // Opens the panel at the current row; never runs an action (spec D8).
    this.statusBar = new StatusBarItem(this.addStatusBarItem(), () => controller.openPanelAtCurrent());
    const serveStatus = this.addStatusBarItem();
    serveStatus.classList.add("artmind-serve-status");
    serveStatus.addEventListener("click", () => void this.restartServe());
    this.serveStatus = serveStatus;
    this.serve.onChange((state) => this.renderServe(state));
    this.renderServe(this.serve.state);
    this.registerView(VIEW_TYPE, (leaf) => new ArtmindView(leaf, this.panelHandlers()));
    this.addSettingTab(new ArtmindSettingTab(this.app, this));
    this.addCommands();

    this.app.workspace.onLayoutReady(async () => {
      // Registered only now: Obsidian fires `create` for every file while the
      // vault loads, and none of those is an arrival.
      this.registerEvent(this.app.vault.on("create", (file) => watchers.fileCreated(file.path)));
      this.registerDomEvent(window, "focus", () => watchers.focusRegained());
      const problem = await controller.checkArtmind();
      if (!problem) {
        // Not awaited: a serve that is slow to start never holds Obsidian up.
        void this.ensureServe();
        await watchers.start();
        await controller.refresh();
      }
    });
  }

  override onunload(): void {
    this.watchers?.stop();
    // Only the serve this plugin started; one started elsewhere stays up.
    void this.serve?.stop();
  }

  async saveSettings(): Promise<void> {
    await this.saveAll();
    const controller = this.controller;
    if (!controller) return;
    if (!(await controller.checkArtmind())) await controller.refresh();
  }

  /** `.artmind/` is a dot-folder Obsidian does not index: read it through the adapter. */
  private async loadMappings(): Promise<void> {
    try {
      this.mappings = readMappings(await this.app.vault.adapter.read(VAULT_YAML), parseYaml);
    } catch {
      this.mappings = [];
    }
  }

  /** Obsidian Git's settings live under the config dir, which Obsidian does
   * not index: read through the adapter. Unreadable counts as off (D10). */
  private async readObsidianGit(): Promise<{ autoPullMinutes: number }> {
    let text: string | null = null;
    try {
      text = await this.app.vault.adapter.read(obsidianGitDataPath(this.app.vault.configDir));
    } catch {
      text = null;
    }
    return { autoPullMinutes: autoPullMinutes(text) };
  }

  /** Not saveSettings: a pid changes nothing artmind needs re-checked. But
   * saveAll, so the persisted state is written back with it. */
  private async saveStartedPid(pid: number): Promise<void> {
    this.artmindSettings.adminUiPid = pid;
    await this.saveAll();
  }

  private async saveServePid(pid: number): Promise<void> {
    this.artmindSettings.servePid = pid;
    await this.saveAll();
  }

  private async ensureServe(): Promise<void> {
    const state = await this.serve?.ensure();
    // Starting quietly is the point; only a problem is worth a notice.
    if (state && state.kind !== "running") this.showServe(state);
  }

  /** The settings toggle: start (or reuse) when turned on, stop ours when off. */
  async serveToggled(): Promise<void> {
    if (this.artmindSettings.serveEnabled) await this.ensureServe();
    else await this.serve?.stop();
  }

  /** Every configured root (index-lite spec §10): the CLI reads its own config. */
  private async indexFolders(): Promise<void> {
    const cli = this.cli;
    if (!cli) return;
    this.notifier.show("prompt", "Indexing folders…");
    const result = await cli.indexFolders();
    if (!result.ok || !result.json) {
      this.notifier.show("error", failedText("index the folders", result.error));
      return;
    }
    this.notifier.show("prompt", indexedText(result.json as IndexLiteRun));
  }

  private async restartServe(): Promise<void> {
    const serve = this.serve;
    if (!serve) return;
    if (!this.artmindSettings.serveEnabled) {
      this.notifier.show("prompt", 'Turn on "Start artmind serve with this vault" in settings first.');
      return;
    }
    this.notifier.show("prompt", "Restarting artmind serve…");
    const outcome = await serve.restart();
    if (outcome.kind === "running") this.notifier.show("prompt", outcome.started ? `Restarted artmind serve on port ${outcome.port}.` : `artmind serve is running on port ${outcome.port}.`);
    else this.showServe(outcome);
  }

  private showServe(outcome: ServeState | ServeStop): void {
    const text = serveText(outcome);
    if (!text) return;
    const fine = outcome.kind === "running" || outcome.kind === "starting" || outcome.kind === "stopped" || outcome.kind === "not_running";
    this.notifier.show(fine ? "prompt" : "error", text);
  }

  private renderServe(state: ServeState): void {
    const el = this.serveStatus;
    if (!el) return;
    el.textContent = serveStatusText(state);
    el.toggleAttribute("hidden", state.kind === "off");
    el.setAttribute("aria-label", `${serveText(state) ?? "artmind serve"} — click to restart`);
  }

  /** Saves settings and the persisted controller state together. */
  private async saveAll(): Promise<void> {
    const persisted = this.controller?.persisted() ?? this.persisted;
    await this.saveData(withPersisted(this.artmindSettings, persisted));
  }

  private render(snapshot: Snapshot): void {
    this.last = snapshot;
    this.statusBar?.render(snapshot.checklist);
    this.ribbon?.render(snapshot.checklist);
    for (const leaf of this.app.workspace.getLeavesOfType(VIEW_TYPE)) {
      if (leaf.view instanceof ArtmindView) leaf.view.update(snapshot);
    }
  }

  private async openPanel(target: PanelTarget = "remote"): Promise<void> {
    let leaf = this.app.workspace.getLeavesOfType(VIEW_TYPE)[0];
    if (!leaf) {
      leaf = this.app.workspace.getRightLeaf(false) ?? this.app.workspace.getLeaf(true);
      await leaf.setViewState({ type: VIEW_TYPE, active: true });
    }
    await this.app.workspace.revealLeaf(leaf);
    if (leaf.view instanceof ArtmindView) {
      if (this.last) leaf.view.update(this.last);
      leaf.view.focus(target);
    }
  }

  private openResolve(): void {
    const controller = this.controller;
    if (!controller) return;
    new ResolveModal(this.app, {
      preview: () => controller.resolvePreview(),
      apply: () => controller.resolveApply(),
      open: (path) => this.openVaultPath(path),
    }).open();
  }

  private openTableReview(table: string | null): void {
    const controller = this.controller;
    if (!controller) return;
    new TableReviewModal(this.app, table, {
      dryRun: (t) => controller.tableDryRun(t),
      project: (t) => controller.tableProject(t),
      openMapping: (path) => this.openExternal(path),
      askAdminUi: () => void this.openAdmin(),
    }).open();
  }

  private openSynthesize(): void {
    const controller = this.controller;
    if (!controller) return;
    new SynthesizeModal(this.app, {
      plan: () => controller.synthesisPlan(),
      run: (domains, limit) => void controller.synthesize(domains, limit),
    }).open();
  }

  private openCurate(kind: CurateKind): void {
    const controller = this.controller;
    if (!controller) return;
    new CurateModal(this.app, {
      kind,
      reading: () => controller.curatePlan(),
      run: (domains, maxPairs) =>
        void (kind === "duplicates" ? controller.findDuplicates(domains, maxPairs) : controller.detectConflicts(domains, maxPairs)),
    }).open();
  }

  /** A note opens in Obsidian; a file under a dot-folder (hidden from
   * Obsidian) opens in the system's editor. */
  private openVaultPath(path: string): void {
    if (path.split("/").some((part) => part.startsWith("."))) {
      const adapter = this.app.vault.adapter as FileSystemAdapter;
      this.openExternal(adapter.getFullPath(path));
      return;
    }
    void this.app.workspace.openLinkText(path, "", true);
  }

  private openExternal(fullPath: string): void {
    // Desktop only (isDesktopOnly): Electron's shell is always there.
    const { shell } = require("electron") as { shell: { openPath(path: string): Promise<string> } };
    void shell.openPath(fullPath);
  }

  /** Open `path` on this vault's admin console, starting it if need be. */
  private async openAdmin(path = "/"): Promise<void> {
    const admin = this.admin;
    if (!admin) return;
    if (!admin.isStarting) this.notifier.show("prompt", "Opening the admin console…");
    const outcome = await admin.open(path);
    const text = adminOutcomeText(outcome);
    if (text) this.notifier.show(outcome.kind === "opened" || outcome.kind === "busy" ? "prompt" : "error", text);
  }

  /** In an Obsidian tab when the setting asks and the Web viewer is on;
   * the browser otherwise, including when the Web viewer refuses. */
  private async openAdminPage(url: string): Promise<void> {
    const app = this.app as unknown as WebViewerApp;
    if (this.artmindSettings.adminInObsidianTab && webViewerAvailable(app)) {
      if (await openInWebViewer(app, url, hostPort(url).base)) return;
    }
    openInBrowser(url);
  }

  /** Kill this vault's serve and admin console (whoever started them),
   * then start both again: serve first, so the console picks up its port. */
  private async restartAdmin(): Promise<void> {
    const admin = this.admin;
    if (!admin || admin.isStarting) return;
    this.notifier.show("prompt", "Restarting artmind serve and the admin console…");
    if (this.artmindSettings.serveEnabled) {
      const served = await this.serve?.restart(true);
      if (served && served.kind !== "running") this.showServe(served);
    }
    const outcome = await admin.restart();
    const text = adminOutcomeText(outcome);
    if (text) this.notifier.show(outcome.kind === "opened" || outcome.kind === "busy" ? "prompt" : "error", text);
  }

  private async stopAdmin(): Promise<void> {
    const outcome = await this.admin?.stop();
    if (outcome) this.notifier.show(outcome.kind === "stopped" || outcome.kind === "not_running" ? "prompt" : "error", stopOutcomeText(outcome));
  }

  private panelHandlers(): PanelHandlers {
    return {
      refresh: () => void this.controller?.refresh({ heavy: true }),
      run: (action) => this.controller?.run(action),
      openAdmin: (path?: string) => void this.openAdmin(path),
      restartAdmin: () => void this.restartAdmin(),
      doctor: () => void this.controller?.runDoctor(),
      setPath: () => {
        const setting = (this.app as unknown as AppInternals).setting;
        setting?.open();
        setting?.openTabById(this.manifest.id);
      },
      copy: (text: string) => void navigator.clipboard.writeText(text),
    };
  }

  /** Every action is also a command (checklist spec §4). */
  private addCommands(): void {
    const c = () => this.controller;
    const commands: Array<[string, string, () => void]> = [
      ["pull", COMMANDS.pull, () => void c()?.run({ type: "pull" })],
      ["apply", COMMANDS.apply, () => void c()?.apply()],
      ["ingest-what-changed", COMMANDS.ingest, () => void c()?.ingestWhatChanged()],
      ["rebuild", COMMANDS.rebuild, () => void c()?.rebuild()],
      ["synthesize", COMMANDS.synthesize, () => c()?.openSynthesize()],
      ["find-duplicates", COMMANDS.findDuplicates, () => c()?.openCurate("duplicates")],
      ["detect-conflicts", COMMANDS.detectConflicts, () => c()?.openCurate("conflicts")],
      ["commit-push", COMMANDS.commitPush, () => c()?.commitPush()],
      ["review-tables", COMMANDS.reviewTables, () => c()?.reviewTables()],
      ["resolve", COMMANDS.resolve, () => c()?.openResolve()],
      ["doctor", COMMANDS.doctor, () => void c()?.runDoctor()],
      ["open-panel", COMMANDS.openPanel, () => void this.openPanel()],
      ["open-admin-console", COMMANDS.openAdmin, () => void this.openAdmin()],
      ["restart-admin-console", COMMANDS.restartAdmin, () => void this.restartAdmin()],
      ["stop-admin-console", COMMANDS.stopAdmin, () => void this.stopAdmin()],
      ["restart-serve", COMMANDS.restartServe, () => void this.restartServe()],
      ["index-folders", COMMANDS.indexFolders, () => void this.indexFolders()],
    ];
    const active = () => this.app.workspace.getActiveFile()?.path ?? null;
    const n = () => this.notes;
    commands.push(
      ["note-supersedes", NOTE_COMMANDS.supersedes, () => void n()?.supersedes(active())],
      ["note-undo-supersession", NOTE_COMMANDS.undoSupersession, () => void n()?.undoSupersession(active())],
      ["note-retire", NOTE_COMMANDS.retire, () => void n()?.retire(active())],
      ["note-restore", NOTE_COMMANDS.restore, () => void n()?.restore(active())],
      ["note-archive", NOTE_COMMANDS.archive, () => void n()?.archive(active())],
      ["note-history", NOTE_COMMANDS.history, () => void n()?.history(active())],
    );
    for (const [id, name, callback] of commands) this.addCommand({ id, name, callback });
  }
}
