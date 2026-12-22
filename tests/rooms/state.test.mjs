import assert from "node:assert/strict";
import test from "node:test";
import { RoomState, MAX_ROOMS } from "../../browser/kadasta/modules/RoomState.sys.mjs";

function state(serialized = "") { let id = 0; return new RoomState(serialized, () => `room-new-${++id}`); }

test("named rooms, active selection and last tab survive native metadata roundtrip", () => {
  const first = state();
  const research = first.create("  Research ✓  ");
  first.activate(research.id);
  research.lastTabId = "persistent-tab";
  first.rename(research.id, "Reading");
  const restored = state(first.serialize());
  assert.equal(restored.activeRoomId, research.id);
  assert.equal(restored.get(research.id).name, "Reading");
  assert.equal(restored.get(research.id).lastTabId, "persistent-tab");
  assert.equal(restored.recovered, false);
});

test("removing the active room chooses a survivor and the final room cannot be removed", () => {
  const rooms = state();
  const main = rooms.activeRoomId;
  const second = rooms.create("Work");
  rooms.activate(second.id);
  assert.equal(rooms.remove(second.id), main);
  assert.equal(rooms.activeRoomId, main);
  assert.throws(() => rooms.remove(main), /at least one/);
  assert.equal(rooms.rooms.length, 1);
});

test("invalid persisted metadata falls back safely and never supplies arbitrary room IDs", () => {
  for (const serialized of ['{', '{"version":2,"rooms":[]}', JSON.stringify({ version: 1, rooms: [{ id: "duplicate", name: "One" }, { id: "duplicate", name: "Two" }] })]) {
    const restored = state(serialized);
    assert.equal(restored.recovered, true);
    assert.equal(restored.rooms.length, 1);
    assert.equal(restored.rooms[0].name, "Main");
  }
});

test("room naming rejects ambiguity, control text and overflow without changing stored rooms", () => {
  const rooms = state();
  const initial = rooms.serialize();
  for (const name of ["", " main ", "line\nbreak", "x".repeat(49)]) assert.throws(() => rooms.create(name));
  assert.equal(rooms.serialize(), initial);
  for (let i = 1; i < MAX_ROOMS; i++) rooms.create(`Room ${i}`);
  assert.throws(() => rooms.create("Overflow"), /up to/);
  assert.equal(rooms.rooms.length, MAX_ROOMS);
});
