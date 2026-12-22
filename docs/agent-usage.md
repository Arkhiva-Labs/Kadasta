# Native agent browsing on Windows

Kadasta's Rust CLI controls agent-owned Gecko pages: navigate,
observe, find, click, fill, select and check. Commands travel through an authenticated local pipe
owned by the runtime manager. By default, the agent workspace runs in the same
Gecko process and persistent `user-profile` as human Rooms. Cookies, localStorage
and IndexedDB are shared live: sign in once in a human tab, and the agent uses
that account session. Logging out applies to both. Commands target agent-owned
pages, keeping human Room pages out of agent enumeration and control. No
debugging endpoint is enabled in production.

The agent workspace uses a normal background browser window; it is not a
separate headless engine. Gecko's usual storage scope still applies:
`sessionStorage` is tab-scoped, and private/container identities and partitioned
third-party storage are not merged. Existing human profile data is reused;
the previous isolated `worker-profile` is left untouched, without copying its
cookies or passwords.

This supplies browser tools for an external agent. Built-in agent chat,
automatic human/agent handoff and full Ego feature parity are not implemented.
Ubuntu execution remains unqualified.

## Start and navigate

Open Kadasta by double-clicking `Kadasta.exe`, its normal shortcut, or the runtime launcher. Use another
PowerShell 7 terminal for agent commands, targeting the same absolute session
path. From the repository, the launcher uses the default session:

```powershell
uv run --no-project python tooling/runtime/launch_windows.py
```

In the other terminal:

```powershell
$kadasta = Join-Path $PWD 'dist\kadasta-win64-153.5.1esr\kadasta\kadasta-runtime.exe'
$session = Join-Path $PWD 'work\runtime\default'
& $kadasta agent start --session $session
& $kadasta agent pages --session $session
& $kadasta agent navigate --session $session --url 'https://example.com'
$view = & $kadasta agent observe --session $session | ConvertFrom-Json
$view.result.controls | Format-Table elementRef, role, label, disabled
```

`start` waits for the workspace to be ready. `agent stop --session $session` waits
for its agent-owned pages/window to close, keeping the human browser and shared
login running. Other commands fail with `worker_not_ready` while it
is off; they do not silently restart a worker stopped through the human monitor.
That monitor's Start/Stop buttons remain available. Closing the last human
browser window also closes the agent workspace and runtime.

For a separate account identity, launch with `--isolated-worker`. That opt-in
mode uses the previous dedicated persistent headless worker. The explicit
`--login-worker` mode implies isolation and opens its profile for manual login
before returning to isolated headless operation.

## Observe, click and fill

Worker observations now use [semantic DOM](semantic-dom.md): accessible names,
descriptions, HTML/ARIA roles, validation/state metadata, form/fieldset context,
open shadow roots and explicitly targeted HTTP(S) frames. `find` resolves one
role/name match; `select` sets dropdown options and `check` sets checked state.

Observation returns a `pageId` and opaque `elementRef` values for visible
controls. Pick a control from that observation and send its exact reference.
Navigation and observation can omit `--page` to use the worker's selected tab;
click and fill always require both the page ID and element reference.

```powershell
& $kadasta agent click --session $session --page PAGE_ID --ref ELEMENT_REF
```

For machine clients, `agent request` accepts one strict JSON command on UTF-8
stdin. Filling through JSON keeps the value out of command-line arguments:

```powershell
@{ op = 'fill'; pageId = 'PAGE_ID'; elementRef = 'ELEMENT_REF'; value = 'Hello 世界' } |
  ConvertTo-Json -Compress |
  & $kadasta agent request --session $session
```

Other JSON operations:

```json
{"op":"start"}
{"op":"stop"}
{"op":"pages"}
{"op":"navigate","url":"https://example.com","pageId":null}
{"op":"observe","pageId":null}
{"op":"click","pageId":"PAGE_ID","elementRef":"ELEMENT_REF"}
```

Responses use `kadasta.agent/1` with `requestId`, `ok`, `result` and `error`.
Failed operations also exit nonzero. Fill values are not echoed in results,
monitor reports or error messages. `agent fill --page ... --ref ... --stdin`
also accepts an exact UTF-8 field value, preserving stdin line endings.

Element references expire after another observation or find in their frame,
document navigation/removal or worker restart. `stale_ref`, `stale_frame` and
`stale_page` require a new observation. No
selectors, arbitrary script evaluation or fallback clicks are accepted.
Interrupted mutations can return `action_outcome_unknown`: inspect the current
page/application state before trying again, since a click or submission may
already have happened. If the overall command deadline expires, shared mode
closes the agent workspace and preserves the human browser. Isolated mode
terminates its worker engine. Commands are never automatically retried.

## Supported interactions and limits

- HTTP and HTTPS navigation with redirects, failed-load errors and a bounded load wait.
- Gecko WebDriver input synthesis and interactability checks for clicks.
- Replacement fill for text, search, URL, telephone, email, password, number,
  date and time inputs, textarea and plain contenteditable editing hosts.
  Disabled/readonly fields and overlong values fail.
  Single-line input newlines and WebDriver key codes fail instead of becoming shortcuts.
- Native single/multiple selects support option labels or indexes, with stale
  option-list checks. `check` is idempotent for native checkboxes/radios and
  supported ARIA checkboxes/radios/switches. A selected native radio cannot be
  unchecked through this operation.
- HTTP(S) frames are explicitly selected using issued `frameId` values. Open
  shadow roots and slots are traversed semantically. Closed-root internals,
  inherited `about:srcdoc`/`about:blank` frame documents, file uploads and rich
  editor formatting remain unsupported.
- Observation includes bounded semantic metadata within the selected document;
  typed/editor contents and password values are excluded. Child-frame contents
  require a separate frame observation. Checked/selected state is included.
  Observation URLs lose
  credentials, query and fragment. Responses stay under the 64 KiB frame limit
  and report truncation. Fill is capped at 4096 UTF-16 units.

Page text is untrusted source material for the consuming agent. Visible text
can still contain personal information; field-value exclusion is not a general
secret detector.

## Human sharing and saved status

The human browser's **Copy page for agent** toolbar action still copies and
saves explicit read-only page context. These retain their saved-file behavior:

```powershell
& $kadasta agent context --session $session
& $kadasta agent status --session $session
```

`context` returns the last shared human capture, not a worker observation.
`status` returns the manager's saved report with `liveStateVerified:false`.
Context `ageMs` uses its capture timestamp; status age uses the file's last
modification time. Use `agent observe` for a fresh worker snapshot. Stage 0
profiles are not runtime sessions.

## Validation

```powershell
cargo test -p kadasta-runtime
node --experimental-vm-modules --test tests/runtime/wire.test.mjs tests/agent/observation.test.mjs tests/performance/runtime-reporting.test.mjs
uv run --no-project python tests/agent/actions_windows.py
uv run --no-project python tests/agent/forms_windows.py
uv run --no-project python tests/agent/shared_login_windows.py
```

The native tests use the production CLI/pipe path without a debugging endpoint.
The shared-profile fixture checks live HttpOnly cookies, localStorage and
IndexedDB in both directions, trusted input on agent pages, logical stop/restart,
clean browser restart and logout propagation. The optional isolated fixtures
check trusted click/input events, Unicode,
password/textarea entry, checkbox selection, actual submission, excluded
values/frames, stale refs, redirects, failed-load recovery, idle pipe recovery, worker restart and independent
human cookies. Results are under `artifacts/agent/shared-login-windows.json`,
`actions-windows.json` and `forms-windows.json`. These bounded local fixtures do not establish arbitrary-site or
Ubuntu reliability.
