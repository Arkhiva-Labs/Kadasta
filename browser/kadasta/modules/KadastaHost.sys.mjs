import { Subprocess } from "resource://gre/modules/Subprocess.sys.mjs";
import { setTimeout, clearTimeout } from "resource://gre/modules/Timer.sys.mjs";
import { GeckoAdapter } from "resource://kadasta/GeckoAdapter.sys.mjs";
import { prepareDocumentBranding, applyWindowBranding, applyButtonBranding } from "resource://kadasta/Branding.sys.mjs";
import { PROTOCOL, BRIDGE_VERSION, encodeFrame, readFrame, id } from "resource://kadasta/Wire.sys.mjs";
import { isAgentWindow, isLiveAgentWindow } from "resource://kadasta/AgentOwnership.sys.mjs";

let session;
const windows = new Set();
function deadline(promise, ms, message) {
  let timer;
  return Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(message)), ms); })]).finally(() => clearTimeout(timer));
}

class HostSession {
  process;
  state = "starting";
  ready = false;
  stopped = false;
  #sendTail = Promise.resolve();
  #queuedWrites = 0;
  #reportTail = Promise.resolve();
  #report;
  #profile;
  #adapter;
  #boot;
  #manifest;
  #config;
  #requests = new Set();
  #pendingPings = new Set();
  #received = [];
  #stderrBytes = 0;
  #reportPath;

