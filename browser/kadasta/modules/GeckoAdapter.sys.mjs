// Fixed privileged product code. No page script, arbitrary eval or browser mutation API.
export class GeckoAdapter {
  #revision;
  #pageIds = new WeakMap();
  constructor(sourceRevision) { this.#revision = sourceRevision; }

  describeHost() {
    return {
      product: Services.appinfo.name,
      version: Services.appinfo.version,
      buildId: Services.appinfo.appBuildID,
      sourceRevision: this.#revision,
      os: Services.appinfo.OS,
      processId: Services.appinfo.processID,
    };
  }

  listPages() {
    const pages = [];
    for (const window of Services.wm.getEnumerator("navigator:browser")) {
      if (!window.gBrowser) continue;
      for (const browser of window.gBrowser.browsers) {
        if (!this.#pageIds.has(browser)) this.#pageIds.set(browser, Services.uuid.generateUUID().toString().replace(/[{}]/g, ""));
        pages.push({ pageId: this.#pageIds.get(browser), owner: "human", remote: browser.isRemoteBrowser });
      }
    }
    if (pages.length > 64) throw new Error("Page summary limit exceeded");
    return pages;
  }

  dispatch(operation) {
    switch (operation.op) {
      case "describe_host": return { kind: "host_info", host: this.describeHost() };
      case "list_pages": return { kind: "pages", pages: this.listPages() };
      default: throw new Error("Host operation denied");
    }
  }
}
