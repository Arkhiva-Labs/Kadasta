# Kadasta framework architecture

Design date: 2026-10-20. Engine selection: Gecko, accepted by the maintainer. The numbered
sections below retain the original proposed architecture. For implemented behavior,
use [current status](../status.md), [agent usage](../agent-usage.md) and the
[development guide](../development.md).

The Windows build now includes a native Rust launcher/runtime, Rooms, semantic
agent commands and shared human/agent login. The default uses agent-owned pages
in the human Gecko process/profile; a separate persistent headless profile is
optional. The earlier [independent headless tasks proposal](proposals/0002-headless-agent-tasks.md)
is historical rationale for isolated mode, not the current default. General
grants, durable receipts, takeover and Linux qualification remain future work.

## 1. Product and boundaries

Kadasta is one desktop browser product with two authority surfaces:

- **Human side:** everyday browsing, profiles/identities, permissions, task supervision, login, takeover, results and settings.
- **Agent side:** a model-independent SDK, CLI and future MCP adapter that compose bounded commands against explicitly granted tasks.

The framework owns task lifecycle, identity mapping, scheduling, policy, observations, input admission and recovery. Gecko owns the web platform, page execution, rendering, site isolation and native browser services. The interface is not the framework, and agent reasoning is not part of the browser engine.

V1 has no mandatory model provider or cloud account. External agents operate through a local authenticated gateway. Sending page content to a connected model is a separate user-authorized integration, not implied by storing browser state locally.

## 2. Processes and startup

```mermaid
flowchart TB
  subgraph HostProcess[Trusted Firefox parent process]
    UI[Product chrome: human tabs and task lane]
    Guard[Dispatch guard and local ownership epoch]
    Bridge[Fixed Kadasta host bridge]
    Adapter[Gecko adapter: frames / input / permissions]
    UI --> Guard
    Guard --> Adapter
    Bridge --> Guard
  end
  subgraph CoreProcess[Trusted Rust sidecar]
    Gateway[Authenticated agent gateway]
    Policy[Grants and identity policy]
    Queue[Task queue and identity admission]
    Journal[Durable command journal]
    Gateway --> Policy --> Queue --> Journal
  end
  Bridge <-->|Dedicated framed stdin/stdout| CoreProcess
  Agent[External agent SDK / CLI / MCP] --> Gateway
  Adapter <-->|Fixed typed JSActors / native engine calls| Content[Sandboxed Gecko content processes]
  Content --> Services[Gecko GPU / network / media services]
```

The Firefox parent starts one `kadasta-core` sidecar per active host instance/profile using Gecko's privileged Subprocess module. This provides dedicated anonymous pipes on both operating systems without a public browser debugging port. The host remains the browser lifecycle owner; the Rust child is a broker, **not an independent supervisor that can restart its own parent**. A later launcher may coordinate multiple host instances, but is not required for the initial design.

Startup sequence:

1. Launch the product binary into its own Kadasta profile, never a default Firefox profile selected implicitly.
2. Product chrome registers the fixed host bridge, actors and local dispatch guard. Agent dispatch starts disabled.
3. Launch the bundled sidecar by absolute installation path, without a shell; sanitized environment, fixed arguments, dedicated stderr drain.
4. Exchange protocol/version/build/boot IDs, capability declarations and instance nonce through the inherited pipes. Bind all grants to that host boot ID.
5. Open the journal, recover old in-flight records conservatively, and expose the OS-protected agent gateway.
6. Enable task provisioning only after host/core compatibility checks pass. Ordinary human browsing remains available if the agent subsystem is unavailable.

Stdout carries protocol frames only. Concurrent bounded readers/writers drain both directions and stderr; no request may block the Gecko parent event loop waiting synchronously for Rust. The Windows private bridge is implemented and covered by owned fixtures; the journal/grant architecture described here and cross-platform timing are not established. See [current status](../status.md) and the original [source evidence](../research/gecko-framework/evidence.md).

The parent, sidecar and installer are trusted components under the same user. A separate Rust process limits fault coupling; it does not make a compromised browser parent harmless. Gecko content processes retain upstream sandbox and site-isolation behavior. A task, tab or container does not map one-to-one to an OS process.

## 3. Human side

Reuse Firefox's desktop tab, navigation, session/history and permission infrastructure with a narrow product patch set. Use product chrome/Web Components and CSS, with privileged modules where needed; ordinary remote content never becomes product chrome.

The initial interface has:

- Human tabs and address/navigation controls.
- A task lane listing identity, owner, phase, expiry, pending decision and uncertainty.
- A task page presentation using the same host's native browsing contexts.
- Trusted start/grant, login/share, stop/takeover, resume and cleanup controls.
- Redacted action receipts, explicit observed results and artifact export.

Selecting or previewing a task does not grant the agent a human tab. Human input into an agent-controlled task page requires the local takeover barrier first. Human tabs outside the task continue normal browsing; account-wide changes made there remain possible external races.