  async initialize() {
    this.#profile = Services.dirsvc.get("ProfD", Ci.nsIFile).path;
    const marker = PathUtils.join(this.#profile, "kadasta-profile.json");
    // Only our launcher-created profiles may start this privileged development bridge.
    this.#config = await IOUtils.readJSON(marker);
    if (this.#config.stage !== 0 || !["normal", "mismatch", "abrupt", "graceful"].includes(this.#config.scenario)) throw new Error("Invalid Stage 0 profile marker");
    id(this.#config.instanceId);
    this.#boot = Services.uuid.generateUUID().toString().replace(/[{}]/g, "");
    const installation = Services.dirsvc.get("GreD", Ci.nsIFile).path;
    this.#manifest = await IOUtils.readJSON(PathUtils.join(installation, "kadasta", "runtime.json"));
    if (Services.appinfo.version !== this.#manifest.runtimeVersion || Services.appinfo.appBuildID !== this.#manifest.buildId) throw new Error("Pinned Gecko runtime mismatch");
    this.#reportPath = PathUtils.join(this.#profile, "kadasta-stage0.json");
    this.#adapter = new GeckoAdapter(this.#manifest.sourceRevision);
    const command = PathUtils.join(installation, "kadasta", Services.appinfo.OS === "WINNT" ? "kadasta-core.exe" : "kadasta-core");
    this.#report = { stage: 0, instanceId: this.#config.instanceId, hostBootId: this.#boot, host: this.#adapter.describeHost(), scenario: this.#config.scenario, state: "starting", agentDispatchEnabled: false, received: [], stderrBytes: 0 };
    await this.report();
    this.process = await Subprocess.call({ command, arguments: ["--stdio"], stderr: "pipe", environment: { SystemRoot: Services.env.get("SystemRoot") }, environmentAppend: false });
    // Start independent pumps before the first write to avoid pipe deadlocks.
    this.pump().catch(error => this.fail(error));
    this.drainStderr().catch(() => {});
    this.process.wait().then(result => this.exited(result.exitCode)).catch(error => this.fail(error));
    await this.send({ type: "hello", protocol: this.#config.scenario === "mismatch" ? "kadasta.host/999" : PROTOCOL, bridgeVersion: BRIDGE_VERSION, hostBootId: this.#boot });
    setTimeout(() => { if (!this.ready && !this.stopped) this.fail(new Error("Handshake deadline exceeded")); }, 5000);
  }

  send(message) {
    if (this.#queuedWrites >= 16) return Promise.reject(new Error("Write queue limit"));
    this.#queuedWrites++;
    this.#sendTail = this.#sendTail.then(() => deadline(this.process.stdin.write(encodeFrame(message)), 3000, "Write deadline exceeded")).finally(() => this.#queuedWrites--);
    return this.#sendTail;
  }

  async pump() {
    while (!this.stopped) {
      const message = await readFrame(this.process.stdout);
      if (!message) return;
      this.#received.push(message.type);
      if (this.#received.length > 64) this.#received.shift();
      switch (message.type) {
        case "ready":
          if (this.ready || message.hostBootId !== this.#boot) throw new Error("Invalid ready state");
          this.ready = true; this.state = "connected"; this.#report.brokerPid = message.brokerPid;
          this.#report.protocol = message.protocol; this.#report.brokerVersion = message.brokerVersion;
          await this.ping(); break;
        case "host_request":
          if (!this.ready || this.#requests.has(message.id)) throw new Error("Unsolicited host request");
          this.#requests.add(message.id);
          await this.send({ type: "host_result", id: message.id, result: this.#adapter.dispatch(message.operation) });
          break;
        case "pong":
          if (!this.#pendingPings.delete(message.id)) throw new Error("Unsolicited pong");
          this.#report.pong = true; break;
        case "host_accepted":
          if (message.hostBootId !== this.#boot || message.id !== "host-description-1") throw new Error("Invalid host acknowledgment");
          this.#report.hostAccepted = true; break;
        case "pages_accepted":
          if (message.id !== "host-pages-1") throw new Error("Invalid page acknowledgment");
          this.#report.pagesAccepted = true; this.#report.pageCount = message.pageCount; break;
        case "error": this.state = message.code === "PROTOCOL_MISMATCH" ? "incompatible" : "failed"; this.#report.error = message.code; break;
        case "stopped": if (message.id !== "shutdown-1") throw new Error("Invalid shutdown acknowledgment"); this.#report.shutdownAcknowledged = true; break;
      }
      await this.report(); this.updateUI();
      if (this.#config.scenario === "graceful" && this.#report.pong && this.#report.hostAccepted && this.#report.pagesAccepted && !this.#report.shutdownRequested) {
        this.#report.shutdownRequested = true; await this.send({ type: "shutdown", id: "shutdown-1" });
      }
    }
  }

  async ping() {
    if (!this.ready || this.stopped || this.state !== "connected" || this.#pendingPings.size >= 8) return;
    const pingId = "ping-" + Services.uuid.generateUUID().toString().replace(/[{}]/g, "");
    this.#pendingPings.add(pingId);
    await this.send({ type: "ping", id: pingId });
  }

  async drainStderr() {
    while (true) {
      const bytes = await this.process.stderr.read();
      if (!bytes || !bytes.byteLength) return;
      this.#stderrBytes += bytes.byteLength;
      if (this.#stderrBytes > 64 * 1024) { await this.fail(new Error("Broker stderr limit")); return; }
      // Count/drain diagnostics; never forward raw output into privileged UI or report.
    }
  }

  report() {
    if (!this.#reportPath) return Promise.resolve();
    const snapshot = { ...this.#report, state: this.state, received: [...this.#received], stderrBytes: this.#stderrBytes, humanPageCount: this.#adapter.listPages().length, statusButtonCount: [...windows].filter(window => window.document.getElementById("kadasta-stage0-status")).length, agentDispatchEnabled: false };
    this.#reportTail = this.#reportTail.then(() => IOUtils.writeJSON(this.#reportPath, snapshot, { tmpPath: this.#reportPath + ".tmp" }));
    return this.#reportTail;
  }

  async exited(exitCode) {
    this.stopped = true; this.ready = false;
    if (!["incompatible", "failed"].includes(this.state)) this.state = this.#report?.shutdownAcknowledged ? "stopped" : "disconnected";
    if (this.#report) { this.#report.exitCode = exitCode; await this.report(); }
    this.updateUI();
  }

  async fail(error) {
    this.state = "failed"; this.ready = false;
    if (this.#report) { this.#report.error = String(error.message).slice(0, 256); await this.report().catch(() => {}); }
    this.updateUI();
    if (this.process && !this.stopped) this.process.kill();
  }

  updateUI() {
    for (const window of windows) {
      const button = window.document.getElementById("kadasta-stage0-status");
      button?.setAttribute("label", "Kadasta: " + this.state);
      button?.setAttribute("tooltiptext", "Stage 0 privileged bridge; agent dispatch disabled. Click to ping the Rust broker.");
    }
  }

  async shutdown() {
    if (!this.process || this.stopped) return;
    await this.process.stdin.close().catch(() => {});
    try { await deadline(this.process.wait(), 2000, "Shutdown deadline"); } catch { this.process.kill(); await this.process.wait(); }
    await Promise.allSettled([this.process.stdout.close(), this.process.stderr.close()]);
  }
}

function attach(window) {
  windows.add(window);
  const button = window.document.createXULElement("toolbarbutton");
  button.id = "kadasta-stage0-status";
  button.className = "toolbarbutton-1";
  applyButtonBranding(button);
  button.setAttribute("label", "Kadasta: starting");
  button.addEventListener("command", () => session?.ping().catch(error => session.fail(error)));
  window.document.getElementById("nav-bar")?.appendChild(button);
  window.addEventListener("unload", () => windows.delete(window), { once: true });
  session?.updateUI();
}

async function attachMode(window) {
  if (isAgentWindow(window)) {
    if (!isLiveAgentWindow(window) && !window.closed) window.close();
    return;
  }
  const profile = Services.dirsvc.get("ProfD", Ci.nsIFile).path;
  const config = await IOUtils.readJSON(PathUtils.join(profile, "kadasta-profile.json"));
  applyWindowBranding(window);
  if ((config.stage === 0 || config.role === "user") && Services.env.get("MOZ_HEADLESS") !== "1") {
    try {
      const { attachRooms } = ChromeUtils.importESModule("resource://kadasta/Rooms.sys.mjs");
      await attachRooms(window);
      const { attachChromeShell } = ChromeUtils.importESModule("resource://kadasta/ChromeShell.sys.mjs");
      attachChromeShell(window);
      const { attachPageContext } = ChromeUtils.importESModule("resource://kadasta/PageContext.sys.mjs");
      attachPageContext(window);
    } catch (error) { Cu.reportError("Kadasta Rooms initialization: " + error); }
  }
  if (config.stage === 1) {
    const { attachRuntime } = ChromeUtils.importESModule("resource://kadasta/RuntimeHost.sys.mjs");
    await attachRuntime(window, config);
    return;
  }
  attach(window);
  if (!session) { session = new HostSession(); await session.initialize(); }
}

export function start() {
  Services.obs.addObserver({ observe: prepareDocumentBranding }, "document-element-inserted");
  const observer = {
    observe(window, topic) {
      if (topic === "browser-delayed-startup-finished") {
        attachMode(window).catch(error => { if (session) session.fail(error); else Cu.reportError("Kadasta host initialization failed: " + error); });
      }
    },
  };
  Services.obs.addObserver(observer, "browser-delayed-startup-finished");
  const { AsyncShutdown } = ChromeUtils.importESModule("resource://gre/modules/AsyncShutdown.sys.mjs");
  AsyncShutdown.profileBeforeChange.addBlocker("Kadasta Stage 0 broker shutdown", () => session?.shutdown());
}
