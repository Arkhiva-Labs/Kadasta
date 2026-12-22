# Current implementation status

Status of the Windows development build. The [original architecture stages](architecture/roadmap.md)
remain design history; this page describes the running implementation.

## Implemented

| Area | Current behavior |
|---|---|
| Engine and UI | Verified prebuilt Gecko ESR 153.5.1esr, Kadasta identity and compact native browser chrome |
| Rooms | Create, rename, switch, remove and move tabs; real previews, global pinned tabs and clean-restart persistence |
| Agent commands | `start`, `stop`, `pages`, `navigate`, `observe`, `find`, `click`, `fill`, `select`, `check`, plus saved `context`/`status` |
| Observations | Bounded semantic DOM, accessible names/descriptions, form/group context, validation/state, supported HTTP(S) frames and open shadow roots |
| Identity | Human and agent pages share one live persistent Gecko profile by default; agent command targets stay outside human Rooms |
| Optional isolation | Explicit separate persistent headless worker through `--isolated-worker`; no profile database copying |
| Lifecycle | Human monitor and CLI start/stop the agent workspace; logical stop preserves human browsing and shared login |
| Distribution | Native Rust `Kadasta.exe` and portable ZIP; Python/Rust are build tools, not runtime prerequisites |

The normal runtime uses `kadasta.runtime/0`, the authenticated agent-control channel
uses `kadasta.agent-control/1`, and CLI replies use `kadasta.agent/1`. The schemas
under `spec/protocol/v1/` describe a separate proposed protocol.

## Validation boundary

The [native test commands](development.md) cover shared identity, browsing,
forms, Rooms, the UI, isolated worker lifecycle and portable launch.
Reports stay local under `artifacts/`.
These fixtures use owned profiles and local synthetic pages.

Clean restart is tested. Crash recovery, arbitrary authenticated websites, media,
extensions and full accessibility/platform behavior still require qualification.
Shared mode uses a background window in the human Gecko instance; it is not a
separate headless engine. Gecko's normal per-tab, private/container and partitioned
storage rules still apply.

## Next usability milestones

1. Integrate an in-browser agent panel, model connection, task loop and progress/errors.
2. Add page inspection, pause/resume and explicit human/agent handoff around the existing Stop control.
3. Extend agent file handling, rich editors/custom controls and real-site workflow coverage.
4. Qualify interrupted actions, crashes, long sessions and everyday browser services.
5. Implement Linux IPC/lifecycle, package Ubuntu and test the mini-PC workflow.

Automatic updates are deferred from these usability milestones. A formal installer,
durable task journal, general grants and multi-task scheduling remain future work.
The current Windows agent is controlled through external tools/CLI.
