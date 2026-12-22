import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { encodeFrame, readFrame } from '../../browser/kadasta/modules/Wire.sys.mjs';

const wireURL = pathToFileURL(new URL('../../browser/kadasta/modules/Wire.sys.mjs', import.meta.url).pathname.replace(/^\/(?=[A-Z]:)/i, '')).href;
const source = (await fs.readFile(new URL('../../browser/kadasta/modules/RuntimeWire.sys.mjs', import.meta.url), 'utf8')).replace('resource://kadasta/Wire.sys.mjs', wireURL);
const {validateRuntime} = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));

test('runtime status advertises dispatch truthfully and rejects smuggled fields', () => {
  const task = {state:'ready',workerPid:12,headless:true,profileLabel:'Dedicated persistent worker profile',pageCount:1,agentDispatchEnabled:false};
  assert.equal(validateRuntime({type:'task_status',task}).task.state,'ready');
  assert.equal(validateRuntime({type:'task_status',task:{...task,agentDispatchEnabled:true}}).task.agentDispatchEnabled,true);
  for (const bad of [{...task,agentDispatchEnabled:'true'},{...task,cookie:'secret'},{...task,pageCount:65},{...task,state:'arbitrary'}]) {
    assert.throws(() => validateRuntime({type:'task_status',task:bad}));
  }
  const shared = {...task, sharedProfile:true, headless:false, profileLabel:'Shared browser profile'};
  assert.equal(validateRuntime({type:'task_status',task:shared}).task.sharedProfile,true);
  assert.throws(() => validateRuntime({type:'task_status',task:{...shared,profileLabel:'Dedicated persistent worker profile'}}));
});

test('shared workspace lifecycle actions are strict and generation-bearing', () => {
  for (const action of ['start_worker', 'stop_worker']) {
    assert.equal(validateRuntime({type:'shared_worker_action',action,generation:1}).action,action);
  }
  for (const bad of [
    {action:'eval',generation:1}, {action:'start_worker',generation:0},
    {action:'stop_worker',generation:1.5}, {action:'start_worker',generation:1,extra:true},
  ]) assert.throws(() => validateRuntime({type:'shared_worker_action',...bad}));
});

test('agent requests are strict, bounded, and deadline-bearing', () => {
  const valid = {type:'agent_request',requestId:'req-1',deadlineUnixMs:Date.now()+1000,command:{op:'observe',pageId:null}};
  assert.equal(validateRuntime(valid).command.op,'observe');
  assert.equal(validateRuntime({...valid,command:{op:'pages'}}).command.op,'pages');
  assert.equal(validateRuntime({...valid,command:{op:'fill',pageId:'page-1',elementRef:'e-1',value:'hello'}}).command.op,'fill');
  for (const bad of [
    {...valid,deadlineUnixMs:0},
    {...valid,extra:'secret'},
    {...valid,command:{op:'unknown',pageId:null}},
    {...valid,command:{op:'fill',pageId:null,elementRef:'e-1',value:'x',extra:true}},
  ]) assert.throws(() => validateRuntime(bad));
});

test('semantic commands preserve frame scope and reject ambiguous forms', () => {
  const base = {type:'agent_request',requestId:'req-2',deadlineUnixMs:Date.now()+1000};
  for (const command of [
    {op:'observe',pageId:'p-1',frameId:'f-1'},
    {op:'select',pageId:'p-1',frameId:'f-1',elementRef:'e-1',optionLabel:'Blue'},
    {op:'select',pageId:'p-1',elementRef:'e-1',optionIndexes:[]},
    {op:'check',pageId:'p-1',elementRef:'e-1',checked:true},
    {op:'find',frameId:'f-1',role:'textbox',name:'Email',formName:'Signup'},
  ]) assert.equal(validateRuntime({...base,command}).command.op, command.op);
  for (const command of [
    {op:'select',pageId:'p-1',elementRef:'e-1',optionLabel:'x',optionIndexes:[0]},
    {op:'check',pageId:'p-1',elementRef:'e-1',checked:'true'},
    {op:'find',role:'text box',name:'Email'},
    {op:'observe',pageId:'p-1',frameId:'bad id'},
  ]) assert.throws(() => validateRuntime({...base,command}));
});

test('runtime framing uses its own validator and refuses Stage 0 messages', async () => {
  let chunks = [encodeFrame({type:'ready',protocol:'kadasta.runtime/0',role:'worker',sessionId:'session-1'}),new ArrayBuffer(0)];
  const pipe = {read:async()=>chunks.shift()};
  assert.equal((await readFrame(pipe,validateRuntime)).role,'worker');
  assert.equal(await readFrame(pipe,validateRuntime),null);
  chunks = [encodeFrame({type:'pong',id:'ping'})];
  await assert.rejects(readFrame({read:async()=>chunks.shift()},validateRuntime));
});

test('on-demand lifecycle states keep the same closed authority boundary', () => {
  for (const state of ['standby','stopping','start_failed','stopped_by_user']) {
    const task = {state,workerPid:null,headless:true,profileLabel:'Dedicated persistent worker profile',pageCount:0,agentDispatchEnabled:false};
    assert.equal(validateRuntime({type:'task_status',task}).task.state,state);
    assert.throws(()=>validateRuntime({type:'task_status',task:{...task,command:'exec'}}));
  }
});
