export const PROTOCOL = "kadasta.host/0";
export const BRIDGE_VERSION = 1;
export const MAX_FRAME_BYTES = 64 * 1024;

export function exact(value, keys) {
  if (!value || typeof value !== "object" || Array.isArray(value) ||
      Object.keys(value).length !== keys.length || keys.some(key => !Object.hasOwn(value, key))) {
    throw new Error("Invalid message fields");
  }
}

export function id(value) {
  if (typeof value !== "string" || !/^[A-Za-z0-9_-]{1,128}$/.test(value)) throw new Error("Invalid ID");
  return value;
}

function boundedString(value, maximum) {
  if (typeof value !== "string" || !value.length || value.length > maximum) throw new Error("Invalid string");
}

// Validate JSON grammar and decoded object keys before JSON.parse loses duplicates.
export function parseStrict(text) {
  let offset = 0;
  const whitespace = () => { while (/[\t\n\r ]/.test(text[offset] || "x")) offset++; };
  function string() {
    if (text[offset] !== '"') throw new Error("Expected JSON string");
    const start = offset++;
    while (offset < text.length) {
      const char = text[offset++];
      if (char === "\\") { offset++; continue; }
      if (char === '"') return JSON.parse(text.slice(start, offset));
    }
    throw new Error("Unterminated JSON string");
  }
  function value(depth) {
    if (depth > 32) throw new Error("JSON nesting limit");
    whitespace();
    if (text[offset] === "{") {
      offset++; whitespace(); const keys = new Set();
      if (text[offset] === "}") { offset++; return; }
      while (true) {
        whitespace(); const key = string();
        if (keys.has(key)) throw new Error("Duplicate JSON key");
        keys.add(key); whitespace();
        if (text[offset++] !== ":") throw new Error("Expected colon");
        value(depth + 1); whitespace();
        const separator = text[offset++];
        if (separator === "}") return;
        if (separator !== ",") throw new Error("Expected object separator");
      }
    }
    if (text[offset] === "[") {
      offset++; whitespace();
      if (text[offset] === "]") { offset++; return; }
      while (true) {
        value(depth + 1); whitespace(); const separator = text[offset++];
        if (separator === "]") return;
        if (separator !== ",") throw new Error("Expected array separator");
      }
    }
    if (text[offset] === '"') { string(); return; }
    const atom = /^(?:true|false|null|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)/.exec(text.slice(offset));
    if (!atom) throw new Error("Invalid JSON value");
    offset += atom[0].length;
  }
  value(0); whitespace();
  if (offset !== text.length) throw new Error("Trailing JSON input");
  const parsed = JSON.parse(text);
  function finite(item) {
    if (typeof item === "number" && !Number.isFinite(item)) throw new Error("Non-finite JSON number");
    if (item && typeof item === "object") Object.values(item).forEach(finite);
  }
  finite(parsed);
  return parsed;
}

export function validateBroker(message) {
  switch (message?.type) {
    case "ready":
      exact(message, ["type", "protocol", "bridgeVersion", "brokerVersion", "brokerPid", "hostBootId", "capabilities"]);
      if (message.protocol !== PROTOCOL || message.bridgeVersion !== BRIDGE_VERSION) throw new Error("Protocol mismatch");
      id(message.hostBootId); boundedString(message.brokerVersion, 64);
      if (!Number.isSafeInteger(message.brokerPid) || message.brokerPid <= 0) throw new Error("Invalid broker PID");
      if (!Array.isArray(message.capabilities) || message.capabilities.length > 8 || message.capabilities.some(x => !["describe_host", "list_pages", "ping"].includes(x))) throw new Error("Invalid capabilities");
      break;
    case "host_request":
      exact(message, ["type", "id", "operation"]); id(message.id); exact(message.operation, ["op"]);
      if (!["describe_host", "list_pages"].includes(message.operation.op)) throw new Error("Host operation denied");
      break;
    case "pong": case "stopped": exact(message, ["type", "id"]); id(message.id); break;
    case "host_accepted": exact(message, ["type", "id", "hostBootId"]); id(message.id); id(message.hostBootId); break;
    case "pages_accepted":
      exact(message, ["type", "id", "pageCount"]); id(message.id);
      if (!Number.isSafeInteger(message.pageCount) || message.pageCount < 0 || message.pageCount > 64) throw new Error("Invalid page count");
      break;
    case "error": exact(message, ["type", "code", "message"]); boundedString(message.code, 64); boundedString(message.message, 2048); break;
    default: throw new Error("Unknown broker message");
  }
  return message;
}

export function encodeFrame(message) {
  const payload = new TextEncoder().encode(JSON.stringify(message));
  if (!payload.length || payload.length > MAX_FRAME_BYTES) throw new Error("Invalid frame size");
  const frame = new Uint8Array(payload.length + 4);
  new DataView(frame.buffer).setUint32(0, payload.length, true);
  frame.set(payload, 4);
  return frame.buffer;
}

const readers = new WeakMap();
export async function readFrame(pipe, validator = validateBroker) {
  if (!readers.has(pipe)) readers.set(pipe, new FrameReader(pipe, validator));
  return readers.get(pipe).read();
}

class FrameReader {
  #pipe;
  #pending = new Uint8Array(0);
  #validator;
  constructor(pipe, validator) { this.#pipe = pipe; this.#validator = validator; }
  async read() {
    while (true) {
      if (this.#pending.length >= 4) {
        const size = new DataView(this.#pending.buffer, this.#pending.byteOffset, 4).getUint32(0, true);
        if (!size || size > MAX_FRAME_BYTES) throw new Error("Invalid frame length");
        if (this.#pending.length >= size + 4) {
          const bytes = this.#pending.slice(4, size + 4);
          this.#pending = this.#pending.slice(size + 4);
          return this.#validator(parseStrict(new TextDecoder("utf-8", { fatal: true }).decode(bytes)));
        }
      }
      // Gecko read() without a length returns an empty buffer on clean EOF.
      // Exact read(4) rejects both clean EOF and truncation, losing that distinction.
      const chunk = await this.#pipe.read();
      if (!chunk || !chunk.byteLength) {
        if (this.#pending.length) throw new Error("Partial frame at EOF");
        return null;
      }
      if (this.#pending.length + chunk.byteLength > 2 * (MAX_FRAME_BYTES + 4)) throw new Error("Receive buffer limit");
      const joined = new Uint8Array(this.#pending.length + chunk.byteLength);
      joined.set(this.#pending); joined.set(new Uint8Array(chunk), this.#pending.length); this.#pending = joined;
    }
  }
}
