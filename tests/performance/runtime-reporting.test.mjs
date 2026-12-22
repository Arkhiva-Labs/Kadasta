import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

async function fixture() {
  const writes = [];
  const context = vm.createContext({
    Services: { uuid: { generateUUID: () => "{owned-test-boot}" }, appinfo: { processID: 123, fissionAutostart: true },
      prefs: { getBoolPref: (_name, fallback) => fallback, getIntPref: (_name, fallback) => fallback } },
    PathUtils: { join: (...parts) => parts.join("/") },
    IOUtils: { writeJSON: async (_path, value) => { writes.push(JSON.parse(JSON.stringify(value))); } },
  });
  const exports = {
    Subprocess: {}, applyButtonBranding() {}, setInterval, clearInterval, setTimeout, clearTimeout,
    encodeFrame() {}, readFrame() {}, id() {}, RUNTIME_PROTOCOL: "kadasta.runtime/0", validateRuntime() {}, attachAgentHost() { return null; }, SharedAgentSession: class {}, isAgentWindow() { return false; },
  };
  const dependencies = new vm.SyntheticModule(Object.keys(exports), function () {
    for (const [key, value] of Object.entries(exports)) this.setExport(key, value);
  }, { context });
  // Expose private objects to this test only, without a product API change.
  const source = await readFile(new URL("../../browser/kadasta/modules/RuntimeHost.sys.mjs", import.meta.url), "utf8");
  const module = new vm.SourceTextModule(source + "\nexport { RuntimeSession, windows };", { context });
  await module.link(() => dependencies);
  await module.evaluate();
  const session = new module.namespace.RuntimeSession({ profile: "owned-profile", role: "user", sessionId: "owned-test", headless: false });
  const browser = { browsers: [{}] };
  module.namespace.windows.add({ gBrowser: browser, document: { getElementById: () => null } });
  return { session, writes, browser, windows: module.namespace.windows };
}

test("idle heartbeats leave identical report snapshots unwritten", async () => {
  const { session, writes } = await fixture();
  session.connected = true;
  session.send = async () => {};
  await session.status();
  await session.status();
  await session.status();
  assert.equal(writes.length, 1);
  session.connected = false;
  await session.report();
  assert.equal(writes.length, 2);
  assert.equal(writes.at(-1).connected, false);
});

test("shared command deadlines close only the agent workspace", async () => {
  const { session } = await fixture();
  const messages = [];
  let cancelled = 0;
  session.config.sharedProfile = true;
  session.connected = true;
  session.send = async message => messages.push(message);
  session.sharedAgent = {
    snapshot: () => ({state:"ready",generation:1,pageCount:1}),
    execute: () => new Promise(() => {}),
    cancel: async () => { cancelled++; },
  };
  await session.handleAgentRequest({requestId:"deadline",deadlineUnixMs:Date.now()+5,command:{op:"observe"}});
  assert.equal(cancelled, 1);
  assert.equal(messages.at(-1).error, "deadline_exceeded");
  assert.equal(session.connected, true);
  assert.equal(session.stopped, false);
});

test("a late shared result cannot replace a reused request ID after stop", async () => {
  const { session } = await fixture();
  const messages = [], completions = [];
  let generation = 1;
  session.config.sharedProfile = true;
  session.connected = true;
  session.send = async message => messages.push(message);
  session.sharedAgent = {
    snapshot: () => ({state:"ready",generation,pageCount:1}),
    action: async (_action, next) => { generation = next; },
    execute: () => new Promise(resolve => completions.push(resolve)),
  };
  const request = {requestId:"reused",deadlineUnixMs:Date.now()+2000,command:{op:"pages"}};
  const first = session.handleAgentRequest(request);
  await session.handleSharedWorkerAction({action:"stop_worker",generation:2});
  const second = session.handleAgentRequest(request);
  completions[0]({old:true});
  await first;
  assert.equal(messages.length, 0);
  completions[1]({current:true});
  await second;
  assert.equal(messages.length, 1);
  assert.equal(messages[0].result.current, true);
});

test("a failed workspace close never acknowledges a completed stop", async () => {
  const { session } = await fixture();
  const messages = [];
  session.config.sharedProfile = true;
  session.connected = true;
  session.send = async message => messages.push(message);
  session.sharedAgent = {
    snapshot: () => ({state:"stopping",generation:2,pageCount:1}),
    action: async () => { throw new Error("workspace_close_timeout"); },
  };
  await session.handleSharedWorkerAction({action:"stop_worker",generation:2});
  assert.equal(messages[0].state, "stopping");
  assert.equal(session.stopped, false);
});

test("tab changes coalesce and push page counts without waiting for heartbeat", async () => {
  const { session, browser } = await fixture();
  const messages = [];
  session.connected = true;
  session.send = async (message) => messages.push(message);
  browser.browsers.push({});
  session.scheduleStatus();
  session.scheduleStatus();
  await new Promise(resolve => setTimeout(resolve, 20));
  assert.equal(messages.length, 1);
  assert.equal(messages[0].pageCount, 2);
});

test("queued state changes retain order and persist the final snapshot", async () => {
  const { session, writes } = await fixture();
  session.connected = true;
  const ready = session.report();
  session.connected = false;
  const stopped = session.report();
  await Promise.all([ready, stopped]);
  assert.deepEqual(writes.map(snapshot => snapshot.connected), [true, false]);
});

test("worker controls start inactive workers and reject duplicate or arbitrary actions", async () => {
  const { session, windows } = await fixture();
  const buttons = { "kadasta-start-worker": {}, "kadasta-stop-worker": {} };
  [...windows][0].document.getElementById = id => buttons[id] || null;
  const sent = [];
  session.send = async message => sent.push(message);
  session.connected = true;
  session.task = { state: "standby" };
  session.update();
  assert.equal(buttons["kadasta-start-worker"].disabled, false);
  assert.equal(buttons["kadasta-stop-worker"].disabled, true);
  await session.workerAction("exec");
  await session.workerAction("start_worker");
  await session.workerAction("start_worker");
  assert.deepEqual(sent.map(message => message.action), ["start_worker"]);
  clearTimeout(session.actionTimer);
  session.pendingAction = null;
  session.task.state = "stopping";
  session.update();
  assert.equal(buttons["kadasta-start-worker"].disabled, true);
  assert.equal(buttons["kadasta-stop-worker"].disabled, true);
});
