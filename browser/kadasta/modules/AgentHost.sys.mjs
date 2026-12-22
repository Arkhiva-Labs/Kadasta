import { clip, normalizeSpace, sanitizeLink } from "resource://kadasta/AgentObservation.sys.mjs";
import { isAgentTab, isAgentWindow } from "resource://kadasta/AgentOwnership.sys.mjs";
const hosts = new WeakMap();
const MAX_BYTES = 48000;
let actorRegistered = false;

function registerActor() {
  if (actorRegistered) return;
  ChromeUtils.registerWindowActor("KadastaAgent", {
    parent: { esModuleURI: "resource://kadasta/KadastaAgentParent.sys.mjs" },
    child: { esModuleURI: "resource://kadasta/KadastaAgentChild.sys.mjs", events: { pagehide: { capture: true } } },
    allFrames: true,
    includeChrome: false,
    matches: ["http://*/*", "https://*/*"],
  });
  actorRegistered = true;
}

export function getAgentHost(window) { return hosts.get(window); }

export function attachAgentHost(window, config) {
  if (hosts.has(window)) return hosts.get(window);
  const isolated = config?.role === "worker" && config.headless;
  const shared = config?.role === "user" && config.sharedProfile && isAgentWindow(window);
  if (!isolated && !shared) return null;
  registerActor();
  const host = new AgentHost(window, config);
  hosts.set(window, host);
  return host;
}

