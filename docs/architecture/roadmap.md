# Implementation stages and acceptance gates

The stages below preserve the original proposed plan and acceptance gates.
Use [current status and usability milestones](../status.md) for the running build
and active priorities. Prefer complete native vertical slices over empty module
scaffolds; use owned synthetic fixtures for uncertain effects.

Implementation update: the Windows build pins verified prebuilt Gecko inputs and
includes Rooms, semantic agent input/observations, shared login and a native Rust
launcher. It is not a Gecko C++ source build. Linux qualification, the general
grant/journal architecture and automatic handoff remain open.

Historical sequencing revision: [independent headless tasks](proposals/0002-headless-agent-tasks.md)
proposed separate worker hosts/profiles as the default. The current default
instead shares the human login through agent-owned pages; isolation is optional.
Automatic updates are deferred from the current usability milestone.

## Stage 0: upstream and private bridge

Pin a supported Firefox ESR source revision and apply a minimal Kadasta product overlay. Build the host on native Windows and Linux. Add a Rust sidecar that exchanges versioned bounded messages through Subprocess pipes, with independent read/write/stderr pumps. Keep the browser debugger disabled in normal launch.

**Exit:** both native targets launch one human tab, negotiate capabilities, refuse a mismatched core, survive a deliberate sidecar exit without losing human browsing, and clean up owned processes. Record exact toolchains/build flags. If parent hooks require broad engine modifications, revisit ADR 0001 before further UI work.

## Stage 1: user/agent authority and storage

Add the task lane, task-owned pages, fresh container identities, trusted scope/grant UI and host-local epoch guard. Support one task initially; grant credentials remain off remote pages. Add takeover before enabling human input on a task page. Start with host-trusted provisioning, not automated agent grant creation.

**Exit:** a task cannot observe/control another task or human tab; new task cookies/storage are separated under the declared container contract; explicit identity sharing is visible; takeover blocks old commands without waiting for the core. Task cleanup preserves human/default identities and reports incomplete cleanup. Measure actual container behavior for localStorage, IndexedDB, cache and workers before claiming coverage.

## Stage 2: durable protocol and recovery

Implement strict schemas, authenticated OS-local gateway, bounded queues, identity admission, SQLite receipt journal, same-ID receipt lookup and host/core reconciliation. Complete schemas for provisioning, handshake, events and artifact access before those surfaces are enabled. SDK/CLI consume these contracts; MCP stays a translator.

**Exit:** malformed/oversized/foreign/expired messages refuse before dispatch; duplicate identical commands return prior receipts; altered payloads conflict. Crash between durable intent, host dispatch and response yields conservative uncertainty. Disk-full/journal failure blocks new effects, while human takeover still works.

## Stage 3: semantic observations and native input

Implement fixed frame actors, native lifecycle mapping, AX/DOM observations and host input adapter. Use original fixtures for same/cross-origin frames with duplicate control names, nested scrolling, overlays, disabled controls, navigation, popup/frame replacement, BFCache and rich text input. Qualify screenshot provenance separately from semantic trees.

**Exit:** refs never route across task/frame/document/epoch; stale/ambiguous refs fail; input takes the engine path and reaches the intended hit target; unauthorized frames are omitted. Password and known secret data are excluded. Coverage/truncation and unsupported canvas/PDF/shadow content are explicit.

## Stage 4: parallelism and background execution

Add multiple independent tasks under global quotas, fair per-task scheduling, identity exclusion and bounded rendering leases. Observe human foreground behavior while tasks run covered/hidden/minimized. Test desktop suspend/resume and native Linux display modes.

**Exit:** same correctness contract across qualified states, or explicit suspension. No task steals focus or silently hangs. Record queue/input/observation spans and complete process-tree resource measurements. Do not globally disable throttling and infer success from one foreground run.

## Stage 5: product distribution and stronger separation

Qualify the installer/package update path, host/core compatibility, profile/journal migrations, recovery and concrete website workflows. Add optional dedicated-profile worker instances with their own window and explicit lifecycle; do not represent them as an already working cross-profile embedded lane. Revisit full application isolation only with a defined OS-principal/VM threat model.

**Exit:** matched native packages pass the boundary fixtures, update failure/recovery preserves user data, required website workflows pass, and every advertised capability identifies its evidence/build scope. Stage 5 is required before general arbitrary authenticated browsing is advertised.

## Cross-stage failure fixtures

| Boundary | Adversarial condition | Required behavior |
|---|---|---|
| Dispatch | Takeover during queue, scroll or before mouse/key dispatch | No new old-epoch dispatch after host barrier; existing effects remain honestly classified |
| Remote effects | Synthetic server commits after local timeout | `outcome-uncertain`; no automatic second submission |
| Observation | Identical frame-local IDs, document reuse, detached target | Unique qualified target or refusal; never guess by matching text |
| Storage | Container disabled, task ID reused, cleanup interrupted | Disable unsupported mode; never fall back to human/default identity |
| IPC | Partial/oversized frame, duplicate JSON key, stderr flood, dead reader | Bounded refusal/cleanup; no deadlock or parent UI blocking |
| Recovery | Parent/core restart and retained old grant | New boot/epoch, no silent resume, receipt history preserved |
| Policy | Redirect/frame origin changes between resolution and input | Final host recheck refuses newly forbidden action |
| Gateway | Wrong SID/UID, stale endpoint, credential replay | Refuse before task data/dispatch; retain same-user threat limitation |

## Performance experiment

Fix native hardware/OS, upstream/core builds, viewport/device scale, content revision, input semantics, storage/cache conditions and postconditions. Separate cold startup, warm scripted tasks and model-driven workflows. Counterbalance order and record every failure/intervention; only compare speed among workflows satisfying equivalent correctness and isolation.

After a small harness diagnostic, predeclare a repeated sample (initial candidate: 30 warm repetitions per state) and report raw durations, median and tail estimates with sample limitations. A small p95 is unstable. Use web responsiveness benchmarks only as secondary diagnostics; they do not include our broker/model loop.

Measure all attributable host/core/content/service processes: private committed memory, private working set, peaks, post-cleanup retained memory, CPU/GPU activity and shared/GPU accounting separately. Compare idle browser, one/four task configurations, human tabs and mixed activity. Package size is not RAM usage. Do not weaken sandboxing or omit required features to improve a benchmark.

Report observation/request/response bytes and tool round trips. Token estimates name the tokenizer; actual provider token usage remains null without provider data. No general superiority claim follows from one synthetic checkout or an earlier Ego timing result.

## Current completion boundary

Windows native fixtures cover the private bridge, runtime lifecycle, Rooms/UI,
agent browsing/forms, shared storage and native/portable launch. Their precise
scope and reports are listed in [current status](../status.md). The full
Windows/Linux gate has not passed. Neither schema checks nor these bounded local
fixtures establish general task security, arbitrary-site reliability or a current
shared-mode performance advantage.
