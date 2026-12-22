# Kadasta browser chrome and Rooms overview

The native Windows host follows the two Ego screenshots supplied by the maintainer:
horizontal rounded tabs, compact native navigation, a charcoal address field,
and a large Rooms preview grid. Kadasta retains its identity assets, muted teal
selection and focus colors, and Rooms terminology. No Ego/Google logos or
user shortcuts are copied into runtime assets. Web pages retain their own
content and styling.

The implementation lives in `ChromeShell.sys.mjs` and
`ChromeShellStyles.sys.mjs`. It styles Gecko's real tab strip, address bar and
caption controls. It does not replace navigation with a web mockup or maintain
a second tab model. The worker panel is closed initially and remains available
through its existing toolbar toggle.

## Using the overview

- Use the four-square button beside the Windows controls, or
  **Ctrl+Shift+Space**, to toggle the overview.
- Preview cards select the corresponding real Room and return to browsing.
- The plus card opens an inline, labeled room-name form. Create applies the
  existing Room model; Cancel leaves state unchanged. Name validation reports
  errors in place.
- The centered room-count menu retains the native Room management commands.
- Escape closes the overview, or cancels an open inline form first. Ctrl+L
  returns directly to the real address bar. Focus returns to the opener.

Previews use Gecko's native viewport snapshot with bounded canvas dimensions.
They reference the last-selected loaded tab for each Room. Pending/lazy tabs
are not loaded solely to produce a preview. A tab without a usable snapshot
shows its title placeholder. Preview canvases are local, transient and
bounded by the room count; there is no network thumbnail service. This is not
a measured memory/performance guarantee.

## Verification

Native Windows QA is in `tests/ui/smoke_windows.py`. The report and screenshots
are under `artifacts/ui/windows-smoke/`.

The executed fixture verifies 1440x900, 1280x800 and 1000x760 outer window
sizes; native geometry and horizontal overflow; actual preview pixels;
real Room selection; focus restoration and Escape; inline Create and Cancel.
Fixtures use local data pages, marked profiles and verified owned processes.
Existing Rooms clean-restart and six worker lifecycle scenarios passed during
the UI work, along with fourteen JavaScript model/protocol/resource checks.

```powershell
uv run --no-project --with marionette-driver==3.7.1 python tests/ui/smoke_windows.py
```

The checks use native chrome commands, DOM interaction and Gecko keyboard
events. Physical OS input, Narrator, display scaling, high contrast, light
appearance and Ubuntu execution have not been qualified. Native rename/menu
prompts remain the existing controls; the new overview uses an inline creation
form. The overview is an adaptation of the supplied layout, not a claim of
complete Ego feature parity or measured pixel-perfect equivalence.

Design notes stay local in `.forma/`. Reference screenshots stay in
`artifacts/forma/references/`.
