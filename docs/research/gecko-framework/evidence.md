# Kadasta Gecko architecture evidence

This review covers Gecko documentation and source as of 20 October 2026.
It informed the initial architecture before the first Kadasta build.

## Repository baseline

The repository initially contained only `.gitattributes`. This review covers the Gecko implementation and excludes earlier Chromium experiments.

## Primary-source observations

| Source | Observed support | What it does not establish |
|---|---|---|
| [Firefox desktop architecture](https://firefox-source-docs.mozilla.org/browser/overview.html) | Gecko renders both Firefox content and product chrome; tab/navigation infrastructure exists | Our product overlay, native shell or patch compatibility |
| [Supported build targets](https://firefox-source-docs.mozilla.org/build/buildsystem/supported-configurations.html) | Windows/x86-64 and Linux/x86-64 are supported upstream targets | Successful Kadasta builds on either platform |
| [Linux setup](https://firefox-source-docs.mozilla.org/setup/linux_build.html) | Native build workflow; distribution/toolchain dependencies | A downloaded or executed toolchain, all-distro compatibility |
| [Subprocess module](https://firefox-source-docs.mozilla.org/toolkit/modules/subprocess/toolkit_modules/subprocess/index.html) | Privileged async child launch with stdin/stdout pipes; pipe lifecycle and deadlock caveats | Our protocol framing, Rust integration or performance |
| [Subprocess source](https://raw.githubusercontent.com/mozilla-firefox/firefox/main/toolkit/modules/subprocess/Subprocess.sys.mjs) | Current upstream privileged module source is inspectable | A stable external embedding ABI or behavior at a future pin |
| [JSActors](https://firefox-source-docs.mozilla.org/dom/ipc/jsactors.html) | Parent/child actor infrastructure for frame/document communication | Complete semantic snapshots, safe arbitrary actors or native input coverage |
| [BrowsingContext/WindowContext](https://firefox-source-docs.mozilla.org/dom/navigation/BrowsingContext.html) | Distinct context/window lifecycle objects | A permanent document identity from one context ID |
| [Navigation replacement](https://firefox-source-docs.mozilla.org/dom/navigation/nav_replace.html) | Cross-process/group lifecycle changes, BFCache and initial-document reuse subtleties | Correct Kadasta ref invalidation without native fixtures |
| [Contextual identities](https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/API/contextualIdentities) | Containers have distinct cookie stores; feature can be disabled | Full profile separation, memory-only storage, every storage/permission boundary |
| [Native messaging](https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/Native_messaging) | An ordinary extension can communicate with a native host | A custom desktop shell, parent dispatch guard or complete input/AX contract |
| [Confined native messaging](https://firefox-source-docs.mozilla.org/toolkit/components/extensions/webextensions/native-messaging-portal-design.html) | Confined Linux packaging changes native process/manifest access and may require portals | A working Snap/Flatpak Kadasta package |
| [Remote protocols](https://firefox-source-docs.mozilla.org/remote/index.html) | BiDi and Marionette are available automation routes | Private authenticated production API or CDP parity |
| [Remote security](https://firefox-source-docs.mozilla.org/remote/Security.html) | Raw remote agent lacks authentication/encryption; system-access mode expands privilege | That localhost alone is a sufficient agent authorization boundary |
| [Remote preferences](https://firefox-source-docs.mozilla.org/remote/Prefs.html) | Testing defaults can alter update behavior; CDP support ended | Suitability of untouched automation defaults for normal browsing |
| [ESR release cycle](https://support.mozilla.org/en-US/kb/firefox-esr-release-cycle) | Extended-support maintenance and major transitions | Automatic maintenance/distribution of our fork or immunity from security defects |

The initially attempted short Subprocess and tabbrowser documentation URLs were inaccessible. Independent documentation discovery found the actual Subprocess page and tab-opening docs; no failed URL was treated as inspected content. Direct source and available lifecycle docs supplied the relevant route. Sources are mutable upstream pages reviewed as of the date above; an implementation must pin its exact source revision.

## Chosen route and alternatives

Ordinary extension/native messaging is a useful cheap baseline. Its scoped documentation does not establish the required custom shell and authoritative parent-side dispatch/takeover contract. This is a documentary coverage shortfall, not a proof that every extension-based workaround is impossible.

The selected design is a thin Firefox-derived host with a Rust child broker over private Subprocess pipes, fixed actors and host-local guard. Source interfaces support a plausible implementation route, while bridge, input, AX, storage and native display-state behavior remain open implementation gates. Do not equate documentary feasibility with executed correctness.

A standalone desktop embedder adds an unqualified host surface; Android GeckoView is not treated as a ready desktop API. External Firefox/BiDi remains a separate reference harness. Chromium is not reconsidered as the primary engine because the maintainer selected Gecko.

Rust is proposed for shared systems components, consistent with the open language choice. Product chrome/actors use Firefox's own JS/module build machinery. No dependency/toolchain versions or upstream commit are fabricated before a native spike.

## Validation boundary and stopping condition

Deliverables cover human and agent responsibilities, process startup/failure, authoritative dispatch, container/profile distinctions, command/receipt contracts, lifecycle/recovery, OS adapters, updates and staged acceptance. Initial schemas intentionally do not claim complete handshake/provisioning/event/artifact endpoints; those must be specified before implementation.

Local validation used JSON Schema draft 2020-12 through `jsonschema==4.25.1` in an isolated uv tool environment. Both schemas, 34 synthetic contract checks and 25 local file/directory links passed; the first check identified a generated-report self-link ordering issue in the validation helper, which was corrected before the passing run. The report is `design-validation.json`. These checks cover examples, forbidden operations/fields, bounded inputs and uncertain receipt invariants; they do not execute browser authorization, native framing or engine input.

APORIA validation checks ledger/blob/relationship structure and live artifact consistency, not semantic correctness or security. Native conformance, compatibility, benchmark and security gates remain unrun. The design phase stops with these limits explicit; it does not claim the browser itself is complete.

Host work was bounded to this architecture question and relevant primary interfaces. No new model API, subagent, remote target execution, background job or recurring monitoring was introduced. Machine configuration and upstream sources were not modified.
