# Proposed protocol v1 contracts

These files define the initial **command and receipt envelope**, not a complete implemented SDK. See [protocol behavior](../../../docs/architecture/protocol.md) for the authority, framing, lifecycle and recovery rules.

- [Agent command schema](agent-command.schema.json)
- [Receipt schema](receipt.schema.json)
- [Examples](examples): synthetic IDs and alternative hypothetical outcomes, no real timings.

Both schemas use JSON Schema draft 2020-12 and reject unknown object fields. Runtime code must also reject duplicate JSON keys and enforce encoded-byte/frame limits, canonical URL/origin policy, grant checks, ownership, references, capability negotiation and actionability. A matching URL regex is not a parsed/authorized URL.

Examples contain no credentials. `grantId` identifies a scoped grant; it is not the connection secret. IDs are opaque; `demo` values illustrate shape only. Completed and uncertain receipt examples represent alternative outcomes of the same example command, not two successive terminal receipts.

Observation results use an `observationId` handle. The full observation payload, handshake, task proposals/grants, event streams and artifact transfer require separate schemas before implementation; a valid initial envelope does not establish those endpoints. Any returned text still obeys the requested encoded-byte and grant output limits, even though JSON Schema string limits count characters.

An agent command cannot carry a trusted-host flag, resume operation, raw eval program or cookie request. Every such operation is absent from the operation union. Schema validation is necessary but cannot authorize an otherwise forbidden command or guarantee remote application effects.
