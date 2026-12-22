"""Shared live identity through the production CLI; fresh owned profile only."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ctypes
import importlib.util
import json
from pathlib import Path
import subprocess
import threading
import traceback
import uuid

ROOT = Path(__file__).resolve().parents[2]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


base = module("shared_login_base", ROOT / "tests/agent/actions_windows.py")
launcher = base.launcher

SCRIPT = """
const identityDb=()=>new Promise((resolve,reject)=>{
  const req=indexedDB.open('kadasta-shared-fixture',1);
  req.onupgradeneeded=()=>req.result.createObjectStore('state');
  req.onsuccess=()=>resolve(req.result); req.onerror=()=>reject(req.error);
});
async function writeIdentity(value){const db=await identityDb();await new Promise((resolve,reject)=>{
  const tx=db.transaction('state','readwrite');tx.objectStore('state').put(value,'identity');
  tx.oncomplete=resolve;tx.onerror=()=>reject(tx.error);
});db.close();}
async function readIdentity(){const db=await identityDb();const value=await new Promise((resolve,reject)=>{
  const req=db.transaction('state').objectStore('state').get('identity');
  req.onsuccess=()=>resolve(req.result || '');req.onerror=()=>reject(req.error);
});db.close();return value;}
async function snapshot(){
 const session=await fetch('/session',{cache:'no-store'}).then(response=>response.json());
 return {account:session.account,local:localStorage.getItem('identity') || '',db:await readIdentity(),
  path:location.pathname,visible:document.visibilityState==='visible',focused:document.hasFocus(),note:document.querySelector('#note').value};
}
async function render(){const data=await snapshot();document.querySelector('#state').textContent=
 `account=${data.account};local=${data.local};db=${data.db}`;return data;}
document.querySelector('#update').onclick=async()=>{
 await fetch('/set-agent',{method:'POST'});localStorage.setItem('identity','agent-local');
 await writeIdentity('agent-db');await render();
};
document.querySelector('#logout').onclick=async()=>{await fetch('/logout',{method:'POST'});await render();};
document.querySelector('#note').oninput=event=>{document.querySelector('#filled').textContent=
 `Note input trusted=${event.isTrusted}; note=${event.target.value}`;};
