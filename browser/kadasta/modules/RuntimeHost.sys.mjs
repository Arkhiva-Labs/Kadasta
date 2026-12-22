import { Subprocess } from "resource://gre/modules/Subprocess.sys.mjs";
import { applyButtonBranding } from "resource://kadasta/Branding.sys.mjs";
import { setInterval, clearInterval, setTimeout, clearTimeout } from "resource://gre/modules/Timer.sys.mjs";
import { encodeFrame, readFrame, id } from "resource://kadasta/Wire.sys.mjs";
import { RUNTIME_PROTOCOL, validateRuntime } from "resource://kadasta/RuntimeWire.sys.mjs";
import { attachAgentHost } from "resource://kadasta/AgentHost.sys.mjs";
import { SharedAgentSession } from "resource://kadasta/SharedAgentSession.sys.mjs";
import { isAgentWindow } from "resource://kadasta/AgentOwnership.sys.mjs";

let active;
const windows = new Set();
const STARTABLE = ["standby", "start_failed", "closed", "stopped_by_user", "stopped", "disconnected", "unavailable", "registration_failed", "protocol_failed"];
const STOPPABLE = ["starting", "connected", "ready"];
function deadline(promise, ms) {
  let timer;
  return Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(() => reject(new Error("Runtime pipe deadline")), ms); })]).finally(() => clearTimeout(timer));
}
const AGENT_ERRORS = new Set([
  "agent_busy", "worker_not_ready", "deadline_exceeded", "invalid_url",
  "page_not_available", "stale_page", "page_not_ready", "page_changed",
  "navigation_timeout", "navigation_failed", "action_outcome_unknown",
  "stale_ref", "stale_frame", "frame_not_supported", "element_not_interactable",
  "unsupported_control", "value_too_large", "invalid_fill_value", "fill_incomplete",
  "unsupported_principal", "frame_not_allowed", "observation_too_large",
  "controls_truncated", "element_not_found", "ambiguous_match", "invalid_option",
  "option_not_found", "ambiguous_option", "option_disabled", "invalid_selection",
  "selection_failed", "checked_state_failed",
]);
function fixedAgentError(error) {
  const code = String(error?.message || "").toLowerCase().replace(/[^a-z0-9_]+/g, "_");
  return AGENT_ERRORS.has(code) ? code : "agent_failed";
}

class RuntimeSession {
  constructor(config) { this.config = config; }
  config; process; timer; task; connected = false; stopped = false; queued = 0;
  tail = Promise.resolve(); reportTail = Promise.resolve(); lastReport = null; statusTimer = null; stderrBytes = 0; smokeStopInvoked = false;
  pendingAction = null; actionTimer = null; cycleTimer = null; smokeCycle = null; agentHost = null; agentRequest = null; sharedAgent = null;
  boot = Services.uuid.generateUUID().toString().replace(/[{}]/g, "");
  error = null;

  async initialize() {
    const config = this.config;
    const profile = Services.dirsvc.get("ProfD", Ci.nsIFile).path;
    if (config.stage !== 1 || config.profile !== profile || !["user", "worker"].includes(config.role) || config.headless !== (Services.env.get("MOZ_HEADLESS") === "1") || config.role === "user" && config.headless) throw new Error("Invalid runtime host assignment");
    id(config.sessionId);
    const installation = Services.dirsvc.get("GreD", Ci.nsIFile).path;
    const manifest = await IOUtils.readJSON(PathUtils.join(installation, "kadasta", "runtime.json"));
    if (Services.appinfo.version !== manifest.runtimeVersion || Services.appinfo.appBuildID !== manifest.buildId) throw new Error("Pinned runtime mismatch");
    this.process = await Subprocess.call({ command: PathUtils.join(installation, "kadasta", "kadasta-runtime.exe"), arguments: ["--link", profile], stderr: "pipe", environment: { SystemRoot: Services.env.get("SystemRoot") }, environmentAppend: false });
    this.pump().catch(error => this.fail(error));
    this.drain().catch(error => this.fail(error));
    this.process.wait().then(result => this.fail(new Error("Engine link exited: " + result.exitCode))).catch(error => this.fail(error));
    await this.send({ type: "hello", protocol: RUNTIME_PROTOCOL, role: config.role, hostBootId: this.boot, hostPid: Services.appinfo.processID, headless: config.headless });
    // Liveness still has six heartbeats within the manager's 30s deadline.
    // Tab changes push immediately rather than waiting for this idle heartbeat.
    this.timer = setInterval(() => { if (this.connected) this.status().catch(() => this.fail()); }, 5000);
    setTimeout(() => { if (!this.connected) this.fail(); }, 10000);
    const { AsyncShutdown } = ChromeUtils.importESModule("resource://gre/modules/AsyncShutdown.sys.mjs");
    AsyncShutdown.profileBeforeChange.addBlocker("Kadasta runtime link shutdown", () => this.shutdown());
    await this.report();
  }

