import test from "node:test";
import assert from "node:assert/strict";
import { clip, normalizeSpace, sanitizeLink, OBSERVATION_LIMITS } from "../../browser/kadasta/modules/AgentObservation.sys.mjs";

test("observation link sanitizer strips credentials and tracking components", () => {
  assert.equal(sanitizeLink("https://user:secret@example.test/a?token=1#fragment"), "https://example.test/a");
  assert.equal(sanitizeLink("javascript:alert(1)"), null);
  assert.equal(sanitizeLink("data:text/html,secret"), null);
});

test("observation text helpers preserve Unicode and apply caps", () => {
  assert.equal(normalizeSpace("  Kadasta\n\tRooms  世界  "), "Kadasta Rooms 世界");
  assert.equal(clip("x".repeat(OBSERVATION_LIMITS.title + 1), OBSERVATION_LIMITS.title).length, OBSERVATION_LIMITS.title);
  const boundary = clip("x".repeat(OBSERVATION_LIMITS.title - 1) + "😀", OBSERVATION_LIMITS.title);
  assert.equal(boundary.length, OBSERVATION_LIMITS.title - 1);
  assert.doesNotMatch(boundary, /\ud800|\udc00/u);
});
