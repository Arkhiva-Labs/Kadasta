import { clip, normalizeSpace, OBSERVATION_LIMITS, sanitizeLink } from "resource://kadasta/AgentObservation.sys.mjs";

const VALUE_TAGS = new Set(["input", "textarea", "select", "option"]);
const SKIP_TAGS = new Set(["script", "style", "noscript", "template", "iframe", "frame"]);
const CONTROL_ROLES = new Set(["button", "link", "textbox", "searchbox", "combobox", "listbox", "option", "checkbox", "radio", "switch", "spinbutton", "slider", "tab", "menuitem", "menuitemcheckbox", "menuitemradio", "treeitem"]);
const LANDMARKS = new Set(["main", "navigation", "complementary", "banner", "contentinfo", "form", "search", "region"]);
const VALIDITY_FLAGS = ["valueMissing", "typeMismatch", "patternMismatch", "tooLong", "tooShort", "rangeUnderflow", "rangeOverflow", "stepMismatch", "badInput", "customError"];

function parentOf(node) {
  return node.assignedSlot || node.parentElement || node.getRootNode?.().host || null;
}

function childrenOf(node) {
  if (node.nodeType === 1 && node.localName === "slot") {
    const assigned = node.assignedNodes({ flatten: true });
    if (assigned.length) return assigned;
  }
  return node.shadowRoot?.childNodes || node.childNodes || [];
}

