# Ego compatibility reference: Windows first

This optional development tool reconstructs the public Ego SDK's native
`globalThis.ego` boundary over an owned stock Chromium process. It is a reference
for behavior and contract development; Kadasta's browser host remains Gecko.
No Kadasta agent command or existing worker is enabled by this tool. Native
worker navigation, click and fill are available separately through the
[Rust agent CLI](../../docs/agent-usage.md).

Implementation order: prove bounded Windows behavior, map the required
operations onto Kadasta's Gecko host, then qualify native Ubuntu behavior.
The current reference has passed synthetic Windows checks; native Ubuntu has
not been exercised.

## Prepare the pinned public SDK

Requires Node.js 22.13+ and an existing Chrome/Chromium executable. No global
package installation or browser download is performed. The SDK source commit,
bundle hash and license notices are pinned in `upstream/ego-sdk.lock.json`.
Compiled SDK files live under ignored `.upstream/ego-sdk/`.

Stage a prepared directory containing `ego-sdk.mjs`, `LICENSE`, `ACORN-LICENSE`
and `PROVENANCE.md`:

```powershell
node tooling/ego-compat/stage-sdk.mjs --from="C:/absolute/path/to/prepared-sdk"
```

The prepared SDK is the MIT public runtime built at commit
`aecc5831fc5a9ea01a078b632185992a3a7ac448`. It uses the upstream build after
`npm ci --ignore-scripts`; a scratch build-script normalization handles CRLF
guide frontmatter, as disclosed in the pinned provenance. Rebuilding on a
different checkout may produce different guide bytes. Review that change and
update the pin deliberately; the loader never silently accepts a new bundle.
The loader verifies all pinned bytes before importing the SDK.

## Windows checks

From the repository root:

```powershell
node --test tests/ego-compat/bridge.test.mjs
node tooling/ego-compat/smoke.mjs --browser="C:/Program Files/Google/Chrome/Application/chrome.exe" --work="$PWD/work/ego-compat" --report="$PWD/artifacts/ego-compat/windows-smoke.json"
node tooling/ego-compat/run.mjs --browser="C:/Program Files/Google/Chrome/Application/chrome.exe" --work="$PWD/work/ego-compat" --script="$PWD/tooling/ego-compat/example.mjs"
```

The smoke test uses an original loopback fixture and new owned browser state.
It checks SDK navigation, form input/click, snapshots and refs, screenshots,
reload storage, task-context separation, cross-task rejection, handoff gating,
SDK finish and normal browser cleanup. User profiles, credentials and existing
browser sessions are not selected. The command needs the actual browser
executable; wrapper scripts and Snap/Flatpak launchers remain unqualified.

## Boundaries and next Gecko milestone

The reference has ephemeral per-task Chromium contexts and no persistent
broker. Snapshots cover single-frame `full_page` content; viewport, subtree
and multi-frame snapshots fail explicitly. Exact Ego snapshot parity, native
dialogs, transfers, visible task-space UI and physical user takeover remain
unqualified. Handoff here verifies the adapter state machine only.

The existing `browser/kadasta/modules/GeckoAdapter.sys.mjs` currently dispatches
`describe_host` and `list_pages`. Its UUID page IDs, human ownership and
`kadasta.host/0` framed bridge are not Chromium's target/session model.
The next bounded Gecko slice is a read-only page observation through that
existing host bridge, with a synthetic fixture and `agentDispatchEnabled`
remaining false. Navigation/input, persistent worker identity, snapshots and
refs then need native Gecko implementations before SDK compatibility can be
claimed for Kadasta itself.

Trusted scripts run with normal Node/OS privileges. This tool is not a sandbox
or security certification; scripts should return normally for owned-browser
cleanup. Process-crash recovery and native Ubuntu lifecycle still need tests.
