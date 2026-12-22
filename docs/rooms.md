# Rooms: named tab workspaces

Rooms is implemented in the Windows Gecko host. Open the four-square button
beside the window controls, or press **Ctrl+Shift+Space**, for the Rooms overview.
Select a preview to open that room. Use the plus card to enter a new room name
and create it, or cancel without changing anything. The centered room-count
menu provides rename, move-tab and remove-room commands.

Each browser window has its own room list and selected room. A new room starts
with a blank tab. Ordinary new tabs belong to the active room. Switching rooms
shows that room's tabs and remembers its last selected tab. Removing a room
moves its tabs into a surviving room; it does not close their pages.

Pinned tabs are shared across rooms. Gecko also keeps tabs sharing a camera,
microphone or screen visible. Rooms organize tabs within the same browser
profile and share its cookies/logins. The default agent workspace shares that
same live profile and account session through its own pages. Agent pages stay
outside Rooms and have no Rooms UI. The optional `--isolated-worker` mode uses a
separate persistent profile. Private windows also have no Rooms UI.

## Persistence and closing behavior

Room IDs, names, order, selected room and per-tab membership use Firefox's
native SessionStore custom window/tab values. SessionStore owns the actual
page/history restoration; no second copy of tab contents is created.

The Windows runtime enables normal session resume for its marked human
profile. Existing generated `browser.startup.page = 0` entries in that human
profile's `user.js` migrate to `3` while preserving other contents and line
endings. Default human launches allow restoration instead of forcing a new
blank window. Explicit startup URLs still open the requested window. Worker
startup preferences and explicit worker launches retain their previous behavior.

Closing the last visible tab leaves an empty room open. Gecko would otherwise
close the window while other rooms still have hidden tabs, so Rooms sets
`browser.tabs.closeWindowWithLastTab = false` in the human profile. Use the
window close button to close the whole window and save its rooms. Clean
shutdown/restart restoration has been tested; crash recovery has not.

## Scope

This is the native human-tab Rooms feature, separate from the Chromium-based
Ego SDK reference under `tooling/ego-compat`. [Native agent commands](agent-usage.md)
operate on agent-owned pages sharing the human profile by default; automatic
agent/user page handoff remains unavailable.
Native Ubuntu execution is not qualified.
Room state is window-scoped; this does not merge room lists across windows or
create separate account identities.

## Validation

The owned native Windows fixture creates and switches rooms, moves a tab,
renames a room, removes a room without losing tabs, shares pinned tabs, checks
new-tab assignment, closes the last active-room tab, and performs a clean quit
and second launch with the same profile. It verifies stable room IDs and tab
URL/membership restoration. No personal profile or remote website is used.

```powershell
node --test tests/rooms/state.test.mjs
cargo test -p kadasta-runtime
uv run --no-project --with marionette-driver==3.7.1 python tests/rooms/smoke_windows.py
```

The native fixture uses named controller methods and XUL command handlers;
it does not certify physical mouse/keyboard interactions or native prompt UI.
Reports and screenshots are under `artifacts/rooms/windows-smoke/`. The
existing native worker lifecycle fixture remains under
`tests/runtime/smoke_windows.py`.

The [browser UI checks](ui.md) additionally exercise the real overview cards,
inline creation/cancellation, preview pixels, keyboard focus and three window
sizes. This interface uses the supplied Ego screenshots as a layout reference
with independently authored Kadasta styling.
