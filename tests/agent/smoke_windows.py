"""Owned Windows smoke test for the read-only page-context export.

The fixture uses a loopback HTTP server and an explicitly owned profile.  It
does not claim live worker/agent IPC; the optional CLI check only validates the
file pipeline against a synthetic Stage 1 session marker.
"""
from __future__ import annotations

import argparse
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


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


rooms = load("agent_rooms_fixture", ROOT / "tests/rooms/smoke_windows.py")


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.startswith("/frame"):
            body = "<!doctype html><title>Nested</title><p>IFRAME_SECRET</p>"
        else:
            body = """<!doctype html><html><head><meta charset=utf-8><title>Agent Fixture 世界</title>
              <style>.hidden{display:none}</style></head><body>
              <h1>Visible Unicode — 世界</h1><p>Visible observation text.</p>
              <label for=name>Display name</label><input id=name type=text value="TEXT_VALUE_SECRET">
              <label>Password <input type=password value="VALUE_SECRET"></label>
              <label>Notes <textarea id=notes>TEXTAREA_SECRET</textarea></label>
              <div contenteditable>EDIT_SECRET</div><button>Open visible button</button>
              <button disabled aria-label="Disabled button">Disabled</button>
              <a href="/next?URL_TOKEN=1#fragment">Safe link</a>
              <div class=hidden>HIDDEN_SECRET</div><script>void 'HIDDEN_SCRIPT_SECRET';</script>
              <iframe src="/frame?IFRAME_SECRET=1"></iframe></body></html>"""
        payload = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


def chrome(client, script: str, args=None):
    return client.execute_script(script, script_args=args or [])


def wait_for(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.1)
    raise TimeoutError("Agent context smoke deadline expired")


def isolate_clipboard(client):
    """Intercept only this test process's clipboard helper; leave the OS alone."""
    chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const registrar = Components.manager.QueryInterface(Ci.nsIComponentRegistrar);
      w.kadastaTestClipboard = [];
      const helper = {
        QueryInterface: ChromeUtils.generateQI(['nsIClipboardHelper']),
        copyString(value) { w.kadastaTestClipboard.push(value); },
        copyStringToClipboard(value) { w.kadastaTestClipboard.push(value); },
      };
      w.kadastaTestClipboardFactory = {
        QueryInterface: ChromeUtils.generateQI(['nsIFactory']),
        createInstance(iid) { return helper.QueryInterface(iid); },
      };
      registrar.registerFactory(Components.ID('{2dd61296-28d6-4cec-ad5b-00168fcbd31b}'),
        'Kadasta test clipboard helper', '@mozilla.org/widget/clipboardhelper;1',
        w.kadastaTestClipboardFactory);
      return true;
    """)


def attach_page_context(client):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const mod = ChromeUtils.importESModule('resource://kadasta/PageContext.sys.mjs');
      const controller = mod.getPageContext(w);
      return controller?.snapshot();
    """)


def context_snapshot(client):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const mod = ChromeUtils.importESModule('resource://kadasta/PageContext.sys.mjs');
      return mod.getPageContext(w)?.snapshot();
    """)


def navigate(client, url):
    chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const principal = Services.scriptSecurityManager.getSystemPrincipal();
      w.gBrowser.selectedBrowser.loadURI(Services.io.newURI(arguments[0]), {triggeringPrincipal: principal});
      return true;
    """, [url])
    wait_for(lambda: chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const browser = w.gBrowser.selectedBrowser;
      return browser.currentURI.spec === arguments[0] && !browser.webProgress.isLoadingDocument;
    """, [url]))


def click_share(client):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const button = w.document.getElementById('kadasta-share-page');
      if (!button || button.disabled) throw new Error('Copy page button unavailable');
      button.doCommand();
      return true;
    """)


