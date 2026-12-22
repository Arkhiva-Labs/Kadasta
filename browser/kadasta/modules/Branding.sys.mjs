// Kadasta product artwork and native window/taskbar identity.
export const BRAND_ICON = "resource://kadasta-brand/kadasta-32.png";

export function applyProductPreferences() {
  const defaults = Services.prefs.getDefaultBranch("");
  Services.scriptloader.loadSubScript("resource://kadasta-brand/kadasta-product.js", {
    pref(name, value) {
      if (typeof value === "boolean") defaults.setBoolPref(name, value);
      else if (typeof value === "number") defaults.setIntPref(name, value);
      else defaults.setStringPref(name, value);
      // This product does not provide Mozilla account/VPN/Relay or sponsored feeds.
      if (name.startsWith("identity.fxaccounts.") || name === "signon.firefoxRelay.feature" ||
          name.startsWith("datareporting.") || name === "toolkit.telemetry.enabled" ||
          name === "termsofuse.bypassNotification" ||
          name === "browser.preferences.moreFromMozilla" || name === "browser.vpn_promo.enabled" ||
          name === "extensions.htmlaboutaddons.recommendations.enabled" || name === "browser.discovery.enabled" ||
          name === "extensions.getAddons.discovery.api_url" ||
          name === "browser.topsites.useRemoteSetting" || name === "browser.newtabpage.activity-stream.default.sites" ||
          name.startsWith("browser.newtabpage.activity-stream.asrouter.providers.") ||
          /activity-stream\.(showSponsored|unifiedAds|discoverystream|feeds\.section\.topstories)/.test(name)) {
        Services.prefs.lockPref(name);
      }
    },
  });
}

export function prepareDocumentBranding(document) {
  if (document.documentURI !== "chrome://browser/content/browser.xhtml") return;
  // AppWindow reads this during chrome load, before delayed-startup observers.
  const marker = Services.dirsvc.get("ProfD", Ci.nsIFile);
  marker.append("kadasta-profile.json");
  if (marker.exists()) document.documentElement.setAttribute("icon", "kadasta");
}

export function applyWindowBranding(window) {
  window.document.documentElement.setAttribute("icon", "kadasta");
  if (Services.appinfo.OS === "WINNT") {
    try {
      const taskbar = Cc["@mozilla.org/windows-taskbar;1"].getService(Ci.nsIWinTaskbar);
      if (taskbar.available) taskbar.setGroupIdForWindow(window, "Kadasta.Local");
    } catch (error) {
      Cu.reportError("Kadasta taskbar grouping: " + error);
    }
  }
}

export function applyButtonBranding(button) {
  button.setAttribute("image", BRAND_ICON);
  button.style.listStyleImage = `url("${BRAND_ICON}")`;
}