  send(message) {
    if (this.stopped || this.queued >= 8) return Promise.reject(new Error("Runtime send unavailable"));
    this.queued++;
    this.tail = this.tail.then(() => deadline(this.process.stdin.write(encodeFrame(message)), 3000)).finally(() => this.queued--);
    return this.tail;
  }

  pageCount() {
    let count = 0;
    for (const window of windows) count += window.gBrowser?.browsers.length || 0;
    return Math.min(count, 64);
  }

  async status() {
    await this.send({ type: "status", pageCount: this.pageCount(), monitorPresent: this.monitorPresent() });
    await this.report();
  }

  scheduleStatus() {
    if (this.statusTimer !== null || !this.connected || this.stopped) return;
    this.statusTimer = setTimeout(() => {
      this.statusTimer = null;
      if (this.connected && !this.stopped) this.status().catch(() => this.fail());
    }, 0);
  }

  async workerAction(action) {
    const allowed = action === "start_worker" ? STARTABLE : action === "stop_worker" ? STOPPABLE : [];
    if (!this.connected || this.pendingAction || !allowed.includes(this.task?.state)) return;
    this.pendingAction = action;
    this.update();
    clearTimeout(this.actionTimer);
    this.actionTimer = setTimeout(() => { this.pendingAction = null; this.update(); }, 3000);
    await this.send({ type: "monitor_action", action });
  }

  driveSmokeCycle() {
    // Explicit owned-profile fixture only. Calls real XUL command handlers.
    if (!this.config.monitorCycleSmoke || this.config.role !== "user") return;
    this.smokeCycle ??= { phase: "initial", starts: 0, stops: 0, workerPids: [] };
    const cycle = this.smokeCycle;
    const schedule = (phase, action, next) => {
      cycle.phase = phase;
      clearTimeout(this.cycleTimer);
      this.cycleTimer = setTimeout(() => {
        cycle.phase = next;
        if (action === "start_worker") cycle.starts++; else cycle.stops++;
        [...windows][0]?.document.getElementById(action === "start_worker" ? "kadasta-start-worker" : "kadasta-stop-worker")?.doCommand();
        this.report().catch(error => this.fail(error));
      }, 5000);
    };
    if (cycle.phase === "initial" && this.task.state === "standby") {
      schedule("standby", "start_worker", "starting");
    } else if (this.task.state === "ready" && ["starting", "restarting"].includes(cycle.phase)) {
      cycle.workerPids.push(this.task.workerPid);
      schedule(cycle.starts === 1 ? "active" : "restarted", "stop_worker", "stopping");
    } else if (cycle.phase === "stopping" && this.task.state === "stopped_by_user") {
      if (cycle.stops === 1) schedule("released", "start_worker", "restarting");
      else cycle.phase = "complete";
    }
  }

  monitorPresent() { return [...windows].some(window => !!window.document.getElementById("kadasta-task-monitor")); }

