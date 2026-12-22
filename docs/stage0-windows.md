# Windows build and Stage 0 bridge reference

For the current native launcher, shared login, agent commands and packaging,
start with [development](development.md) and [current status](status.md).
The build tooling below is still used by the current product; sections describing
the `kadasta-core` ping/introspection fixture retain their original Stage 0 scope.

Implemented Windows development slice: pinned Mozilla Firefox ESR **153.5.1esr**, privileged fixed Gecko modules, a compiled native Rust broker and private framed subprocess pipes. The host creates one normal human browsing window/tab and a small `Kadasta: connected` toolbar button. Click the button to ping the broker.

**Build boundary:** this creates a locally unsigned Kadasta product from verified Mozilla Gecko inputs, replacing application identity, localized product resources, Windows version metadata and icons. It retains a privileged AutoConfig development overlay and our compiled broker. It does **not** compile Gecko C++, produce a signed Kadasta release or qualify Linux. See [product branding](branding.md).

## Build and run

Prerequisites: native Windows x64, PowerShell 7, Rust/Cargo with an MSVC linker, uv/Python, and 7-Zip. The existing local toolchain used for initial verification was Rust/Cargo 1.93.0, Visual Studio 18 Community and 7-Zip 26.04. Cargo.lock pins the Rust dependency resolution.

From the repository root:

```powershell
pwsh -NoProfile -File tooling/stage0/build_windows.ps1
uv run --no-project python tooling/stage0/launch_windows.py
```

The builder downloads only the artifact named by [firefox-esr.lock.json](../upstream/firefox-esr.lock.json), verifies its pinned official archive digest, extracts it without running the installer, checks version/build/source metadata, compiles `kadasta-core` with `--locked --release`, and validates the pristine upstream executable's Mozilla Authenticode signature before creating the unsigned Kadasta executable. It installs nothing globally and does not change an existing Firefox installation.

The output is `dist/kadasta-win64-153.5.1esr/`. The native `Kadasta.exe` verifies the
assembled manifest and starts the runtime with `work/runtime/default`, sharing
the human Kadasta profile with agent-owned pages. The explicit Stage 0 Python
fixture launcher instead creates a marked profile under `work/stage0/profiles/`
and enables only its original ping/introspection bridge. Neither selects an
existing Firefox profile implicitly. Automatic updates are deferred.

An existing verified installer can be reused:

```powershell
pwsh -NoProfile -File tooling/stage0/build_windows.ps1 -Archive 'C:\path\Firefox Setup 153.5.1esr.exe'
```

The fixed AutoConfig bootstrap enables privileged local configuration code (`general.config.sandbox_enabled=false`). It does **not** disable Gecko's web-content sandbox. It registers our local resource modules, waits for the native browser window, and starts the broker only inside a launcher-marked profile. This is a development bootstrap, not an ordinary website/extension API or a production installation security boundary.

## Implemented components

### Kadasta artwork

