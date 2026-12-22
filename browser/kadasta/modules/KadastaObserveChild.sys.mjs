import { clip, normalizeSpace, OBSERVATION_LIMITS, sanitizeLink } from "resource://kadasta/AgentObservation.sys.mjs";

const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "IFRAME", "FRAME"]);
const CONTROL_SELECTOR = "button,a,input,textarea,select,[role~='button'],[role~='link'],[role~='textbox'],[role~='checkbox'],[role~='radio']";

function elementHidden(element, window) {
  if (!element || element.nodeType !== 1) return true;
  if (element.hidden || element.hasAttribute("hidden") || element.getAttribute("aria-hidden") === "true") return true;
  const style = window.getComputedStyle(element);
  return style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse";
}

function excluded(element, window) {
  for (let current = element; current && current.nodeType === 1; current = current.parentElement) {
    if (SKIP_TAGS.has(current.localName?.toUpperCase()) || current.isContentEditable || elementHidden(current, window)) return true;
    if (["INPUT", "TEXTAREA", "SELECT", "OPTION"].includes(current.localName?.toUpperCase())) return true;
  }
  return false;
}

function controlExcluded(element, window) {
  for (let current = element; current && current.nodeType === 1; current = current.parentElement) {
    if (SKIP_TAGS.has(current.localName?.toUpperCase()) || current.isContentEditable || elementHidden(current, window)) return true;
  }
  return false;
}

function visibleLabelText(label, window, deadline) {
  if (controlExcluded(label, window)) return "";
  const walker = label.ownerDocument.createTreeWalker(label, window.NodeFilter.SHOW_TEXT);
  const parts = [];
  let nodes = 0;
  let length = 0;
  let node;
  while ((node = walker.nextNode())) {
    if (++nodes > 1000 || window.performance.now() > deadline) break;
    if (excluded(node.parentElement, window)) continue;
    const remaining = OBSERVATION_LIMITS.controlLabel - length - (length ? 1 : 0);
    if (remaining <= 0) break;
    const part = normalizeSpace(clip(node.nodeValue, remaining));
    if (!part) continue;
    const nextLength = length + (length ? 1 : 0) + part.length;
    parts.push(part);
    length = nextLength;
  }
  return parts.join(" ");
}

function boundedLabel(control, window, deadline) {
  const explicit = normalizeSpace(clip(control.getAttribute("aria-label"), OBSERVATION_LIMITS.controlLabel));
  if (explicit) return clip(explicit, OBSERVATION_LIMITS.controlLabel);
  const labels = control.labels || [];
  let labelCount = 0;
  let associated = "";
  for (const label of labels) {
    if (++labelCount > 32 || window.performance.now() > deadline) break;
    associated = visibleLabelText(label, window, deadline);
    if (associated) break;
  }
  if (associated) return clip(associated, OBSERVATION_LIMITS.controlLabel);
  const placeholder = normalizeSpace(clip(control.getAttribute("placeholder"), OBSERVATION_LIMITS.controlLabel));
  if (placeholder) return clip(placeholder, OBSERVATION_LIMITS.controlLabel);
  if (["button", "a"].includes(control.localName)) {
    return clip(visibleLabelText(control, window, deadline), OBSERVATION_LIMITS.controlLabel);
  }
  return "";
}

function roleFor(control) {
  const explicit = normalizeSpace(control.getAttribute("role"));
  if (explicit) return explicit.split(" ")[0];
  switch (control.localName) {
    case "a": return "link";
    case "button": return "button";
    case "textarea": return "textbox";
    case "select": return "combobox";
    case "input":
      return { checkbox: "checkbox", radio: "radio", button: "button", submit: "button", reset: "button" }[control.type] || "textbox";
    default: return "button";
  }
}

export function observeDocument(document, window, deadline, onControl = null) {
  let text = "";
  let nodeCount = 0;
  let truncated = false;
  const walker = document.createTreeWalker(document.body || document.documentElement, window.NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    if (++nodeCount > OBSERVATION_LIMITS.nodes || window.performance.now() > deadline) { truncated = true; break; }
    if (excluded(node.parentElement, window)) continue;
    const remaining = OBSERVATION_LIMITS.text - text.length;
    const raw = clip(node.nodeValue, remaining + 1);
    if (raw.length < node.nodeValue.length) truncated = true;
    const value = normalizeSpace(raw);
    if (!value) continue;
    const next = text ? `${text} ${value}` : value;
    if (next.length > OBSERVATION_LIMITS.text) { text = clip(next, OBSERVATION_LIMITS.text); truncated = true; break; }
    text = next;
  }
  const omittedFrames = document.querySelectorAll("iframe,frame").length;
  const controls = [];
  const candidates = document.createTreeWalker(document.body || document.documentElement, window.NodeFilter.SHOW_ELEMENT);
  let candidate;
  let scanned = 0;
  while ((candidate = candidates.nextNode())) {
    if (++scanned > OBSERVATION_LIMITS.nodes || window.performance.now() > deadline) { truncated = true; break; }
    if (!candidate.matches(CONTROL_SELECTOR) || controlExcluded(candidate, window)) continue;
    const control = candidate;
    if (controls.length >= OBSERVATION_LIMITS.controls) { truncated = true; break; }
    const item = { role: roleFor(control), label: boundedLabel(control, window, deadline), disabled: !!control.disabled || control.getAttribute("aria-disabled") === "true" };
    if (control.localName === "input" && control.type) item.inputType = String(control.type).slice(0, 32);
    if (control.localName === "a") {
      const link = sanitizeLink(control.href);
      if (link) item.url = link;
    }
    if (onControl) item.elementRef = onControl(control);
    controls.push(item);
  }
  return {
    documentURI: clip(String(document.documentURI || ""), OBSERVATION_LIMITS.documentURI),
    title: clip(document.title, OBSERVATION_LIMITS.title),
    text,
    controls,
    omittedFrames,
    truncated,
  };
}

export class KadastaObserveChild extends JSWindowActorChild {
  receiveMessage(message) {
    if (message?.name !== "Kadasta:ObservePage") throw new Error("Unsupported observation message");
    const protocol = this.contentWindow?.location?.protocol;
    if (!['http:', 'https:'].includes(protocol)) return { error: "UNSUPPORTED_PRINCIPAL" };
    if (this.contentWindow?.parent !== this.contentWindow) return { error: "FRAME_NOT_ALLOWED" };
    const requested = Number.isSafeInteger(message.data?.deadlineMs) ? message.data.deadlineMs : 500;
    const deadlineMs = Math.max(1, Math.min(requested, OBSERVATION_LIMITS.deadlineMs));
    return observeDocument(this.document, this.contentWindow, this.contentWindow.performance.now() + deadlineMs);
  }
}
