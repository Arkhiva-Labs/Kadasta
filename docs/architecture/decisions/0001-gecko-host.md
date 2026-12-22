# ADR 0001: Gecko host and shared broker

Date: 2026-10-20. Engine decision accepted by the maintainer. Integration decision is an architecture proposal pending native qualification.

## Context

Kadasta needs a Windows/Linux browser for human use and scoped agent tasks. The repository initially contains only `.gitattributes`. There is no existing engine integration to migrate. Gecko is selected; Chromium performance comparisons do not override that instruction.

## Decision

Use a thin Firefox-derived desktop product with its native tab/content process architecture. Keep a bounded product-chrome/actor patch overlay against an exact supported Firefox ESR source revision. Preserve upstream rendering, networking, sandbox and site-isolation architecture.

A Rust child broker handles durable task policy, scheduling, receipts and the authenticated agent gateway. The privileged host launches it using Subprocess anonymous pipes. The host owns browser lifecycle and a local dispatch guard; takeover does not wait for the broker. No browser-parent restart capability is implied by the sidecar process split.

Default integrated tasks use fresh container identities, accurately described as storage contexts inside a profile. Full profile separation is a distinct later mode using another native browser instance/window. Agent APIs and the trusted human channel are separate. Native host modules are fixed product code; raw agent programs never run there.

## Alternatives assessed

| Route | Benefit | Why not the selected product architecture |
|---|---|---|
| Ordinary Firefox extension + native messaging | Small maintenance surface and documented transport | Scoped public interfaces do not establish our required parent dispatch barrier, custom shell and full native/semantic contract. Useful bounded baseline, not proven impossible to extend. |
| External Firefox through BiDi | Cheap automation/conformance route | Does not itself deliver the integrated human shell or private host authority model. Keep as a reference harness. |
| Standalone desktop Gecko embedder | Full host freedom | No ready desktop GeckoView-equivalent contract established in this review; adds substantial integration work before proving need. |
| Electron/CEF | Existing earlier prototype experience | Uses Chromium and does not satisfy the maintainer's selected Gecko foundation. |

## Consequences

Rust memory safety is helpful for broker implementation but does not contain a compromised same-user process. Product chrome is highly privileged and needs narrow audited interfaces. Gecko internal APIs are not stable embedder APIs; each upstream update must run bridge/actor/native-input conformance. Shipping a fork makes our update and distribution path our responsibility.

The first implementation must prove Subprocess handshake, local takeover and one real page input path on native Windows and Linux before more browser UI is built. If those hooks require broad engine patches, revisit the integration decision rather than silently expanding the fork.

Implementation update: [the source/artifact lock](../../../upstream/firefox-esr.lock.json) now pins Firefox ESR 153.5.1esr and its exact source/build metadata. The [Windows slice](../../stage0-windows.md) uses a local privileged AutoConfig bootstrap over verified Mozilla binaries to qualify private pipes before a full product/source-build integration. It does not compile Gecko C++, disable the content sandbox or establish Linux/task security/performance results.

Primary evidence is recorded in [the source review](../../research/gecko-framework/evidence.md).
