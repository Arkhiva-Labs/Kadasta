<img src="design/brand/current/kadasta-logo.png" alt="Kadasta Lookout logo" width="128" />

# Kadasta

A Gecko browser for people and agents, with a Rust runtime and native browser UI.
The current runnable build is **Windows x64**; Ubuntu support remains planned.
See [current status](docs/status.md) for the implementation boundary and remaining work.

## Available now

- **Rooms:** named tab workspaces, real previews, tab movement, shared pinned tabs and clean-restart persistence. Open the overview with **Ctrl+Shift+Space**.
- **Shared login:** human Rooms and agent-owned pages use one live Gecko profile by default. Sign in once; cookies and site storage are shared. An isolated headless worker is optional.
- **Agent tools:** navigate, observe, find, click, fill, select and check through an authenticated local Rust CLI. Observations use semantic DOM, including supported frames and open shadow roots.
- **Native Windows app:** branded `Kadasta.exe`, compact charcoal chrome and a portable ZIP. The assembled browser runs without Python or Rust installed.

## Build and run

From PowerShell 7 in this repository:

```powershell
pwsh -NoProfile -File tooling/stage0/build_windows.ps1
.\dist\kadasta-win64-153.5.1esr\Kadasta.exe
```

Keep the executable with the accompanying Gecko files. The development launcher
reuses `work/runtime/default`; a portable package starts with a fresh profile.
Build prerequisites, packaging and native test commands are in the
[development guide](docs/development.md).

## Check a change

```powershell
pwsh -NoProfile -File tooling/check_windows.ps1
```

This runs Rust, JavaScript, branding and documentation/schema checks. Native
browser fixtures are separate, explicit checks described in the development guide.

## Repository layout

| Path | Purpose |
|---|---|
| `browser/kadasta/` | Gecko chrome, privileged modules, actors, bootstrap and branding |
| `crates/` | Rust protocol, Stage 0 broker, runtime/launcher and CIWG experiment |
| `tooling/` | Build, packaging, validation, branding and research tools |
| `tests/` | Unit tests and owned native Windows fixtures |
| `docs/` | Usage guides, current status, architecture proposals and research records |
| `spec/` | Proposed protocol schemas; not the implemented CLI contract |
| `upstream/` | Pinned upstream artifact/source metadata |
| `design/brand/current/` | Source logo and wordmark for the Windows build |

Build outputs, browser profiles, validation reports and design drafts stay local.
See [development](docs/development.md) for generated paths and [branding](docs/branding.md)
for icon generation.

## Documentation

Start with the [documentation index](docs/README.md), [agent usage](docs/agent-usage.md),
[semantic DOM](docs/semantic-dom.md), [Rooms](docs/rooms.md) or [UI guide](docs/ui.md).
The index distinguishes implemented behavior from historical designs and experiments.

The engine input is pinned to Mozilla ESR **153.5.1esr** and assembled from verified
prebuilt binaries; this repository does not compile Gecko C++. Integrated AI chat,
automatic page handoff and durable task grants/receipts remain future work.
Automatic updates are deferred from the current usability milestone.
