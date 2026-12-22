# Windows and Linux platform architecture

This document is platform design and qualification guidance. The current runnable
implementation is Windows x64, with a native Rust launcher/runtime and a pinned
prebuilt Gecko distribution. Linux IPC/lifecycle and native Ubuntu qualification
remain open; see [current status](../status.md) and [development](../development.md).

Proposed initial qualification targets: **Windows 11 x86-64** and **Ubuntu 24.04 LTS x86-64**, covering Wayland and X11. These are Kadasta's intended test targets, not results already obtained or the complete set of upstream Firefox platforms. Other distributions and ARM64 remain future qualification targets.

## Shared implementation

- Firefox product chrome, host bridge, JSActors, Gecko adapter and wire protocol.
- Rust policy, scheduler, journal, ref metadata, connection handling and CLI behavior.
- Strict schema validation, original synthetic site fixtures and expected remote effects.
- Same user/agent ownership semantics, error codes, protocol limits and recovery rules.

Produce separate native builds. No Windows binary compatibility on Linux is assumed, and WSL execution does not qualify native Linux desktop behavior. Platform-specific code belongs behind `kadasta-platform`; the policy engine must not contain path, registry or display-system branches.

## Platform adapter contract

| Responsibility | Windows | Linux |
|---|---|---|
| Host/core IPC | Anonymous stdin/stdout pipes created by the browser's Subprocess launch | Same logical pipe protocol through native process descriptors |
| Agent IPC | Local named pipe, explicit current-user DACL, reject remote clients, validate peer/session | Unix-domain socket below verified user-owned runtime directory; directory 0700/socket 0600 and peer UID checks |
| Private runtime files | Resolve local application data using platform API; current-user access controls | Prefer verified `$XDG_RUNTIME_DIR/kadasta`; no shared `/tmp` predictable endpoint |
| Persistent state | Dedicated Kadasta data/profile directories below the user's application data | Separate XDG data/config/state directories; managed Gecko profile path recorded explicitly |
| Core failure | Parent observes pipe EOF/exit, closes agent gate and reconciles receipts | Same; close descriptors and reap child without zombies |
| Child shutdown | Close stdin, drain bounded output, wait, then terminate only owned processes if needed | Same; signals/process groups limited to explicitly owned descendants |
| Desktop behavior | Native window/input/IME, DPI and file-dialog tests | Native Wayland/X11, scaling, compositor, input/IME and file-dialog tests |
| Initial packaging | Signed product installer with matching browser/core versions | Native `.deb` for the qualified Ubuntu target; development archive is not a universal distro promise |

If XDG runtime ownership/permissions cannot be established, disable the agent gateway and leave human browsing available. Do not silently fall back to a weak public endpoint. Sandboxed Flatpak/Snap builds need separately qualified portal/native-process integration and are deferred for v1.

Use an ACL-protected launch/session credential in addition to peer checks. Same-user PID/UID matching helps reject unrelated endpoints but does not contain an arbitrary program already executing as that user. Endpoints are instance-scoped; stale endpoint cleanup requires verified ownership and a live-instance check.

## Upstream integration

Use a supported Firefox ESR release as the initial candidate. Before implementation claims, pin the exact source commit, release/channel, build configuration, toolchains and ordered patch set. Store these in a real upstream lock/manifest when selected; no placeholder commit is presented as a working dependency today.

Keep the Firefox source checkout out of the hand-authored application modules. Track product overlay files and small patches with rationale/owner/conformance gate. Preserve upstream multiprocess and sandbox configuration. Internal Subprocess/actor/input hooks are version-sensitive and must be checked at each pin.

Build natively on Windows and Linux first using upstream-supported toolchains. Use Rust for the broker and the Firefox-provided JS/module build machinery for product chrome. Choose concrete Rust/toolchain/dependency versions during the first native spike, then lock them. Avoid introducing an unrelated Electron/Tauri shell around Gecko.

The repository has a Cargo workspace and lockfile, Node-based tooling/tests and
uv-driven Python build/test tools. Preserve those established boundaries when
adding a platform. Source review is not a successful native Linux build.

## Release and update ownership

Each release records browser/core/protocol versions, upstream revision, patch manifest, schema/journal migration versions and qualified OS/display modes. Refuse mismatched incompatible host/core pairs; do not leave an older core running against a newly updated host.

Kadasta owns its fork's update publication and signing. Do not assume Mozilla's update infrastructure will distribute our modified product. Integrate upstream fixes on a documented triage/release process; ESR reduces some feature churn but still requires timely updates and major ESR transitions.

Verify a signed release manifest and platform artifact before installation. Apply updates only after new task admission is stopped and in-flight work is resolved or marked uncertain. Never run an automatic OS-wide package-manager command from an agent task. Linux package and self-update ownership must not compete; the initial packaged deployment uses its declared package update path.

Journal migration must be transactional/recoverable; back up metadata before irreversible changes. Profile migrations need explicit compatibility testing. Never promise safe engine downgrade after a profile upgrade; recovery can require a preserved pre-upgrade profile. Existing OS/browser user data outside Kadasta is never a migration cleanup target.

## Platform qualification matrix

For each native target test startup/handshake, schema negotiation, pipe backpressure/EOF, foreign-peer rejection, profile lock, grant creation, input/frame routing, takeover, broker crash, disk-full receipt failure and task cleanup preserving human tabs.

Additionally test Windows DPI/IME/window occlusion and Linux Wayland/X11 fractional scaling/occlusion/locked-session behavior. Native Gecko input should not depend on global desktop automation permissions or compositor-wide pointer injection. An operation that cannot work in a display state returns explicit suspension instead of stealing focus or disabling the sandbox.

Media codecs/DRM, WebRTC, enterprise authentication, extension compatibility, accessibility integration and GPU backends need separate acceptance tests before being advertised. Their upstream existence is not qualification of our build/distribution.

Primary platform documentation: [supported Firefox targets](https://firefox-source-docs.mozilla.org/build/buildsystem/supported-configurations.html), [Linux builds](https://firefox-source-docs.mozilla.org/setup/linux_build.html), [confined native messaging constraints](https://firefox-source-docs.mozilla.org/toolkit/components/extensions/webextensions/native-messaging-portal-design.html). These establish source feasibility and constraints, not Kadasta runtime support.
