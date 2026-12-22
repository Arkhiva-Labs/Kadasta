"""Smoke the native executable and a relocated portable archive using owned profiles."""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import threading
import traceback
import uuid

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("launcher_runtime_fixture", ROOT / "tests/runtime/smoke_windows.py")
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"<!doctype html><title>Native Kadasta executable</title><h1>Native launcher browsing works</h1>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    stage = ROOT / "work/native-launcher-tests" / str(uuid.uuid4())
    stage.mkdir(parents=True)
    evidence = {"passed": False, "checks": [], "scope": "Owned native executable and relocated package; system-only PATH; loopback HTTP"}
    server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    environment = os.environ.copy()
    windows_root = Path(os.environ["SystemRoot"])
    environment["PATH"] = str(windows_root / "System32") + ";" + str(windows_root)
    process = None
    try:
        pin = json.loads((ROOT / "upstream/firefox-esr.lock.json").read_text())
        source = ROOT / f"dist/kadasta-win64-{pin['release']}"
        relocated = stage / "Relocated build with spaces"
        subprocess.run([r"C:\Program Files\7-Zip\7z.exe", "x", str(args.archive.resolve()), f"-o{relocated}", "-y", "-bso0", "-bsp0"], check=True)
        roots = [path for path in relocated.iterdir() if (path / "Kadasta.exe").is_file()]
        assert len(roots) == 1
        bundle = roots[0]
        for name, executable, runtime, session, arguments in [
            ("development", source / "Kadasta.exe", source, stage / "session", ["--session", str(stage / "session")]),
            ("portable", bundle / "Kadasta.exe", bundle / "dist" / source.name, bundle / "work/runtime/default", []),
        ]:
            process = subprocess.Popen([str(executable), *arguments], cwd=stage, env=environment)
            current = fixture.wait_for(lambda: fixture.report(session), lambda r: r["state"] == "running" and r["user"]["state"] == "ready")
            assert current["sharedProfile"] and current["user"]["monitorPresent"]
            assert Path(current["user"]["profile"]) == session / "user-profile"
            assert not fixture.visible_windows(process.pid), "Launcher unexpectedly opened a console"
            manager = runtime / "kadasta/kadasta-runtime.exe"

            def call(command):
                completed = subprocess.run([str(manager), "agent", "request", "--session", str(session)],
                    input=json.dumps(command), text=True, encoding="utf-8", capture_output=True, timeout=30, env=environment)
                value = json.loads(completed.stdout)
                assert completed.returncode == 0 and value["ok"], (command, completed.stdout, completed.stderr)
                return value["result"]

            call({"op": "start"})
            call({"op": "navigate", "url": f"http://127.0.0.1:{server.server_port}/"})
            view = call({"op": "observe"})
            assert "Native launcher browsing works" in view["text"]
            call({"op": "stop"})
            fixture.close_browser(current["user"]["hostPid"])
            assert process.wait(timeout=40) == 0
            assert fixture.report(session)["state"] == "stopped"
            assert fixture.report(session)["userJobProcesses"] == 0
            evidence["checks"].append(f"{name}: no-Python launch, shared profile, native agent browsing and clean shutdown")

        # Corrupt only the extracted fixture copy: refusal must precede profile creation.
        changed = bundle / "dist" / source.name / "kadasta/modules/RoomState.sys.mjs"
        original = changed.read_bytes()
        rejected = bundle / "work/rejected-session"
        try:
            changed.write_bytes(original + b"\n// owned launcher-integrity fixture\n")
            process = subprocess.Popen([str(bundle / "Kadasta.exe"), "--session", str(rejected)], cwd=stage, env=environment)
            fixture.wait_for(lambda: fixture.visible_windows(process.pid))
            fixture.close_browser(process.pid)  # Owned native error dialog only.
            assert process.wait(timeout=10) != 0
            assert not rejected.exists()
            evidence["checks"].append("modified privileged overlay is rejected before a browser profile is created")
        finally:
            changed.write_bytes(original)
        evidence["passed"] = True
    except Exception as error:
        evidence.update(error=str(error), traceback=traceback.format_exc())
    finally:
        if process is not None and process.poll() is None:
            # The GUI launcher waits on a separate manager. Close this fixture's
            # owned process tree so its manager Job Object also cleans Gecko.
            subprocess.run([str(windows_root / "System32/taskkill.exe"),
                            "/PID", str(process.pid), "/T", "/F"], capture_output=True)
            process.wait(timeout=10)
        server.shutdown(); server.server_close()
        output = ROOT / "artifacts/runtime/native-launcher-windows.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": evidence["passed"], "report": str(output)}, indent=2))
    raise SystemExit(0 if evidence["passed"] else 1)


if __name__ == "__main__":
    main()
