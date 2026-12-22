import assert from 'node:assert/strict';
import test from 'node:test';
import { NativeBridge } from '../../tooling/ego-compat/native-bridge.mjs';

class FakeClient {
  requests = [];
  handlers = new Map();
  eventHandler;
  nextContext = 1;
  nextTarget = 1;
  nextSession = 1;

  onEvent(handler) {
    this.eventHandler = handler;
    return () => { this.eventHandler = undefined; };
  }

  request(method, params = {}, sessionId) {
    this.requests.push({ method, params, sessionId });
    const handler = this.handlers.get(method);
    if (handler) return handler(params, sessionId, this);
    if (method === 'Target.createBrowserContext') return Promise.resolve({ browserContextId: `ctx-${this.nextContext++}` });
    if (method === 'Target.createTarget') return Promise.resolve({ targetId: `target-${this.nextTarget++}` });
    if (method === 'Target.attachToTarget') return Promise.resolve({ sessionId: `session-${this.nextSession++}` });
    if (method === 'Target.getTargets') return Promise.resolve({ targetInfos: [] });
    if (method === 'Target.getTargetInfo') return Promise.resolve({ targetInfo: { targetId: params.targetId } });
    if (method === 'Browser.getVersion') return Promise.resolve({ currentVersion: 'native-bridge-prototype/0.1.0', updateAvailable: false });
    if (method === 'Page.getFrameTree') return Promise.resolve({ frameTree: { frame: { id: 'frame-1' } } });
    if (method === 'Accessibility.getFullAXTree') return Promise.resolve({ nodes: [{ nodeId: 'root', role: { value: 'RootWebArea' }, childIds: [] }] });
    return Promise.resolve({});
  }

  emit(message) { this.eventHandler?.(message); }
}

async function makeBridge() {
  const client = new FakeClient();
  const bridge = new NativeBridge(client);
  return { bridge, client };
}

async function createSpace(bridge, name) {
  const task = await bridge.createTaskSpace(name);
  bridge.useTaskSpace(task.id);
  return task;
}

test('missing task is reported by task-scoped APIs and raw CDP', async () => {
  const { bridge, client } = await makeBridge();
  assert.deepEqual(await bridge.listTabs(), { error: 'Task space not selected', error_code: 'EGO_TASK_SPACE_NOT_SELECTED' });
  await assert.rejects(() => bridge.snapshot(), error => error.error_code === 'EGO_TASK_SPACE_NOT_SELECTED');
  bridge.onSendCDPMessageError = (message, code) => { bridge._seenError = { message, code }; };
  bridge.sendCDPMessage(JSON.stringify({ id: 1, method: 'Browser.getVersion' }));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(bridge._seenError.code, 'EGO_TASK_SPACE_NOT_SELECTED');
  assert.equal(client.requests.filter(r => r.method === 'Browser.getVersion').length, 0);
});

test('handoff rejects tab, snapshot, and raw CDP operations', async () => {
  const { bridge, client } = await makeBridge();
  const task = await createSpace(bridge, 'handoff');
  await bridge.handOffTaskSpace();
  assert.equal((await bridge.listTabs()).error_code, 'EGO_TASK_SPACE_USER_IN_CONTROL');
  assert.equal((await bridge.createTab('https://example.test')).error_code, 'EGO_TASK_SPACE_USER_IN_CONTROL');
  await assert.rejects(() => bridge.snapshot(), error => error.error_code === 'EGO_TASK_SPACE_USER_IN_CONTROL');
  const errors = [];
  bridge.onSendCDPMessageError = (message, code) => errors.push({ message, code });
  bridge.sendCDPMessage(JSON.stringify({ id: 2, method: 'Browser.getVersion' }));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(errors[0].code, 'EGO_TASK_SPACE_USER_IN_CONTROL');
  assert.equal(client.requests.filter(r => r.method === 'Browser.getVersion').length, 0);
  assert.equal(task.id, 1);
});