function hidden(element, window) {
  for (let node = element, depth = 0; node?.nodeType === 1 && depth < 64; node = parentOf(node), depth++) {
    if (node.hidden || node.hasAttribute("hidden") || node.getAttribute("aria-hidden") === "true" || node.inert) return true;
    const style = window.getComputedStyle(node);
    if (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse") return true;
  }
  return false;
}

function valueText(node) {
  let element = node.nodeType === 1 ? node : parentOf(node);
  for (let depth = 0; element && depth < 64; element = parentOf(element), depth++) {
    if (VALUE_TAGS.has(element.localName) || SKIP_TAGS.has(element.localName) || element.isContentEditable) return true;
  }
  return !!element; // Refuse text when the value/ancestor boundary is unknown.
}

export function optionName(option) {
  return clip(normalizeSpace(clip(option.label, 1024)), 240);
}

function disabled(element) {
  // Native matching handles disabled fieldsets, their first legend exception,
  // and disabled optgroups. ARIA/inert inheritance follows composed parents.
  if (element.matches(":disabled")) return true;
  for (let node = element, depth = 0; node && depth < 64; node = parentOf(node), depth++) {
    if (node.inert || node.getAttribute?.("aria-disabled") === "true") return true;
  }
  return false;
}

function attr(element, name, limit = 240) {
  return normalizeSpace(clip(element.getAttribute(name), limit));
}

function readText(root, context, allowHidden = false) {
  const stack = [{ node: root, depth: 0 }];
  const seen = new Set();
  let text = "", count = 0;
  while (stack.length && count++ < 512 && context.window.performance.now() <= context.deadline) {
    const { node, depth } = stack.pop();
    if (seen.has(node) || depth > 64 || valueText(node)) continue;
    seen.add(node);
    const element = node.nodeType === 1 ? node : parentOf(node);
    if (!allowHidden && element && hidden(element, context.window)) continue;
    const raw = node.nodeType === 3 ? node.nodeValue : node.localName === "img" ? node.getAttribute("alt") : "";
    if (raw) {
      text = normalizeSpace(`${text} ${clip(raw, 241 - text.length)}`);
      if (text.length >= 240) return clip(text, 240);
    }
    const children = childrenOf(node);
    for (let index = Math.min(children.length, 512 - count) - 1; index >= 0; index--) stack.push({ node: children[index], depth: depth + 1 });
  }
  return clip(text, 240);
}

function referencedText(element, attribute, context) {
  const root = element.getRootNode();
  const ids = attr(element, attribute, 1024).split(/\s+/u).filter(Boolean).slice(0, 16);
  let text = "";
  for (const id of ids) {
    const target = root.getElementById?.(id);
    if (target) text = clip(normalizeSpace(`${text} ${readText(target, context, true)}`), 240);
    if (text.length >= 240) break;
  }
  return text;
}

function accessibleName(element, context, includeContents = true) {
  const labelled = referencedText(element, "aria-labelledby", context);
  if (labelled) return labelled;
  const aria = attr(element, "aria-label");
  if (aria) return aria;
  let labels = "";
  for (let index = 0; index < Math.min(element.labels?.length || 0, 8); index++) labels = clip(normalizeSpace(`${labels} ${readText(element.labels[index], context, true)}`), 240);
  if (labels) return labels;
  if (element.localName === "input" && ["button", "submit", "reset", "image"].includes(element.type)) {
    return clip(normalizeSpace(element.value || element.alt || ({ submit: "Submit", reset: "Reset" }[element.type]) || ""), 240);
  }
  return (includeContents ? readText(element, context) : "") || attr(element, "placeholder") || attr(element, "title");
}

function roleOf(element) {
  const explicit = attr(element, "role", 64).split(" ").find(role => CONTROL_ROLES.has(role) || LANDMARKS.has(role) || role === "heading");
  if (explicit) return explicit;
  if (element.localName === "a" && element.hasAttribute("href")) return "link";
  if (element.localName === "button") return "button";
  if (element.localName === "select") return element.multiple || element.size > 1 ? "listbox" : "combobox";
  if (element.localName === "textarea" || element.isContentEditable) return "textbox";
  if (element.localName === "input") {
    if (["hidden", "file"].includes(element.type)) return null;
    return ({ checkbox: "checkbox", radio: "radio", button: "button", submit: "button", reset: "button", image: "button", search: "searchbox", number: "spinbutton", range: "slider" })[element.type] || "textbox";
  }
  if (/^h[1-6]$/u.test(element.localName)) return "heading";
  return ({ main: "main", nav: "navigation", aside: "complementary", header: "banner", footer: "contentinfo", form: "form", search: "search" })[element.localName] || null;
}

function groupName(element, context) {
  for (let node = parentOf(element), depth = 0; node && depth < 64; node = parentOf(node), depth++) {
    if (node.localName === "fieldset") {
      const legend = [...node.children].find(child => child.localName === "legend");
      return accessibleName(node, context, false) || (legend ? readText(legend, context) : "");
    }
    if (node.getAttribute?.("role") === "group") return accessibleName(node, context, false);
  }
  return "";
}

function controlDescriptor(element, role, context, formInfo) {
  const name = accessibleName(element, context);
  const described = referencedText(element, "aria-describedby", context);
  const validity = element.validity;
  const invalidAttribute = element.getAttribute("aria-invalid");
  const item = {
    role, name, label: name,
    description: described || attr(element, "aria-description"),
    disabled: disabled(element), readOnly: !!element.readOnly || element.getAttribute("aria-readonly") === "true",
    required: !!element.required || element.getAttribute("aria-required") === "true",
    invalid: !!(validity && !validity.valid) || (invalidAttribute !== null && !["false", ""].includes(invalidAttribute)),
    validationErrors: validity ? VALIDITY_FLAGS.filter(flag => validity[flag]) : [],
    formId: formInfo?.formId || null, formName: formInfo?.name || null,
    groupName: groupName(element, context), editable: !!element.isContentEditable || element.localName === "textarea" || element.localName === "input",
  };
  if (element.localName === "input") item.inputType = clip(element.type, 32);
  if (element.localName === "a") { const url = sanitizeLink(element.href); if (url) item.url = url; }
  if (["checkbox", "radio", "switch", "menuitemcheckbox", "menuitemradio"].includes(role)) {
    if (element.localName === "input") item.checked = element.indeterminate ? "mixed" : !!element.checked;
    else if (element.getAttribute("aria-checked") === "mixed") item.checked = "mixed";
    else if (element.hasAttribute("aria-checked")) item.checked = element.getAttribute("aria-checked") === "true";
  }
  if (element.hasAttribute("aria-expanded")) item.expanded = element.getAttribute("aria-expanded") === "true";
  if (element.hasAttribute("aria-selected")) item.selected = element.getAttribute("aria-selected") === "true";
  if (element.localName === "select") {
    item.multiple = element.multiple;
    item.optionCount = element.options.length;
    item.options = [];
    for (let index = 0; index < Math.min(element.options.length, 64); index++) {
      const option = element.options[index];
      item.options.push({ index, label: optionName(option), selected: option.selected, disabled: disabled(option) });
    }
    item.optionsTruncated = item.optionCount > item.options.length;
  }
  if (typeof element.maxLength === "number" && element.maxLength >= 0) item.maxLength = element.maxLength;
  return item;
}

export function observeSemanticDocument(document, window, deadline, onControl = null) {
  const context = { window, deadline };
  const controls = [], forms = [], headings = [], landmarks = [];
  const formMap = new Map();
  const stack = [{ node: document.documentElement, depth: 0 }];
  const seen = new Set();
  let text = "", nodes = 0, truncated = false, controlsTruncated = false, omittedFrames = 0;
  function ensureForm(form) {
    if (!form) return null;
    let info = formMap.get(form);
    if (!info) {
      info = { formId: `form-${formMap.size + 1}`, name: accessibleName(form, context, false) || attr(form, "name"), method: clip(form.method || "get", 16) };
      const action = sanitizeLink(form.action); if (action) info.action = action;
      formMap.set(form, info);
      if (forms.length < 64) forms.push(info); else truncated = true;
    }
    return info;
  }
  while (stack.length) {
    if (++nodes > OBSERVATION_LIMITS.nodes || window.performance.now() > deadline) { truncated = true; controlsTruncated = true; break; }
    const { node, depth } = stack.pop();
    if (!node || seen.has(node)) continue;
    seen.add(node);
    if (depth > 64) { truncated = true; controlsTruncated = true; continue; }
    if (node.nodeType === 3) {
      if (valueText(node) || hidden(parentOf(node), window)) continue;
      const remaining = OBSERVATION_LIMITS.text - text.length;
      if (remaining <= 0) { truncated = true; continue; }
      const raw = clip(node.nodeValue, Math.max(remaining + 1, 0));
      if (raw.length < node.nodeValue.length) truncated = true;
      const value = normalizeSpace(raw);
      if (value) { const joined = normalizeSpace(`${text} ${value}`); if (joined.length > OBSERVATION_LIMITS.text) truncated = true; text = clip(joined, OBSERVATION_LIMITS.text); }
      continue;
    }
    if (node.nodeType === 1) {
      if (node.localName === "iframe" || node.localName === "frame") omittedFrames++;
      if (hidden(node, window) || SKIP_TAGS.has(node.localName)) continue;
      const role = roleOf(node);
      if (node.localName === "form") ensureForm(node);
      if (role === "heading") {
        const level = /^h[1-6]$/u.test(node.localName) ? Number(node.localName[1]) : Number(attr(node, "aria-level", 2)) || 2;
        if (headings.length < 128) headings.push({ level, name: accessibleName(node, context) }); else truncated = true;
      }
      if (LANDMARKS.has(role)) {
        if (landmarks.length < 64) landmarks.push({ role, name: accessibleName(node, context, false) }); else truncated = true;
      }
      if (CONTROL_ROLES.has(role)) {
        if (controls.length < OBSERVATION_LIMITS.controls) {
          const item = controlDescriptor(node, role, context, ensureForm(node.form));
          if (onControl) item.elementRef = onControl(node, item);
          controls.push(item);
        } else { truncated = true; controlsTruncated = true; }
      }
      if (VALUE_TAGS.has(node.localName) || node.isContentEditable) continue;
    }
    const children = childrenOf(node);
    const limit = Math.min(children.length, OBSERVATION_LIMITS.nodes - nodes);
    if (limit < children.length) { truncated = true; controlsTruncated = true; }
    for (let index = limit - 1; index >= 0; index--) stack.push({ node: children[index], depth: depth + 1 });
  }
  return { kind: "kadasta.semantic-dom", version: 1,
    documentURI: clip(document.documentURI, OBSERVATION_LIMITS.documentURI), title: clip(document.title, OBSERVATION_LIMITS.title),
    text, controls, forms, headings, landmarks, omittedFrames, controlsTruncated, truncated };
}
