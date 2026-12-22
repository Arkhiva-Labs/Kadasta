// Independent implementation of the documented globalThis.ego boundary.
// No installed Ego code, profiles, credentials, or browser binaries are loaded.
const PAGE_DOMAINS = new Set(['Page', 'Runtime', 'DOM', 'Accessibility', 'Input', 'Network', 'Emulation', 'CSS', 'Log']);
const BROWSER_METHODS = new Set(['Browser.getVersion', 'Browser.setDownloadBehavior']);
const TARGET_METHODS = new Set(['Target.getTargets', 'Target.getTargetInfo', 'Target.attachToTarget', 'Target.detachFromTarget', 'Target.activateTarget', 'Target.closeTarget', 'Target.createTarget', 'Target.setAutoAttach']);
const INTERACTIVE = new Set(['button', 'link', 'textbox', 'searchbox', 'checkbox', 'radio', 'combobox', 'listbox', 'option', 'slider', 'spinbutton', 'menuitem', 'tab', 'switch']);

export class BoundaryError extends Error {
  constructor(message, code = 'EGO_OPERATION_FAILED') { super(message); this.error_code = code; }
}

function invalid(message) { return Object.assign(new TypeError(message), { error_code: 'EGO_INVALID_ARGUMENT' }); }
function resultError(error) { return { error: error.message, error_code: error.error_code ?? 'EGO_OPERATION_FAILED' }; }

export class NativeBridge {
  #client;
  #spaces = new Map();
  #sessions = new Map();
  #nextId = 1;
  #selected;
  #unsubscribe;

  constructor(client) {
    this.#client = client;
    this.onCDPMessage = undefined;
    this.onSendCDPMessageError = undefined;
    this.#unsubscribe = client.onEvent(message => this.#event(message));
    for (const name of ['useTaskSpace', 'listProfiles', 'getBrowserVersion', 'listTaskSpaces', 'createTaskSpace', 'claimTaskSpace', 'listTabs', 'createTab', 'closeTaskSpace', 'completeTaskSpace', 'handOffTaskSpace', 'takeOverTaskSpace', 'snapshot', 'setAgentTaskState', 'animationHighlightMouseToPosition', 'sendCDPMessage']) this[name] = this[name].bind(this);
  }

  useTaskSpace(...args) {
    if (args.length !== 1 || !Number.isSafeInteger(args[0])) throw invalid('useTaskSpace requires one integer ID');
    this.#selected = args[0];
    return args[0];
  }

  async listProfiles(...args) {
    if (args.length) throw invalid('listProfiles accepts no arguments');
    return { profiles: [{ id: 'adapter-local', name: 'Isolated prototype', isDefault: true }] };
  }

  async getBrowserVersion() { return { currentVersion: 'native-bridge-prototype/0.1.0', updateAvailable: false }; }