Passwords and browser permission prompts are handled in trusted human presentation. A task can use authenticated pages only after an explicit identity binding. It cannot grant itself access, accept browser permission prompts or infer consent from text on a website.

## 4. Agent side

`kadasta` CLI and `sdk-js` are clients of the same versioned protocol. A future MCP server is a translator to that API, not a second authority implementation. No unrestricted raw BiDi, Marionette, cookie export, host evaluation or arbitrary filesystem/network helper is exposed to ordinary agents.

Agents can propose tasks and requested scope. Trusted UI creates the task and issues a connection-bound grant. Automatic future provisioning can exist only inside a user-authored policy with explicit operation/origin/identity/resource limits. V1 requires a human-created grant.

A task grant names principal, host/profile/identity, owned pages, allowed operations and frame origins, expiry, policy revision and budgets. Observe, act, upload, download, clipboard, device access and authenticated identity access are different authorities. The first wire schema covers observe/read/navigation/input; the others remain unsupported until separately specified.

The SDK may run ordinary agent-side JavaScript loops. This does not authorize executing the model's program in the privileged host or Rust process.

## 5. Storage, identity and ownership

| Object | Purpose | Important invariant |
|---|---|---|
| Host instance | One product parent, sidecar and profile lock | New boot ID invalidates all prior grants and handles |
| Profile | On-disk Gecko browsing environment | Distinct from a container; do not share one profile concurrently between hosts |
| Identity | A named default/container storage context inside a profile | Task mapping is explicit; a new container does not inherit human cookies |
| Task | Goal, grant, owned pages, queue, budgets and receipts | No implicit authority over other tasks or tabs |
| Page/frame/document | Live browsing context and current observed document | Engine identities remain private and fully qualified |
| Control epoch | Local human/agent ownership generation | Old epochs cannot dispatch or obtain new observations |
| Rendering lease | Temporary execution resources | Separate from task retention, identity and user focus |

V1 defaults to a fresh container identity for each task in the active Kadasta profile. This supports integrated page presentation without inventing an unsupported cross-profile view embedding mechanism. New containers isolate their supported storage; shared browser services, metadata, extensions and privileged code remain outside that promise. Storage coverage and deletion are acceptance tests, not assumptions.

Task containers are temporary by lifecycle policy, **not guaranteed memory-only**. Crash cleanup, disk artifacts, browser history and website activity may outlive task termination. The UI must state this. Human/default containers are never cleanup targets.

The user may instead bind a task to an existing identity for login reuse. V1 admits only one active agent task per shared identity, serializes task operations, and requires human takeover before editing that task's pages. This does not prevent another human tab or device from changing the same remote account.

Stronger separation is a later `dedicated-profile` mode: another host instance with its own sidecar/profile. The control plane can aggregate task summaries, but native page interaction occurs in that instance's window. Do not claim seamless in-window cross-profile tabs, migrate live refs, or copy cookies to fake this capability. Whole-profile permission differences and disk cleanup need their own qualification.

## 6. Authority at two boundaries

The Rust core is authoritative for grants, queue admission, receipt history and policy revisions. The Gecko host guard is authoritative for whether agent input/observation can run **now** on a particular task page. Both must approve dispatch; neither may expand the other's permissions.

Grant restrictions, origin-policy changes and expiry also need a host barrier: close or narrow the local gate before acknowledging the restriction as effective. The host enforces its own monotonic grant deadline, and never dispatches against an outdated policy mirror. Core/host revision disagreement suspends the task until reconciled. Already dispatched work retains its actual or uncertain outcome.

The host validates the private channel, host boot ID, task/page ownership, grant revision, epoch, live frame origin and target/document generation. Parent-side state is not taken from content actor assertions. Content actors have no grants, transport credentials or authority to issue host commands.

The human takeover path lives in the host guard, before any sidecar round trip:

1. Close the task's agent dispatch gate and increment its epoch.
2. Cancel queued host work and invalidate observations; interrupt local in-flight work where possible.
3. Enable human interaction on the task page and send the revocation event to Rust.
4. Journal known/uncertain in-flight outcomes. If Rust is unavailable, the host remains human-owned and no agent reconnect can reopen the gate.

On reconnect/restart, the host's new boot/epoch handshake and durable recovery state must agree before any new grant. Resume requires a new trusted grant and fresh observation; it is never triggered by listing tasks or reading a receipt.

Already dispatched native input or remote requests cannot be undone by takeover. The guard's linearization boundary is **before dispatch**; post-dispatch effects remain reported honestly.

## 7. Scheduling, durability and recovery

Rust maintains bounded per-task queues, one operation at a time, fair global admission and identity-level exclusion. Start with conservative concurrency and expose queue time separately from execution time. Admission deadlines include queue residence; expired commands never dispatch later.

