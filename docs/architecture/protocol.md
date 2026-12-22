# Kadasta protocol and state contracts

Version: `kadasta/1`, draft agent/task protocol. Wire schemas describe proposed agent interfaces only. The implemented private [Stage 0 link](../stage0-windows.md) uses separate `kadasta.host/0` types for lifecycle and fixed host introspection; no external agent endpoint exists yet.

## 1. Three authority channels

| Channel | Peer | Permitted authority |
|---|---|---|
| Human host | Trusted product chrome, verified by host principal and fixed call sites | Create/restrict grants, choose identity, login/share, revoke, take over, resume, approve concrete export/input |
| Agent gateway | Authenticated SDK/CLI/future MCP connection | Propose scope, execute granted task commands, query its receipts/events and request closure of owned tasks |
| Host/core link | Gecko bridge and its privately spawned Rust sidecar | Version handshake, host-owned page registry, guard state, typed engine commands, receipt and lifecycle events |

A human action is not an agent message with `trusted: true`. The agent validator never recognizes grant creation, resume, permission acceptance or host-internal message kinds. Native handles, credentials and raw automation commands never appear in ordinary replies.

Host and agent entry points validate complete schemas at runtime, including unknown fields, bounds and protocol version. Serialized TypeScript/Rust types alone are insufficient. All dispatch must recheck current policy, not merely the policy accepted when queued.

## 2. Framing and connection lifecycle

Private host/core and local agent IPC use a 4-byte unsigned little-endian payload length followed by one strict UTF-8 JSON message. Initial maximum frame: 1 MiB; maximum nesting: 32; initial maximum queued frames per connection: 16. These are proposed defaults to qualify, not measured optimums. Reject zero/oversized lengths, duplicate keys, non-finite numbers, malformed UTF-8 and incomplete frames. Bound buffers before allocating declared lengths.

Read, write and stderr pumps run concurrently with backpressure and cancellation. Stdout is never a log stream. Large screenshots/downloads are separate authorized artifact handles, not unbounded base64 embedded in command frames.

The agent connection begins with a version/capability handshake and short-lived credential issued by the trusted host. The broker binds the resulting principal/grant to that connection; secret material is neither passed in normal command objects nor written to logs. Receipt/event retrieval requires the same task scope. Reconnect requires reauthentication; historical receipt access never authorizes execution.

The host/core handshake uses inherited pipes and an instance nonce. The native core binary path and protocol/build compatibility are validated before tasks become available. No secret is sent through a command-line argument. A new core or host incarnation requires reconciliation; it does not inherit a running grant automatically.

## 3. Task, grant and command identity

Task lifecycle is `proposed -> active -> suspended/completed/expired -> closed`. Ownership is separately `human|agent`; health is separately `healthy|uncertain`. Commands require active lifecycle, agent owner, healthy state, current host boot/control epoch/policy revision, unexpired grant and available budget. These checks prevent ambiguous combinations of one overloaded status field.

Create a task through the trusted UI. Its grant stores principal, host boot, profile/identity, page ownership, frame-origin authorities, allowed operations, expiry and quotas. A task can request renewal within preauthorized limits; listing/observing it does not renew its lease. The first implementation has no automatic grant expansion or agent-controlled resume.

Each command carries a unique `commandId` and the current task/grant/boot/epoch/revision. The broker computes a canonical protected digest of the validated payload. Duplicate ID plus identical payload returns the existing receipt; altered payload returns `COMMAND_ID_CONFLICT`. Retransmission is not a new browser action. Command IDs remain registered for the task receipt-retention period, including after close; expired retention never permits old grants to execute.

Initial command shapes are in [agent-command.schema.json](../../spec/protocol/v1/agent-command.schema.json): navigate, observe, readText, click, fill, scroll and press. Their examples deliberately omit credentials because authentication belongs to the connection. Password filling, arbitrary scripts, raw cookies, host fetch, uploads, downloads and external protocols are not part of this command surface.

## 4. Admission and dispatch

```mermaid
sequenceDiagram
  participant A as Agent
  participant C as Rust core
  participant J as SQLite journal
  participant H as Host guard
  participant G as Gecko content/input
  A->>C: Validated command + current grant metadata
  C->>C: Authenticate, deduplicate, admit bounded queue
  C->>J: Persist queued receipt
  C->>C: Recheck policy/lease; acquire identity admission
  C->>J: Commit dispatch intent
  C->>H: Typed command + current boot/epoch/revision
  H->>H: Recheck ownership, frame origin, generation, actionability
  H->>G: Dispatch fixed engine operation
  G-->>H: Input ACK / observation / postcondition evidence
  H-->>C: Typed outcome
  C->>J: Commit final receipt and ordered event
  C-->>A: Receipt
```

The host guard rechecks immediately before the native effect. Between-target scroll/layout changes may invalidate resolution and require a bounded retry before input; do not retry an already possibly dispatched mutation. Nested frame operations must not broaden scope after navigation.

