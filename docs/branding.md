# Kadasta product branding

The build uses the [source logo](../design/brand/current/kadasta-logo.png) and [wordmark](../design/brand/current/kadasta-wordmark.svg). The Windows product uses Kadasta application identity, native executable metadata and icons, menus and localized product names. The bundled browser and toolkit archives are rebranded deterministically rather than changing rendered text after page load.

## Build boundary

The builder verifies the pinned upstream installer/source metadata and the pristine executable's Mozilla signature. It retains original inputs under `.upstream/cache/` and creates `kadasta-host.exe` with Kadasta PE version resources and all native icon groups replaced. The resulting development executable is **unsigned**; it does not retain or claim Mozilla's signature. Gecko engine DLLs and security components are reused, and Gecko C++ is not compiled.

`browser/application.ini` sets the application name and vendor to Kadasta and the remoting name to `kadasta`. The verified launchers pass `-app` as the first engine argument so that Gecko reads this application data. The upstream application ID is retained for registered engine components and add-on compatibility; profiles remain explicitly assigned by Kadasta.

Both `omni.ja` archives are decoded from their optimized upstream ZIP layout and rebuilt as deterministic ZIPs. Localization identifiers and implementation names stay stable. Product display values and artwork are changed, while original license documents, contributor copyright and technical source attribution are retained. Internal compatibility identifiers such as `about:firefoxview`, built-in extension IDs and `@mozilla.org` XPCOM contracts are not product names.

Mozilla account, VPN, Relay and sponsored-feed integrations are disabled for this product. Product preferences are applied during trusted AutoConfig startup, after upstream defaults, so that upstream defaults cannot restore the unsupported product promotions. Automatic upstream updates and crash submission are disabled. A production Kadasta installer, signing certificate and update channel remain separate work.

The local product bypasses the upstream Terms of Use notification flow without recording acceptance. This is required because the pinned newtab module otherwise waits for that flow before initializing. Telemetry submission and uploads remain disabled and locked. Add-on discovery recommendations and remote default shortcuts are disabled; installing and managing add-ons remains available. The About dialog describes Kadasta and links to the preserved open-source notices instead of attributing the upstream foundation's community or fundraising program to Kadasta.

## Rebuild

```powershell
npm ci --prefix tooling/branding
node tooling/branding/generate_icons.mjs
pwsh -NoProfile -File tooling/stage0/build_windows.ps1
# Refresh a previously verified local product from preserved upstream inputs:
uv run --no-project python tooling/stage0/prepare_windows.py --refresh-overlay
```

The native Rust `Kadasta.exe` launcher carries the selected icon and this build's Kadasta product metadata. `Kadasta.lnk` points to that executable. Runtime startup needs no Python installation; build tooling still uses Python and PowerShell. The launcher verifies the assembled manifest and starts the internal engine through the Rust runtime manager with the product's application data.

## Evidence

- [Resource parser/rebrand tests](../tests/branding/test_omni_rebrand.py) check archive round trips and preservation of identifiers, URLs and license material.
- [Native icon test](../tests/branding/smoke_windows.py) compares Windows HICON pixels against the selected icon.
- [Product UI test](../tests/branding/product_ui.py) uses a temporary owned automation profile, records the runtime product name, requires meaningful primary-page rendering and captures screenshots. Automation is enabled only for that fixture.
- The build writes browser and toolkit resource audits to `artifacts/branding/`. The icon generator writes `icons.json` and `app-icons.png` there.

Legal and technical attribution is intentionally distinguished from product branding. Tests must not count an empty page as successful rebranding, and original artwork filenames alone do not prove that original artwork is still shipped: resource URLs are retained while their payloads can change.

Domain references to external services and the engine's original license notices remain accurate.