test('target and session references from another task are rejected before forwarding', async () => {
  const { bridge, client } = await makeBridge();
  const first = await createSpace(bridge, 'first');
  const firstTarget = first && client.requests.find(r => r.method === 'Target.createTarget').params;
  const targetId = `target-1`;
  const second = await bridge.createTaskSpace('second');
  bridge.useTaskSpace(second.id);
  const before = client.requests.length;
  const errors = [];
  bridge.onSendCDPMessageError = (message, code) => errors.push({ message, code });
  bridge.sendCDPMessage(JSON.stringify({ id: 3, method: 'Target.closeTarget', params: { targetId } }));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(errors.length, 1);
  assert.equal(client.requests.length, before + 1); // Target.getTargets ownership lookup only
  assert.equal(client.requests.at(-1).method, 'Target.getTargets');
  assert.equal(client.requests.some(r => r.method === 'Target.closeTarget'), false);

  // A session known to the first task must not be usable after selecting second.
  bridge.sendCDPMessage(JSON.stringify({ id: 4, method: 'Runtime.evaluate', sessionId: 'session-first' }));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(errors.length, 2);
  assert.equal(client.requests.some(r => r.method === 'Runtime.evaluate'), false);
  void firstTarget;
});

test('completed task cannot be taken over until explicitly claimed', async () => {
  const { bridge } = await makeBridge();
  const task = await createSpace(bridge, 'completed');
  await bridge.completeTaskSpace();
  assert.equal((await bridge.takeOverTaskSpace()).error_code, 'EGO_TASK_SPACE_INACTIVE');
  const claimed = await bridge.claimTaskSpace(task.id);
  assert.equal(claimed.ownership, 'agent');
  bridge.useTaskSpace(claimed.id);
  assert.equal((await bridge.takeOverTaskSpace()).includes('taken over'), true);
});

test('control changed during async target lookup prevents forwarding', async () => {
  const { bridge, client } = await makeBridge();
  await createSpace(bridge, 'race');
  let release;
  client.handlers.set('Target.getTargets', () => new Promise(resolve => { release = resolve; }));
  const errors = [];
  bridge.onSendCDPMessageError = (message, code) => errors.push({ message, code });
  bridge.sendCDPMessage(JSON.stringify({ id: 5, method: 'Target.getTargetInfo', params: { targetId: 'target-1' } }));
  await new Promise(resolve => setImmediate(resolve));
  await bridge.handOffTaskSpace();
  release({ targetInfos: [{ type: 'page', targetId: 'target-1', browserContextId: 'ctx-1' }] });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(errors[0].code, 'EGO_TASK_SPACE_USER_IN_CONTROL');
  assert.equal(client.requests.some(r => r.method === 'Target.getTargetInfo'), false);
});

test('CDP callback delivery is asynchronous', async () => {
  const { bridge, client } = await makeBridge();
  await createSpace(bridge, 'callbacks');
  const messages = [];
  bridge.onCDPMessage = message => messages.push(JSON.parse(message));
  bridge.sendCDPMessage(JSON.stringify({ id: 6, method: 'Browser.getVersion' }));
  assert.equal(messages.length, 0);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(messages, [{ id: 6, result: { currentVersion: 'native-bridge-prototype/0.1.0', updateAvailable: false } }]);
  client.emit({ sessionId: 'unknown', method: 'Runtime.consoleAPICalled', params: {} });
  await new Promise(queueMicrotask);
  assert.equal(messages.length, 1);
});

test('unknown target, unknown session, and Browser.close are blocked before forwarding', async () => {
  const { bridge, client } = await makeBridge();
  await createSpace(bridge, 'unknowns');
  const errors = [];
  bridge.onSendCDPMessageError = (message, code) => errors.push({ message, code });
  bridge.sendCDPMessage(JSON.stringify({ id: 7, method: 'Target.activateTarget', params: { targetId: 'does-not-exist' } }));
  bridge.sendCDPMessage(JSON.stringify({ id: 8, method: 'Runtime.evaluate', sessionId: 'does-not-exist' }));
  bridge.sendCDPMessage(JSON.stringify({ id: 9, method: 'Browser.setDownloadBehavior', params: { browserContextId: 'ctx-foreign' } }));
  bridge.sendCDPMessage(JSON.stringify({ id: 10, method: 'Browser.close' }));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(errors.length, 4);
  assert.equal(client.requests.some(r => ['Target.activateTarget', 'Runtime.evaluate', 'Browser.setDownloadBehavior', 'Browser.close'].includes(r.method)), false);
});
