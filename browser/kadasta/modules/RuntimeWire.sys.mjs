import { exact, id } from "resource://kadasta/Wire.sys.mjs";
export const RUNTIME_PROTOCOL = "kadasta.runtime/0";

function validateCommand(command) {
  if (!command || typeof command !== "object" || Array.isArray(command)) throw new Error("Invalid agent command");
  const op = command.op;
  if (!["pages", "navigate", "observe", "click", "fill", "select", "check", "find"].includes(op)) throw new Error("Unsupported agent command");
  const keys = Object.keys(command);
  const required = op === "pages" ? ["op"] : op === "navigate" ? ["op", "url"] : op === "find" ? ["op", "role", "name"] : ["op", ...(op === "observe" ? [] : ["pageId", "elementRef"]), ...(op === "check" ? ["checked"] : []), ...(op === "fill" ? ["value"] : [])];
  const optional = op === "navigate" ? ["pageId"] : op === "observe" ? ["pageId", "frameId"] : op === "click" || op === "fill" || op === "check" ? ["frameId"] : op === "select" ? ["frameId", "optionLabel", "optionIndexes"] : op === "find" ? ["pageId", "frameId", "formName"] : [];
  if (keys.length < required.length || keys.length > required.length + optional.length || required.some(key => !Object.hasOwn(command, key)) || keys.some(key => !required.includes(key) && !optional.includes(key))) throw new Error("Invalid agent command fields");
  if (command.pageId !== null && command.pageId !== undefined && (typeof command.pageId !== "string" || !/^[A-Za-z0-9_-]{1,128}$/.test(command.pageId))) throw new Error("Invalid page ID");
  if (["click", "fill", "select", "check"].includes(op) && typeof command.pageId !== "string") throw new Error("Page ID required");
  if (command.frameId !== null && command.frameId !== undefined && (typeof command.frameId !== "string" || !/^[A-Za-z0-9_-]{1,128}$/.test(command.frameId))) throw new Error("Invalid frame ID");
  if (op === "navigate" && (typeof command.url !== "string" || command.url.length > 8192)) throw new Error("Invalid navigation URL");
  if (["click", "fill", "select", "check"].includes(op) && (typeof command.elementRef !== "string" || !/^[A-Za-z0-9_-]{1,128}$/.test(command.elementRef))) throw new Error("Invalid element ref");
  if (op === "fill" && (typeof command.value !== "string" || command.value.length > 4096)) throw new Error("Invalid fill value");
  if (op === "check" && typeof command.checked !== "boolean") throw new Error("Invalid checked value");
  if (op === "select") {
    const hasLabel = typeof command.optionLabel === "string";
    const hasIndexes = Array.isArray(command.optionIndexes);
    if (hasLabel === hasIndexes || (hasLabel && (!command.optionLabel.length || command.optionLabel.length > 240)) || (hasIndexes && (command.optionIndexes.length > 32 || command.optionIndexes.some((x, i, a) => !Number.isInteger(x) || x < 0 || x > 999 || a.indexOf(x) !== i)))) throw new Error("Invalid select options");
  }
  if (op === "find" && (typeof command.role !== "string" || !/^[A-Za-z0-9_-]{1,64}$/.test(command.role) || typeof command.name !== "string" || !command.name.trim().length || command.name.length > 240 || (command.formName != null && (typeof command.formName !== "string" || !command.formName.trim().length || command.formName.length > 240)))) throw new Error("Invalid find query");
  return command;
}

export function validateRuntime(message) {
  if (message?.type === "ready") {
    exact(message, ["type", "protocol", "role", "sessionId"]);
    if (message.protocol !== RUNTIME_PROTOCOL || !["user", "worker"].includes(message.role)) throw new Error("Runtime protocol/role mismatch");
    id(message.sessionId);
  } else if (message?.type === "task_status") {
    exact(message, ["type", "task"]);
    const taskKeys = ["state", "workerPid", "headless", "profileLabel", "pageCount", "agentDispatchEnabled"];
    if (message.task && Object.hasOwn(message.task, "sharedProfile")) taskKeys.push("sharedProfile");
    exact(message.task, taskKeys);
    const task = message.task;
    if (!["standby", "starting", "connected", "ready", "stopping", "start_failed", "closing", "closed", "stopped_by_user", "stopped", "disconnected", "unavailable", "registration_failed", "protocol_failed"].includes(task.state) ||
        !(task.workerPid === null || Number.isSafeInteger(task.workerPid) && task.workerPid > 0) ||
        typeof task.headless !== "boolean" || (task.sharedProfile === true ? (task.profileLabel !== "Shared browser profile" || task.headless) : task.profileLabel !== "Dedicated persistent worker profile") ||
        (task.sharedProfile !== undefined && typeof task.sharedProfile !== "boolean") ||
        !Number.isSafeInteger(task.pageCount) || task.pageCount < 0 || task.pageCount > 64 || typeof task.agentDispatchEnabled !== "boolean") throw new Error("Invalid task status");
  } else if (message?.type === "shared_worker_action") {
    exact(message, ["type", "action", "generation"]);
    if (!["start_worker", "stop_worker"].includes(message.action) ||
        !Number.isSafeInteger(message.generation) || message.generation <= 0) throw new Error("Invalid shared workspace action");
  } else if (message?.type === "agent_request") {
    exact(message, ["type", "requestId", "deadlineUnixMs", "command"]);
    id(message.requestId);
    if (!Number.isSafeInteger(message.deadlineUnixMs) || message.deadlineUnixMs <= 0) throw new Error("Invalid agent deadline");
    validateCommand(message.command);
  } else { throw new Error("Unknown runtime message"); }
  return message;
}