SQLite stores command identity, protected payload digest, task/grant/epoch, ordered state transitions, timing and sanitized results. Commit dispatch intent durably before sending an effectful operation to the host. Use transactions and an explicitly qualified durability policy; no acknowledgment of durable acceptance before the configured commit succeeds.

Identical command retries return the stored receipt. Reusing an ID with a different payload fails. Crash after dispatch intent without a definitive result becomes `outcome-uncertain`, even if the crash may have occurred before physical dispatch. Never automatically replay uncertain mutations. Exactly-once remote application effects require application support.

Host/core link loss closes agent admission locally. Human browsing survives sidecar failure. Engine/content crash invalidates its refs and suspends affected tasks; sidecar failure alone does not terminate unrelated human tabs. Disk-full/journal failure blocks new effectful dispatch, while local takeover remains available.

Quarantine operates on registered owned browsing contexts. Never kill a renderer PID merely because it appears associated with a task: Gecko may share processes across contexts, and unrelated human tabs must be preserved. Closing an owned context stops future local work where possible; it does not prove remote effects were canceled.

## 8. Gecko observation and input

Use a fixed parent-side adapter and fixed JSWindowActor programs for frame-scoped extraction. Map Gecko BrowsingContext/WindowGlobal/document lifecycles into broker-owned opaque refs; keep engine IDs private. Exact native AX and input hooks must be established at the pinned upstream revision, not assumed equivalent to CDP.

Each observation includes scope, revision, covered/omitted frames, completeness/truncation, semantic role/name/state/text and optional screenshot crop. Authorize each frame's origin separately. Layout/AX text does not imply an actionable target, especially in cross-process frames, canvas, PDFs and closed shadow content.

A ref is bound to host boot, task, page, frame, document generation, observation revision and control epoch. Invalidate on ambiguous lifecycle changes, BFCache transitions, frame replacement and mutations; revalidate connectivity and native document identity just before input. A URL or BrowsingContext ID alone is not a document identity.

Input must resolve uniquely, scroll the correct nested container, check visibility/enabled/hit target, and dispatch through engine input machinery. Do not replace real input with DOM `.click()` or call mere dispatch an application transaction success. The host guard applies again immediately before the effect. APIs unavailable on the pinned revision produce `UNSUPPORTED_CAPABILITY`, not an unannounced weaker path.

BiDi/Marionette remain a separate reference harness and development aid. Production does not enable a public remote-debugging endpoint or system-access mode as its host integration strategy.

## 9. Rendering and performance

Acquire a bounded rendering lease while an active operation needs layout, input or a postcondition; release it when work stops. Background execution, page visibility, human focus and permission are separate concepts. Do not falsify visibility, globally disable throttling, or steal focus as the default optimization.

Qualify foreground, covered, hidden, minimized and Linux display-session behavior. Unsupported states suspend the task explicitly. Suspend/resume or lock transitions require rechecking the remaining deadline, current ownership and observation state.

Instrument transport, auth, queue, extraction, layout/scroll, hit-test, dispatch acknowledgment, postcondition and serialization spans. Trace full process-tree memory/CPU/GPU and retained resources after task cleanup. Token estimates identify their tokenizer; billed model usage is null unless provided by the model service. No numerical performance advantage is claimed by this architecture.

## 10. Proposed implementation layout

```text
browser/                    Firefox product chrome and bounded upstream patch overlay
  kadasta/                  Host bridge, task lane, dispatch guard, actors and adapter
  patches/                  Reviewed patches against exact upstream revision
crates/
  kadasta-core/             Sidecar entry point and lifecycle
  kadasta-protocol/         Runtime-validated messages and error types
  kadasta-policy/           Grant and scope decisions; no engine handles
  kadasta-scheduler/        Bounded queues, deadlines and identity admission
  kadasta-journal/          SQLite migrations, receipts and recovery
  kadasta-platform/         OS-local IPC, protected paths and process cleanup
  kadasta-cli/              Agent client and future MCP adapter entry points
packages/sdk-js/            Typed agent client; generated protocol types
spec/protocol/v1/           Wire schemas and examples (present now)
tests/conformance/          Original benign browser fixtures and expected effects
tooling/upstream/           Pin, patch application, build and rebase tooling
docs/                       Architecture, decisions and source evidence (present now)
```

The current tree contains `kadasta-protocol`, the original `kadasta-core` broker,
`kadasta-runtime` (including the native launcher), the separate `kadasta-ciwg`
experiment, privileged modules, build/package tooling and native Windows fixtures.
The additional policy/scheduler/journal/SDK directories in the proposed layout
above are not implemented. `Cargo.lock` records dependency resolution and the
[upstream lock](../../upstream/firefox-esr.lock.json) pins verified engine inputs.
There is no Gecko C++ source compilation in this development distribution.

Related specifications: [protocol](protocol.md), [security](security.md), [platforms](platforms.md), [roadmap](roadmap.md), [host decision](decisions/0001-gecko-host.md).
