"""Production CLI semantic-DOM fixture for Windows native-agent coverage.

This is intentionally independent of Marionette/DevTools.  It exercises only
the public ``kadasta-runtime agent request`` pipe and two loopback origins.
Run after the semantic worker overlay is available; this module does not launch
anything during collection/import.
"""
from __future__ import annotations

import importlib.util
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import threading
import time
import traceback
import uuid

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


launcher = load("semantic_forms_launcher", ROOT / "tooling/runtime/launch_windows.py")
runtime_fixture = load("semantic_forms_runtime_fixture", ROOT / "tests/runtime/smoke_windows.py")


class FormsFixture(BaseHTTPRequestHandler):
    lock = threading.Lock()
    submissions: list[tuple[str, dict]] = []

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/cross":
            body = """<!doctype html><title>Cross origin</title>
            <label id=cross-label>Remote city</label><input id=remote-city aria-labelledby=cross-label>
            <button id=remote-button>Remote action</button><script>
            document.querySelector('#remote-city').addEventListener('input',e=>fetch('/proof',{method:'POST',body:JSON.stringify({kind:'cross',trusted:e.isTrusted,text:e.currentTarget.value})}));
            document.querySelector('#remote-button').addEventListener('click',e=>fetch('/proof',{method:'POST',body:JSON.stringify({kind:'crossbutton',trusted:e.isTrusted})}));</script>"""
        elif path == "/frame":
            body = """<!doctype html><title>Frame</title>
            <label for=frame-city>Frame city</label><input id=frame-city>
            <button id=frame-button>Frame action</button><a id=frame-next href=/frame-next>Frame next</a>
            <script>document.querySelector('#frame-button').addEventListener('click',e=>fetch('/proof',{method:'POST',body:JSON.stringify({kind:'framebutton',trusted:e.isTrusted})}));</script>"""
        elif path == "/frame-next":
            body = """<!doctype html><title>Frame next</title>
            <label for=frame-city-next>Frame city next</label><input id=frame-city-next>
            <button id=frame-next-button>Frame next action</button>"""
        else:
            body = """<!doctype html><html><head><title>Semantic forms</title>
            <style>#hidden-label{display:none}</style></head><body>
            <span id=hidden-label>Hidden accessible label</span>
            <h1>Semantic forms</h1><main id=semantic-main>
            <form id=profile name=Shipping aria-label="Shipping"><fieldset><legend>Shipping</legend>
              <label for=city-a>City</label><input id=city-a name=city required aria-describedby=city-help>
              <span id=city-help>Use your current city</span>
              <label for=country>Country</label><select id=country name=country>
                <option disabled selected>Choose a country</option><option>Indonesia</option><option disabled>Disabledland</option><option label="  Japan &#10; ">PRIVATE_OPTION_JP</option></select>
              <label for=colors>Colors</label><select id=colors multiple>
                <option>Red</option><option>Green</option><option disabled>Blue</option></select>
              <button type=button id=replace-options>Refresh options</button>
            </fieldset></form><form id=billing name=Billing aria-label="Billing"><fieldset><legend>Billing</legend>
              <label for=city-b>City</label><input id=city-b name=city>
            </fieldset></form>
            <fieldset disabled><legend><label for=legend-check>Enabled legend check</label><input id=legend-check type=checkbox></legend>
              <label for=disabled-field>Disabled group field</label><input id=disabled-field>
            </fieldset></main>
            <input id=hidden-input aria-labelledby=hidden-label>
            <input aria-labelledby=deep-source title="Safe deep label">
            <label id=editor-label for=editor>Editor field</label><div id=editor role=textbox aria-labelledby=editor-label contenteditable=true>EDITABLE_SECRET</div>
            <label for=start-date>Start date</label><input id=start-date type=date>
            <label for=start-time>Start time</label><input id=start-time type=time>
            <label><input id=native-check type=checkbox>Native flag</label>
            <div id=custom-switch role=switch aria-checked=false tabindex=0>Custom switch</div>
            <div id=shadow-host></div><div id=slot-host>
              <div slot=form-slot><label for=slotted-input>Slotted field</label><input id=slotted-input></div>
            </div>
            <iframe id=same-frame src=/frame></iframe>
            <iframe id=cross-frame src=CROSS_ORIGIN/cross></iframe>
            <script>
              const host=document.querySelector('#shadow-host'); const root=host.attachShadow({mode:'open'});
              const rich=document.createElement('div'); rich.contentEditable='true'; document.body.appendChild(rich);
              let deep=rich; for(let index=0;index<70;index++){const span=document.createElement('span'); deep.appendChild(span); deep=span;}
              deep.id='deep-source'; deep.textContent='DEEP_EDITABLE_SECRET';
              root.innerHTML='<label for="shadow-input">Shadow field</label><input id="shadow-input">';
              const slotHost=document.querySelector('#slot-host'); const slotRoot=slotHost.attachShadow({mode:'open'});
              slotRoot.innerHTML='<slot name="form-slot"></slot>'; slotHost.firstElementChild.slot='form-slot';
              document.querySelector('#custom-switch').addEventListener('click',e=>{
                e.currentTarget.setAttribute('aria-checked',e.currentTarget.getAttribute('aria-checked')!=='true');
                fetch('/proof',{method:'POST',body:JSON.stringify({kind:'switch',trusted:e.isTrusted,checked:e.currentTarget.getAttribute('aria-checked')})});
              });
              document.querySelector('#native-check').addEventListener('change',e=>fetch('/proof',{method:'POST',body:JSON.stringify({kind:'checkbox',trusted:e.isTrusted,checked:e.currentTarget.checked})}));
              document.querySelector('#editor').addEventListener('input',e=>fetch('/proof',{method:'POST',body:JSON.stringify({kind:'editor',trusted:e.isTrusted,text:e.currentTarget.textContent})}));
              document.querySelector('#slotted-input').addEventListener('input',e=>fetch('/proof',{method:'POST',body:JSON.stringify({kind:'slotted',trusted:e.isTrusted,text:e.currentTarget.value})}));
              document.querySelector('#shadow-host').shadowRoot.querySelector('#shadow-input').addEventListener('input',e=>fetch('/proof',{method:'POST',body:JSON.stringify({kind:'shadow',trusted:e.isTrusted,text:e.currentTarget.value})}));
              document.querySelector('#start-date').addEventListener('input',e=>fetch('/proof',{method:'POST',body:JSON.stringify({kind:'date',trusted:e.isTrusted,text:e.currentTarget.value})}));
              document.querySelector('#start-time').addEventListener('input',e=>fetch('/proof',{method:'POST',body:JSON.stringify({kind:'time',trusted:e.isTrusted,text:e.currentTarget.value})}));
              document.querySelector('#profile').addEventListener('submit',e=>e.preventDefault());
              document.querySelector('#replace-options').addEventListener('click',()=>{
                const select=document.querySelector('#country'); select.replaceChildren(new Option('Indonesia'),new Option('Japan'));
              });
            </script></body></html>"""
        payload = body.replace("CROSS_ORIGIN", getattr(self, "cross_origin", "http://127.0.0.1")).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        size = min(int(self.headers.get("Content-Length", "0")), 32768)
        raw = self.rfile.read(size)
        with self.lock:
            self.submissions.append((self.path, json.loads(raw or b"{}")))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *_):
        pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            pass


