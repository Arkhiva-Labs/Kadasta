import { SessionStore } from "resource:///modules/sessionstore/SessionStore.sys.mjs";
import { PrivateBrowsingUtils } from "resource://gre/modules/PrivateBrowsingUtils.sys.mjs";
import { RoomState, MAX_ROOMS } from "resource://kadasta/RoomState.sys.mjs";
import { isAgentTab, isAgentWindow } from "resource://kadasta/AgentOwnership.sys.mjs";

const WINDOW_KEY = "kadasta.rooms";
const ROOM_KEY = "kadasta.roomId";
const TAB_KEY = "kadasta.tabId";
const HIDDEN_KEY = "kadasta.roomHidden";
const controllers = new WeakMap();
const uuid = () => Services.uuid.generateUUID().toString().replace(/[{}]/g, "");

export function getRooms(window) { return controllers.get(window); }

export async function attachRooms(window) {
  if (controllers.has(window) || isAgentWindow(window) || !window.gBrowser || window.closed || PrivateBrowsingUtils.isWindowPrivate(window)) return controllers.get(window);
  // Do not overwrite saved metadata while Firefox is still restoring it.
  await SessionStore.promiseInitialized;
  await SessionStore.promiseAllWindowsRestored;
  if (window.closed || controllers.has(window)) return controllers.get(window);
  const controller = new RoomsController(window);
  controllers.set(window, controller);
  controller.initialize();
  return controller;
}

class RoomsController {
  #window;
  #browser;
  #state;
  #button;
  #popup;
  #updating = false;
  #timer = null;
  #saved = null;
  #listeners = [];
  #sleep = new Map();
  #sleepTimer = null;

