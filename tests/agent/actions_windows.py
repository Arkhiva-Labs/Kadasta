"""Production CLI -> Rust manager -> native headless Gecko, using owned fixtures.

No Marionette, DevTools endpoint or arbitrary script execution is enabled in
Kadasta. Page scripts below are ordinary application code served over loopback.
"""
from __future__ import annotations

import importlib.util
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import socket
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


launcher = load("agent_action_launcher", ROOT / "tooling/runtime/launch_windows.py")
runtime_fixture = load("agent_action_runtime_fixture", ROOT / "tests/runtime/smoke_windows.py")


class Fixture(BaseHTTPRequestHandler):
    lock = threading.Lock()
    requests = []
    submissions = []

    def do_GET(self):
        with self.lock:
            self.requests.append((self.path.split("?")[0], self.headers.get("Cookie", "")))
        if self.path.startswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", "/form?URL_SECRET=1#fragment")
            self.end_headers()
            return
        if self.path.startswith("/broken"):
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        if self.path.startswith("/human"):
            body = "<!doctype html><title>Human Room</title><p>Human page stays here.</p><script>setInterval(()=>fetch('/human-alive'),500)</script>"
            cookie = "owner=human; Path=/; SameSite=Lax"
        elif self.path.startswith("/frame"):
            body = "<!doctype html><p>IFRAME_SECRET</p><button>Frame button</button>"
            cookie = None
        elif self.path.startswith("/next"):
            body = "<!doctype html><title>Next page</title><h1>Navigated successfully</h1><button>New document</button>"
            cookie = None
        elif self.path.startswith("/form"):
            cookie = "owner=worker; Path=/; SameSite=Lax"
            body = """<!doctype html><html><head><meta charset=utf-8><title>Agent actions 世界😀</title></head>
            <body><h1>Native form fixture 世界😀</h1>
            <form id=form><label>Name <input id=name value=INPUT_INITIAL_SECRET></label>
            <label>Notes <textarea id=notes>TEXTAREA_INITIAL_SECRET</textarea></label>
            <label>Password <input id=password type=password value=PASSWORD_INITIAL_SECRET></label>
            <label>Accept <input id=accept type=checkbox></label>
            <label>Read only <input id=readonly readonly value=READONLY_INITIAL_SECRET></label>
            <label>Short field <input maxlength=3></label>
            <button disabled>Disabled button</button><button id=submit>Send form</button></form>
            <div contenteditable>EDITABLE_SECRET</div><p hidden>HIDDEN_SECRET</p>
            <iframe src=/frame></iframe><p id=result>Waiting</p><a href=/next>Next page link</a>
            <script>
              const inputs=[];
              document.querySelector('form').addEventListener('input',e=>inputs.push(e.isTrusted));
              document.querySelector('form').addEventListener('submit',async e=>{
                e.preventDefault();
                const data={name:document.querySelector('#name').value,notes:document.querySelector('#notes').value,
                  password:document.querySelector('#password').value,accepted:document.querySelector('#accept').checked,
                  trustedClick:window.lastClickTrusted,inputEvents:inputs};
                await fetch('/submitted',{method:'POST',body:JSON.stringify(data)});
                document.querySelector('#result').textContent='Form submitted successfully';
              });
              document.querySelector('#submit').addEventListener('click',e=>window.lastClickTrusted=e.isTrusted);
            </script></body></html>"""
        else:
            cookie = None
            body = "<!doctype html><title>Fixture</title>"
        payload = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        payload = self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 32768))
        with self.lock:
            self.submissions.append((json.loads(payload), self.headers.get("Cookie", "")))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *_):
        pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            pass  # Owned browser teardown may cancel a fixture request.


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
    raise TimeoutError("Native agent fixture deadline expired")


