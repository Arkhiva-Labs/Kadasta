import test from 'node:test';
import assert from 'node:assert/strict';
import { parseStrict, encodeFrame, readFrame, validateBroker, MAX_FRAME_BYTES } from '../../browser/kadasta/modules/Wire.sys.mjs';

test('strict JSON detects duplicate decoded keys, nesting and non-finite values', () => {
  for (const input of ['{"id":1,"id":2}', '{"id":1,"\\u0069d":2}', '[1,]', '{"id":1}x', '1e999', '['.repeat(34)+'0'+']'.repeat(34)]) {
    assert.throws(() => parseStrict(input));
  }
  assert.deepEqual(parseStrict('{"id":"a\\\"b","list":[1,true,null]}'), { id: 'a"b', list: [1,true,null] });
});

test('broker validator refuses unknown operations and shape/identity confusion', () => {
  for (const value of [
    { type: 'host_request', id: 'request', operation: { op: 'eval', code: 'ignored' } },
    { type: 'pong', id: 'ping', trusted: true },
    { type: 'pages_accepted', id: 'pages', pageCount: 65 },
    { type: 'ready', protocol: 'kadasta.host/999', bridgeVersion: 1, brokerVersion: '0.1', brokerPid: 1, hostBootId: 'boot', capabilities: [] },
  ]) assert.throws(() => validateBroker(value));
  assert.equal(validateBroker({ type: 'host_request', id: 'request', operation: { op: 'list_pages' } }).id, 'request');
});

test('wire format is little endian UTF-8 and rejects malformed/oversized reads', async () => {
  const frame = encodeFrame({ type: 'pong', id: 'ping' });
  const chunks = [frame.slice(0, 2), frame.slice(2, 8), frame.slice(8), new ArrayBuffer(0)];
  const pipe = { read: async () => chunks.shift() };
  assert.deepEqual(await readFrame(pipe), { type: 'pong', id: 'ping' });
  assert.equal(new DataView(frame).getUint32(0, true), frame.byteLength - 4);
  assert.equal(await readFrame(pipe), null);
  const header = new ArrayBuffer(4); new DataView(header).setUint32(0, MAX_FRAME_BYTES + 1, true);
  await assert.rejects(readFrame({ read: async () => header }));
  const partial = [new ArrayBuffer(1), new ArrayBuffer(0)];
  await assert.rejects(readFrame({ read: async () => partial.shift() }));
});

test('coalesced frames preserve boundaries and partial payload EOF is an error', async () => {
  const one = new Uint8Array(encodeFrame({ type: 'pong', id: 'one' }));
  const two = new Uint8Array(encodeFrame({ type: 'pong', id: 'two' }));
  const combined = new Uint8Array(one.length + two.length); combined.set(one); combined.set(two, one.length);
  const chunks = [combined.buffer, new ArrayBuffer(0)];
  const pipe = { read: async () => chunks.shift() };
  assert.equal((await readFrame(pipe)).id, 'one');
  assert.equal((await readFrame(pipe)).id, 'two');
  assert.equal(await readFrame(pipe), null);
  const truncated = [one.buffer.slice(0, -1), new ArrayBuffer(0)];
  await assert.rejects(readFrame({ read: async () => truncated.shift() }));
});
