# Independent headless agent tasks

Date: 2026-10-21. Status: **proposed design; no runtime changes**. Author: Opheline, for the maintainer.

Current implementation note (2026-10-29): the Windows default uses agent-owned
pages in the human browser's live profile so both share one sign-in. A separate
headless profile remains available with `--isolated-worker`. This historical
proposal does not describe the current default; see [agent usage](../../agent-usage.md).

Requirement: users browse normally while agents work in separate, headless browsing state. This revises the original same-host task-container direction in the [architecture](../README.md), [security model](../security.md) and [roadmap](../roadmap.md) if adopted. It preserves the working [Stage 0 bridge](../../stage0-windows.md). It is not an accepted ADR or a claim that task isolation/grants already work.

## Recommendation

Use one visible Gecko host for human browsing and a dedicated **headless Gecko host with its own profile for each active agent task**. A Rust runtime manager owns worker lifecycle, scoped grants, a bounded scheduler and durable task records. Agent tabs in the visible UI are task monitors, not agent control over human tabs.

Start with one active worker, a queue and synthetic websites. Increase concurrency only after state, authority, cleanup and foreground responsiveness tests pass. A separate OS/VM execution backend remains an option when the threat model requires it.

## Evidence and limits

| Anchor | Inspected material | What it establishes |
|---|---|---|
| E1 | [Original architecture](../README.md), [roadmap](../roadmap.md) | Original proposal uses task container identities within the human host/profile. It does not satisfy the newly explicit independent headless host requirement. |
| E2 | [Windows smoke fixture](../../../tests/stage0/smoke_windows.py), [launcher](../../../tooling/stage0/launch_windows.py), [adapter](../../../browser/kadasta/modules/GeckoAdapter.sys.mjs) | Recorded native Windows headless handshake, host/page introspection and failure/shutdown cases. `agentDispatchEnabled` is false. No task actions, grants, simultaneous human/agent operation or Linux qualification. This design review did not rerun the native tests. |
| E3 | Perplexity, [Making SPACE](https://www.perplexity.ai/en-GB/hub/blog/making-space-secure-and-efficient-runtimes-for-long-running-agents) | Official vendor description, accessed through indexed official text because direct page fetch failed. Architectural inspiration, not an independently verified security or performance result. |

SPACE describes a control plane, node services and a VM guest daemon, with explicit sandbox lifecycle, external credential controls and snapshot-based recovery. Its copy-on-write storage and warm templates address provisioning cost. Kadasta can borrow separation of control from execution and explicit lifecycle accounting. Its proposed local Gecko workers do not inherit SPACE's VM boundary, full-memory snapshots, storage backend or reported timings. All mechanisms below are Kadasta proposals unless E2 explicitly covers them.

## User tabs and agent tabs

| Surface | Meaning | Allowed interaction |
|---|---|---|
| User tabs | Ordinary tabs in the visible human profile | User input; no agent enumeration, observation or control by default |
| Agent task tab | Trusted monitor for a task and its logical worker pages | Start, inspect, approve a bounded request, pause actions, stop, export a result |
| Worker page | Real browsing context inside that task's headless host | Only the task's granted operations and origins; no desktop focus/input injection |

A task may own several pages, such as search results and a report page. The task is the lifetime/authority boundary; a page tab is not a separate sandbox. Selecting an agent task tab never activates a worker window or changes page ownership. It displays status, current origin, identity label, grant expiry, latest timestamped preview, receipts and pending decisions.

Example: the maintainer edits a document in a user tab while a research task reads three explicitly allowed public sites in its own headless profile. The research task cannot discover the document tab. The maintainer can inspect its last preview without stopping either workflow. An upload request waits for a scoped decision instead of accessing arbitrary user files.

The monitor renders screenshots as images and observations as inert, escaped data. Website content cannot create trusted grant buttons or execute inside product chrome. Preview generation is rate-limited and demand-driven; opening a monitor does not grant additional page-content export to a model.

## Process ownership

```mermaid
flowchart TB
  User[User] --> UI[Visible Gecko host: human profile and user tabs]
  UI --> Monitor[Trusted task monitors and grant UI]
  Monitor <-->|Private host link| Manager[Rust runtime manager]
  Agent[External agent SDK / CLI] -->|Separate authenticated gateway| Manager
  Manager --> Journal[Task journal / grants / resource admission]
  Manager -->|Private worker link| A[Headless Gecko task A: profile A]
  Manager -->|Private worker link| B[Headless Gecko task B: profile B]
  A --> GuardA[Local grant and epoch guard]
  GuardA --> PagesA[Task A pages / content processes]
  B --> GuardB[Local grant and epoch guard]
  GuardB --> PagesB[Task B pages / content processes]
```

The runtime manager launches and records owned process trees and profile leases. It never attaches to an arbitrary Firefox process. User and worker modes are immutable for a host boot; a worker cannot attach a human profile or change itself into the user host. Reject concurrent opens of the same profile, symlink/reparse escapes and ambiguous ownership rather than falling back to a default Firefox profile.

Stage 0 currently starts `kadasta-core` as a child of each Gecko host. That child cannot supervise/restart its own parent. Introduce a Rust `kadasta-runtime` entrypoint that owns hosts; retain the existing inherited Gecko-to-Rust pipe as a per-host engine link. A small, fixed-role link helper can connect to the manager through OS-protected IPC. It authenticates its launch assignment and boot identity. It has no independent grant-issuing authority. Do not start a second coordinator inside every host or create a restart loop between parent and child.

Separate protocol roles are required: UI decisions, worker events, engine dispatch and external agent commands. The external gateway cannot claim to be a privileged worker or fabricate host observations. Every worker link is bound to its exact task, profile lease and boot. Initial registration must support the required version/capabilities before dispatch is enabled. Current `kadasta.host/0` remains unchanged until a new typed contract is implemented.

Workers use fixed engine APIs and actors for page-scoped input; they must not use global mouse/keyboard injection, user clipboard, active-window selection or the human browser's debugging endpoint. A host-local guard admits each operation independently of the agent SDK and checks lease, epoch, origin/document and budget immediately before dispatch.

## What a task container contains

Use **task environment** for the framework object. Keep Firefox container identities as a separate Gecko concept.

```text
TaskEnvironment
  task_id, principal_id, desired_state
  worker_boot_id, profile_lease, backend_kind
  profile_directory, artifact_directory
  identity_binding, owned_page_registry
  grant_revision, ownership_epoch, execution_lease
  resource_budget, effect_receipts, recovery_checkpoint
```

Each default environment has a fresh dedicated profile, a private artifact root, a worker process tree and narrowly granted pages. It shares the installed read-only browser binaries. It does not copy the human profile, cookies, extensions, saved passwords or browsing history. Firefox containers can later partition supported storage *within* a worker; they are not the primary task isolation boundary.

| Boundary | Proposed first backend | Limit |
|---|---|---|
| Browsing storage and settings | Dedicated profile per task | Must qualify cookies, localStorage, IndexedDB, cache, service workers, permissions, history and cleanup |
| UI and focus | Separate headless host | Does not eliminate CPU, memory, network or GPU contention |
| Browser crash | Separate parent/process tree | OS/resource-wide failures can still affect the human host |
| Host filesystem / same-user code | Broker-mediated artifact APIs | Same-user privileged compromise can still read other files; a directory/profile is not an OS sandbox |
| Network | Operation/origin admission first; separately qualified egress backend later | Navigation scopes alone do not constrain every request made by page scripts, subresources, DNS or browser services |
| Arbitrary untrusted code | Unsupported in the initial browser-worker backend | Requires an independently qualified restricted principal/VM backend |

Keep isolation capabilities explicit in backend metadata. If a task requests strict egress or filesystem containment and the backend cannot enforce it, refuse admission. Do not silently translate it to a weaker browsing-origin rule. Windows named-pipe DACLs and Linux runtime-directory/socket ownership are different implementations, not interchangeable permission bits. Neither protects against a fully compromised process with the same user privileges.

Anonymous workers are the first slice. Authentication comes later through a trusted login flow into the *task profile*. Any interactive login may require the controlled headed handoff below. Reusing an identity requires explicit consent and serialization where tasks share it; do not clone the human profile as a login shortcut. An external secret store can keep long-lived credentials out of observations/logs, but authenticated browser cookies and page tokens can still exist in the worker. No claim of zero credentials in browser memory.

Separate profiles also do not isolate a remote account. Two sessions can modify the same server-side document or shopping cart. Declare shared account bindings, serialize known conflicting tasks and report unresolved external races.

## Scoped grants

Agents request scope. The trusted user surface or an explicit user-authored policy issues it. Website text and model output cannot approve, expand or renew grants. Headless operation does not imply unattended consent.

Illustrative internal grant record, **not a new implemented wire schema or bearer token**:

```json
{
  "grantId": "grant-research-17",
  "principalId": "local-research-agent",
  "connectionBinding": "gateway-session-reference",
  "taskId": "task-17",
  "profileLeaseId": "profile-lease-17",
  "workerBootId": "boot-17",
  "ownershipEpoch": 3,
  "policyRevision": 1,
  "pages": {"creation": "within-task", "maximum": 4},
  "topLevelOrigins": ["https://example.org"],
  "frameOrigins": ["https://example.org"],
  "operations": ["navigate", "observe", "read_text", "scroll"],
  "identity": "anonymous-task-profile",
  "artifacts": {"writeNamespace": "task-17/results", "readInputs": []},
  "observationExport": "local-client-only",
  "expiresAt": "2026-10-21T12:00:00Z",
  "budgets": {"commands": 200, "wallSeconds": 600, "artifactBytes": 10485760}
}
```

Production identifiers/bindings are opaque and non-reusable. Monotonic deadlines supplement persisted wall-clock expiry so clock changes cannot extend a lease. New page IDs are minted by the host within this task; caller-supplied engine IDs or wildcards cannot select human pages. Redirects, popups, downloads and cross-origin frames need their own admission rules. An origin allowlist is neither an SSRF firewall nor an interpretation of a site's business intent.

Navigation, observations, typing/clicking, file upload/download, clipboard, devices, credential use, external protocols and model export are separate capabilities. A read grant cannot submit a form. Generic click authority cannot safely distinguish a harmless link from purchase/delete/send; mutation support requires bounded workflow rules and explicit effect approvals where intent cannot be established. An approval binds destination, operation, payload/artifact digest, document/policy revision, identity and expiry. Files are granted as specific broker-held artifacts, not arbitrary paths typed by an agent.

Revocation increments the epoch, closes admission, drops queued commands and invalidates page/element references. The worker acknowledges its local dispatch barrier. The UI distinguishes **revocation requested** from **barrier acknowledged**. If the worker is unresponsive, the manager terminates its owned tree and reports containment status; it cannot claim a previously sent server request was undone. Heartbeat/lease expiry stops new dispatch after the bounded validity period even when the coordinator is unavailable. Receipt uncertainty is preserved after crashes; never automatically retry an uncertain effect with a new ID.

## Lifecycle, persistence and recovery

Keep task state, worker state and ownership state separate. A task waiting overnight does not need to hold an idle browser indefinitely.

```text
task:   created -> awaiting-grant -> queued -> running
        running -> waiting-decision / paused-actions / checkpointed
        running -> completed / failed / outcome-uncertain / cancelled
worker: absent -> starting -> ready -> draining -> stopped
owner:  none / agent / human-handoff
```

Persist desired state, grant history, effect receipts, budgets, artifact metadata and checkpoint status in a transactional journal. Browser pointers, element refs, process IDs and document IDs are ephemeral and boot-scoped. Reconciliation checks current profile/process ownership and actual worker readiness before any further operation. A journal/manager failure blocks new effects.

Use precise pause vocabulary:

- **Pause actions:** close the dispatch gate. Page scripts, timers and already-issued requests may continue. This does not freeze a website.
- **Checkpoint and stop:** quiesce command dispatch, preserve receipts/artifacts, gracefully close the worker/profile and commit a restart checkpoint only after completion. No live profile-directory copying. A failed shutdown leaves an incomplete checkpoint, not a valid resume point.
- **Resume from disk:** launch with the retained profile and reacquire pages, session state, references and grants. JS memory, sockets and in-flight interaction do not resume exactly. Browser session restore is a convenience, not a VM checkpoint or remote rollback.

Snapshots cannot undo a remote server effect. Forking authenticated tasks can duplicate identity and conflicting actions; keep it out of v1. Clean warm templates may contain only validated anonymous baseline data, never recycled logged-in profiles. Full-memory snapshots, portable VM restore and btrfs-style cloning on Windows are not promised.

Closing a monitor tab does not cancel its task. Proposed UI-exit policy: stop new dispatch and checkpoint/stop workers by default; an explicit task-level **continue in background** grant can authorize remaining execution within its original expiry/budget. The runtime manager must be independently owned for that mode. Sleep, logout, reboot and manager crashes still interrupt execution. Resume requires lease/clock/policy reconciliation, not blind queued replay.

Keep profile/artifact retention distinct from execution. Temporary means scheduled cleanup, not memory-only or guaranteed secure erasure. Preserve explicit exports, report pending cleanup, verify exact owned paths before deletion, and never target a human profile. Credential/session validity on remote sites is outside local deletion guarantees.

## Inspect, approve and take over

Three separate operations avoid a misleading seamless-takeover promise:

1. **Inspect:** read an existing timestamped preview, allowed text and receipts. No execution ownership changes. Show age, origin, viewport and worker boot so stale previews are recognizable.
2. **Approve:** grant only the concrete pending request through trusted UI. Merely viewing a task does not approve it. Resume only after host revalidation; stale requests need a new decision.
3. **Open for human control:** revoke agent dispatch, obtain the barrier, drain/record in-flight effects, close the headless host, release its profile lock, then launch a dedicated headed task host with that profile. Keep the human browsing profile separate. Invalidate all old references and grants. If safe shutdown/profile ownership cannot be established, report the task unavailable rather than opening it concurrently.

Step 3 is a controlled restart; live DOM/JS continuity and successful login/session restoration are not guaranteed. Returning to the agent repeats the ownership/profile transition and requires revalidation. A future remote interactive viewport could avoid restart, but must prove input routing, rendering and secret handling before being advertised. Do not assume a running headless process can simply become headed.

## Resource policy for long-running work

Headless is an execution mode, not a measured efficiency win. Count the complete worker tree, helper/core processes and shared/GPU accounting. Avoid a browser parent per page; pages within one task share its host under normal Gecko process rules.

Begin with one admitted worker and queued tasks. Add a configurable maximum, global memory headroom, fair command queues, per-task page/artifact/command/time quotas and backpressure. Prefer waiting on task events or bounded scheduled checks over a tight observe loop. End every wait at grant expiry. User activity receives scheduling priority, without promising responsiveness under unbounded workload.

Use Windows Job Objects and Linux cgroup-v2 integration only through a qualified resource adapter with explicit capability reporting. Grouping/cleanup, CPU limits, memory limits and IO limits are separate capabilities; do not claim identical controls on both systems. Fall back to measured admission limits only when the task's required resource policy allows it. Do not globally disable Gecko background behavior to make one test pass.

## Alternatives and research portfolio

| Option | Benefit | Cost / decision |
|---|---|---|
| Same human host plus Firefox containers | Lower host count and direct presentation | Baseline fails the separate headless-host requirement; retain only as a historical comparison |
| One dedicated headless profile/host per task | Clear task state, focus and lifecycle ownership | Recommended first backend; higher resource cost, same-user boundary remains |
| OS/VM-isolated task backend | Potential containment for untrusted code and stronger egress/filesystem controls | Conditional later backend; qualify Windows/Linux separately; no current security/performance result |

APORIA hypotheses remain **proposed/untested**. Structural case validation is not experimental support. Keep three active branches:

| Branch | Mechanism, assumptions and strongest alternative | Smallest distinguishing test / falsifier | Decision consequence |
|---|---|---|---|
| A: independent task worker | Separate profiles/parents remove shared browsing state and focus routing. Assumes fixed worker-only APIs and correct profile ownership. Challenge: same-user compromise and remote account effects still cross boundaries. Anchors E1/E2. | One visible host plus one headless worker on a synthetic site. Use distinct cookie/storage sentinels and server-observed actions; keep typing in the human host. Kill only the worker tree. Any human-state read, wrong target, focus theft or human-host termination falsifies the claimed boundary. | Pass supports the bounded worker slice; failure blocks agent actions until the actual routing/ownership cause is fixed. It never establishes OS isolation. |
| B: resource null | Headless separation may provide no practical memory/foreground-latency benefit. Rendering savings may be outweighed by another parent and services; IPC speed is not end-to-end speed. Anchor E2 gives no resource evidence. | Equal pages/actions/cache/viewport, headed worker versus headless worker, then one/two workers while the user host performs a fixed task. Record complete-tree commit/working set, CPU, human action latency, task correctness and queue time. Predeclare the machine-specific acceptable regression before collecting results. | If responsiveness or memory budget fails, reduce admission or checkpoint idle tasks before adding pools or more workers. No RAM/speed claim without measurements. |
| C: measurement artifact | A hidden headed process or successful IPC acknowledgement can masquerade as successful headless execution. Headless behavior and correctness are independent observables. Anchor E2 covers only introspection. | Record launch mode and owned native windows; compare deterministic server-side outcomes and final page state across headed/headless modes. A headless label without those outcomes, or unexpected worker windows/input focus, rejects the measurement. | Correct instrumentation/unsupported capability reporting before comparing speed or tokens. |

These tests are a proposed bounded experiment portfolio, not tests performed by this brainstorming session. Profile isolation tests cover declared browser state, not every possible privileged side channel. Performance tests cannot establish security. Provider token usage stays unknown without actual provider counters; log protocol bytes/round trips separately.

## Migration and acceptance gates

1. **Independent worker spike:** preserve Stage 0; add runtime ownership, immutable human/worker roles, dedicated profile leases, private typed registration and a task monitor. One visible host and one anonymous headless worker only. Pass branch A/C fixtures and process cleanup first on native Windows, then Linux. Current introspection must never enumerate the human host through a worker link.
2. **Read-only scoped task:** implement host-local grants/epochs/leases, fixed navigation/observation APIs and complete provisioning/event schemas. Test expiry, wrong principal/task/boot, redirect/frame changes, stale references, manager loss and revocation with commands queued. No mutation capabilities yet.
3. **Durable effects and handoff:** add effect journal/reconciliation, bounded action approvals, concrete artifact grants and controlled headed handoff. Test late server effects, incomplete checkpoints, manager/worker crashes, profile locks and login/session loss before claiming restart safety.
4. **Concurrent and long-lived tasks:** qualify admission/resource adapters, worker fairness, UI close/background consent, sleep/resume and retention. Run branch B with real process-tree measurements. Then consider anonymous warm templates or a stronger isolation backend only for a demonstrated bottleneck or threat-model requirement.

First success criterion: the maintainer can use human tabs while one anonymous headless task completes a granted synthetic read workflow, without receiving human browsing state, stealing focus or surviving beyond its authority. It is a smaller, testable product promise than general-purpose autonomous browsing.
