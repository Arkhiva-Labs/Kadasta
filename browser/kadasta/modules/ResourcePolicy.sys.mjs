// Resource bounds applied by trusted AutoConfig before browser startup.
// Keep Fission and sandboxing enabled; only remove unused prelaunch capacity
// and reduce per-site worker process fan-out in the dedicated headless host.

const PRELAUNCH_PREF = "dom.ipc.processPrelaunch.enabled";
const ISOLATED_PROCESS_COUNT_PREF = "dom.ipc.processCount.webIsolated";
const RESUME_FROM_CRASH_PREF = "browser.sessionstore.resume_from_crash";

export function resourcePolicyFor(env) {
  const headless = env?.get("MOZ_HEADLESS") === "1";
  return {
    prelaunchEnabled: false,
    isolatedProcessCount: headless ? 1 : null,
    resumeFromCrash: headless ? false : null,
  };
}

export function applyResourcePolicy(env = Services.env, prefs = Services.prefs) {
  const policy = resourcePolicyFor(env);
  const defaults = prefs.getDefaultBranch("");
  defaults.setBoolPref(PRELAUNCH_PREF, policy.prelaunchEnabled);
  if (policy.isolatedProcessCount !== null) {
    defaults.setIntPref(ISOLATED_PROCESS_COUNT_PREF, policy.isolatedProcessCount);
  }
  if (policy.resumeFromCrash !== null) {
    defaults.setBoolPref(RESUME_FROM_CRASH_PREF, policy.resumeFromCrash);
  }
  return policy;
}

export const RESOURCE_POLICY_PREFS = Object.freeze({
  PRELAUNCH_PREF,
  ISOLATED_PROCESS_COUNT_PREF,
  RESUME_FROM_CRASH_PREF,
});