def main():
    output = ROOT / "artifacts/agent/actions-windows.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    session = ROOT / "work/runtime-agent-tests" / str(uuid.uuid4())
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    process = None
    evidence = {"passed": False, "session": str(session), "checks": [],
                "scope": "Native Windows CLI and production worker pipe, own profiles and loopback site; no debug endpoint"}
    try:
        installation = launcher.stage0.verify_runtime()
        executable = installation / "kadasta/kadasta-runtime.exe"
        process = launcher.launch(session, isolated=True, user_url=origin + "/human", seconds=180)

        def report():
            return json.loads((session / "runtime-status.json").read_text(encoding="utf-8"))

        def call(command, expect=None):
            completed = subprocess.run([str(executable), "agent", "request", "--session", str(session.resolve())],
                input=json.dumps(command, ensure_ascii=False), text=True, encoding="utf-8", capture_output=True, timeout=30)
            reply = json.loads(completed.stdout) if completed.stdout.strip() else None
            if expect:
                if not reply or reply.get("ok") or reply.get("error") != expect or completed.returncode == 0:
                    raise AssertionError(f"Expected {expect}: {completed.stdout} {completed.stderr}")
            elif completed.returncode != 0 or not reply or not reply.get("ok"):
                raise AssertionError(f"Command {command['op']} failed: {completed.stdout} {completed.stderr}")
            return reply["result"] if reply and reply.get("ok") else reply

        initial = wait_for(lambda: (r if (r := report())["user"]["state"] == "ready" else None))
        assert initial["worker"]["state"] == "standby"
        wait_for(lambda: (session / "kadasta-agent-control.json").exists())
        call({"op": "pages"}, expect="worker_not_ready")
        call({"op": "start"})
        ready = wait_for(lambda: (r if (r := report())["worker"]["state"] == "ready" else None))
        old_worker_pid = ready["worker"]["hostPid"]
        assert ready["user"]["hostPid"] != old_worker_pid
        assert not runtime_fixture.visible_windows(old_worker_pid)
        evidence["checks"].append("on-demand headless worker start")

        # The pipe's accept deadline must not turn normal idleness into failure.
        time.sleep(31.5)

        pages = call({"op": "pages"})
        evidence["checks"].append("control endpoint survives idle accept deadline")
        page = pages[0]["pageId"]
        call({"op": "navigate", "url": origin + "/redirect?URL_SECRET=1#fragment", "pageId": page})
        observation = call({"op": "observe", "pageId": page})
        serialized = json.dumps(observation, ensure_ascii=False)
        for secret in ["INITIAL_SECRET", "EDITABLE_SECRET", "HIDDEN_SECRET", "IFRAME_SECRET", "URL_SECRET"]:
            assert secret not in serialized, f"Observation leaked {secret}"
        assert "世界😀" in serialized and observation["omittedFrames"] == 1
        evidence["checks"].append("native navigation and bounded value-free Unicode observation")

        def ref(label, observation=observation):
            return next(c["elementRef"] for c in observation["controls"] if c["label"] == label)

        call({"op": "click", "pageId": page, "elementRef": ref("Disabled button")}, expect="element_not_interactable")
        call({"op": "fill", "pageId": page, "elementRef": ref("Read only"), "value": "ignored"}, expect="element_not_interactable")
        call({"op": "fill", "pageId": page, "elementRef": ref("Short field"), "value": "too long"}, expect="value_too_large")
        call({"op": "fill", "pageId": page, "elementRef": ref("Name"), "value": "line one\nline two"}, expect="invalid_fill_value")
        call({"op": "fill", "pageId": page, "elementRef": ref("Name"), "value": "\ue007"}, expect="invalid_fill_value")
        for label, value in [("Name", "the maintainer 世界😀"), ("Notes", "Native multiline\nsecond line"), ("Password", "fixture-password")]:
            call({"op": "fill", "pageId": page, "elementRef": ref(label), "value": value})
        call({"op": "click", "pageId": page, "elementRef": ref("Accept")})
        call({"op": "click", "pageId": page, "elementRef": ref("Send form")})
        submitted, cookie = wait_for(lambda: Fixture.submissions[0] if Fixture.submissions else None)
        assert submitted["name"] == "the maintainer 世界😀" and submitted["notes"] == "Native multiline\nsecond line"
        assert submitted["password"] == "fixture-password" and submitted["accepted"]
        assert submitted["trustedClick"] and submitted["inputEvents"] and all(submitted["inputEvents"])
        assert "owner=worker" in cookie and "owner=human" not in cookie
        evidence["checks"].append("trusted native typing, password/textarea fill, checkbox click and form submission")

        refreshed = call({"op": "observe", "pageId": page})
        assert "Form submitted successfully" in refreshed["text"]
        assert "fixture-password" not in json.dumps(refreshed)
        call({"op": "click", "pageId": page, "elementRef": ref("Send form")}, expect="stale_ref")
        next_ref = ref("Next page link", refreshed)
        call({"op": "navigate", "url": origin + "/next", "pageId": page})
        call({"op": "click", "pageId": page, "elementRef": next_ref}, expect="stale_ref")
        assert "Navigated successfully" in call({"op": "observe", "pageId": page})["text"]
        evidence["checks"].append("refs invalidated by refresh and document navigation")
        call({"op": "navigate", "url": origin + "/broken", "pageId": page}, expect="navigation_failed")
        call({"op": "navigate", "url": origin + "/next", "pageId": page})
        evidence["checks"].append("redirects work and failed loads return an error")

        call({"op": "stop"})
        call({"op": "pages"}, expect="worker_not_ready")
        call({"op": "start"})
        restarted = wait_for(lambda: (r if (r := report())["worker"]["state"] == "ready" else None))
        assert restarted["worker"]["hostPid"] != old_worker_pid
        call({"op": "observe", "pageId": page}, expect="stale_page")
        call({"op": "stop"})
        evidence["checks"].append("stop/restart clears old worker page identities")
        assert report()["user"]["state"] == "ready"
        wait_for(lambda: any(path == "/human-alive" and "owner=human" in cookie for path, cookie in Fixture.requests))
        assert all("owner=worker" not in cookie for path, cookie in Fixture.requests if path.startswith("/human"))
        evidence["checks"].append("human profile stays isolated and responsive")
        runtime_fixture.close_browser(report()["user"]["hostPid"])
        assert process.wait(timeout=35) == 0
        evidence["passed"] = True
    except Exception as error:
        evidence.update(error=str(error), traceback=traceback.format_exc())
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        server.shutdown()
        server.server_close()
        output.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"passed": evidence["passed"], "report": str(output)}, indent=2))
    raise SystemExit(0 if evidence["passed"] else 1)


if __name__ == "__main__":
    main()
