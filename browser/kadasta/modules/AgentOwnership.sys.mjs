import { SessionStore } from "resource:///modules/sessionstore/SessionStore.sys.mjs";

export const AGENT_WINDOW_KEY = "kadasta.agentWindow";
export const AGENT_TAB_KEY = "kadasta.agentOwned";
const ownedWindows = new WeakSet();
let observingClosedWindows = false;
let pruningClosedWindows = false;

export function forgetClosedAgentWindows() {
  if (pruningClosedWindows) return;
  pruningClosedWindows = true;
  try {
    const closed = SessionStore.getClosedWindowData();
    for (let index = closed.length - 1; index >= 0; index--) {
      if (closed[index].extData?.[AGENT_WINDOW_KEY] === "1") SessionStore.forgetClosedWindow(index);
    }
  } finally { pruningClosedWindows = false; }
}

export function markAgentWindow(window) {
  if (!observingClosedWindows) {
    Services.obs.addObserver(forgetClosedAgentWindows, "sessionstore-closed-objects-changed");
    observingClosedWindows = true;
  }
  window.__kadastaAgentWindow = true;
  ownedWindows.add(window);
  try { SessionStore.setCustomWindowValue(window, AGENT_WINDOW_KEY, "1"); } catch {}
  return window;
}

export function isAgentWindow(window) {
  try { return ownedWindows.has(window) || !!window?.__kadastaAgentWindow || SessionStore.getCustomWindowValue(window, AGENT_WINDOW_KEY) === "1"; } catch { return ownedWindows.has(window) || !!window?.__kadastaAgentWindow; }
}

export function isLiveAgentWindow(window) {
  return !!window && !window.closed && (ownedWindows.has(window) || !!window.__kadastaAgentWindow);
}

export function markAgentTab(tab) {
  tab.setAttribute(AGENT_TAB_KEY, "true");
  try { SessionStore.setCustomTabValue(tab, AGENT_TAB_KEY, "1"); } catch {}
  return tab;
}

export function isAgentTab(tab) {
  try { return !!tab && (tab.hasAttribute(AGENT_TAB_KEY) || SessionStore.getCustomTabValue(tab, AGENT_TAB_KEY) === "1"); } catch { return !!tab?.hasAttribute(AGENT_TAB_KEY); }
}
