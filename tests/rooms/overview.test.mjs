import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { RoomState, MAX_ROOMS } from "../../browser/kadasta/modules/RoomState.sys.mjs";

// Exercise the real controller with Gecko services replaced by local doubles.
const source = readFileSync(new URL("../../browser/kadasta/modules/Rooms.sys.mjs", import.meta.url), "utf8")
  .replace(/^import .*;$/gm, "").replace(/^export /gm, "");
function fixture(count, size) {
  const rooms = Array.from({length: count}, (_, i) => ({id: "r"+i, name: "Room "+i, lastTabId: "t"+(i+count)}));
  const tabs = Array.from({length: size}, (_, i) => ({
    "kadasta.roomId": rooms[i%count].id, "kadasta.tabId": "t"+i, hidden: i%count !== 0, pinned: false,
  }));
  let reads = 0;
  const SessionStore = {
    getCustomWindowValue: () => JSON.stringify({version: 1, activeRoomId: "r0", rooms}),
    getCustomTabValue(tab, key) { if (key === "kadasta.roomId") reads++; return tab[key]; },
  };
  const Controller = runInNewContext(source+"\nRoomsController", {
    RoomState, MAX_ROOMS, SessionStore, isAgentTab: tab => tab.agent,
  });
  const controller = new Controller({gBrowser: {tabs, selectedTab: tabs[0]}});
  return {controller, tabs, rooms, reads: () => reads};
}

for (const [count, size] of [[1, 20], [8, 80], [24, 240]]) {
  test(`overview reads room IDs once for ${count} rooms and ${size} tabs`, () => {
    const {controller, reads, tabs} = fixture(count, size);
    assert.equal(controller.activeRoomId, "r0");
    assert.equal(controller.activeRoomName, "Room 0");
    assert.equal(controller.roomCount, count);
    const rows = controller.previewTabs();
    assert.equal(reads(), size);
    for (const [i, row] of rows.entries()) {
      assert.equal(row.tabCount, size / count);
      assert.equal(row.tab, tabs[count+i]);
    }
    const snapshot = controller.snapshot();
    assert.equal(reads(), 2*size);
    assert.equal(snapshot.tabs.length, size);
    assert.equal(snapshot.tabs[0].selected, true);
    assert.equal(snapshot.rooms[0].tabCount, size/count);
  });
}

test("pinned, closing and agent tabs are excluded from previews; missing last tab falls back", () => {
  const {controller, tabs} = fixture(3, 6);
  tabs[3].closing = true;
  tabs[1].pinned = true;
  tabs[4].agent = true;
  const rows = controller.previewTabs();
  assert.equal(rows[0].tab, tabs[0]);
  assert.equal(rows[1].tab, null);
  assert.equal(rows[1].tabCount, 0);
  assert.equal(rows[2].tab, tabs[5]);
  const snapshot = controller.snapshot();
  assert.equal(snapshot.tabs.length, 4);
  assert.equal(snapshot.tabs[1].roomId, null);
  tabs[5]["kadasta.roomId"] = "r1";
  assert.equal(controller.previewTabs()[1].tab, tabs[5]);
});