def run_cli_pipeline(runtime, profile, context_file):
    executable = runtime / "kadasta/kadasta-runtime.exe"
    if not executable.is_file():
        return {"skipped": True, "reason": "runtime manager unavailable"}
    session = ROOT / "work/agent-tests" / str(uuid.uuid4())
    user = session / "user-profile"
    user.mkdir(parents=True)
    (session / "kadasta-session.json").write_text(json.dumps({"stage": 1, "profilePolicy": "separate-persistent-explicit-login"}), encoding="utf-8")
    (user / "kadasta-profile.json").write_text(json.dumps({
        "stage": 1, "role": "user", "sessionId": "synthetic-agent-session", "pipe": "\\\\.\\pipe\\kadasta-synthetic",
        "secret": "synthetic-secret", "profile": str(user.resolve()), "headless": False,
        "monitorSmoke": False, "monitorCycleSmoke": False,
    }), encoding="utf-8")
    destination = user / "kadasta-agent-context.json"
    destination.write_bytes(context_file.read_bytes())
    (session / "runtime-status.json").write_text(json.dumps({
        "stage": 1, "sessionId": "synthetic-agent-session", "runtimePid": 1,
        "state": "running", "capturedAt": "synthetic", "worker": {
            "state": "standby", "pageCount": 0, "headless": True, "generation": 1,
        },
    }), encoding="utf-8")
    context = subprocess.run([str(executable), "agent", "context", "--session", str(session.resolve())], capture_output=True, text=True, encoding="utf-8", check=True)
    status = subprocess.run([str(executable), "agent", "status", "--session", str(session.resolve())], capture_output=True, text=True, encoding="utf-8", check=True)
    context_result = json.loads(context.stdout)
    status_result = json.loads(status.stdout)
    if context_result["context"] != json.loads(context_file.read_text(encoding="utf-8")):
        raise AssertionError("CLI did not preserve the native page context")
    if status_result["liveStateVerified"] or status_result["worker"]["agentDispatchEnabled"]:
        raise AssertionError("CLI incorrectly advertised live state or agent dispatch")
    return {"skipped": False, "context": context_result, "status": status_result}


