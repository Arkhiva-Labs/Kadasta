# Development guide

## Tools and boundaries

Use native Windows x64 and PowerShell 7 for the qualified build path. Building needs
Rust/Cargo, Node.js, uv/Python and 7-Zip (default `C:\Program Files\7-Zip\7z.exe`).
The build may download the exact pinned Mozilla archive if it is not cached.
Keep `Cargo.lock` and the pins under `upstream/` with the source.

Rust owns the launcher/runtime and private protocol handling. Gecko owns browsing;
`browser/kadasta/modules/` contains privileged JS/XUL/CSS product integration.
Python and PowerShell support build, packaging and tests. The assembled application
runs without development tools installed.

## Build and launch

Run from the repository root:

```powershell
pwsh -NoProfile -File tooling/stage0/build_windows.ps1
.\dist\kadasta-win64-153.5.1esr\Kadasta.exe
```

This assembles verified prebuilt Gecko inputs with the local release Rust binaries,
product resources and privileged modules. It does not compile Gecko C++.
The default development profile is `work/runtime/default/user-profile`.
Use [agent usage](agent-usage.md) for CLI commands and shared/isolated mode behavior.

After a source change to Rust or privileged modules, close the owned Kadasta runtime
before refreshing the existing distribution:

```powershell
cargo build --locked --release -p kadasta-core -p kadasta-runtime
uv run --no-project python tooling/stage0/prepare_windows.py --refresh-overlay
```

The assembler verifies the existing distribution before refresh. Rebuild/refresh
through the tools instead of editing files inside `dist/` manually.

## Portable package

Choose a new output directory; packaging refuses to overwrite a bundle or ZIP:

```powershell
uv run --no-project python tooling/package_windows.py --output C:\path\Kadasta-Windows-x64
```

The package contains a root `Kadasta.exe`, `dist/` and a README. Profiles and logs
are created under a writable `work/` on first launch. Existing development profiles
are not copied into the package. The ZIP is accompanied by a SHA-256 file.

## Fast checks

```powershell
pwsh -NoProfile -File tooling/check_windows.ps1
```

This fail-fast entrypoint checks formatting and locked Rust tests for the product
protocol/core/runtime packages, all Node test modules, branding pytest and
documentation links/draft schemas. It does not launch a browser or rebuild Gecko.
Python test dependencies use uv's isolated tool environment; they may need fetching
on first use. The separate `kadasta-ciwg` crate is experimental and is not part of
the product fast checks.

For a small change, start with the relevant existing command. Native browser tests
are explicit and should run one at a time:

| Changed area | Native fixture |
|---|---|
| Shared profile/lifecycle | `uv run --no-project python tests/agent/shared_login_windows.py` |
| Agent browsing/input | `uv run --no-project python tests/agent/actions_windows.py` |
| Semantic DOM/forms | `uv run --no-project python tests/agent/forms_windows.py` |
| Isolated lifecycle | `uv run --no-project python tests/runtime/smoke_windows.py` |
| Rooms | `uv run --no-project --with marionette-driver==3.7.1 python tests/rooms/smoke_windows.py` |
| Chrome/overview | `uv run --no-project --with marionette-driver==3.7.1 python tests/ui/smoke_windows.py` |
| Native launcher/package | `uv run --no-project python tests/runtime/launcher_windows.py --archive C:\path\Kadasta-Windows-x64.zip` |

Fixture profiles stay under `work/`; reports/screenshots stay under `artifacts/`.
Some development fixtures explicitly enable Marionette for their owned test host.
Production launch does not enable a public debugging endpoint. Do not point a
fixture at personal profiles or run several native UI fixtures concurrently.

## Repository housekeeping

- Keep the source logo and wordmark in `design/brand/current/`. Design drafts and `.forma/` references stay local.
- Store validation output in `artifacts/`. Only the published research summaries and the matched RAM fixture manifest are versioned under `docs/research/`.
- Keep local profiles/state in `work/`, assembled applications in `dist/`, Cargo output in `target/` and downloaded engine inputs in `.upstream/`. These paths are ignored by Git.
- Python bytecode, pytest/tool caches, local environment files and editor metadata are also ignored.
- Keep current behavior in [status](status.md) and usage guides; label design proposals and historical measurements explicitly.
- Retain historical test reports with their original scope. A passing old report is not proof for an untested new build or platform.