def wait_for(predicate, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        time.sleep(0.1)
    raise TimeoutError("Semantic forms fixture deadline expired")


def _control(observation, label):
    return next(control for control in observation["controls"] if control.get("label") == label)


def main():
    output = ROOT / "artifacts/agent/forms-windows.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    session = ROOT / "work/runtime-form-tests" / str(uuid.uuid4())
    first = ThreadingHTTPServer(("127.0.0.1", 0), FormsFixture)
    second = ThreadingHTTPServer(("127.0.0.1", 0), FormsFixture)
    threading.Thread(target=first.serve_forever, daemon=True).start()
    threading.Thread(target=second.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{first.server_port}"
    cross_origin = f"http://localhost:{second.server_port}"
    FormsFixture.cross_origin = cross_origin
    process = None
    evidence = {"passed": False, "session": str(session), "checks": [],
                "scope": "Production CLI, owned random profile, two loopback origins; no debug endpoint"}
    try:
        executable = launcher.stage0.verify_runtime() / "kadasta/kadasta-runtime.exe"
        process = launcher.launch(session, isolated=True, user_url=origin, seconds=240)

        def report():
            return json.loads((session / "runtime-status.json").read_text(encoding="utf-8"))

        def call(command, expect=None, allow_unknown=False):
            completed = subprocess.run(
                [str(executable), "agent", "request", "--session", str(session.resolve())],
                input=json.dumps(command), text=True, encoding="utf-8", capture_output=True, timeout=35,
            )
            reply = json.loads(completed.stdout) if completed.stdout.strip() else None
            if allow_unknown and reply and reply.get("error") == "action_outcome_unknown":
                return None  # Verify the new frame document below; never replay.
            if expect:
                if not reply or reply.get("ok") or reply.get("error") != expect:
                    raise AssertionError(f"Expected {expect}: {completed.stdout} {completed.stderr}")
                return None
            if completed.returncode or not reply or not reply.get("ok"):
                safe = {key: ("<redacted>" if key in {"value", "text"} else value) for key, value in command.items()}
                raise AssertionError(f"Command failed: {safe}: {completed.stdout} {completed.stderr}")
            return reply["result"]

        wait_for(lambda: (r if (r := report())["user"]["state"] == "ready" else None))
        call({"op": "start"})
        wait_for(lambda: (r if (r := report())["worker"]["state"] == "ready" else None))
        page = call({"op": "pages"})[0]["pageId"]
        call({"op": "navigate", "pageId": page, "url": origin})
        observation = call({"op": "observe", "pageId": page})
        disabled_field = _control(observation, "Disabled group field")
        call({"op": "fill", "pageId": page, "elementRef": disabled_field["elementRef"], "value": "blocked"}, expect="element_not_interactable")
        encoded = json.dumps(observation, ensure_ascii=False)
        assert "DEEP_EDITABLE_SECRET" not in encoded and "PRIVATE_OPTION_JP" not in encoded
        assert _control(observation, "Safe deep label")["name"] == "Safe deep label"
        assert all(key not in control for control in observation["controls"] for key in ("value", "password"))
        for secret in ("EDITABLE_SECRET", "HIDDEN_SECRET", "PASSWORD_INITIAL_SECRET"):
            assert secret not in encoded
        assert _control(observation, "City")["required"] is True
        city = _control(observation, "City")
        assert city["description"] == "Use your current city"
        assert city["formName"] == "Shipping"
        assert city["invalid"] is True and "valueMissing" in city["validationErrors"]
        assert observation.get("headings") and any(item.get("name") == "Semantic forms" for item in observation["headings"])
        assert observation.get("landmarks") and any(item.get("role") == "main" for item in observation["landmarks"])
        assert city.get("groupName") == "Shipping"
        assert _control(observation, "Enabled legend check")["disabled"] is False
        assert _control(observation, "Disabled group field")["disabled"] is True
        hidden = _control(observation, "Hidden accessible label")
        assert hidden["elementRef"]
        assert _control(observation, "Shadow field")["elementRef"]
        assert _control(observation, "Slotted field")["elementRef"]
        evidence["checks"].append("aria-labelledby hidden target and describedby/required semantics")

        # Duplicate City controls require explicit semantic scope.
        call({"op": "find", "pageId": page, "role": "textbox", "name": "City"}, expect="ambiguous_match")
        scoped = call({"op": "find", "pageId": page, "role": "textbox", "name": "City", "formName": "Billing"})
        assert scoped["elementRef"] != city["elementRef"]
        observation = call({"op": "observe", "pageId": page})
        evidence["checks"].append("formName/fieldset duplicate disambiguation")

        country = _control(observation, "Country")
        call({"op": "select", "pageId": page, "elementRef": country["elementRef"], "optionLabel": "Japan"})
        call({"op": "select", "pageId": page, "elementRef": country["elementRef"], "optionLabel": "Japan"})
        call({"op": "select", "pageId": page, "elementRef": country["elementRef"], "optionLabel": "Disabledland"}, expect="option_disabled")
        colors = _control(observation, "Colors")
        call({"op": "select", "pageId": page, "elementRef": colors["elementRef"], "optionIndexes": [0, 1]})
        call({"op": "select", "pageId": page, "elementRef": colors["elementRef"], "optionIndexes": []})
        call({"op": "click", "pageId": page, "elementRef": _control(observation, "Refresh options")["elementRef"]})
        call({"op": "select", "pageId": page, "elementRef": country["elementRef"], "optionLabel": "Japan"}, expect="stale_ref")
        observation = call({"op": "observe", "pageId": page})
        country = _control(observation, "Country")
        call({"op": "select", "pageId": page, "elementRef": country["elementRef"], "optionLabel": "Japan"})
        evidence["checks"].append("single/multi select repeat-idempotence and disabled option rejection")

        native = _control(observation, "Native flag")
        switch = _control(observation, "Custom switch")
        call({"op": "check", "pageId": page, "elementRef": native["elementRef"], "checked": True})
        call({"op": "check", "pageId": page, "elementRef": native["elementRef"], "checked": True})
        call({"op": "check", "pageId": page, "elementRef": switch["elementRef"], "checked": True})
        call({"op": "check", "pageId": page, "elementRef": switch["elementRef"], "checked": True})
        proof = wait_for(lambda: [item for item in FormsFixture.submissions if item[0] == "/proof"] if {item[1].get("kind") for item in FormsFixture.submissions if item[0] == "/proof"} >= {"checkbox", "switch"} else None)
        assert any(item[1].get("kind") == "checkbox" and item[1].get("trusted") for item in proof)
        assert any(item[1].get("kind") == "switch" and item[1].get("trusted") for item in proof)
        evidence["checks"].append("native checkbox and ARIA switch idempotence")

        # Values and editable contents are never returned by observation, but
        # the public fill operation must still produce trusted native input.
        editor = _control(observation, "Editor field")
        shadow = _control(observation, "Shadow field")
        slotted = _control(observation, "Slotted field")
        date = _control(observation, "Start date")
        clock = _control(observation, "Start time")
        call({"op": "fill", "pageId": page, "elementRef": editor["elementRef"], "value": "typed editor"})
        call({"op": "fill", "pageId": page, "elementRef": shadow["elementRef"], "value": "typed shadow"})
        call({"op": "fill", "pageId": page, "elementRef": slotted["elementRef"], "value": "typed slot"})
        call({"op": "fill", "pageId": page, "elementRef": date["elementRef"], "value": "2026-10-29"})
        call({"op": "fill", "pageId": page, "elementRef": clock["elementRef"], "value": "14:30"})
        expected_proof = {"editor": "typed editor", "shadow": "typed shadow", "slotted": "typed slot", "date": "2026-10-29", "time": "14:30"}
        proof = wait_for(lambda: [item for item in FormsFixture.submissions if item[0] == "/proof"] if all(any(item[1].get("kind") == kind and item[1].get("text") == value for item in FormsFixture.submissions if item[0] == "/proof") for kind, value in expected_proof.items()) else None)
        assert all(any(item[1].get("kind") == kind and item[1].get("text") == value and (kind in {"date", "time"} or item[1].get("trusted")) for item in proof) for kind, value in expected_proof.items())
        assert "typed editor" not in json.dumps(call({"op": "observe", "pageId": page}), ensure_ascii=False)
        evidence["checks"].append("contenteditable/shadow/slotted trusted fill with value exclusion")

        # Frame discovery/targeting: use IDs returned by top-level observation.
        frames = observation.get("frames", [])
        same = next(frame for frame in frames if (frame.get("url") or "").endswith("/frame"))
        frame_observation = call({"op": "observe", "pageId": page, "frameId": same["frameId"]})
        frame_button = _control(frame_observation, "Frame action")
        call({"op": "click", "pageId": page, "frameId": same["frameId"], "elementRef": frame_button["elementRef"]})
        wait_for(lambda: any(item[1].get("kind") == "framebutton" and item[1].get("trusted") for item in FormsFixture.submissions))
        call({"op": "click", "pageId": page, "elementRef": frame_button["elementRef"]}, expect="stale_ref")
        frame_next = _control(frame_observation, "Frame next")
        call({"op": "click", "pageId": page, "frameId": same["frameId"], "elementRef": frame_next["elementRef"]}, allow_unknown=True)
        def loaded_frame_next():
            items = call({"op": "observe", "pageId": page}).get("frames", [])
            return items if any((frame.get("url") or "").endswith("/frame-next") for frame in items) else None
        frames = wait_for(loaded_frame_next)
        call({"op": "observe", "pageId": page, "frameId": same["frameId"]}, expect="stale_frame")
        frames = call({"op": "observe", "pageId": page}).get("frames", frames)
        same = next(frame for frame in frames if (frame.get("url") or "").endswith("/frame-next"))
        frame_observation = call({"op": "observe", "pageId": page, "frameId": same["frameId"]})
        assert _control(frame_observation, "Frame city next")["elementRef"]
        cross = next(frame for frame in frames if (frame.get("url") or "").startswith(cross_origin))
        cross_observation = call({"op": "observe", "pageId": page, "frameId": cross["frameId"]})
        remote = _control(cross_observation, "Remote city")
        call({"op": "fill", "pageId": page, "frameId": cross["frameId"], "elementRef": remote["elementRef"], "value": "remote city"})
        call({"op": "click", "pageId": page, "frameId": cross["frameId"], "elementRef": _control(cross_observation, "Remote action")["elementRef"]})
        wait_for(lambda: any(item[1].get("kind") == "crossbutton" and item[1].get("trusted") for item in FormsFixture.submissions))
        proof = wait_for(lambda: [item for item in FormsFixture.submissions if item[0] == "/proof"] if any(item[1].get("kind") == "cross" for item in FormsFixture.submissions if item[0] == "/proof") else None)
        assert any(item[1].get("kind") == "cross" and item[1].get("trusted") for item in proof)
        evidence["checks"].append("same-origin and cross-origin explicit frame targeting with wrong-frame refusal")

        # Navigation invalidates frame IDs; this must not fall back to top-level.
        call({"op": "navigate", "pageId": page, "url": origin + "/frame"})
        call({"op": "observe", "pageId": page, "frameId": same["frameId"]}, expect="stale_frame")
        evidence["checks"].append("child/frame identity becomes stale after child and top navigation")
        call({"op": "stop"})
        runtime_fixture.close_browser(report()["user"]["hostPid"])
        assert process.wait(timeout=40) == 0
        evidence["passed"] = True
    except Exception as error:
        evidence.update(error=str(error), traceback=traceback.format_exc())
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        first.shutdown(); first.server_close()
        second.shutdown(); second.server_close()
        output.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"passed": evidence["passed"], "report": str(output)}, indent=2))
    raise SystemExit(0 if evidence["passed"] else 1)


if __name__ == "__main__":
    main()