class AgentHost {
  #window; #config; #ids = new WeakMap(); #reverse = new Map(); #prefix = Services.uuid.generateUUID().toString().replace(/[{}-]/g, "").slice(0, 16); #next = 0; #busy = false;
  #frameBooks = new WeakMap(); #nextFrame = 0;
  constructor(window, config) { this.#window = window; this.#config = config; }

  #pageId(browser) {
    let id = this.#ids.get(browser);
    if (!id) { id = `p-${this.#prefix}-${++this.#next}`; this.#ids.set(browser, id); this.#reverse.set(id, browser); }
    return id;
  }
  #browser(pageId) {
    if (pageId !== null && pageId !== undefined && typeof pageId !== "string") throw new Error("invalid_page_id");
    const browser = pageId ? this.#reverse.get(pageId) : this.#window.gBrowser.selectedBrowser;
    if (!browser) throw new Error(pageId ? "stale_page" : "page_not_available");
    if (pageId && ![...this.#window.gBrowser.browsers].includes(browser)) { this.#reverse.delete(pageId); throw new Error("stale_page"); }
    const tab = browser && this.#window.gBrowser.getTabForBrowser?.(browser);
    if (this.#config.sharedProfile && !isAgentTab(tab)) throw new Error("page_not_available");
    return browser;
  }
  #book(browser) {
    const top = browser.browsingContext.currentWindowGlobal;
    if (!top) throw new Error("page_not_ready");
    let book = this.#frameBooks.get(browser);
    if (!book || book.top !== top) {
      book = { top, ids: new WeakMap(), records: new Map() };
      this.#frameBooks.set(browser, book);
    }
    return book;
  }

  #contexts(browser) {
    const contexts = [];
    const stack = [{ context: browser.browsingContext, depth: 0, parent: null }];
    let truncated = false;
    while (stack.length && contexts.length < 32) {
      const item = stack.pop();
      contexts.push(item);
      const children = [...item.context.children];
      if (item.depth >= 8) { if (children.length) truncated = true; continue; }
      for (let index = children.length - 1; index >= 0; index--) {
        stack.push({ context: children[index], depth: item.depth + 1, parent: item.context });
      }
    }
    return { contexts, truncated: truncated || stack.length > 0 };
  }

  #frames(browser) {
    const book = this.#book(browser);
    const { contexts, truncated } = this.#contexts(browser);
    const frames = [];
    const live = new Set();
    const contextIds = new Map();
    for (const { context, parent } of contexts) {
      const global = context.currentWindowGlobal;
      if (!global) continue;
      let frameId = book.ids.get(global);
      if (!frameId) { frameId = `f-${this.#prefix}-${++this.#nextFrame}`; book.ids.set(global, frameId); }
      const uri = global.documentURI?.spec || (parent === null ? browser.documentURI?.spec : "") || "";
      book.records.set(frameId, { context, global, top: book.top });
      contextIds.set(context, frameId); live.add(frameId);
      frames.push({ frameId, parentFrameId: contextIds.get(parent) || null,
        url: sanitizeLink(uri), name: clip(context.name || "", 240), supported: /^https?:\/\//iu.test(uri) });
    }
    for (const frameId of book.records.keys()) if (!live.has(frameId)) book.records.delete(frameId);
    return { frames, framesTruncated: truncated };
  }

  #target(browser, frameId) {
    const book = this.#book(browser);
    if (frameId === null || frameId === undefined) {
      const info = this.#frames(browser).frames.find(frame => frame.parentFrameId === null);
      if (!info) throw new Error("page_not_ready");
      frameId = info.frameId;
    }
    const record = book.records.get(frameId);
    if (!record || record.top !== browser.browsingContext.currentWindowGlobal ||
        record.context.currentWindowGlobal !== record.global ||
        !this.#contexts(browser).contexts.some(item => item.context === record.context)) throw new Error("stale_frame");
    const uri = record.global.documentURI?.spec || "";
    if (!/^https?:\/\//iu.test(uri)) throw new Error("frame_not_supported");
    return { ...record, frameId };
  }

  async #query(browser, target, name, data, mutation) {
    const beforeURI = target.global.documentURI?.spec;
    let result;
    try { result = await target.global.getActor("KadastaAgent").sendQuery(name, data); }
    catch (error) {
      if (mutation) throw new Error("action_outcome_unknown");
      if (target.context.currentWindowGlobal !== target.global) throw new Error("stale_frame");
      throw error;
    }
    if (target.top !== browser.browsingContext.currentWindowGlobal ||
        target.context.currentWindowGlobal !== target.global) throw new Error(mutation ? "action_outcome_unknown" : "stale_frame");
    if (!mutation && target.global.documentURI?.spec !== beforeURI) throw new Error("page_changed");
    if (result?.error) throw new Error(String(result.error).toLowerCase());
    return result;
  }

  #bounded(output) {
    const size = () => new TextEncoder().encode(JSON.stringify(output)).byteLength;
    while (size() > MAX_BYTES && output.controls?.length) {
      output.controls.pop(); output.truncated = true; output.controlsTruncated = true;
    }
    for (const field of ["headings", "landmarks", "forms", "frames"]) {
      while (size() > MAX_BYTES && output[field]?.length > (field === "frames" ? 1 : 0)) {
        output[field].pop(); output.truncated = true;
        if (field === "frames") output.framesTruncated = true;
      }
    }
    if (size() > MAX_BYTES && output.text) { output.text = clip(output.text, 8000); output.truncated = true; }
    if (size() > MAX_BYTES) throw new Error("observation_too_large");
    return output;
  }

  pages() {
    const pages = [...this.#window.gBrowser.browsers].filter(browser => !this.#config.sharedProfile || isAgentTab(this.#window.gBrowser.getTabForBrowser?.(browser))).map(browser => ({ pageId: this.#pageId(browser), url: sanitizeLink(browser.currentURI.spec), selected: browser === this.#window.gBrowser.selectedBrowser }));
    while (new TextEncoder().encode(JSON.stringify(pages)).byteLength > MAX_BYTES) pages.pop();
    return pages;
  }

  async navigate(command) {
    const url = String(command.url || "");
    if (url.length > 8192 || !/^https?:\/\//iu.test(url) || /[\s\u0000-\u001f]/u.test(url)) throw new Error("invalid_url");
    let parsed;
    try { parsed = new URL(url); } catch { throw new Error("invalid_url"); }
    if (parsed.username || parsed.password) throw new Error("invalid_url");
    const browser = this.#browser(command.pageId);
    const uri = Services.io.newURI(parsed.href);
    const beforeGlobal = browser.browsingContext.currentWindowGlobal;
    const beforeURI = browser.currentURI.spec;
    const sameDocument = beforeURI.split("#")[0] === uri.spec.split("#")[0] && beforeURI !== uri.spec;
    await new Promise((resolve, reject) => {
      const deadline = Date.now() + 15000;
      const check = () => {
        if (this.#window.closed || !browser.isConnected) { reject(new Error("stale_page")); return; }
        if (Date.now() >= deadline) { browser.stop(); reject(new Error("navigation_timeout")); return; }
        if ((sameDocument || browser.browsingContext.currentWindowGlobal !== beforeGlobal) &&
            !browser.webProgress.isLoadingDocument) {
          const documentURI = browser.documentURI?.spec || browser.currentURI.spec;
          if (!/^https?:\/\//iu.test(browser.currentURI.spec) || !/^https?:\/\//iu.test(documentURI)) {
            reject(new Error("navigation_failed")); return;
          }
          resolve(); return;
        }
        this.#window.setTimeout(check, 30);
      };
      try { browser.loadURI(uri, { triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal() }); }
      catch { reject(new Error("navigation_failed")); return; }
      this.#window.setTimeout(check, 0);
    });
    return { pageId: this.#pageId(browser), url: sanitizeLink(browser.currentURI.spec) };
  }

  async observe(command) {
    const browser = this.#browser(command.pageId);
    const target = this.#target(browser, command.frameId);
    const result = await this.#query(browser, target, "Kadasta:Observe", undefined, false);
    const { documentURI: _documentURI, ...safeResult } = result;
    return this.#bounded({ ...safeResult, pageId: this.#pageId(browser), frameId: target.frameId,
      url: sanitizeLink(target.global.documentURI?.spec), ...this.#frames(browser) });
  }

  async action(command, name) {
    const browser = this.#browser(command.pageId);
    const target = this.#target(browser, command.frameId);
    const result = await this.#query(browser, target, name, { elementRef: command.elementRef, value: command.value,
      optionLabel: command.optionLabel, optionIndexes: command.optionIndexes, checked: command.checked }, true);
    return { ...result, pageId: this.#pageId(browser), frameId: target.frameId };
  }

  async find(command) {
    const browser = this.#browser(command.pageId);
    const target = this.#target(browser, command.frameId);
    const result = await this.#query(browser, target, "Kadasta:Find", { role: command.role, name: normalizeSpace(command.name), formName: command.formName ? normalizeSpace(command.formName) : undefined }, false);
    return this.#bounded({ ...result, pageId: this.#pageId(browser), frameId: target.frameId });
  }

  async execute(command) {
    if (this.#busy) throw new Error("agent_busy");
    this.#busy = true;
    try {
      if (command.op === "pages") return this.pages();
      if (command.op === "navigate") return await this.navigate(command);
      if (command.op === "observe") return await this.observe(command);
      if (command.op === "find") return await this.find(command);
      if (command.op === "click") return await this.action(command, "Kadasta:Click");
      if (command.op === "fill") return await this.action(command, "Kadasta:Fill");
      if (command.op === "select") return await this.action(command, "Kadasta:Select");
      if (command.op === "check") return await this.action(command, "Kadasta:Check");
      throw new Error("unsupported_agent_operation");
    } finally { this.#busy = false; }
  }
}
