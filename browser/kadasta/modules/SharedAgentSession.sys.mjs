import { BrowserWindowTracker } from "resource:///modules/BrowserWindowTracker.sys.mjs";
import { forgetClosedAgentWindows, markAgentTab, markAgentWindow } from "resource://kadasta/AgentOwnership.sys.mjs";
import { attachAgentHost } from "resource://kadasta/AgentHost.sys.mjs";
import { setTimeout } from "resource://gre/modules/Timer.sys.mjs";

function sleep(ms) { return new Promise(resolve => setTimeout(resolve, ms)); }

export class SharedAgentSession {
  #getHumanWindow;
  #config;
  #onState;
  #window = null;
  #host = null;
  #generation = 0;
  #state = "standby";
  #busy = null;
  #tabListener = null;
  #unloadListener = null;
  #closing = false;
  #restoreHumanFocus = false;
  #humanWindow = null;

  constructor(getHumanWindow, config, onState) {
    this.#getHumanWindow = getHumanWindow;
    this.#config = config;
    this.#onState = onState;
  }

  snapshot() {
    return { state: this.#state, generation: this.#generation, pageCount: this.#window?.gBrowser?.browsers?.length || 0 };
  }

  async action(action, generation = this.#generation) {
    if (!Number.isSafeInteger(generation) || generation < this.#generation) throw new Error("stale_generation");
    if (action === "start_worker") { this.#generation = generation; return this.#start(); }
    if (action === "stop_worker") { this.#generation = generation; return this.cancel(); }
    throw new Error("unsupported_workspace_action");
  }

  async #start() {
    if (this.#window && !this.#window.closed) return this.snapshot();
    this.#state = "starting"; this.#emit();
    const human = this.#getHumanWindow();
    if (!human || human.closed) throw new Error("human_window_unavailable");
    const args = Cc["@mozilla.org/supports-string;1"].createInstance(Ci.nsISupportsString);
    args.data = "about:blank";
    const hadFocus = Services.focus.activeWindow === human;
    this.#humanWindow = human; this.#restoreHumanFocus = hadFocus; this.#closing = false;
    const window = BrowserWindowTracker.openWindow({ openerWindow: human, args, private: false, features: "popup,toolbar=no,location=no,menubar=no,status=no,resizable=yes", all: false });
    markAgentWindow(window);
    this.#window = window;
    try {
      await new Promise((resolve, reject) => {
        let settled = false;
        const finish = (error) => { if (settled) return; settled = true; Services.obs.removeObserver(observer, "browser-delayed-startup-finished"); window.clearTimeout(timer); error ? reject(error) : resolve(); };
        const observer = subject => { if (subject === window) finish(); };
        const timer = window.setTimeout(() => finish(new Error("workspace_start_timeout")), 15000);
        Services.obs.addObserver(observer, "browser-delayed-startup-finished");
      });
    } catch (error) {
      this.#state = "start_failed"; this.#emit();
      this.#closing = true;
      if (!window.closed) window.close();
      this.#window = null;
      throw error;
    }
    this.#unloadListener = () => {
      if (this.#window !== window || this.#closing) return;
      this.#window = null; this.#host = null; this.#state = "stopped_by_user"; this.#emit();
    };
    window.addEventListener("unload", this.#unloadListener);
    for (const tab of window.gBrowser.tabs) markAgentTab(tab);
    markAgentWindow(window);
    this.#tabListener = event => { if (event.type === "TabOpen") markAgentTab(event.target); this.#emit(); };
    for (const type of ["TabOpen", "TabClose"]) window.gBrowser.tabContainer.addEventListener(type, this.#tabListener);
    this.#host = attachAgentHost(window, { ...this.#config, role: "user", sharedProfile: true, headless: false });
    if (hadFocus && !human.closed) human.focus();
    this.#state = "ready"; this.#emit();
    return this.snapshot();
  }

  async execute(command) {
    if (this.#state !== "ready" || !this.#host) throw new Error("worker_not_ready");
    if (this.#busy) throw new Error("agent_busy");
    const operation = this.#host.execute(command);
    this.#busy = operation;
    try { return await operation; } finally { if (this.#busy === operation) this.#busy = null; if (this.#restoreHumanFocus && !this.#humanWindow?.closed) this.#humanWindow.focus(); }
  }

  async cancel() {
    this.#busy = null;
    const window = this.#window;
    if (window && this.#unloadListener) window.removeEventListener("unload", this.#unloadListener);
    this.#unloadListener = null;
    if (window && this.#tabListener) for (const type of ["TabOpen", "TabClose"]) window.gBrowser.tabContainer.removeEventListener(type, this.#tabListener);
    this.#tabListener = null;
    this.#closing = true; this.#host = null;
    if (!window || window.closed) { forgetClosedAgentWindows(); this.#window = null; this.#state = "stopped_by_user"; this.#emit(); return this.snapshot(); }
    this.#state = "stopping"; this.#emit();
    for (const tab of [...window.gBrowser.tabs]) { try { window.gBrowser.removeTab(tab, { skipPermitUnload: true, skipSessionStore: true }); } catch {} }
    if (!window.closed) window.close();
    for (let i = 0; i < 100 && !window.closed; i++) await sleep(50);
    if (!window.closed) throw new Error("workspace_close_timeout");
    // SessionStore can otherwise promote recently closed popups into the next
    // restored session. Forget only marked agent windows, including pending flushes.
    await sleep(0);
    forgetClosedAgentWindows();
    this.#window = null; this.#state = "stopped_by_user";
    this.#emit();
    return this.snapshot();
  }

  #emit() { this.#onState?.(this.snapshot()); }
}
