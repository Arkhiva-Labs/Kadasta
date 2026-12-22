export class CdpConnection {
  #socket;
  #sequence = 0;
  #pending = new Map();
  #listeners = new Set();

  static async connect(url, timeoutMs = 10000) {
    const parsed = new URL(url);
    if (parsed.protocol !== 'ws:' || parsed.hostname !== '127.0.0.1') throw new Error('Only an owned loopback browser endpoint is accepted');
    const connection = new CdpConnection();
    const socket = connection.#socket = new WebSocket(url);
    socket.addEventListener('message', event => connection.#receive(event.data));
    socket.addEventListener('close', () => connection.#rejectAll(new Error('CDP connection closed')));
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => { socket.close(); reject(new Error('CDP connection timed out')); }, timeoutMs);
      socket.addEventListener('open', () => { clearTimeout(timer); resolve(); }, { once: true });
      socket.addEventListener('error', () => { clearTimeout(timer); reject(new Error('CDP connection failed')); }, { once: true });
    });
    return connection;
  }

  request(method, params = {}, sessionId, timeoutMs = 10000) {
    if (this.#socket.readyState !== WebSocket.OPEN) return Promise.reject(new Error('CDP connection is not open'));
    return new Promise((resolve, reject) => {
      const id = ++this.#sequence;
      const timer = setTimeout(() => { this.#pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, timeoutMs);
      this.#pending.set(id, { resolve, reject, timer });
      try { this.#socket.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) })); }
      catch (error) { clearTimeout(timer); this.#pending.delete(id); reject(error); }
    });
  }

  onEvent(listener) {
    this.#listeners.add(listener);
    return () => this.#listeners.delete(listener);
  }

  close() {
    this.#rejectAll(new Error('CDP connection disposed'));
    this.#listeners.clear();
    this.#socket.close();
  }

  #receive(raw) {
    let message;
    try { message = JSON.parse(String(raw)); } catch { return; }
    if (message.id !== undefined) {
      const pending = this.#pending.get(message.id);
      if (!pending) return;
      this.#pending.delete(message.id);
      clearTimeout(pending.timer);
      if (message.error) pending.reject(Object.assign(new Error(message.error.message), { cdpError: message.error }));
      else pending.resolve(message.result ?? {});
    } else {
      for (const listener of this.#listeners) listener(message);
    }
  }

  #rejectAll(error) {
    for (const pending of this.#pending.values()) { clearTimeout(pending.timer); pending.reject(error); }
    this.#pending.clear();
  }
}
