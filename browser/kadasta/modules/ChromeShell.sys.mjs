import { CHROME_SHELL_CSS } from "resource://kadasta/ChromeShellStyles.sys.mjs";
import { getRooms } from "resource://kadasta/Rooms.sys.mjs";

const shells = new WeakMap();
const XHTML = "http://www.w3.org/1999/xhtml";
export function getChromeShell(window) { return shells.get(window); }
export function attachChromeShell(window) {
  if (shells.has(window) || !getRooms(window)) return shells.get(window);
  const shell = new ChromeShell(window);
  shells.set(window, shell); shell.initialize();
  return shell;
}

class ChromeShell {
  #window; #document; #rooms; #grid; #overview; #button; #close;
  #focusBefore; #open = false; #generation = 0; #cache = new Map();
  #observer = null;
  #jobs = [];
  #running = 0;
  #previewFailures = new Map();
  #onRooms; #onKeys;
  #onPromptStart; #onPromptEnd; #promptOverview = false;
  constructor(window) { this.#window = window; this.#document = window.document; this.#rooms = getRooms(window); }

  initialize() {
    const document = this.#document;
    document.documentElement.setAttribute("kadasta-shell", "charcoal");
    const style = this.#element("style"); style.id = "kadasta-shell-style"; style.textContent = CHROME_SHELL_CSS;
    document.documentElement.appendChild(style);
    const toolbar = document.getElementById("TabsToolbar");
    const controls = toolbar.querySelector(".titlebar-buttonbox");
    this.#button = document.createXULElement("toolbarbutton");
    this.#button.id = "kadasta-room-overview-button";
    this.#button.className = "toolbarbutton-1";
    this.#button.setAttribute("skipintoolbarset", "true");
    this.#button.setAttribute("label", "Rooms overview");
    this.#button.setAttribute("aria-label", "Rooms overview");
    this.#button.setAttribute("aria-haspopup", "dialog");
    this.#button.setAttribute("aria-expanded", "false");
    this.#button.setAttribute("tabindex", "0");
    this.#button.setAttribute("tooltiptext", "Rooms overview (Ctrl+Shift+Space)");
    this.#button.addEventListener("command", () => this.toggleOverview());
    if (controls) controls.insertBefore(this.#button, controls.querySelector(".titlebar-min"));
    else toolbar.appendChild(this.#button);
    // Reuse the existing native Rooms menu as the centered overview selector.
    const selector = document.getElementById("kadasta-rooms");
    selector.setAttribute("tabindex", "0");
    toolbar.appendChild(selector);
    this.#overview = this.#element("div");
    this.#overview.id = "kadasta-overview"; this.#overview.hidden = true;
    this.#overview.setAttribute("role", "dialog"); this.#overview.setAttribute("aria-modal", "true");
    this.#overview.setAttribute("aria-label", "Rooms overview");
    this.#overview.setAttribute("aria-owns", "kadasta-rooms");
    this.#grid = this.#element("div"); this.#grid.id = "kadasta-overview-grid";
    this.#overview.appendChild(this.#grid);
    this.#close = this.#element("button");
    this.#close.id = "kadasta-overview-close"; this.#close.textContent = "‹  Kadasta";
    this.#close.setAttribute("aria-label", "Back to browser"); this.#close.title = "Back to browser (Escape)";
    this.#close.addEventListener("click", () => this.closeOverview()); this.#overview.appendChild(this.#close);
    document.documentElement.appendChild(this.#overview);
    this.#onRooms = () => { if (this.#open) this.#render(); };
    this.#onKeys = event => this.#key(event);
    this.#onPromptStart = () => { this.#promptOverview = this.#open; if (this.#open) this.closeOverview(); };
    this.#onPromptEnd = event => { const restore = this.#promptOverview && !event.detail.created; this.#promptOverview = false; if (restore) this.openOverview(); };
    this.#window.addEventListener("kadasta-rooms-changed", this.#onRooms);
    this.#window.addEventListener("keydown", this.#onKeys, true);
    this.#window.addEventListener("kadasta-room-prompt-opening", this.#onPromptStart);
    this.#window.addEventListener("kadasta-room-prompt-closed", this.#onPromptEnd);
    this.#window.addEventListener("unload", () => {
      this.#generation++; this.#clearPreviews();
      this.#window.removeEventListener("kadasta-rooms-changed", this.#onRooms);
      this.#window.removeEventListener("keydown", this.#onKeys, true);
      this.#window.removeEventListener("kadasta-room-prompt-opening", this.#onPromptStart);
      this.#window.removeEventListener("kadasta-room-prompt-closed", this.#onPromptEnd);
      this.#cache.clear(); shells.delete(this.#window);
    }, { once: true });
  }

  openOverview() {
    if (this.#open) return;
    this.#focusBefore = this.#document.activeElement;
    this.#open = true; this.#overview.hidden = false;
    this.#document.documentElement.setAttribute("kadasta-overview-open", "true");
    this.#button.setAttribute("checked", "true"); this.#button.setAttribute("aria-expanded", "true");
    this.#render();
    this.#grid.querySelector('[aria-current="true"]')?.focus();
  }

  closeOverview() {
    if (!this.#open) return;
    this.#open = false; this.#generation++; this.#overview.hidden = true;
    this.#clearPreviews();
    this.#document.documentElement.removeAttribute("kadasta-overview-open");
    this.#button.removeAttribute("checked"); this.#button.setAttribute("aria-expanded", "false");
    const selector = this.#document.getElementById("kadasta-rooms");
    selector.setAttribute("label", "Rooms: " + this.#rooms.activeRoomName);
    if (this.#focusBefore?.isConnected && this.#focusBefore.getBoundingClientRect().width > 0) this.#focusBefore.focus();
    else this.#window.gBrowser.selectedBrowser.focus();
  }
  toggleOverview() { if (this.#open) this.closeOverview(); else this.openOverview(); }
  snapshot() {
    return { overviewOpen: this.#open, roomCount: this.#rooms.roomCount,
      cardCount: this.#grid.querySelectorAll("[data-room-id]").length,
      width: this.#window.innerWidth, height: this.#window.innerHeight,
      previewCount: this.#grid.querySelectorAll("canvas").length,
      previewFailures: [...this.#previewFailures].map(([roomId, error]) => ({ roomId, error })),
      focus: this.#document.activeElement?.id || this.#document.activeElement?.localName || null };
  }

  #element(name) { return this.#document.createElementNS(XHTML, name); }
  #clearPreviews() {
    this.#observer?.disconnect();
    this.#observer = null;
    this.#jobs.length = 0;
    this.#grid.replaceChildren();
  }

  #drain() {
    while (this.#open && this.#running < 2 && this.#jobs.length) {
      const job = this.#jobs.shift();
      if (job.generation !== this.#generation || !job.page.isConnected || !job.visible) continue;
      job.started = true;
      this.#running++;
      void this.#capture(job.room, job.page, job.generation, job.key)
        .catch(() => this.#previewFailures.set(job.room.id, "Preview unavailable"))
        .finally(() => { this.#running--; this.#drain(); });
    }
  }

  #render() {
    this.#clearPreviews();
    const jobs = new WeakMap();
    if (this.#window.IntersectionObserver) {
      this.#observer = new this.#window.IntersectionObserver(entries => {
        for (const entry of entries) {
          const job = jobs.get(entry.target);
          if (!job || job.generation !== this.#generation) continue;
          job.visible = entry.isIntersecting;
          if (job.visible && !job.started && !this.#jobs.includes(job)) this.#jobs.push(job);
        }
        this.#drain();
      });
    }
    const generation = ++this.#generation;
    const rooms = this.#rooms.previewTabs();
    const selector = this.#document.getElementById("kadasta-rooms");
    selector.setAttribute("label", `${rooms.length} ${rooms.length === 1 ? "Room" : "Rooms"}`);
    selector.setAttribute("aria-label", `${rooms.length} Rooms; room menu`);
    this.#grid.replaceChildren();
    for (const room of rooms) {
      const card = this.#element("div"); card.className = "kd-room-card";
      const button = this.#element("button"); button.className = "kd-room-preview";
      button.dataset.roomId = room.id; button.setAttribute("aria-label", `Open ${room.name}, ${room.tabCount} tabs`);
      button.setAttribute("aria-current", String(room.id === this.#rooms.activeRoomId));
      button.addEventListener("click", () => { this.#rooms.switchRoom(room.id); this.closeOverview(); });
      const chrome = this.#element("div"); chrome.className = "kd-preview-chrome"; chrome.setAttribute("aria-hidden", "true");
      const tabs = this.#element("div"); tabs.className = "kd-preview-tabs";
      const title = this.#element("span"); title.className = "kd-preview-tab"; title.textContent = room.tab?.label || "New tab";
      const plus = this.#element("span"); plus.textContent = "+"; tabs.append(title, plus);
      const address = this.#element("div"); address.className = "kd-preview-address";
      address.textContent = this.#address(room.tab?.linkedBrowser?.currentURI?.spec);
      chrome.append(tabs, address);
      const page = this.#element("div"); page.className = "kd-preview-page";
      const browser = room.tab && !room.tab.hasAttribute("pending") ? room.tab.linkedBrowser : null;
      const key = browser?.browsingContext?.currentWindowGlobal?.innerWindowId;
      const cached = this.#cache.get(room.id);
      this.#cache.delete(room.id);
      const reuse = key && cached?.key === key && cached.uri === browser.currentURI?.spec &&
        Date.now() - cached.at < 3000;
      if (reuse) {
        page.appendChild(cached.canvas);
        this.#cache.set(room.id, cached);
      }
      else {
        const placeholder = this.#element("div"); placeholder.className = "kd-preview-placeholder";
        const heading = this.#element("strong"); heading.textContent = room.name;
        const detail = this.#element("span"); detail.textContent = room.tab?.label || "New tab";
        placeholder.append(heading, detail); page.appendChild(placeholder);
      }
      button.append(chrome, page); card.appendChild(button);
      const caption = this.#element("div"); caption.className = "kd-room-caption";
      const name = this.#element("span"); name.className = "kd-room-name"; name.textContent = room.name;
      const count = this.#element("span"); count.className = "kd-room-count"; count.textContent = `${room.tabCount} ${room.tabCount === 1 ? "tab" : "tabs"}`;
      caption.append(name, count); card.appendChild(caption); this.#grid.appendChild(card);
      if (browser && !reuse) {
        const job = { room, page, generation, key, visible: !this.#observer, started: false };
        jobs.set(card, job);
        if (this.#observer) this.#observer.observe(card);
        else this.#jobs.push(job);
      }
    }
    const add = this.#element("button"); add.id = "kadasta-overview-new";
    add.setAttribute("aria-label", "New room"); add.title = "New room";
    const plus = this.#element("span"); plus.textContent = "+"; plus.setAttribute("aria-hidden", "true"); add.appendChild(plus);
    add.addEventListener("click", () => this.#createForm(add));
    this.#grid.appendChild(add);
    this.#drain();
    const live = new Set(rooms.map(room => room.id));
    for (const id of this.#cache.keys()) if (!live.has(id)) this.#cache.delete(id);
  }

  #createForm(add) {
    const form = this.#element("form"); form.id = "kadasta-overview-new-form";
    const title = this.#element("h2"); title.textContent = "New room";
    const label = this.#element("label"); label.textContent = "Room name"; label.htmlFor = "kadasta-room-name";
    const input = this.#element("input"); input.id = "kadasta-room-name"; input.name = "roomName";
    input.type = "text"; input.maxLength = 48; input.autocomplete = "off";
    input.placeholder = "Research, work, or something new";
    const error = this.#element("p"); error.id = "kadasta-room-create-error"; error.setAttribute("role", "alert");
    input.setAttribute("aria-describedby", error.id);
    const actions = this.#element("div"); actions.className = "kd-room-create-actions";
    const cancel = this.#element("button"); cancel.id = "kadasta-room-create-cancel"; cancel.type = "button"; cancel.textContent = "Cancel";
    cancel.addEventListener("click", () => { this.#render(); this.#document.getElementById("kadasta-overview-new").focus(); });
    const submit = this.#element("button"); submit.id = "kadasta-room-create-submit"; submit.type = "submit"; submit.textContent = "Create room";
    actions.append(cancel, submit); form.append(title, label, input, error, actions);
    form.addEventListener("submit", event => {
      event.preventDefault();
      try { this.#rooms.createRoom(input.value); this.closeOverview(); }
      catch (failure) { error.textContent = failure.message; input.setAttribute("aria-invalid", "true"); input.focus(); }
    });
    add.replaceWith(form); input.focus();
  }

  async #capture(room, page, generation, key) {
    if (room.tab.closing || room.tab.hasAttribute("pending")) return;
    const uri = room.tab.linkedBrowser?.currentURI?.spec;
    const canvas = this.#element("canvas");
    const browser = room.tab.linkedBrowser;
    // Hidden tab panels report zero document dimensions to PageThumbs' actor.
    // Use the native viewport snapshot primitive with bounded viewport geometry;
    // this does not select, navigate, or wake a pending tab.
    const viewport = this.#window.gBrowser.selectedBrowser.getBoundingClientRect();
    const width = browser.clientWidth || viewport.width || this.#window.innerWidth;
    const height = browser.clientHeight || viewport.height || this.#window.innerHeight - 84;
    const scale = Math.min(480 / width, 320 / height, 1);
    let timer;
    let image;
    let abandoned = false;
    try {
      const capture = browser.drawSnapshot(0, 0, width, height, scale, "#303030", true);
      void capture.then(bitmap => { if (abandoned) bitmap?.close(); }, () => {});
      image = await Promise.race([
        capture,
        new Promise(resolve => { timer = this.#window.setTimeout(() => resolve(null), 2500); }),
      ]);
      if (!this.#open || generation !== this.#generation || !page.isConnected ||
          browser.currentURI?.spec !== uri || browser.browsingContext?.currentWindowGlobal?.innerWindowId !== key) return;
      if (!image) { this.#previewFailures.set(room.id, "Thumbnail deadline exceeded"); return; }

      canvas.width = image.width; canvas.height = image.height;
      canvas.getContext("2d").drawImage(image, 0, 0);
      canvas.setAttribute("aria-hidden", "true");
      page.replaceChildren(canvas);
      if (key) {
        this.#cache.set(room.id, { canvas, key, uri, at: Date.now() });
        while (this.#cache.size > 8) this.#cache.delete(this.#cache.keys().next().value);
      }
      this.#previewFailures.delete(room.id);
    } catch (error) { this.#previewFailures.set(room.id, String(error.message).slice(0, 240)); }
    finally { abandoned = true; this.#window.clearTimeout(timer); image?.close(); }
  }

  #address(value) {
    if (!value || value === "about:blank" || value === "about:newtab" || value === "about:home") return "Search or enter an address";
    try { const url = new URL(value); return url.protocol === "http:" || url.protocol === "https:" ? url.host + url.pathname : "Local page"; }
    catch { return "Local page"; }
  }
  #key(event) {
    if (event.ctrlKey && event.shiftKey && event.code === "Space") { event.preventDefault(); event.stopPropagation(); this.toggleOverview(); return; }
    if (!this.#open) return;
    if (event.key === "Escape" && this.#document.getElementById("kadasta-overview-new-form")) {
      event.preventDefault(); event.stopPropagation(); this.#render(); this.#document.getElementById("kadasta-overview-new").focus(); return;
    }
    if (event.key === "Escape" || ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "l")) {
      event.preventDefault(); event.stopPropagation(); this.closeOverview();
      if (event.key !== "Escape") this.#window.gURLBar.focus();
    } else if (event.key === "Tab") {
      const nodes = [...this.#grid.querySelectorAll("button,input"), this.#document.getElementById("kadasta-rooms"), this.#close];
      const index = nodes.indexOf(this.#document.activeElement);
      nodes[(index + (event.shiftKey ? -1 : 1) + nodes.length) % nodes.length]?.focus();
      event.preventDefault(); event.stopPropagation();
    }
  }
}