The [selected logo](../design/brand/current/kadasta-logo.png) is the source for transparent PNG icons and a multi-resolution Windows ICO in `browser/kadasta/branding/`. The assembler copies these into the verified overlay and places `kadasta.ico` under `browser/chrome/icons/default/`. In marked Kadasta profiles, the privileged host sets the XUL window's `icon` attribute during `document-element-inserted`, before native chrome loading reads it. Delayed startup gives Kadasta windows their own taskbar group. All native executable icon groups and Windows product metadata are also replaced with Kadasta identity; pristine upstream inputs are preserved separately. This follows Gecko's [native icon lookup and loading](https://raw.githubusercontent.com/mozilla/gecko-dev/master/widget/windows/nsWindow.cpp).

The assembled folder contains a native Rust `Kadasta.exe` launcher and a `Kadasta.lnk` shortcut to it. Double-click the executable to start the browser with the default shared human/agent profile; Python and Rust are not required to run the assembled browser. Keep the Gecko files together. The internal `kadasta-host.exe` is started with the product's application data by the native launcher.

The launcher verifies the recorded engine, broker, runtime manager and privileged overlay hashes before starting. The development copy reuses `work/runtime/default` in this checkout. A portable package keeps `Kadasta.exe`, `dist/` and a writable `work/` beside each other; its initially empty profile is created on first launch. Package a fresh portable folder with `uv run --no-project python tooling/package_windows.py --output C:\path\Kadasta-Windows-x64`. Packaging includes no development profiles or login data.

Regenerate artwork and refresh an existing verified runtime:

```powershell
npm ci --prefix tooling/branding
node tooling/branding/generate_icons.mjs
uv run --no-project python tooling/stage0/prepare_windows.py --refresh-overlay
uv run --no-project python tests/branding/smoke_windows.py
```

Refresh first verifies the previously assembled executable and overlay, and requires the current source/build/archive pin. A complete build also installs the same artwork and shortcut automatically. Local branding reports are written to `artifacts/branding/`.

### Host and broker

| Component | Responsibility |
|---|---|
| [Rust protocol](../crates/kadasta-protocol/src/lib.rs) | Strict serde types, protocol constants, little-endian framing, bounded payloads and duplicate/unknown-field refusal |
| [Rust session](../crates/kadasta-core/src/lib.rs) | First-message handshake, version/boot binding, fixed host requests, ping/shutdown and unsolicited-result rejection |
| [Rust process](../crates/kadasta-core/src/main.rs) | Independent bounded input/output pumps, clean EOF and explicit process status; no network listener |
| [Gecko host](../browser/kadasta/modules/KadastaHost.sys.mjs) | Subprocess launch, independent stdout/stderr reads, bounded writes, handshake/deadlines, status button, lifecycle/reporting |
| [Privileged adapter](../browser/kadasta/modules/GeckoAdapter.sys.mjs) | Fixed `describe_host` and `list_pages` operations using actual Gecko application/window/browser objects |
| [Gecko wire module](../browser/kadasta/modules/Wire.sys.mjs) | Incremental frame decoding, UTF-8/JSON/key validation and strict broker message validation |

Adapter page summaries contain opaque page IDs, `human` ownership and the native remote-browser flag. They intentionally contain no URL, title, cookie or page text. The adapter has no arbitrary script, navigation, input, task grant or external agent endpoint. `agentDispatchEnabled` remains false in every report.

## Typed private protocol

This link uses `kadasta.host/0`, bridge version 1. It is distinct from the future `kadasta/1` agent protocol. Each message is a 4-byte unsigned little-endian JSON byte length followed by strict UTF-8, with a 64 KiB Stage 0 frame limit.

Host to broker:

- `hello { protocol, bridgeVersion, hostBootId }`
- `ping { id }`
- `host_result { id, result: host_info | pages }`
- `shutdown { id }`

Broker to host:

- `ready { protocol, bridgeVersion, brokerVersion, brokerPid, hostBootId, capabilities }`
- `host_request { id, operation: describe_host | list_pages }`
- `pong`, `host_accepted`, `pages_accepted`, `stopped`, or bounded `error` messages.

These descriptions abbreviate wire shapes; Rust enums and Gecko validators define the exact field names and allowed variants. The first message must negotiate the expected protocol/version and a bounded boot ID. Duplicate hello, unknown fields/operations, invalid frames, unsolicited results and replayed host results fail the session. The broker has no command-line execution/eval request and accepts only `--stdio` as its launch argument.

Subprocess reads must be incremental: Gecko's exact-size reads reject both clean EOF and truncation. The implemented decoder uses chunk reads to distinguish clean EOF between frames from a partial header/payload. It preserves coalesced frames, bounds accumulation and rejects malformed UTF-8, duplicate decoded JSON keys, excessive nesting and non-finite numbers.

## Lifecycle behavior

1. Host boot/version is negotiated over inherited pipes; the core requests actual host and page descriptions.
2. Core acknowledges results; host ping/pong proves the other message direction as well.
3. Protocol mismatch is reported as `incompatible`; no ready state is granted and the human browser remains running.
4. Abrupt core exit closes the pipe and reports `disconnected`; human pages and the toolbar remain.
5. Graceful core shutdown is acknowledged and reports `stopped`; the host remains running.
6. Closing the host closes stdin and waits for its core, with a bounded force-stop fallback. The test additionally verifies core cleanup when its owning host is terminated.

Reports are bounded snapshots at `<dedicated profile>/kadasta-stage0.json`; raw broker stderr is drained/counted rather than exposed to product chrome or written into the report. Synthetic test scenarios come only from the launcher-created profile marker. No remote debugging port, Marionette or system-access mode is enabled.

## Verification

```powershell
cargo test --workspace
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
node --test tests/stage0/wire.test.mjs
uv run --no-project python tests/stage0/smoke_windows.py
# Optional headless native Windows check:
uv run --no-project python tests/stage0/smoke_windows.py --headless
```

The native smoke test launches independent synthetic profiles for normal round trips, protocol mismatch, forced core exit and graceful core shutdown. It checks actual `WINNT` application metadata, page/toolbar presence, host survival, disabled agent dispatch and owned-process cleanup. Forced termination is restricted to verified expected executable images from this test's own profile reports. It never attaches to an existing user browser.

The [Windows smoke test](../tests/stage0/smoke_windows.py) writes visible and headless reports to `artifacts/stage0/`. Neither demonstrates Linux support, general website compatibility, agent authority, human takeover during real mutation, durable task receipts or performance superiority.

## Next implementation boundary

Replace the development AutoConfig bootstrap with the reviewed Firefox product overlay/build path when needed, while preserving the same private typed link. Add Linux packaging/pipe qualification to close the original Stage 0 gate. Stage 1 then adds task-owned identities, grants and the actual host-side dispatch/takeover barrier. Do not expose these introspection operations directly to external agents as a substitute for that policy layer.
