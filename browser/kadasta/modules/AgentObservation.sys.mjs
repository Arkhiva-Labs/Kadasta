// Pure, bounded helpers shared by the fixed read-only content actor.
export const OBSERVATION_LIMITS = Object.freeze({
  title: 512,
  text: 12000,
  controlLabel: 240,
  controls: 100,
  nodes: 24000,
  deadlineMs: 1000,
  url: 2048,
  documentURI: 8192,
});

export function clip(value, limit) {
  const text = String(value ?? "");
  if (text.length <= limit) return text;
  let end = limit;
  const code = text.charCodeAt(end - 1);
  if (code >= 0xd800 && code <= 0xdbff) end--;
  return text.slice(0, end);
}

export function sanitizeLink(value) {
  try {
    if (String(value ?? "").length > 8192) return null;
    const url = new URL(String(value));
    if (!['http:', 'https:'].includes(url.protocol)) return null;
    url.username = '';
    url.password = '';
    url.search = '';
    url.hash = '';
    return url.href.length <= OBSERVATION_LIMITS.url ? url.href : null;
  } catch {
    return null;
  }
}

export function normalizeSpace(value) {
  return String(value ?? '').replace(/\s+/gu, ' ').trim();
}