Agent keyboard events stay inside the owned task page. Refuse combinations that activate privileged browser chrome or switch/close unrelated tabs/windows; do not forward them as global desktop shortcuts. Tab traversal must not escape the task content boundary. Qualify this behavior on both operating systems before advertising keyboard support.

Timeouts include queue time. The broker sends a remaining execution budget; the host starts its own monotonic timer when it receives it and never relies on synchronized process clocks. The core remains authoritative for the total deadline and cancellation. A late host result after uncertain completion is appended as evidence; it cannot silently change history or trigger another command.

## 5. Receipts and journal semantics

Receipt schema: [receipt.schema.json](../../spec/protocol/v1/receipt.schema.json).

| State | Interpretation | Retry behavior |
|---|---|---|
| queued | Accepted, not dispatched | Query same command ID; do not enqueue a duplicate |
| dispatch-intent | Durably recorded before sending to host | Crash here is conservatively uncertain |
| dispatched | Engine operation/input was acknowledged | Not proof of website transaction completion |
| observed | Declared observation/postcondition evidence captured | Commit final result |
| completed | Command handling finished successfully | Same-ID lookup returns its receipt; application effect field remains separate |
| rejected | Refused before any possible effect | Correct scope/target then submit a new ID if permitted |
| canceled | Canceled with known no dispatch | New command requires valid current authority |
| outcome-uncertain | An effect may have happened, with no definitive result | Inspect/reconcile; never automatically replay |

`dispatch` is `no|yes|unknown`; `effect` is `not-observed|postcondition-observed|unknown`. Successful native input without an application postcondition may complete with `effect: not-observed`. A matching page text postcondition only proves that text was observed, not that a payment or message was committed remotely.

Core persists state and task-local event sequence in one transaction. Proposed storage uses SQLite WAL plus a durability policy qualified by crash tests (initial candidate `synchronous=FULL`). Fsync/commit failure prevents new effectful dispatch. Journal a keyed payload digest, sanitized operation metadata and redacted results; do not log plaintext fill values, passwords, tokens or raw DOM by default. State required to execute is held in bounded live memory or a separately protected explicit artifact, never assumed reconstructible from redacted logs.

Host output without a matching pending command/host boot is rejected. Sequence gaps require state resynchronization. Terminal receipts are immutable; later reconciliation adds a linked event/evidence record rather than erasing uncertainty. Store migration version, host/engine build and failure reason for recovery.

## 6. Target refs and observations

Host-private registry key:

```text
hostBootId / taskId / pageId / frameId / documentGeneration /
observationRevision / controlEpoch / opaqueRef
```

An agent receives only opaque refs plus safe frame/document provenance. Neither DOM indexes nor renderer-local node IDs become globally actionable IDs. Scope cannot be inferred from matching names or a URL. Map Gecko native lifecycles conservatively, including same-origin document replacement, initial about:blank reuse, cross-group navigation, BFCache and actor destruction.

An observation includes `revision`, `pageId`, `controlEpoch`, `scope`, `complete`, `truncated`, frame coverage/omissions and semantic nodes. Default output budget is 64 KiB and 500 nodes, bounded by the grant and frame limit; initial negotiated hard output limit is 256 KiB. The wire frame limit is larger to allow envelope overhead. Estimates are configurable proposed defaults.

Node data includes role/name/state, bounded visible text, source (`accessibility|dom|visual`) and an optional actionable ref. Covered text without safe input mapping has no ref. Password fields and known secret properties are omitted. Arbitrary page text may still contain personal information.

V1 implements full/viewport/subtree observations without deltas. Add deltas only after full semantic parity, coverage and base-revision rejection are tested. Cross-origin unauthorized or inaccessible frames are reported as omissions, not empty successful captures. CSS/XPath selector escape hatches are not part of the initial agent API.

## 7. Errors and capability negotiation

Use stable codes such as `UNAUTHORIZED`, `GRANT_EXPIRED`, `HUMAN_IN_CONTROL`, `POLICY_CHANGED`, `STALE_REF`, `FRAME_ORIGIN_DENIED`, `TASK_UNCERTAIN`, `QUEUE_FULL`, `UNSUPPORTED_CAPABILITY`, `DEADLINE_EXCEEDED`, `JOURNAL_UNAVAILABLE` and `COMMAND_ID_CONFLICT`. Error messages must not reveal other tasks, secrets or native filesystem paths.

Host capabilities separately declare frame observation, native input, accessibility source coverage, identity modes, qualified background states and policy enforcement (`navigation-only`, not an implied egress sandbox). A declared capability means that build passed its fixture gate, not merely that an upstream API exists.

Schemas intentionally cover the initial command and receipt envelope. Host handshake, task proposals/grants, event subscription and artifact transfer are specified conceptually here and must gain strict versioned schemas before their implementation gates pass. Unsupported or unversioned messages fail closed.