  async pump() {
    while (!this.stopped) {
      const message = await readFrame(this.process.stdout, validateRuntime);
      if (!message) { this.fail(new Error("Runtime channel closed")); return; }
      if (message.type === "ready") {
        if (this.connected || message.role !== this.config.role || message.sessionId !== this.config.sessionId) throw new Error("Invalid ready assignment");
        this.connected = true; await this.status();
      } else {
        if (!this.connected) throw new Error("Task status before ready");
        if (message.type === "agent_request") {
          void this.handleAgentRequest(message).catch(error => this.fail(error));
          continue;
        }
        if (message.type === "shared_worker_action") {
          void this.handleSharedWorkerAction(message).catch(error => this.fail(error));
          continue;
        }
        this.task = message.task; this.pendingAction = null; clearTimeout(this.actionTimer);
        this.update(); this.driveSmokeCycle(); await this.report();
        // Explicit synthetic UI wiring fixture; never enabled by website content.
        if (this.config.monitorSmoke && !this.config.monitorCycleSmoke && !this.smokeStopInvoked && this.task.state === "ready") {
          this.smokeStopInvoked = true;
          [...windows][0]?.document.getElementById("kadasta-stop-worker")?.doCommand();
        }
      }
    }
  }

  async handleAgentRequest(message) {
    if (this.agentRequest) {
      await this.send({ type: "agent_result", requestId: message.requestId, ok: false, result: null, error: "agent_busy" });
      return;
    }
    const request = { requestId: message.requestId };
    this.agentRequest = request;
    const shared = this.config.role === "user" && this.config.sharedProfile === true;
    const generation = shared ? this.sharedAgent?.snapshot().generation : null;
    const remaining = Math.max(1, message.deadlineUnixMs - Date.now());
    let timer = null;
    try {
      if (!this.connected || (shared ? !this.sharedAgent || this.sharedAgent.snapshot().state !== "ready" : this.config.role !== "worker" || !this.config.headless || !this.agentHost)) throw new Error("worker_not_ready");
      const result = await Promise.race([
        shared ? this.sharedAgent.execute(message.command) : this.agentHost.execute(message.command),
        new Promise((_, reject) => { timer = this.#windowTimer(() => reject(new Error("deadline_exceeded")), remaining); }),
      ]);
      if (Date.now() > message.deadlineUnixMs) throw new Error("deadline_exceeded");
      if (this.agentRequest !== request) return;
      if (shared && this.sharedAgent.snapshot().generation !== generation) throw new Error("action_outcome_unknown");
      await this.send({ type: "agent_result", requestId: message.requestId, ok: true, result, error: null });
    } catch (error) {
      if (this.agentRequest !== request) return;
      const code = fixedAgentError(error);
      if (shared && code === "deadline_exceeded") await this.sharedAgent.cancel().catch(() => {});
      await this.send({ type: "agent_result", requestId: message.requestId, ok: false, result: null, error: code });
    } finally { if (timer !== null) clearTimeout(timer); if (this.agentRequest === request) this.agentRequest = null; }
  }

  async sharedStatus(snapshot) {
    if (!this.connected || this.stopped) return;
    await this.send({ type: "shared_worker_status", state: snapshot.state,
      generation: snapshot.generation, pageCount: snapshot.pageCount });
    await this.report();
  }

  async handleSharedWorkerAction(message) {
    if (!this.config.sharedProfile || this.config.role !== "user" || !this.sharedAgent) throw new Error("Shared workspace assignment mismatch");
    if (message.action === "stop_worker") this.agentRequest = null;
    try { await this.sharedAgent.action(message.action, message.generation); }
    catch {
      await this.sharedStatus(message.action === "start_worker" ? {
        state: "start_failed", generation: message.generation, pageCount: 0,
      } : this.sharedAgent.snapshot());
    }
  }

  #windowTimer(callback, ms) { return setTimeout(callback, ms); }

  async drain() {
    while (!this.stopped) {
      const bytes = await this.process.stderr.read(); if (!bytes?.byteLength) return;
      this.stderrBytes += bytes.byteLength; if (this.stderrBytes > 65536) throw new Error("Diagnostic limit");
    }
  }

  update() {
    for (const window of windows) {
      const label = window.document.getElementById("kadasta-task-state");
      if (label) label.textContent = !this.connected ? "Runtime disconnected — worker status unavailable" :
        this.task?.state === "start_failed" ? "Worker could not start · try again" :
        STARTABLE.includes(this.task?.state) ? "Worker off · start when needed" :
        this.task?.state === "stopping" ? "Stopping worker…" :
        this.task?.agentDispatchEnabled ? `Agent: ready · ${this.task?.pageCount || 0} page(s) · ${this.config.sharedProfile ? "shared login" : "headless"}` :
        `Agent: ${this.task?.state || "connecting"} · ${this.task?.pageCount || 0} page(s) · ${this.config.sharedProfile ? "shared login" : "headless"}`;
      const start = window.document.getElementById("kadasta-start-worker");
      if (start) start.disabled = !this.connected || !!this.pendingAction || !STARTABLE.includes(this.task?.state);
      const stop = window.document.getElementById("kadasta-stop-worker");
      if (stop) stop.disabled = !this.connected || !!this.pendingAction || !STOPPABLE.includes(this.task?.state);
    }
  }

  report() {
    const path = PathUtils.join(this.config.profile, "kadasta-runtime-host.json");
    const resourcePolicy = {
      prelaunchEnabled: Services.prefs.getBoolPref("dom.ipc.processPrelaunch.enabled", true),
      isolatedProcessLimit: Services.prefs.getIntPref("dom.ipc.processCount.webIsolated", 4),
      resumeFromCrash: Services.prefs.getBoolPref("browser.sessionstore.resume_from_crash", true),
      fissionEnabled: Services.appinfo.fissionAutostart,
      contentSandboxLevel: Services.prefs.getIntPref("security.sandbox.content.level", -1),
    };
    const task = this.task ? { ...this.task, agentDispatchEnabled: this.agentDispatchEnabled() } : null;
    const snapshot = { stage: 1, role: this.config.role, sessionId: this.config.sessionId, hostBootId: this.boot, hostPid: Services.appinfo.processID, headless: this.config.headless, connected: this.connected, pageCount: this.pageCount(), monitorPresent: this.monitorPresent(), monitorText: [...windows][0]?.document.getElementById("kadasta-task-state")?.textContent || null, smokeStopInvoked: this.smokeStopInvoked, smokeCycle: this.smokeCycle, task, stderrBytes: this.stderrBytes, error: this.error, agentDispatchEnabled: this.agentDispatchEnabled(), resourcePolicy };
    const serialized = JSON.stringify(snapshot);
    this.reportTail = this.reportTail.then(async () => {
      if (serialized === this.lastReport) return;
      await IOUtils.writeJSON(path, snapshot, { tmpPath: path + ".tmp" });
      this.lastReport = serialized;
    });
    return this.reportTail;
  }

  agentDispatchEnabled() { return this.connected && (this.config.sharedProfile && this.config.role === "user" ? this.sharedAgent?.snapshot().state === "ready" : this.config.role === "worker" && this.config.headless && !!this.agentHost); }

  fail(error = new Error("Runtime unavailable")) {
    this.error ??= String(error.message).slice(0, 256);
    this.connected = false; this.stopped = true; this.agentRequest = null; clearInterval(this.timer); clearTimeout(this.statusTimer); clearTimeout(this.actionTimer); clearTimeout(this.cycleTimer); this.update();
    this.report().catch(() => {}); this.process?.kill();
  }

  async shutdown() {
    clearInterval(this.timer);
    clearTimeout(this.statusTimer);
    clearTimeout(this.actionTimer);
    clearTimeout(this.cycleTimer);
    if (this.sharedAgent) await this.sharedAgent.cancel().catch(() => {});
    if (!this.stopped) await this.send({ type: "closing" }).catch(() => {});
    this.stopped = true;
    await this.process?.stdin.close().catch(() => {});
    try { await deadline(this.process.wait(), 1500); } catch { this.process?.kill(); }
  }
}

function attachMonitor(window, config) {
  const document = window.document;
  const panel = document.createXULElement("vbox");
  panel.id = "kadasta-task-monitor";
  panel.hidden = true;
  panel.style.cssText = "background:#17202b;color:#edf3f8;padding:12px 18px;gap:7px;border-bottom:1px solid #405365;";
  const title = document.createXULElement("label"); title.setAttribute("value", "KADASTA  /  AGENT WORKER"); title.style.cssText = "font-weight:700;letter-spacing:1px;font-size:11px;";
  const state = document.createXULElement("description"); state.id = "kadasta-task-state"; state.textContent = "Connecting to Rust runtime…";
  const detail = document.createXULElement("description"); detail.textContent = config.sharedProfile ? "Agent pages share your browser sign-in and site data. Start or stop the agent workspace here." : "Start the worker when needed; stop it to release memory. It keeps a separate persistent login profile. Agent actions are available only while the dedicated headless worker is ready.";
  const row = document.createXULElement("hbox");
  const start = document.createXULElement("button"); start.id = "kadasta-start-worker"; start.setAttribute("label", config.sharedProfile ? "Start agent" : "Start worker"); start.disabled = true;
  start.addEventListener("command", () => active?.workerAction("start_worker").catch(error => active.fail(error)));
  const stop = document.createXULElement("button"); stop.id = "kadasta-stop-worker"; stop.setAttribute("label", config.sharedProfile ? "Stop agent" : "Stop worker"); stop.disabled = true;
  stop.addEventListener("command", () => active?.workerAction("stop_worker").catch(error => active.fail(error)));
  row.append(start, stop); panel.append(title, state, detail, row);
  document.getElementById("navigator-toolbox").after(panel);
  const toggle = document.createXULElement("toolbarbutton"); toggle.id = "kadasta-runtime-status"; toggle.className = "toolbarbutton-1"; toggle.setAttribute("label", "Kadasta tasks");
  applyButtonBranding(toggle);
  toggle.addEventListener("command", () => { panel.hidden = !panel.hidden; });
  document.getElementById("nav-bar").appendChild(toggle);
}

export async function attachRuntime(window, config) {
  if (isAgentWindow(window)) return;
  windows.add(window); window.addEventListener("unload", () => {
    windows.delete(window);
    if (config.sharedProfile && !windows.size && active && !active.stopped) {
      active.agentRequest = null;
      void (async () => {
        await active.sharedAgent?.cancel().catch(() => {});
      })().catch(() => {});
    }
  }, { once: true });
  for (const type of ["TabOpen", "TabClose"]) {
    window.gBrowser.tabContainer.addEventListener(type, () => active?.scheduleStatus());
  }
  let agentHost = null;
  if (config.role === "user") attachMonitor(window, config);
  else if (config.role === "worker" && config.headless) agentHost = attachAgentHost(window, config);
  else if (!config.headless) {
    const label = window.document.createXULElement("label"); label.setAttribute("value", "KADASTA WORKER LOGIN PROFILE — sign in here, then close this window before starting headless mode.");
    label.style.cssText = "padding:10px;background:#17202b;color:white;font-weight:bold;";
    window.document.getElementById("navigator-toolbox").after(label);
  }
  if (!active) {
    active = new RuntimeSession(config);
    active.agentHost = agentHost;
    if (config.sharedProfile && config.role === "user") {
      active.sharedAgent = new SharedAgentSession(() => [...windows].find(candidate => !candidate.closed), config,
        snapshot => { void active.sharedStatus(snapshot).catch(error => active.fail(error)); });
    }
    await active.initialize();
  }
  else if (active.config.sessionId !== config.sessionId) { throw new Error("Host session changed"); }
  else if (config.role === "worker" && config.headless) active.agentHost ??= agentHost;
  active.update();
}
