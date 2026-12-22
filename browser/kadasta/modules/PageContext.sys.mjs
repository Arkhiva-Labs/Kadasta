import { getRooms } from "resource://kadasta/Rooms.sys.mjs";
import { clip, OBSERVATION_LIMITS, sanitizeLink } from "resource://kadasta/AgentObservation.sys.mjs";

const controllers = new WeakMap();
let registered = false;
const CONTEXT_FILE = "kadasta-agent-context.json";
const XHTML = "http://www.w3.org/1999/xhtml";

export function getPageContext(window) { return controllers.get(window); }
export function attachPageContext(window) {
  if (controllers.has(window) || !getRooms(window)) return controllers.get(window);
  if (!registered) {
    ChromeUtils.registerWindowActor("KadastaObserve", {
      parent: { esModuleURI: "resource://kadasta/KadastaObserveParent.sys.mjs" },
      child: { esModuleURI: "resource://kadasta/KadastaObserveChild.sys.mjs" },
      matches: ["http://*/*", "https://*/*"], allFrames: false, includeChrome: false,
    });
    registered = true;
  }
  const controller = new PageContext(window);
  controllers.set(window, controller); controller.initialize();
  return controller;
}

class PageContext {
  #window; #button; #feedback; #running = null; #timer; #hideTimer;
  #status = "idle"; #progress; #selection;
  constructor(window) { this.#window = window; }
  initialize() {
    const document = this.#window.document;
    this.#button = document.createXULElement("toolbarbutton");
    this.#button.id = "kadasta-share-page"; this.#button.className = "toolbarbutton-1";
    this.#button.setAttribute("label", "Copy page for agent");
    this.#button.setAttribute("aria-label", "Copy page for agent");
    this.#button.setAttribute("tooltiptext", "Copy page text and control labels for your agent. Form values are excluded.");
    this.#button.setAttribute("image", 'data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="%23b8d5c9" stroke-width="1.7"%3E%3Crect x="8" y="3" width="12" height="15" rx="2"/%3E%3Cpath d="M16 21H6a2 2 0 0 1-2-2V8M11 7h6M11 11h6M11 15h3"/%3E%3C/svg%3E');
    this.#button.addEventListener("command", () => { void this.sharePage(); });
    document.getElementById("nav-bar").appendChild(this.#button);
    this.#feedback = document.createElementNS(XHTML, "div");
    this.#feedback.id = "kadasta-agent-feedback";
    this.#feedback.setAttribute("role", "status"); this.#feedback.setAttribute("aria-live", "polite"); this.#feedback.hidden = true;
    this.#feedback.style.cssText = "position:fixed;right:22px;bottom:22px;z-index:110000;padding:12px 17px;max-width:390px;border:1px solid #608375;border-radius:10px;background:#25342d;color:#e5eee9;font:13px 'Segoe UI',sans-serif;box-shadow:0 6px 24px #0005;";
    document.documentElement.appendChild(this.#feedback);
    this.#selection = () => this.#update();
    this.#window.gBrowser.tabContainer.addEventListener("TabSelect", this.#selection);
    this.#progress = { onLocationChange: () => this.#update() };
    this.#window.gBrowser.addProgressListener(this.#progress);
    this.#window.addEventListener("unload", () => {
      this.#window.clearTimeout(this.#timer); this.#window.clearTimeout(this.#hideTimer);
      this.#window.gBrowser.tabContainer.removeEventListener("TabSelect", this.#selection);
      this.#window.gBrowser.removeProgressListener(this.#progress);
      controllers.delete(this.#window);
    }, { once: true });
    this.#update();
  }

  snapshot() { return { status: this.#status, sharing: !!this.#running, eligible: this.#eligible() }; }
  sharePage() {
    if (this.#running) return this.#running;
    this.#running = this.#capture().catch(error => {
      this.#status = "failed";
      this.#notice(error.message === "PAGE_CHANGED" ? "Page changed. Copy its context again." : "Could not prepare page context. Try again after the page finishes loading.");
      return null;
    }).finally(() => { this.#running = null; this.#update(); });
    this.#update();
    return this.#running;
  }

  #eligible() { return /^https?:\/\//.test(this.#window.gBrowser.selectedBrowser?.currentURI?.spec ?? ""); }
  #update() { this.#button.disabled = !!this.#running || !this.#eligible(); }
  #notice(text) {
    this.#feedback.textContent = text; this.#feedback.hidden = false;
    this.#window.clearTimeout(this.#hideTimer);
    this.#hideTimer = this.#window.setTimeout(() => { this.#feedback.hidden = true; }, 5000);
  }

  async #capture() {
    if (!this.#eligible()) throw new Error("UNSUPPORTED_PAGE");
    const browser = this.#window.gBrowser.selectedBrowser;
    const uri = browser.currentURI.spec;
    const global = browser.browsingContext.currentWindowGlobal;
    if (!global) throw new Error("PAGE_NOT_READY");
    const rooms = getRooms(this.#window).snapshot();
    const room = rooms.rooms.find(item => item.id === rooms.activeRoomId);
    this.#status = "preparing"; this.#notice("Preparing page context…");
    const observation = await Promise.race([
      global.getActor("KadastaObserve").sendQuery("Kadasta:ObservePage", { deadlineMs: 500 }),
      new Promise((_, reject) => { this.#timer = this.#window.setTimeout(() => reject(new Error("OBSERVATION_TIMEOUT")), 2500); }),
    ]).finally(() => this.#window.clearTimeout(this.#timer));
    if (this.#window.closed || this.#window.gBrowser.selectedBrowser !== browser ||
        browser.browsingContext.currentWindowGlobal !== global || browser.currentURI.spec !== uri ||
        getRooms(this.#window).snapshot().activeRoomId !== room.id) throw new Error("PAGE_CHANGED");
    if (!observation || observation.error || observation.documentURI !== uri ||
        typeof observation.text !== "string" || typeof observation.title !== "string" ||
        !Array.isArray(observation.controls) || typeof observation.truncated !== "boolean" ||
        !Number.isSafeInteger(observation.omittedFrames) || observation.omittedFrames < 0) throw new Error("INVALID_OBSERVATION");
    const url = sanitizeLink(uri);
    if (!url) throw new Error("UNSUPPORTED_PAGE");
    const controls = observation.controls.slice(0, OBSERVATION_LIMITS.controls).map(control => {
      if (!control || typeof control.role !== "string" || typeof control.label !== "string" || typeof control.disabled !== "boolean") throw new Error("INVALID_CONTROL");
      const item = { role: clip(control.role, 32), label: clip(control.label, OBSERVATION_LIMITS.controlLabel), disabled: control.disabled };
      if (typeof control.inputType === "string") item.inputType = clip(control.inputType, 32);
      if (typeof control.url === "string") { const safe = sanitizeLink(control.url); if (safe) item.url = safe; }
      return item;
    });
    const capturedAtUnixMs = Date.now();
    const context = {
      version: 1, kind: "kadasta.page-context", capturedAt: new Date(capturedAtUnixMs).toISOString(), capturedAtUnixMs,
      room: { id: room.id, name: room.name },
      page: { url, title: clip(observation.title, OBSERVATION_LIMITS.title), text: clip(observation.text, OBSERVATION_LIMITS.text), controls,
        omittedFrames: observation.omittedFrames, truncated: observation.truncated || observation.text.length > OBSERVATION_LIMITS.text || observation.controls.length > OBSERVATION_LIMITS.controls },
      scope: { topLevelOnly: true, formValuesIncluded: false, readOnly: true },
    };
    const serialized = JSON.stringify(context, null, 2);
    if (new TextEncoder().encode(serialized).byteLength > 128 * 1024) throw new Error("CONTEXT_TOO_LARGE");
    const file = PathUtils.join(Services.dirsvc.get("ProfD", Ci.nsIFile).path, CONTEXT_FILE);
    await IOUtils.writeJSON(file, context, { tmpPath: file + ".tmp", flush: true });
    Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(serialized);
    this.#status = "copied";
    this.#notice("Copied page context. Paste it into your agent chat.");
    return context;
  }
}
