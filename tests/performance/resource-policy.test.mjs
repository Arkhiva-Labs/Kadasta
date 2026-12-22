import assert from "node:assert/strict";
import test from "node:test";
import {
  applyResourcePolicy,
  resourcePolicyFor,
  RESOURCE_POLICY_PREFS,
} from "../../browser/kadasta/modules/ResourcePolicy.sys.mjs";

const env = (value) => ({ get: (name) => name === "MOZ_HEADLESS" ? value : undefined });

test("user host disables prelaunch without changing per-site isolation", () => {
  assert.deepEqual(resourcePolicyFor(env(undefined)), {
    prelaunchEnabled: false,
    isolatedProcessCount: null,
    resumeFromCrash: null,
  });
});

test("headless worker bounds per-site process fan-out while retaining Fission", () => {
  assert.deepEqual(resourcePolicyFor(env("1")), {
    prelaunchEnabled: false,
    isolatedProcessCount: 1,
    resumeFromCrash: false,
  });
});

test("applyResourcePolicy writes only the intended resource prefs", () => {
  const writes = [];
  const prefs = {
    getDefaultBranch: (root) => {
      assert.equal(root, "");
      return {
        setBoolPref: (name, value) => writes.push([name, value]),
        setIntPref: (name, value) => writes.push([name, value]),
      };
    },
  };
  applyResourcePolicy(env("1"), prefs);
  assert.deepEqual(writes, [
    [RESOURCE_POLICY_PREFS.PRELAUNCH_PREF, false],
    [RESOURCE_POLICY_PREFS.ISOLATED_PROCESS_COUNT_PREF, 1],
    [RESOURCE_POLICY_PREFS.RESUME_FROM_CRASH_PREF, false],
  ]);
});
