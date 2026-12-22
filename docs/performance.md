# Resource usage: local Windows measurements

The current Windows default uses agent-owned pages in the human Gecko process
and shares its live profile. The optional isolated mode uses a separate headless
worker. See [current status](status.md) and [agent usage](agent-usage.md).

The measurements and execution notes below describe earlier **isolated-worker
builds** and retain their original scope/results, including unresolved findings.
They are not a matched benchmark of the current shared-profile mode. References
to the "normal launcher" or "latest rebuild" below refer to those historical runs.

## On-demand worker: measured savings, storage check unresolved

The normal launcher now starts only the visible user browser. Use **Start worker**
in the task monitor when needed; **Stop worker** releases the worker's owned
Windows process tree, while the user browser stays open. Start can then launch a
new worker generation using the same dedicated persistent profile. The first
worker task pays engine startup latency.

An explicit `--worker-url` retains eager startup for existing callers. Native
`--eager-worker` starts a blank worker immediately; `--defer-worker` defers an
explicit URL. Explicit worker-login mode still starts its visible login host.
General agent task dispatch remains disabled in this prototype.

The release executable and overlay are assembled. On 22 October 2026, the approved
checks passed 8 Rust tests, 10 JavaScript tests, 6 native lifecycle scenarios, and
all 8 built-in UI pages. Native checks retain the separate persistent login,
Fission, content sandbox, and owned-process cleanup.

The v2 and v3 RAM probes stopped before their lifecycle cycles at a process-count
check. Parent/image records exposed the console lineages, but neither parentage
nor a periodically written job count proves atomic job membership. The v4 sampler
instead records the full registered process-tree closure, including consoles,
and requires stable PID/creation-time sets around each snapshot. Missing required
roots and memory-read errors remain incomplete; job counts stay diagnostic.

The [RAM results](research/ram-footprint/results.md) record three complete fresh
memory cycles plus a partial diagnostic. Early public launches measured
266.6–273.6 MiB unique resident memory (Windows USS) and 573.4–578.5 MiB private
commit. Across six paired Stop transitions, USS fell 224.8–381.2 MiB (31.9–53.5%)
and private commit fell 452.2–603.9 MiB. After worker use, off-state medians ranged
283.4–480.1 MiB USS, so a persistent sub-300-MiB footprint is not established.

Overall memory-cycle acceptance remains failed: the last run preserved its cookie
and user isolation but a new worker localStorage write did not survive Stop/Start.
It recorded normal final cleanup with both jobs empty. Stop currently terminates
the job; a graceful shutdown/flush investigation remains necessary before claiming
full persistence validation. The unchanged-app sampler allowance is exhausted.

The older before/after measurements below concern two active hosts and a different
page fixture; they are not a matched baseline for these new absolute numbers.

## Implemented changes

- Disable speculative content-process prelaunch. Content processes are created when needed. This trades some process-creation latency on a new browsing context for lower idle memory.
- Limit the headless worker to one isolated content process per site. This does not combine different sites or disable Fission. The visible user host keeps its upstream per-site limit.
- Disable crash-tab recovery only in headless mode. The next explicit worker URL no longer restores previous worker tasks alongside the new one. Cookies and local storage remain persistent; visible user-session recovery remains enabled.
- Set resource defaults on the default preference branch. Headless settings are not saved into the profile for the next visible login session, and explicit saved user preferences take precedence.
- Send host liveness heartbeats every five seconds instead of every second. Tab changes push status immediately. The existing 30-second liveness deadline and pipe-disconnection handling remain in place.
- Deliver task status only when it changes, with a separate delivery cache per host. Write browser/manager report files only when their contents change.
- Reduce idle manager polling from ten to four wakeups per second. Incoming pipe events still wake the manager immediately.

The [Mozilla process model](https://firefox-source-docs.mozilla.org/dom/ipc/process_model.html) documents per-site isolated processes. Native diagnostics confirm Fission remains enabled and the Windows content sandbox remains at level 9 in this build.

## Before/after evidence

Measured on 21 October 2026 on Windows 11, Ryzen 9 7950X, approximately 64 GiB RAM. The same two successfully reused synthetic session profiles were measured before and after, with the full user/worker runtime and a loopback page containing 300 cards. Each idle sample lasted 12 seconds after a three-second settling period. Values below are medians of those two matched runs.

| Measurement | Before | After |
| --- | ---: | ---: |
| Private committed memory | 1,157.3 MiB | 1,052.9 MiB |
| Owned processes | 27 | 21 |
| Observed all-host readiness | 1.293 s | 1.280 s |
| Subsequent local user-page load-event completion | 15 ms | 15 ms |
| Unchanged status files rewritten during each idle sample | 3 of 3 | 0 of 3 |

The private-memory reduction is **104.4 MiB, approximately 9.0%**. Private commit is allocated private memory, not a measurement of unique resident physical RAM. Working-set sums are also recorded but can double-count shared pages. These savings cover the combined changes, including removal of unintended restored worker tabs; they do not isolate each setting's contribution.

Short CPU samples varied. Machine-normalized CPU medians were about 0.214% before and 0.184% after, but there are only two matched samples and overlapping ranges. A separate 33-second post-change idle run measured about 0.397%. This does **not** establish a reliable overall CPU-percentage improvement. The confirmed reductions are fivefold lower heartbeat frequency, fewer idle manager wakeups, and elimination of unchanged report writes. Other browser background work remains.

The 33-second run remained connected beyond the liveness deadline, retained 21 processes, left all three status files unchanged during sampling, and shut down successfully. A third old synthetic user profile failed to register both before and after the change; its failed attempts are preserved and excluded from the paired resource medians. It had pre-existing interrupted-startup/crash-recovery state. Its exact startup failure remains unresolved.

The local before, after, long-idle and comparison reports are stored under
`artifacts/performance/resource-optimization/`. Native lifecycle and UI reports
are generated separately under `artifacts/runtime/` and `artifacts/branding/`.

All sessions were owned test profiles; no personal profiles or external accounts were used. OS caches were not flushed. Navigation figures describe the local fixture, not Internet sites or JavaScript-engine benchmarks. Background/occluded pages can throttle animation callbacks, so page beacons are not treated as visible first-paint measurements. Process I/O counters include pipes/device traffic and do not directly measure physical SSD writes.

## Validation and reproduction

```powershell
node --experimental-vm-modules --test tests/performance/resource-policy.test.mjs tests/performance/runtime-reporting.test.mjs tests/runtime/wire.test.mjs
cargo test -p kadasta-runtime
cargo build --locked --release -p kadasta-runtime
uv run --no-project python tooling/stage0/prepare_windows.py --refresh-overlay
uv run --no-project python tests/runtime/smoke_windows.py
uv run --no-project --with marionette-driver python tooling/performance/benchmark_windows.py
```

The benchmark records explicitly registered host/launcher/link PIDs and descendants. This matters on Windows because browser relaunch can re-parent the actual browser process. Status-file modification time now indicates a content change, rather than a periodic heartbeat; liveness is tracked over the private runtime channel.