def scenario(binary: Path, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = ROOT / "work/agent-tests" / str(uuid.uuid4())
    port = rooms.free_port()
    process = rooms.start_host(binary, binary.parent / "browser/application.ini", profile, port)
    client = None
    pid = None
    try:
        client = rooms.connect(profile, port)
        pid = client.session_capabilities["moz:processID"]
        rooms.wait_for(lambda: chrome(client, "return !!Services.wm.getMostRecentWindow('navigator:browser')"))
        wait_for(lambda: attach_page_context(client))
        isolate_clipboard(client)
        base = f"http://127.0.0.1:{server.server_port}/main?URL_TOKEN=1#fragment"
        navigate(client, base)
        if not context_snapshot(client)["eligible"]:
            raise AssertionError("HTTP page was not eligible for sharing")
        context_file = profile / "kadasta-agent-context.json"
        click_share(client)
        wait_for(lambda: context_file.is_file() and context_snapshot(client)["status"] == "copied")
        payload = json.loads(context_file.read_text(encoding="utf-8"))
        serialized = context_file.read_text(encoding="utf-8")
        copied = chrome(client, "return Services.wm.getMostRecentWindow('navigator:browser').kadastaTestClipboard;")
        if len(copied) != 1 or json.loads(copied[0]) != payload:
            raise AssertionError("clipboard helper did not receive the exported context")
        forbidden = ["VALUE_SECRET", "TEXTAREA_SECRET", "EDIT_SECRET", "HIDDEN_SECRET", "IFRAME_SECRET", "URL_TOKEN"]
        if any(token in serialized for token in forbidden):
            raise AssertionError("context export leaked excluded page data")
        if "?" in payload["page"]["url"] or "#" in payload["page"]["url"] or "@" in payload["page"]["url"]:
            raise AssertionError("context URL was not sanitized")
        if not any(control["role"] == "textbox" for control in payload["page"]["controls"]):
            raise AssertionError("form control metadata missing")
        controls = payload["page"]["controls"]
        if payload["page"]["title"] != "Agent Fixture 世界" or "世界" not in payload["page"]["text"]:
            raise AssertionError("native export did not preserve Unicode")
        if not any(control["label"] == "Notes" for control in controls):
            raise AssertionError("wrapped textarea label missing")
        if not any(control["label"] == "Disabled button" and control["disabled"] for control in controls):
            raise AssertionError("disabled state missing")
        if not any(control.get("url") == f"http://127.0.0.1:{server.server_port}/next" for control in controls):
            raise AssertionError("sanitized link metadata missing")
        if payload["page"]["omittedFrames"] != 1:
            raise AssertionError("embedded frame omission count missing")
        baseline = context_file.read_bytes()
        navigate(client, base)
        chrome(client, """
              const w = Services.wm.getMostRecentWindow('navigator:browser');
              const mod = ChromeUtils.importESModule('resource://kadasta/PageContext.sys.mjs');
              void mod.getPageContext(w).sharePage();
              w.gBrowser.selectedTab = w.gBrowser.addTab('about:blank', {
                triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal()
              });
              return true;
        """)
        wait_for(lambda: context_snapshot(client)["status"] == "failed", timeout=5)
        if context_snapshot(client)["eligible"]:
            raise AssertionError("about:blank unexpectedly eligible for sharing")
        if context_file.read_bytes() != baseline:
            raise AssertionError("stale navigation overwrote context export")
        if chrome(client, "return Services.wm.getMostRecentWindow('navigator:browser').kadastaTestClipboard.length;") != 1:
            raise AssertionError("stale capture reached the clipboard helper")
        cli = run_cli_pipeline(rooms.launcher.runtime_directory(), profile, context_file)
        report = {"passed": True, "profile": str(profile), "context": payload, "cli": cli,
                  "scope": "Owned Windows page-context export; isolated clipboard helper; synthetic loopback HTTP; no live worker IPC"}
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report
    except Exception:
        if client is not None:
            try:
                diagnostic = {"controller": context_snapshot(client)}
                diagnostic["actor"] = client.execute_async_script("""
                  const done = arguments[arguments.length - 1];
                  const w = Services.wm.getMostRecentWindow('navigator:browser');
                  try {
                    w.gBrowser.selectedBrowser.browsingContext.currentWindowGlobal
                      .getActor('KadastaObserve').sendQuery('Kadasta:ObservePage', {deadlineMs: 500})
                      .then(result => done({result}), error => done({error: String(error), stack: error.stack}));
                  } catch (error) { done({error: String(error), stack: error.stack}); }
                """)
                diagnostic["console"] = chrome(client, "return Services.console.getMessageArray().map(m => m.message).slice(-12);")
                (output / "diagnostic.json").write_text(json.dumps(diagnostic, indent=2), encoding="utf-8")
            except Exception as diagnostic_error:
                (output / "diagnostic-error.txt").write_text(str(diagnostic_error), encoding="utf-8")
        raise
    finally:
        if client is not None:
            rooms.native_quit(client)
        try:
            process.wait(timeout=15)
        except Exception:
            if pid:
                rooms.stage0.terminate_owned(pid, binary)
            if process.poll() is None:
                rooms.stage0.terminate_owned(process.pid, binary)
                process.wait(timeout=10)
        server.shutdown()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/agent/windows-smoke")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"passed": False, "scope": "Owned Windows page-context export"}
    try:
        runtime = rooms.launcher.verify_runtime()
        binary = (args.binary or rooms.launcher.host_executable(runtime)).resolve()
        report.update(scenario(binary, args.output.resolve()))
        report.update({"binary": str(binary), "runtime": str(runtime), "passed": True})
    except Exception as error:
        report.update({"passed": False, "error": str(error), "traceback": traceback.format_exc()})
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "report": str(args.output / "report.json")}, indent=2))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
