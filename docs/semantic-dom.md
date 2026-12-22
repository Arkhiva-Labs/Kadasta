# Semantic DOM and broader forms

Kadasta's agent workspace exposes a bounded semantic view of each document rather than
dumping HTML. Agents can identify fields by role and accessible name, inspect
form context and state, then act on an opaque element reference. Human Rooms
and the older explicit human page-context export keep their existing behavior.

## What an observation contains

`agent observe` returns `kind: "kadasta.semantic-dom"`, version 1, with:

- `controls`: role, `name`/legacy `label`, description, element reference,
  disabled/readonly/required/invalid flags, fixed validation-error names,
  checked/expanded/selected state where applicable, input type, form association
  and fieldset/group name.
- `forms`, `headings`, and `landmarks`: document structure useful for choosing
  between repeated field names or understanding the current step.
- Select controls: option indexes, normalized display labels, selected/disabled
  flags, option count and option-list truncation. Raw option values are omitted.
- `frameId` and `frames`: the selected document plus bounded child-frame
  identities, names, sanitized URLs and support status.

For example, an empty required field may be described as:

```json
{
  "role": "textbox",
  "name": "Work email",
  "description": "Use your company address",
  "formName": "Signup",
  "groupName": "Contact details",
  "required": true,
  "invalid": true,
  "validationErrors": ["valueMissing"],
  "elementRef": "e-opaque-document-ref"
}
```

Names use bounded `aria-labelledby`, `aria-label`, native labels, captions and
placeholder/title fallbacks. Descriptions use `aria-describedby` or
`aria-description`. Explicitly referenced hidden labels may contribute, while
typed input, textarea, password and contenteditable contents are excluded.
Validation reports flags rather than browser validation messages containing
values. Checked/selected widget state is intentionally visible.

The implementation follows a bounded subset of the concepts in
[Accessible Name and Description Computation](https://www.w3.org/TR/accname-1.2/)
and [WAI-ARIA](https://www.w3.org/TR/wai-aria-1.2/). It does not activate Gecko's
full platform accessibility tree or claim full AccName conformance.

## Find by meaning, then act

With the normal runtime session open, use PowerShell 7:

```powershell
$kadasta = Join-Path $PWD 'dist\kadasta-win64-153.5.1esr\kadasta\kadasta-runtime.exe'
$session = Join-Path $PWD 'work\runtime\default'
& $kadasta agent start --session $session
# Navigate to your form first, then:
$target = (& $kadasta agent find --session $session --role combobox --name Country |
  ConvertFrom-Json).result
& $kadasta agent select --session $session --page $target.pageId --frame $target.frameId --ref $target.elementRef --option-label Japan
```

`find` requires an exact normalized accessible-name and role match. Repeated
names return `ambiguous_match`; narrow them with `--form Shipping`, select an
explicit frame, or inspect each control's `groupName` and use its reference.
There is no fuzzy match, CSS selector fallback or silent first-match action.

Find refreshes that document's references. Use its returned `pageId`, `frameId`
and `elementRef` immediately for the next action. Another find or observation
in the same frame expires the previous element refs.

Equivalent machine commands go to `agent request` as UTF-8 JSON on stdin:

```json
{"op":"find","pageId":"PAGE","role":"textbox","name":"City","formName":"Shipping"}
{"op":"select","pageId":"PAGE","elementRef":"REF","optionLabel":"Japan"}
{"op":"select","pageId":"PAGE","elementRef":"REF","optionIndexes":[0,2]}
{"op":"select","pageId":"PAGE","elementRef":"REF","optionIndexes":[]}
{"op":"check","pageId":"PAGE","elementRef":"REF","checked":true}
{"op":"fill","pageId":"PAGE","elementRef":"REF","value":"Replacement editor text"}
```

Select accepts exactly one targeting method: a unique display label or an index
set. Multiple selection sets the complete desired set, including empty clear;
repeating it does not toggle selected items. Changing the option elements
invalidates the saved reference. Disabled choices are rejected before effects.
Selecting an enabled option can replace a disabled selected placeholder.

Check sets the requested state rather than blindly toggling it. Disabled native
fieldset/optgroup rules, the first-legend exception, ARIA disabled/readonly state
and inert ancestors are respected. A selected native radio cannot be cleared
by check; select another radio instead.

Fill supports plain contenteditable editing hosts plus ordinary text/password,
number, date/time inputs and textarea. It replaces the contents and verifies the
result without returning it. Rich-text formatting, file uploads, month/week and
datetime-local widgets remain unqualified. Text typing uses Gecko's native input
path; select/date/time controls use its control handling, whose event flags can
differ from keyboard typing. Application-specific rich editors may need adapters.

## Frames and shadow roots

Open shadow roots and assigned slots participate in the same document's
semantic traversal. Closed-root internals are unavailable.

Observe the top document to discover its frame list, then target a supported
frame explicitly:

```json
{"op":"observe","pageId":"PAGE"}
{"op":"observe","pageId":"PAGE","frameId":"FRAME"}
{"op":"find","pageId":"PAGE","frameId":"FRAME","role":"textbox","name":"Remote city"}
{"op":"fill","pageId":"PAGE","frameId":"FRAME","elementRef":"REF","value":"Example city"}
```

Same-origin and cross-origin HTTP(S) frames use their own window actors.
References never fall back to another frame. Frame IDs are bound to the page,
top document and frame document; replacement/navigation/removal makes old
identities stale. After clicking a navigating link, observe until the new
document is present, then use its newly issued frame ID. A click acknowledgement
does not promise that navigation has completed.

Inherited `about:blank`/`about:srcdoc` documents are not supported by this slice.
Use the returned `supported` field rather than assuming every frame is actionable.

## Bounds and validation

Observations are limited to 100 controls, 12,000 UTF-16 text units and a bounded
node/depth/time budget. They expose `truncated` and `controlsTruncated`. Semantic
find refuses an incomplete control scan instead of assuming uniqueness.
Select observations expose up to 64 labels; actions support up to 1000 options.
Frame discovery is bounded to 32 contexts and eight nesting levels. The encoded
worker result is capped at 48,000 bytes inside the existing 64 KiB protocol frame.

`tests/agent/forms_windows.py` exercises the production Rust/Gecko path with owned
loopback pages: names/descriptions/validation/grouping, repeated-name ambiguity,
single/multiple selects, checkbox/switch state, editor/date/time fills, shadow
roots/slots, distinct-origin frames and stale references. The original browsing
and explicit human-sharing fixtures remain separate regression checks.