  // One opt-in per document. Never infer that an arbitrary page is safe to discard.
  allowSleep(tab) {
    if (this.#sleep.delete(tab)) return;
    const browser = tab.linkedBrowser;
    const id = browser?.browsingContext?.currentWindowGlobal?.innerWindowId;
    if (!id || !this.#canSleep(tab, true)) throw new Error("This tab cannot be unloaded.");
    this.#sleep.set(tab, { id, uri: browser.currentURI.spec, since: null });
    this.#scheduleSleep();
  }

  #canSleep(tab, selecting = false) {
    if (!tab || tab.closing || tab.pinned || isAgentTab(tab) ||
        (!selecting && (tab === this.#browser.selectedTab || tab.multiselected)) ||
        ["pending", "busy", "soundplaying", "muted", "sharing", "pictureinpicture", "activemedia-blocked",
         "attention", "undiscardable"].some(name => tab.hasAttribute(name))) return false;
    const browser = tab.linkedBrowser;
    return !!browser?.isRemoteBrowser && !browser.audioMuted && !browser.webProgress?.isLoadingDocument &&
      /^https?:/i.test(browser.currentURI?.spec) && typeof this.#browser.discardBrowser === "function";
  }

  #scheduleSleep() {
    const now = Date.now();
    this.#window.clearTimeout(this.#sleepTimer);
    let next = Infinity;
    for (const [tab, item] of this.#sleep) {
      if (tab.closing || !tab.isConnected || tab.hasAttribute("pending") ||
          tab.linkedBrowser?.browsingContext?.currentWindowGlobal?.innerWindowId !== item.id ||
          tab.linkedBrowser?.currentURI?.spec !== item.uri) {
        this.#sleep.delete(tab);
        continue;
      }
      if (tab === this.#browser.selectedTab) { item.since = null; continue; }
      item.since ??= now;
      const remaining = item.since + 15 * 60_000 - now;
      if (remaining > 0) { next = Math.min(next, remaining); continue; }
      this.#sleep.delete(tab);
      if (this.#canSleep(tab)) {
        try { this.#browser.discardBrowser(tab); } catch (error) { Cu.reportError(error); }
      }
    }
    this.#sleepTimer = Number.isFinite(next) ? this.#window.setTimeout(() => this.#scheduleSleep(), next) : null;
  }

  constructor(window) {
    this.#window = window;
    this.#browser = window.gBrowser;
    this.#state = new RoomState(SessionStore.getCustomWindowValue(window, WINDOW_KEY), () => "room-" + uuid());
  }

  initialize() {
    const document = this.#window.document;
    // Gecko ignores hidden tabs when deciding whether the last visible tab
    // closes the window. A Room must not close other Rooms' hidden pages.
    // This controller runs only in human windows, excluding agent workspaces.
    Services.prefs.setBoolPref("browser.tabs.closeWindowWithLastTab", false);
    this.#button = document.createXULElement("toolbarbutton");
    this.#button.id = "kadasta-rooms";
    this.#button.className = "toolbarbutton-1";
    this.#button.setAttribute("type", "menu");
    this.#button.setAttribute("tooltiptext", "Switch Rooms. Pinned and sharing tabs stay visible across Rooms.");
    const style = document.createElementNS("http://www.w3.org/1999/xhtml", "style");
    style.id = "kadasta-rooms-style";
    style.textContent = "#kadasta-rooms { max-width: 220px; } #kadasta-rooms > .toolbarbutton-icon { display: none; } #kadasta-rooms > .toolbarbutton-text { display: inline !important; margin-inline: 4px; }";
    document.documentElement.appendChild(style);
    this.#popup = document.createXULElement("menupopup");
    this.#popup.id = "kadasta-rooms-popup";
    this.#popup.addEventListener("popupshowing", event => { if (event.target === this.#popup) this.#renderMenu(); });
    this.#button.appendChild(this.#popup);
    document.getElementById("nav-bar").appendChild(this.#button);
    for (const type of ["TabOpen", "TabClose", "TabSelect", "TabPinned", "TabUnpinned", "SSTabRestored", "SSTabRestoring"]) {
      const listener = event => this.#onTabEvent(event);
      this.#browser.tabContainer.addEventListener(type, listener);
      this.#listeners.push([type, listener]);
    }
    this.#window.addEventListener("unload", () => {
      this.#window.clearTimeout(this.#sleepTimer); this.#sleep.clear();
      this.#window.clearTimeout(this.#timer);
      for (const [type, listener] of this.#listeners) this.#browser.tabContainer.removeEventListener(type, listener);
      controllers.delete(this.#window);
    }, { once: true });
    this.#synchronize(true);
  }

  get activeRoomId() { return this.#state.activeRoomId; }
  get activeRoomName() { return this.#state.get(this.activeRoomId).name; }
  get roomCount() { return this.#state.rooms.length; }

  // Only retain metadata for this read. SessionStore remains authoritative.
  #roomRows(tabs, withPreview = false, tabDetails = null) {
    const rows = this.#state.rooms.map(({ id, name }) => ({ id, name, tabCount: 0 }));
    const byId = new Map(rows.map((row, i) => [row.id, { row, last: this.#state.rooms[i].lastTabId, found: false }]));
    if (withPreview) for (const row of rows) row.tab = null;
    for (const tab of tabs) {
      const roomId = tab.pinned ? null : this.#roomId(tab);
      if (tabDetails) tabDetails.push({ roomId, hidden: tab.hidden, selected: tab === this.#browser.selectedTab,
        pinned: tab.pinned, url: tab.linkedBrowser?.currentURI?.spec ?? "about:blank" });
      const entry = byId.get(roomId);
      if (!entry) continue;
      entry.row.tabCount++;
      if (withPreview && !entry.found) {
        entry.row.tab ??= tab;
        if (this.#tabId(tab) === entry.last) {
          entry.row.tab = tab;
          entry.found = true;
        }
      }
    }
    return rows;
  }

  snapshot() {
    const tabs = [];
    const rooms = this.#roomRows(this.#tabs(), false, tabs);
    return { activeRoomId: this.activeRoomId, rooms, tabs };
  }

  createRoom(name) {
    const room = this.#state.create(name);
    this.switchRoom(room.id);
    return { id: room.id, name: room.name };
  }

  previewTabs() {
    return this.#roomRows(this.#tabs(), true);
  }

  renameRoom(id, name) { this.#state.rename(id, name); this.save(); this.#refreshOpenMenu(); }

  switchRoom(id) {
    this.#rememberSelected();
    this.#state.activate(id);
    this.#synchronize(true);
  }

  moveTab(tab, id) {
    this.#state.get(id);
    if (!this.#tabs().includes(tab) || tab.pinned) throw new Error("Choose an unpinned tab in this window.");
    this.#assign(tab, id);
    this.#synchronize();
  }

  deleteRoom(id) {
    // Removal never closes pages or destroys their history/storage.
    const fallback = this.#state.remove(id);
    for (const tab of this.#tabs()) if (!tab.pinned && this.#roomId(tab) === id) this.#assign(tab, fallback);
    this.#synchronize(true);
  }

  save() {
    this.#rememberSelected();
    const serialized = this.#state.serialize();
    if (serialized !== this.#saved) {
      SessionStore.setCustomWindowValue(this.#window, WINDOW_KEY, serialized);
      this.#saved = serialized;
    }
    this.#button.setAttribute("label", "Rooms: " + this.#state.get(this.#state.activeRoomId).name);
    this.#button.setAttribute("aria-label", "Rooms: " + this.#state.get(this.#state.activeRoomId).name);
    this.#window.dispatchEvent(new this.#window.CustomEvent("kadasta-rooms-changed"));
  }

  #tabs() { return [...this.#browser.tabs].filter(tab => !tab.closing && !isAgentTab(tab)); }
  #roomId(tab) { return SessionStore.getCustomTabValue(tab, ROOM_KEY); }
  #assign(tab, roomId, current = this.#roomId(tab)) {
    if (current !== roomId) SessionStore.setCustomTabValue(tab, ROOM_KEY, roomId);
    if (tab.getAttribute("kadasta-room-id") !== roomId) tab.setAttribute("kadasta-room-id", roomId);
    this.#tabId(tab);
  }
  #tabId(tab) {
    let id = SessionStore.getCustomTabValue(tab, TAB_KEY);
    if (!id) { id = uuid(); SessionStore.setCustomTabValue(tab, TAB_KEY, id); }
    return id;
  }
  #rememberSelected() {
    const tab = this.#browser.selectedTab;
    if (tab && !tab.pinned && !tab.closing && this.#roomId(tab) === this.#state.activeRoomId) this.#state.get(this.#state.activeRoomId).lastTabId = this.#tabId(tab);
  }
  #extensionHidden(tab) { return !!SessionStore.getCustomTabValue(tab, "hiddenBy"); }
  #show(tab) {
    if (SessionStore.getCustomTabValue(tab, HIDDEN_KEY) && !this.#extensionHidden(tab)) {
      this.#browser.showTab(tab);
      SessionStore.deleteCustomTabValue(tab, HIDDEN_KEY);
    }
  }

  #synchronize(selectRoomTab = false) {
    if (this.#updating || this.#window.closed) return;
    this.#updating = true;
    try {
      const roomId = this.#state.activeRoomId;
      const ids = new Set(this.#state.rooms.map(room => room.id));
      const tabs = this.#tabs();
      for (const tab of tabs) {
        if (tab.pinned) {
          SessionStore.deleteCustomTabValue(tab, ROOM_KEY);
          SessionStore.deleteCustomTabValue(tab, HIDDEN_KEY);
          tab.removeAttribute("kadasta-room-id");
        } else {
          const current = this.#roomId(tab);
          this.#assign(tab, ids.has(current) ? current : roomId, current);
        }
      }
      let target = tabs.filter(tab => !tab.pinned && this.#roomId(tab) === roomId && !this.#extensionHidden(tab));
      if (!target.length) {
        const tab = this.#browser.addTab("about:blank", { triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal(), skipAnimation: true });
        this.#assign(tab, roomId); target = [tab];
      }
      for (const tab of target) this.#show(tab);
      // Gecko refuses to hide the selected tab: select the destination first.
      if (selectRoomTab || (!this.#browser.selectedTab?.pinned && !target.includes(this.#browser.selectedTab))) {
        const last = this.#state.get(roomId).lastTabId;
        this.#browser.selectedTab = target.find(tab => this.#tabId(tab) === last) ?? target[0];
      }
      for (const tab of this.#tabs()) {
        if (tab.pinned || this.#roomId(tab) === roomId || tab.hidden) continue;
        this.#browser.hideTab(tab);
        if (tab.hidden) SessionStore.setCustomTabValue(tab, HIDDEN_KEY, "1");
        // Pinned/sharing tabs intentionally remain visible; Rooms are not identities.
      }
      this.save(); this.#refreshOpenMenu();
    } finally { this.#updating = false; }
    if (this.#sleep.size) this.#scheduleSleep();
  }

  #onTabEvent(event) {
    if (event.type === "TabClose") this.#sleep.delete(event.target);
    if (event.type === "TabSelect" && this.#sleep.has(event.target)) this.#sleep.get(event.target).since = null;
    if (this.#updating) return;
    if (event.type === "TabSelect") {
      const tab = event.target;
      const roomId = tab.pinned ? null : this.#roomId(tab);
      if (roomId && roomId !== this.#state.activeRoomId && this.#state.rooms.some(room => room.id === roomId)) { this.switchRoom(roomId); return; }
    }
    if (event.type === "TabOpen" && !isAgentTab(event.target) && !this.#roomId(event.target)) this.#assign(event.target, this.#state.activeRoomId);
    if (event.type === "TabUnpinned") this.#assign(event.target, this.#state.activeRoomId);
    if (this.#timer !== null) return;
    this.#timer = this.#window.setTimeout(() => { this.#timer = null; this.#synchronize(); }, 0);
  }

  #item(label, id, action) {
    const item = this.#window.document.createXULElement("menuitem");
    item.id = id; item.setAttribute("label", label);
    item.addEventListener("command", () => this.#command(action));
    return item;
  }
  #command(action) {
    try { action(); }
    catch (error) { Services.prompt.alert(this.#window, "Rooms", error.message); }
  }
  #prompt(rename = false) {
    const current = this.#state.get(this.#state.activeRoomId);
    const value = { value: rename ? current.name : "" };
    let changed = false;
    this.#window.dispatchEvent(new this.#window.CustomEvent("kadasta-room-prompt-opening"));
    try {
      if (!Services.prompt.prompt(this.#window, rename ? "Rename room" : "New room", "Room name", value, null, {})) return;
      try {
        const result = rename ? this.renameRoom(current.id, value.value) : this.createRoom(value.value);
        changed = true;
        return result;
      } catch (error) { Services.prompt.alert(this.#window, "Rooms", error.message); }
    } finally {
      this.#window.dispatchEvent(new this.#window.CustomEvent("kadasta-room-prompt-closed", { detail: { created: changed && !rename } }));
    }
  }
  #refreshOpenMenu() {
    // popupshowing always builds fresh items for a closed menu.
    if (this.#popup?.state === "open" || this.#popup?.state === "showing") this.#renderMenu();
  }

  #renderMenu() {
    if (!this.#popup) return;
    const document = this.#window.document;
    this.#popup.replaceChildren();
    for (const room of this.#roomRows(this.#tabs())) {
      const item = this.#item(`${room.name} (${room.tabCount})`, "kadasta-room-" + room.id, () => this.switchRoom(room.id));
      item.setAttribute("type", "radio"); item.setAttribute("name", "kadasta-rooms");
      item.setAttribute("checked", String(room.id === this.#state.activeRoomId));
      this.#popup.appendChild(item);
    }
    this.#popup.appendChild(document.createXULElement("menuseparator"));
    const create = this.#item("New room…", "kadasta-room-create", () => this.#prompt());
    create.disabled = this.#state.rooms.length >= MAX_ROOMS;
    this.#popup.appendChild(create);
    this.#popup.appendChild(this.#item("Rename room…", "kadasta-room-rename", () => this.#prompt(true)));
    const move = document.createXULElement("menu");
    move.id = "kadasta-room-move"; move.setAttribute("label", "Move current tab to");
    move.disabled = this.#state.rooms.length < 2 || !!this.#browser.selectedTab?.pinned;
    const destinations = document.createXULElement("menupopup");
    for (const room of this.#state.rooms) if (room.id !== this.#state.activeRoomId) destinations.appendChild(this.#item(room.name, "kadasta-room-move-" + room.id, () => this.moveTab(this.#browser.selectedTab, room.id)));
    move.appendChild(destinations); this.#popup.appendChild(move);
    this.#popup.appendChild(document.createXULElement("menuseparator"));
    const selected = this.#browser.selectedTab;
    const enrolled = this.#sleep.has(selected);
    const sleep = this.#item(enrolled ? "Keep this tab loaded" : "Unload this tab after 15 min in background…",
      "kadasta-room-sleep", () => {
        if (selected !== this.#browser.selectedTab) return;
        if (this.#sleep.has(selected) || Services.prompt.confirm(this.#window, "Unload this tab once?",
          "Only for idle reading pages. Unsaved forms, uploads and other live state may be lost. Continue?")) {
          if (selected === this.#browser.selectedTab) this.allowSleep(selected);
        }
      });
    sleep.disabled = !enrolled && !this.#canSleep(selected, true);
    this.#popup.appendChild(sleep);
    const remove = this.#item("Remove room (keep tabs)", "kadasta-room-delete", () => this.deleteRoom(this.#state.activeRoomId));
    remove.disabled = this.#state.rooms.length === 1;
    this.#popup.appendChild(remove);
  }
}
