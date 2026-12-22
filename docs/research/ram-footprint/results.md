# RAM verification results — 22 October 2026

The tested build started with its independent worker turned off. In four fresh public-launch
snapshots it used **266.6–273.6 MiB Windows USS** and **573.4–578.5 MiB private
commit**. These are early startup snapshots, not a sustained idle guarantee.

Three fresh sessions completed all five memory phases. Stopping the worker reduced
registered-tree USS by **224.8–381.2 MiB (31.9–53.5%)** across six paired stops.
Private commit fell by **452.2–603.9 MiB (36.6–48.9%)**. The six comparisons are
repeated transitions within three sessions, not six independent trials.

After worker use, stopped-state medians ranged **283.4–480.1 MiB USS** and
**578.5–784.1 MiB commit**. Kadasta is therefore **not consistently below 300 MiB**.
The active-worker medians remained 601.4–722.2 MiB USS and 1,095.3–1,236.3 MiB
commit. The optimization removes an unused engine; it does not eliminate the
cost of running two engines.

## Full phase medians

Each cell below is a median of two complete snapshots, at least one second apart.
Units are MiB. All samples keep the same ready user host within that session.

| Session | Standby | First active | First stopped | Restarted | Final stopped |
| --- | ---: | ---: | ---: | ---: | ---: |
| a-v4 USS | 302.1 | 616.2 | 296.6 | 713.1 | 331.9 |
| b-v4 USS | 320.0 | 722.2 | 351.8 | 705.0 | 480.1 |
| b-v6 USS | 389.7 | 601.4 | 283.4 | 680.3 | 439.0 |
| a-v4 commit | 606.5 | 1,113.6 | 594.5 | 1,235.8 | 631.9 |
| b-v4 commit | 627.2 | 1,225.1 | 654.9 | 1,236.3 | 784.1 |
| b-v6 commit | 710.5 | 1,095.3 | 578.5 | 1,193.9 | 740.0 |

The early public-launch snapshots above are separate from these later phase
medians. Startup/background activity and fixed phase timing cause substantial
variation; selecting only the smallest value would misrepresent that variation.

## Validation outcome

- Passed: 8 Rust tests, 10 JavaScript tests, 6 native lifecycle scenarios, 8 built-in
  UI pages. The native suite verified existing explicit worker-login persistence,
  separate profiles, Fission/content sandbox, and Windows job cleanup.
- Three measured cycles each completed two Start/Stop generations with different
  worker PIDs, the same ready user PID, and zero reported worker-job processes
  when off. Snapshots include all registered rooted descendants and consoles.
- The final b-v6 run closed normally and recorded both final Windows jobs empty.
  A subsequent read-only scan found no assembled Kadasta host/runtime processes.
- **Overall storage acceptance failed.** In b-v6, the restarted worker received
  the persisted synthetic cookie, while `localStorage.getItem('kadasta_ram_probe')`
  returned null after the first generation had set it. User observations contained
  neither the worker cookie nor its storage value.

This distinguishes preserved existing login state from durability of a new write
immediately followed by Stop. The current Stop path terminates the job. Pending
storage flush is a plausible explanation, not a demonstrated root cause. An extra
worker page observation with an empty cookie jar was also recorded; beacons are
not mapped to processes/contexts, so its cause remains unresolved.

The method's full acceptance criterion is unmet; none of the memory-cycle runs is
reported as an overall pass. Memory snapshots remain valid phase observations.
The next production investigation should establish graceful worker shutdown with
a bounded termination fallback and repeat the fresh-write persistence case.
No such production change was made under the unchanged-app sampler allowance.

## Ego and measurement limits

The final read-only Ego snapshot used the same psutil accounting route and found
11 existing processes, **316.6 MiB USS**, **843.8 MiB private commit**, and 889.8 MiB
summed working set. Ego's workload was untouched and unmatched. These figures do
not establish general browser superiority. No Ego launch, tabs, navigation,
profile databases, or personal site data were used.

USS measures unique resident pages and excludes shared pages. Summed working set
is retained in the raw data but can double-count shared pages. The measured set
is the registered process-tree closure, not an independently queried Windows job
membership list. PID/creation-time sets must be stable around memory collection;
missing roots, inaccessible processes, or changing populations reject a snapshot.
Only first complete observations are used; invalid attempts stay in the reports.

These are short, exploratory loopback-page checks with five-second phase holds.
Readiness means a host registered; it does not establish a quiescent page or storage
flush. Different workload, caching, startup activity and sampling time affect RAM.
No caches were purged or working sets trimmed. No CPU improvement is inferred.

## Execution and evidence

The v2/v3 pairs stopped before lifecycle measurements at an invalid count gate.
The v4 pair completed phase measurements but failed a later unspecified storage
assertion. The a-v5 diagnostic was interrupted by a transient Windows metadata-read
sharing error; its partial cycle is excluded from full-phase comparisons. The last
b-v6 repair retained observations, named assertions, and bounded JSON-read retries
(29 retries in that run), identifying the storage failure above.

The standing repair allowance was exhausted by a-v4, b-v4, a-v5, and b-v6: four runs,
each below 60 seconds, within 16 allowed browser-parent starts. The approved b-v5
plan was never executed and was superseded by b-v6. No counters were reset and no
further target execution is included in that allowance.

Raw observations, diagnostics and UI captures stay local under
`artifacts/performance/ram-footprint/`. Native reports stay in `artifacts/runtime/`.

- [Offline summary script](../../../tooling/performance/summarize_ram.mjs)