(async()=>{
 if(location.pathname==='/login'){
  localStorage.setItem('identity','human-local');await writeIdentity('human-db');
  history.replaceState({},'', '/human');
 }
 await render();
 if(location.pathname==='/human'){
  let busy=false;
  setInterval(async()=>{if(busy)return;busy=true;try{
   const data=await render();await fetch('/human-proof',{method:'POST',body:JSON.stringify(data)});
  }finally{busy=false;}},250);
 }
})();
"""


class Fixture(BaseHTTPRequestHandler):
    proofs = []
    lock = threading.Lock()

    def do_GET(self):
        cookie = self.headers.get("Cookie", "")
        if self.path == "/session":
            account = "agent-session" if "identity=agent-session" in cookie else "human-session" if "identity=human-session" in cookie else "signed-out"
            self.send(200, json.dumps({"account": account}), "application/json")
            return
        title = "Human shared login" if self.path in {"/login", "/human"} else "Agent shared login"
        body = f"<!doctype html><meta charset=utf-8><title>{title}</title><h1>{title}</h1><p id=state>Loading</p><label>Agent note<input id=note></label><p id=filled></p><button id=update>Update shared session</button><button id=logout>Log out</button><script>{SCRIPT}</script>"
        self.send(200, body, cookie="identity=human-session; Path=/; HttpOnly; SameSite=Lax; Max-Age=3600" if self.path == "/login" else None)

    def do_POST(self):
        if self.path == "/human-proof":
            value = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 8192)))
            with self.lock:
                self.proofs.append(value)
                self.proofs[:] = self.proofs[-256:]
        cookie = "identity=agent-session; Path=/; HttpOnly; SameSite=Lax; Max-Age=3600" if self.path == "/set-agent" else "identity=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0" if self.path == "/logout" else None
        self.send(200, "{}", "application/json", cookie)

    def send(self, status, body, mime="text/html; charset=utf-8", cookie=None):
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(payload)

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            pass

    def log_message(self, *_):
        pass


def main():
    session = ROOT / "work/shared-login-tests" / str(uuid.uuid4())
    output = ROOT / "artifacts/agent/shared-login-windows.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    evidence = {"passed": False, "checks": [], "session": str(session),
                "scope": "Production shared-profile CLI, owned loopback fixture, no real credentials or debug endpoint"}
    process = None
    try:
        executable = launcher.stage0.verify_runtime() / "kadasta/kadasta-runtime.exe"

        def report():
            return json.loads((session / "runtime-status.json").read_text(encoding="utf-8"))

        def call(command, expect=None):
            completed = subprocess.run([str(executable), "agent", "request", "--session", str(session.resolve())],
                input=json.dumps(command), text=True, encoding="utf-8", capture_output=True, timeout=35)
            reply = json.loads(completed.stdout) if completed.stdout.strip() else None
            if expect:
                assert reply and not reply["ok"] and reply.get("error") == expect, f"Expected {expect}: {completed.stdout} {completed.stderr}"
                return reply
            assert completed.returncode == 0 and reply and reply["ok"], f"{command['op']} failed: {completed.stdout} {completed.stderr}"
            return reply["result"]

        def human(account, local, db):
            with Fixture.lock:
                return next((p for p in reversed(Fixture.proofs) if p["account"] == account and p["local"] == local and p["db"] == db and p["path"] == "/human" and p["visible"]), None)

        process = launcher.launch(session, user_url=origin + "/login", seconds=240)
        base.wait_for(lambda: (r if (r := report())["user"]["state"] == "ready" else None))
        base.wait_for(lambda: human("human-session", "human-local", "human-db"))
        user_pid = report()["user"]["hostPid"]
        assert not (session / "worker-profile").exists()
        call({"op": "start"})
        call({"op": "start"})  # Idempotent logical start.
        shared = report()
        assert shared["sharedProfile"] and shared["worker"]["profile"] == shared["user"]["profile"]
        assert shared["worker"]["hostPid"] == user_pid and not shared["worker"]["headless"]
        pages = call({"op": "pages"})
        assert len(pages) == 1 and not any("/human" in (page.get("url") or "") for page in pages)
        page = pages[0]["pageId"]
        call({"op": "navigate", "pageId": page, "url": origin + "/agent"})

        def observed(*markers):
            view = call({"op": "observe", "pageId": page})
            return view if all(marker in view["text"] for marker in markers) else None

        base.wait_for(lambda: observed("account=human-session", "local=human-local", "db=human-db"))
        evidence["checks"].append("human HttpOnly cookie, localStorage and IndexedDB visible to agent without copying")
        target = call({"op": "find", "pageId": page, "role": "textbox", "name": "Agent note"})
        call({"op": "fill", "pageId": page, "elementRef": target["elementRef"], "value": "shared fixture note"})
        base.wait_for(lambda: observed("Note input trusted=true; note=shared fixture note"))
        assert human("human-session", "human-local", "human-db")["note"] == ""
        evidence["checks"].append("native trusted typing is confined to the agent page")
        target = call({"op": "find", "pageId": page, "role": "button", "name": "Update shared session"})
        call({"op": "click", "pageId": page, "elementRef": target["elementRef"]})
        base.wait_for(lambda: observed("account=agent-session", "local=agent-local", "db=agent-db"))
        base.wait_for(lambda: human("agent-session", "agent-local", "agent-db"))
        assert report()["user"]["hostPid"] == user_pid and report()["user"]["pageCount"] == 1
        evidence["checks"].append("agent updates shared storage live while human page remains selected and responsive")
        call({"op": "stop"})
        assert report()["user"]["state"] == "ready" and report()["user"]["hostPid"] == user_pid
        call({"op": "pages"}, expect="worker_not_ready")
        call({"op": "start"})
        new_page = call({"op": "pages"})[0]["pageId"]
        assert new_page != page
        page = new_page
        call({"op": "navigate", "pageId": page, "url": origin + "/agent"})
        base.wait_for(lambda: observed("account=agent-session", "local=agent-local", "db=agent-db"))
        evidence["checks"].append("agent stop/restart preserves login and does not restart human Gecko")
        call({"op": "stop"})
        base.runtime_fixture.close_browser(user_pid)
        assert process.wait(timeout=40) == 0
        with Fixture.lock:
            Fixture.proofs.clear()
        process = launcher.launch(session, user_url=origin + "/human", seconds=180)
        base.wait_for(lambda: (r if (r := report())["state"] == "running" and r["user"]["state"] == "ready" else None))
        base.wait_for(lambda: human("agent-session", "agent-local", "agent-db"))
        call({"op": "start"})
        page = call({"op": "pages"})[0]["pageId"]
        call({"op": "navigate", "pageId": page, "url": origin + "/agent"})
        base.wait_for(lambda: observed("account=agent-session", "local=agent-local", "db=agent-db"))
        evidence["checks"].append("same shared profile persists across clean browser restart")
        target = call({"op": "find", "pageId": page, "role": "button", "name": "Log out"})
        call({"op": "click", "pageId": page, "elementRef": target["elementRef"]})
        base.wait_for(lambda: human("signed-out", "agent-local", "agent-db"))
        evidence["checks"].append("agent logout is immediately reflected in human browsing")
        # Close only the human window while the agent workspace remains active.
        human_windows = []
        for hwnd in base.runtime_fixture.visible_windows(report()["user"]["hostPid"]):
            title = ctypes.create_unicode_buffer(1024)
            base.runtime_fixture.user32.GetWindowTextW(hwnd, title, len(title))
            if "Human shared login" in title.value:
                human_windows.append(hwnd)
        assert len(human_windows) == 1, "Expected exactly one owned human window"
        assert base.runtime_fixture.user32.PostMessageW(human_windows[0], 0x0010, 0, 0)
        assert process.wait(timeout=40) == 0
        assert report()["state"] == "stopped" and report()["userJobProcesses"] == 0
        evidence["checks"].append("closing the human window shuts down its active agent workspace cleanly")

        # Exercise actual monitor command handlers across a second clean restore.
        process = launcher.launch(session, user_url=origin + "/human", seconds=120, monitor_cycle_smoke=True)
        host_report = session / "user-profile/kadasta-runtime-host.json"
        cycle = base.wait_for(lambda: (r if ((r := json.loads(host_report.read_text(encoding="utf-8"))).get("smokeCycle") or {}).get("phase") == "complete" else None), timeout=45)
        assert cycle["smokeCycle"]["starts"] == cycle["smokeCycle"]["stops"] == 2
        assert set(cycle["smokeCycle"]["workerPids"]) == {cycle["hostPid"]}
        assert cycle["pageCount"] == 1 and cycle["monitorPresent"] and cycle["connected"]
        evidence["checks"].append("human monitor starts and stops the shared workspace twice without restarting Gecko")
        base.runtime_fixture.close_browser(cycle["hostPid"])
        assert process.wait(timeout=40) == 0

        # Existing shared and legacy session markers permit explicit mode changes.
        process = launcher.launch(session, isolated=True, user_url=origin + "/human", seconds=90)
        base.wait_for(lambda: (r if (r := report())["state"] == "running" and r["user"]["state"] == "ready" and r["worker"]["profile"] != r["user"]["profile"] else None))
        base.runtime_fixture.close_browser(report()["user"]["hostPid"])
        assert process.wait(timeout=40) == 0
        process = launcher.launch(session, user_url=origin + "/human", seconds=90)
        base.wait_for(lambda: (r if (r := report())["state"] == "running" and r.get("sharedProfile") and r["user"]["state"] == "ready" else None))
        call({"op": "start"})
        page = call({"op": "pages"})[0]["pageId"]
        call({"op": "navigate", "pageId": page, "url": origin + "/agent"})
        base.wait_for(lambda: observed("account=signed-out", "local=agent-local", "db=agent-db"))
        evidence["checks"].append("switching isolated/shared modes preserves the existing human profile")
        call({"op": "stop"})
        base.runtime_fixture.close_browser(report()["user"]["hostPid"])
        assert process.wait(timeout=40) == 0
        evidence["passed"] = True
    except Exception as error:
        evidence.update(error=str(error), traceback=traceback.format_exc())
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        server.shutdown(); server.server_close()
        output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": evidence["passed"], "report": str(output)}, indent=2))
    raise SystemExit(0 if evidence["passed"] else 1)


if __name__ == "__main__":
    main()