  async listTaskSpaces(...args) {
    if (args.length) throw invalid('listTaskSpaces accepts no arguments');
    return { taskSpaces: [...this.#spaces.values()].map(space => this.#descriptor(space)) };
  }

  async createTaskSpace(...args) {
    const [name, profileId] = args;
    if (args.length < 1 || args.length > 2 || typeof name !== 'string' || !name.trim() || (profileId !== undefined && typeof profileId !== 'string')) throw invalid('createTaskSpace requires a nonempty name and optional profile ID');
    if (profileId && !['default', 'adapter-local'].includes(profileId)) return resultError(new BoundaryError('Profile not found', 'EGO_PROFILE_NOT_FOUND'));
    const { browserContextId } = await this.#client.request('Target.createBrowserContext', { disposeOnDetach: true });
    try {
      const { targetId } = await this.#client.request('Target.createTarget', { url: 'about:blank', browserContextId });
      const space = { id: this.#nextId++, name, browserContextId, targetIds: new Set([targetId]), activeTargetId: targetId, ownership: 'agent', control: 'agent', epoch: 0, taskState: '' };
      this.#spaces.set(space.id, space);
      return this.#descriptor(space);
    } catch (error) { await this.#client.request('Target.disposeBrowserContext', { browserContextId }).catch(() => {}); throw error; }
  }

  async claimTaskSpace(...args) {
    const [id, name] = args;
    if (args.length < 1 || args.length > 2 || !Number.isSafeInteger(id) || (name !== undefined && typeof name !== 'string')) throw invalid('claimTaskSpace requires an integer ID and optional name');
    const space = this.#spaces.get(id);
    if (!space) return resultError(new BoundaryError(`Task space not found: ${id}`, 'EGO_TASK_SPACE_NOT_FOUND'));
    if (name !== undefined) space.name = name;
    space.ownership = 'agent'; space.control = 'agent'; space.epoch++;
    return this.#descriptor(space);
  }

  async listTabs(...args) {
    if (args.length) throw invalid('listTabs accepts no arguments');
    try {
      const space = this.#space();
      const targets = await this.#targets(space);
      this.#check(space);
      return { tabs: targets.map((target, index) => ({ index, targetId: target.targetId, title: target.title, url: target.url, active: target.targetId === space.activeTargetId })) };
    } catch (error) { return resultError(error); }
  }

  async createTab(...args) {
    if (args.length !== 1 || typeof args[0] !== 'string') throw invalid('createTab requires a URL string');
    try {
      const space = this.#space();
      const { targetId } = await this.#client.request('Target.createTarget', { url: args[0], browserContextId: space.browserContextId });
      space.targetIds.add(targetId); space.activeTargetId = targetId;
      return { targetId };
    } catch (error) { return resultError(error); }
  }

  async closeTaskSpace(...args) {
    if (args.length) throw invalid('closeTaskSpace accepts no arguments');
    try {
      const space = this.#space();
      space.epoch++;
      await this.#client.request('Target.disposeBrowserContext', { browserContextId: space.browserContextId });
      this.#spaces.delete(space.id);
      for (const [id, entry] of this.#sessions) if (entry.spaceId === space.id) this.#sessions.delete(id);
      return `${space.id} task space closed.`;
    } catch (error) { return resultError(error); }
  }

  async completeTaskSpace(...args) {
    if (args.length) throw invalid('completeTaskSpace accepts no arguments');
    try { const space = this.#space(); space.ownership = 'user'; space.control = 'user'; space.epoch++; return `${space.id} task space completed.`; }
    catch (error) { return resultError(error); }
  }

  async handOffTaskSpace(...args) {
    if (args.length) throw invalid('handOffTaskSpace accepts no arguments');
    try { const space = this.#space(); space.control = 'user'; space.epoch++; return `${space.id} has been handed off to the user.`; }
    catch (error) { return resultError(error); }
  }

  async takeOverTaskSpace(...args) {
    if (args.length) throw invalid('takeOverTaskSpace accepts no arguments');
    try {
      const space = this.#space(false);
      if (space.ownership !== 'agent') throw new BoundaryError('Claim the completed space explicitly', 'EGO_TASK_SPACE_INACTIVE');
      space.control = 'agent'; space.epoch++;
      return `${space.id} has been taken over by the agent.`;
    } catch (error) { return resultError(error); }
  }

  async setAgentTaskState(...args) {
    if (args.length !== 1 || typeof args[0] !== 'string') throw invalid('setAgentTaskState requires a string');
    try { const space = this.#space(); space.taskState = args[0]; return `${space.id} state updated.`; }
    catch (error) { return resultError(error); }
  }

  async animationHighlightMouseToPosition(...args) {
    if (args.length !== 2 || args.some(value => typeof value !== 'number' || !Number.isFinite(value))) throw invalid('Mouse highlight requires two finite coordinates');
    try {
      const space = this.#space();
      const epoch = space.epoch;
      const sessionId = await this.#pageSession(space);
      this.#check(space, epoch);
      const expression = `(()=>{const e=document.createElement('div');e.style.cssText='position:fixed;pointer-events:none;z-index:2147483647;width:16px;height:16px;border:2px solid #ed6b3b;border-radius:50%;left:${args[0] - 8}px;top:${args[1] - 8}px';document.documentElement.append(e);setTimeout(()=>e.remove(),400)})()`;
      await this.#client.request('Runtime.evaluate', { expression }, sessionId);
      return `${space.id} mouse highlight shown.`;
    } catch (error) { return resultError(error); }
  }

  async snapshot(options = {}) {
    if (!options || typeof options !== 'object' || Array.isArray(options)) throw invalid('Snapshot options must be an object');
    if (options.scope && options.scope !== 'full_page') throw new BoundaryError('Prototype supports full_page snapshots only; viewport/subtree scopes are unimplemented', 'EGO_SNAPSHOT_FAILED');
    if (options.maxResultLength !== undefined && (!Number.isInteger(options.maxResultLength) || options.maxResultLength < 0)) throw invalid('maxResultLength must be a nonnegative integer');
    const space = this.#space();
    const epoch = space.epoch;
    const sessionId = await this.#pageSession(space);
    this.#check(space, epoch);
    const { frameTree } = await this.#client.request('Page.getFrameTree', {}, sessionId);
    if (frameTree.childFrames?.length) throw new BoundaryError('Prototype snapshot is limited to a single frame', 'EGO_SNAPSHOT_FAILED');
    this.#check(space, epoch);
    const { nodes } = await this.#client.request('Accessibility.getFullAXTree', {}, sessionId);
    this.#check(space, epoch);
    const byId = new Map(nodes.map(node => [node.nodeId, node]));
    const children = new Set(nodes.flatMap(node => node.childIds ?? []));
    const roots = nodes.filter(node => !children.has(node.nodeId));
    const lines = ['root'];
    const refs = [];
    const visited = new Set();
    const visit = (node, depth) => {
      if (!node || visited.has(node.nodeId)) return;
      visited.add(node.nodeId);
      const rawRole = node.role?.value ?? 'generic';
      const role = ({ RootWebArea: 'document', StaticText: 'text', generic: 'container', none: 'container', InlineTextBox: 'text' })[rawRole] ?? rawRole;
      const name = node.name?.value ?? '';
      let nextDepth = depth;
      if (!node.ignored && rawRole !== 'InlineTextBox' && (!options.interactiveOnly || INTERACTIVE.has(role))) {
        // In this SDK a present frameId denotes an iframe-owned ref. Top-page
        // refs must omit it, even though CDP exposes the main frame's ID.
        const ref = INTERACTIVE.has(role) && Number.isInteger(node.backendDOMNodeId) ? { refId: node.backendDOMNodeId, backendNodeId: node.backendDOMNodeId, role, name } : undefined;
        lines.push(`${'  '.repeat(Math.min(depth, 100))}${role}${name ? ` ${JSON.stringify(name)}` : ''}${ref && options.includeActionMarks !== false ? ` [ref=${ref.refId}]` : ''}`);
        if (ref) refs.push(ref);
        nextDepth++;
      }
      for (const id of node.childIds ?? []) visit(byId.get(id), nextDepth);
    };
    for (const root of roots) visit(root, 1);
    let content = lines.join('\n');
    if (options.maxResultLength) content = content.slice(0, options.maxResultLength);
    return { content, refs: refs.filter(ref => content.includes(`[ref=${ref.refId}]`)) };
  }

  sendCDPMessage(...args) {
    if (args.length !== 1 || typeof args[0] !== 'string') throw invalid('sendCDPMessage requires one JSON string');
    let request;
    try { request = JSON.parse(args[0]); } catch { throw invalid('Invalid CDP JSON'); }
    if (!request || !Number.isSafeInteger(request.id) || typeof request.method !== 'string') throw invalid('CDP request requires integer id and method');
    let space;
    try { space = this.#space(); }
    catch (error) { this.#sendError(error); return; }
    void this.#dispatch(request, space, space.epoch).then(
      result => this.#deliver({ id: request.id, result, ...(request.sessionId ? { sessionId: request.sessionId } : {}) }),
      error => {
        if (error.error_code) this.#sendError(error);
        else this.#deliver({ id: request.id, error: error.cdpError ?? { code: -32000, message: error.message }, ...(request.sessionId ? { sessionId: request.sessionId } : {}) });
      },
    );
  }

  async dispose() {
    this.#unsubscribe();
    for (const space of this.#spaces.values()) await this.#client.request('Target.disposeBrowserContext', { browserContextId: space.browserContextId }).catch(() => {});
    this.#spaces.clear(); this.#sessions.clear();
  }

  #descriptor(space) { return { id: space.id, name: space.name, taskId: space.name, ownership: space.ownership, createdBy: 'agent', profileId: 'adapter-local', profileName: 'Isolated prototype' }; }

  #space(requireControl = true) {
    if (this.#selected === undefined) throw new BoundaryError('Task space not selected', 'EGO_TASK_SPACE_NOT_SELECTED');
    const space = this.#spaces.get(this.#selected);
    if (!space) throw new BoundaryError(`Task space not found: ${this.#selected}`, 'EGO_TASK_SPACE_NOT_FOUND');
    if (requireControl) this.#check(space);
    return space;
  }

  #check(space, epoch = space.epoch) {
    if (this.#spaces.get(space.id) !== space) throw new BoundaryError('Task space no longer exists', 'EGO_TASK_SPACE_NOT_FOUND');
    if (space.control !== 'agent') throw new BoundaryError('manual_takeover', 'EGO_TASK_SPACE_USER_IN_CONTROL');
    if (space.ownership !== 'agent') throw new BoundaryError('Task space is inactive', 'EGO_TASK_SPACE_INACTIVE');
    if (space.epoch !== epoch) throw new BoundaryError('Task control changed during the operation', 'EGO_TASK_SPACE_INACTIVE');
  }

  async #targets(space) {
    const { targetInfos } = await this.#client.request('Target.getTargets');
    const targets = targetInfos.filter(target => target.type === 'page' && target.browserContextId === space.browserContextId);
    space.targetIds = new Set(targets.map(target => target.targetId));
    if (!space.targetIds.has(space.activeTargetId)) space.activeTargetId = targets[0]?.targetId;
    return targets;
  }

  async #ownTarget(space, targetId) {
    await this.#targets(space);
    if (!targetId || !space.targetIds.has(targetId)) throw new BoundaryError('Target is outside the selected task space');
  }

  async #pageSession(space) {
    const epoch = space.epoch;
    await this.#targets(space);
    this.#check(space, epoch);
    if (!space.activeTargetId) throw new BoundaryError('No active page', 'EGO_WEB_CONTENTS_UNAVAILABLE');
    for (const [sessionId, entry] of this.#sessions) if (entry.spaceId === space.id && entry.targetId === space.activeTargetId && entry.internal) return sessionId;
    const { sessionId } = await this.#client.request('Target.attachToTarget', { targetId: space.activeTargetId, flatten: true });
    this.#sessions.set(sessionId, { spaceId: space.id, targetId: space.activeTargetId, internal: true });
    return sessionId;
  }

  async #dispatch(request, space, epoch) {
    const { method } = request;
    const params = { ...(request.params ?? {}) };
    const domain = method.split('.')[0];
    if (!BROWSER_METHODS.has(method) && !TARGET_METHODS.has(method) && !PAGE_DOMAINS.has(domain)) throw new BoundaryError(`CDP method is outside the prototype contract: ${method}`);
    let sessionId = request.sessionId;
    if (sessionId && this.#sessions.get(sessionId)?.spaceId !== space.id) throw new BoundaryError('Session is outside the selected task space');
    if (method === 'Target.getTargets') { const targetInfos = await this.#targets(space); this.#check(space, epoch); return { targetInfos }; }
    if (method === 'Target.getTargetInfo') params.targetId ??= space.activeTargetId;
    if (['Target.getTargetInfo', 'Target.attachToTarget', 'Target.activateTarget', 'Target.closeTarget'].includes(method)) await this.#ownTarget(space, params.targetId);
    if (method === 'Target.detachFromTarget' && this.#sessions.get(params.sessionId)?.spaceId !== space.id) throw new BoundaryError('Detach session is outside the selected task space');
    if (method === 'Target.createTarget' || method === 'Browser.setDownloadBehavior') {
      if (params.browserContextId && params.browserContextId !== space.browserContextId) throw new BoundaryError('Browser context is outside the selected task space');
      params.browserContextId = space.browserContextId;
    }
    if (!sessionId && (PAGE_DOMAINS.has(domain) || method === 'Target.setAutoAttach')) sessionId = await this.#pageSession(space);
    this.#check(space, epoch);
    const result = await this.#client.request(method, params, sessionId);
    if (method === 'Target.attachToTarget') this.#sessions.set(result.sessionId, { spaceId: space.id, targetId: params.targetId, internal: false });
    if (method === 'Target.detachFromTarget') this.#sessions.delete(params.sessionId);
    if (method === 'Target.activateTarget') space.activeTargetId = params.targetId;
    if (method === 'Target.createTarget') { space.targetIds.add(result.targetId); space.activeTargetId = result.targetId; }
    return result;
  }

  #event(message) {
    const entry = this.#sessions.get(message.sessionId);
    if (!entry || entry.internal) return;
    const space = this.#spaces.get(entry.spaceId);
    if (!space || space.control !== 'agent' || space.ownership !== 'agent') return;
    if (message.method === 'Target.attachedToTarget') this.#sessions.set(message.params.sessionId, { spaceId: space.id, targetId: message.params.targetInfo.targetId, internal: false });
    if (message.method === 'Target.detachedFromTarget') this.#sessions.delete(message.params.sessionId);
    this.#deliver(message);
  }

  #deliver(message) { queueMicrotask(() => { if (typeof this.onCDPMessage === 'function') this.onCDPMessage(JSON.stringify(message)); }); }
  #sendError(error) { queueMicrotask(() => { if (typeof this.onSendCDPMessageError === 'function') this.onSendCDPMessageError(error.message, error.error_code ?? 'EGO_CDP_SEND_FAILED'); }); }
}
