export const MAX_ROOMS = 24;
export const MAX_ROOM_NAME = 48;

export function roomName(value) {
  if (typeof value !== "string") throw new Error("Enter a room name.");
  const name = value.trim().normalize("NFC");
  if (!name || name.length > MAX_ROOM_NAME || /[\u0000-\u001f\u007f]/.test(name)) throw new Error(`Use a room name with 1–${MAX_ROOM_NAME} characters.`);
  return name;
}

// Window metadata only. Native SessionStore owns tab contents and history.
export class RoomState {
  rooms = [];
  activeRoomId;
  recovered = false;
  #id;

  constructor(serialized, makeId) {
    this.#id = makeId;
    if (serialized) {
      try {
        const data = JSON.parse(serialized);
        if (data.version !== 1 || !Array.isArray(data.rooms) || !data.rooms.length || data.rooms.length > MAX_ROOMS) throw new Error("Invalid room metadata");
        const ids = new Set(), names = new Set();
        for (const room of data.rooms) {
          const name = roomName(room.name);
          if (typeof room.id !== "string" || !/^[a-zA-Z0-9-]{1,80}$/.test(room.id) || ids.has(room.id) || names.has(name.toLowerCase())) throw new Error("Duplicate or invalid room");
          ids.add(room.id); names.add(name.toLowerCase());
          this.rooms.push({ id: room.id, name, lastTabId: typeof room.lastTabId === "string" ? room.lastTabId : null });
        }
        this.activeRoomId = ids.has(data.activeRoomId) ? data.activeRoomId : this.rooms[0].id;
      } catch {
        this.rooms = [];
        this.recovered = true;
      }
    }
    if (!this.rooms.length) {
      const room = { id: this.#id(), name: "Main", lastTabId: null };
      this.rooms.push(room); this.activeRoomId = room.id;
    }
  }

  get(id) { const room = this.rooms.find(room => room.id === id); if (!room) throw new Error("Room no longer exists."); return room; }
  activate(id) { this.get(id); this.activeRoomId = id; }
  create(value) {
    if (this.rooms.length >= MAX_ROOMS) throw new Error(`A window can contain up to ${MAX_ROOMS} rooms.`);
    const name = this.#availableName(value);
    const room = { id: this.#id(), name, lastTabId: null };
    this.rooms.push(room);
    return room;
  }
  rename(id, value) { const room = this.get(id); room.name = this.#availableName(value, id); }
  remove(id) {
    this.get(id);
    if (this.rooms.length === 1) throw new Error("Keep at least one room.");
    const fallback = this.activeRoomId === id ? this.rooms.find(room => room.id !== id).id : this.activeRoomId;
    this.rooms = this.rooms.filter(room => room.id !== id);
    if (this.activeRoomId === id) this.activeRoomId = fallback;
    return fallback;
  }
  serialize() { return JSON.stringify({ version: 1, activeRoomId: this.activeRoomId, rooms: this.rooms }); }
  #availableName(value, except) {
    const name = roomName(value);
    if (this.rooms.some(room => room.id !== except && room.name.toLowerCase() === name.toLowerCase())) throw new Error("A room with that name already exists.");
    return name;
  }
}
