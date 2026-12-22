# Documentation

## Current product and development

| Guide | Contents |
|---|---|
| [Current status](status.md) | Implemented features, evidence, limitations and usability priorities |
| [Development](development.md) | Repository structure, prerequisites, build/package commands and checks |
| [Agent usage](agent-usage.md) | Implemented Rust CLI, shared login and optional isolated mode |
| [Semantic DOM](semantic-dom.md) | Observations, role/name lookup, forms, frames and supported interactions |
| [Rooms](rooms.md) | Workspaces, pinned tabs, clean restart and closing behavior |
| [UI](ui.md) | Browser chrome, overview controls and native UI validation |
| [Branding](branding.md) | Product resources, logo, native launcher and provenance |
| [Windows build and Stage 0 reference](stage0-windows.md) | Pinned assembly and the original private bridge fixture |

## Architecture and proposals

The documents below retain the original design and acceptance gates. Their proposed
components are not an inventory of implemented features. Use [current status](status.md)
and the usage guides for the running Windows build.

| Document | Scope |
|---|---|
| [Architecture](architecture/README.md) | Original process, authority and module design |
| [Protocol](architecture/protocol.md) | Proposed task protocol and recovery contract |
| [Security](architecture/security.md) | Trust boundaries and proposed authority controls |
| [Platforms](architecture/platforms.md) | Windows/Linux integration and qualification targets |
| [Original stages](architecture/roadmap.md) | Historical implementation stages and acceptance gates |
| [Gecko decision](architecture/decisions/0001-gecko-host.md) | Engine selection and rationale |
| [Independent headless tasks](architecture/proposals/0002-headless-agent-tasks.md) | Historical separate-profile default proposal; isolation is now optional |
| [Draft schemas](../spec/protocol/v1/README.md) | Proposed `kadasta/1` contracts, distinct from the implemented agent CLI |

## Research and retained evidence

- [Resource measurements](performance.md): historical isolated-worker measurements; no matched shared-mode performance result.
- [Gecko framework evidence](research/gecko-framework/evidence.md): source review and access limitations.
- [RAM footprint](research/ram-footprint/results.md) covers historical measurements and unresolved storage findings.
- [Ego compatibility reference](../tooling/ego-compat/README.md): separate reference tooling, not Kadasta's native Gecko backend.

Validation tools write local reports and screenshots to `artifacts/`.
Historical reports describe the fixture and build they tested. They do not establish
current arbitrary-site reliability, Linux support or general performance guarantees.
