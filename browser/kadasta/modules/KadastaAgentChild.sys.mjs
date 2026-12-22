import { observeSemanticDocument, optionName } from "resource://kadasta/SemanticDOM.sys.mjs";
import { normalizeSpace } from "resource://kadasta/AgentObservation.sys.mjs";

const MAX_BYTES = 48000;
const MAX_FILL = 4096;
const TEXT_INPUT_TYPES = new Set([
  "text", "search", "url", "tel", "email", "password", "number",
  "date", "time",
]);
const actorStates = new WeakMap();

function getState(actor) {
  let state = actorStates.get(actor);
  if (state) return state;
  state = { refs: new Map(), nonce: "" };
  actorStates.set(actor, state);
  return state;
}

function ensureHttpPage(actor) {
  const window = actor.contentWindow;
  if (!window || !["http:", "https:"].includes(window.location.protocol)) {
    throw new Error("UNSUPPORTED_PRINCIPAL");
  }
  return window;
}

function isVisible(element, window) {
  for (let current = element; current; current = current.parentElement || current.getRootNode()?.host) {
    if (current.hidden || current.hasAttribute("hidden") || current.inert || current.getAttribute("aria-hidden") === "true") return false;
    const style = window.getComputedStyle(current);
    if (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse") return false;
  }
  return !!element;
}

function isDisabled(element) {
  if (element.matches?.(":disabled") || element.getAttribute("aria-disabled") === "true") return true;
  for (let current = element; current; current = current.parentElement || current.getRootNode()?.host) {
    if (current.inert || current.getAttribute?.("aria-disabled") === "true") return true;
  }
  return false;
}

function newRef(state, element) {
  const ref = `e-${state.nonce}-${state.refs.size + 1}`;
  state.refs.set(ref, { element, options: element.localName === "select" ? Array.prototype.slice.call(element.options, 0, 1000) : null });
  return ref;
}

function observe(actor) {
  const window = ensureHttpPage(actor);
  const state = getState(actor);
  state.refs.clear();
  state.nonce = Services.uuid.generateUUID().toString().replace(/[{}-]/g, "").slice(0, 16);
  const result = observeSemanticDocument(
    actor.document,
    window,
    window.performance.now() + 1000,
    element => newRef(state, element),
  );
  while (new TextEncoder().encode(JSON.stringify(result)).byteLength > MAX_BYTES && result.controls.length) {
    result.controls.pop();
    result.controlsTruncated = true;
    result.truncated = true;
  }
  if (new TextEncoder().encode(JSON.stringify(result)).byteLength > MAX_BYTES) {
    result.text = result.text.slice(0, 8000);
    result.truncated = true;
  }
  for (const key of ["landmarks", "headings", "forms"]) while (new TextEncoder().encode(JSON.stringify(result)).byteLength > MAX_BYTES && result[key].length) { result[key].pop(); result.truncated = true; }
  return result;
}

function getRef(actor, data) {
  const item = getState(actor).refs.get(data?.elementRef);
  if (!item?.element?.isConnected) throw new Error("STALE_REF");
  return item;
}

function interactionModule() {
  return ChromeUtils.importESModule("chrome://remote/content/marionette/interaction.sys.mjs").interaction;
}

function validateFillValue(element, value) {
  if (value.length > MAX_FILL || /[\uE000-\uE05D]/u.test(value)) throw new Error("INVALID_FILL_VALUE");
  if (element.localName === "input" && /[\r\n]/u.test(value)) throw new Error("INVALID_FILL_VALUE");
  if (element.maxLength >= 0 && value.length > element.maxLength) throw new Error("VALUE_TOO_LARGE");
}

async function clickOrFill(actor, message) {
  const item = getRef(actor, message.data);
  const element = item.element;
  if (!isVisible(element, actor.contentWindow) || isDisabled(element) || element.readOnly || element.getAttribute("aria-readonly") === "true") throw new Error("ELEMENT_NOT_INTERACTABLE");
  const interaction = interactionModule();
  if (message.name === "Kadasta:Click") {
    await interaction.clickElement(element, false, true);
    return { ok: true };
  }
  if (!(element.isContentEditable || element.localName === "textarea" || element.localName === "input" && TEXT_INPUT_TYPES.has(element.type))) throw new Error("UNSUPPORTED_CONTROL");
  const value = String(message.data?.value ?? "");
  validateFillValue(element, value);
  interaction.clearElement(element);
  await interaction.sendKeysToElement(element, value, { webdriverClick: true });
  if (element.isContentEditable) {
    const actual = String(element.innerText ?? element.textContent ?? "").replace(/\s+/gu, " ").trim();
    if (actual !== value.replace(/\s+/gu, " ").trim()) throw new Error("FILL_INCOMPLETE");
  } else if (element.value !== value) throw new Error("FILL_INCOMPLETE");
  return { ok: true };
}

function optionDisabled(option) {
  if (option.matches?.(":disabled") || option.getAttribute("aria-disabled") === "true") return true;
  for (let current = option.parentElement || option.getRootNode()?.host; current; current = current.parentElement || current.getRootNode()?.host) {
    if (current.inert || current.getAttribute?.("aria-disabled") === "true") return true;
  }
  return false;
}

function validateOptionSnapshot(item, select) {
  if (!item.options || item.options.length !== select.options.length) throw new Error("STALE_REF");
  for (let index = 0; index < item.options.length; index++) if (item.options[index] !== select.options[index]) throw new Error("STALE_REF");
}

async function select(actor, data) {
  const item = getRef(actor, data);
  const select = item.element;
  if (select.localName !== "select" || isDisabled(select) || select.readOnly || select.getAttribute("aria-readonly") === "true") throw new Error("UNSUPPORTED_CONTROL");
  if (select.options.length > 1000) throw new Error("UNSUPPORTED_CONTROL");
  validateOptionSnapshot(item, select);
  const hasIndexes = Array.isArray(data.optionIndexes);
  const hasLabel = typeof data.optionLabel === "string";
  if (hasIndexes === hasLabel) throw new Error("INVALID_OPTION");
  let indexes;
  if (hasLabel) {
    indexes = [...select.options].map((option, index) => optionName(option) === normalizeSpace(data.optionLabel) ? index : -1).filter(index => index >= 0);
    if (indexes.length !== 1) throw new Error(indexes.length > 1 ? "AMBIGUOUS_OPTION" : "OPTION_NOT_FOUND");
  } else {
    indexes = [...new Set(data.optionIndexes)];
    if (indexes.some(index => !Number.isInteger(index) || index < 0 || index >= select.options.length)) throw new Error("INVALID_OPTION");
  }
  if (!select.multiple && indexes.length !== 1) throw new Error("INVALID_OPTION");
  const desired = new Set(indexes);
  if (!select.multiple) {
    if (optionDisabled(select.options[indexes[0]])) throw new Error("OPTION_DISABLED");
  } else for (let index = 0; index < select.options.length; index++) {
    const option = select.options[index];
    if (option.selected !== desired.has(index) && optionDisabled(option)) throw new Error("OPTION_DISABLED");
  }
  const interaction = interactionModule();
  if (!select.multiple) {
    if (!select.options[indexes[0]].selected) interaction.selectOption(select.options[indexes[0]]);
  } else {
    for (let index = 0; index < select.options.length; index++) if (select.options[index].selected !== desired.has(index)) interaction.selectOption(select.options[index]);
  }
  if ([...select.options].some((option, index) => option.selected !== desired.has(index))) throw new Error("UNSUPPORTED_CONTROL");
  return { ok: true };
}

async function check(actor, data) {
  const element = getRef(actor, data).element;
  if (isDisabled(element) || element.readOnly || element.getAttribute("aria-readonly") === "true") throw new Error("ELEMENT_NOT_INTERACTABLE");
  const role = element.getAttribute("role");
  const native = element.localName === "input" && ["checkbox", "radio"].includes(element.type);
  if (!native && !["checkbox", "radio", "switch"].includes(role)) throw new Error("UNSUPPORTED_CONTROL");
  const current = native ? !!element.checked : element.getAttribute("aria-checked") === "true";
  if (element.type === "radio" && current && !data.checked) throw new Error("UNSUPPORTED_CONTROL");
  if (current === !!data.checked) return { ok: true, checked: current };
  await interactionModule().clickElement(element, false, true);
  const checked = native ? !!element.checked : element.getAttribute("aria-checked") === "true";
  if (checked !== !!data.checked) throw new Error("UNSUPPORTED_CONTROL");
  return { ok: true, checked };
}

function find(actor, data) {
  const result = observe(actor);
  if (result.controlsTruncated) throw new Error("CONTROLS_TRUNCATED");
  const matches = result.controls.filter(control => control.role === data.role && control.name === data.name && (!data.formName || control.formName === data.formName));
  if (!matches.length) throw new Error("ELEMENT_NOT_FOUND");
  if (matches.length > 1) throw new Error("AMBIGUOUS_MATCH");
  return matches[0];
}

const FIXED_ERRORS = new Set(["UNSUPPORTED_PRINCIPAL", "STALE_REF", "ELEMENT_NOT_INTERACTABLE", "UNSUPPORTED_CONTROL", "VALUE_TOO_LARGE", "INVALID_FILL_VALUE", "FILL_INCOMPLETE", "INVALID_OPTION", "OPTION_NOT_FOUND", "AMBIGUOUS_OPTION", "OPTION_DISABLED", "CONTROLS_TRUNCATED", "ELEMENT_NOT_FOUND", "AMBIGUOUS_MATCH", "UNSUPPORTED_AGENT_OPERATION"]);
function fixedError(error) {
  const code = String(error?.message || "").toUpperCase();
  return FIXED_ERRORS.has(code) ? code : "AGENT_FAILED";
}

export class KadastaAgentChild extends JSWindowActorChild {
  handleEvent(event) {
    if (event.type === "pagehide") actorStates.delete(this);
  }

  async receiveMessage(message) {
    try {
      if (message?.name === "Kadasta:Observe") return observe(this);
      if (message?.name === "Kadasta:Find") return find(this, message.data || {});
      if (message?.name === "Kadasta:Click" || message?.name === "Kadasta:Fill") return await clickOrFill(this, message);
      if (message?.name === "Kadasta:Select") return await select(this, message.data || {});
      if (message?.name === "Kadasta:Check") return await check(this, message.data || {});
      throw new Error("UNSUPPORTED_AGENT_OPERATION");
    } catch (error) {
      return { error: fixedError(error) };
    }
  }
}
