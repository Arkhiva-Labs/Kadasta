"""Owned synthetic Kadasta totals and separate pinned-Gecko allocation reports.

Only run through the reviewed APORIA pipeline. No real profiles or Ego access.
"""
from __future__ import annotations

import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import re
import socket
import struct
import subprocess
import threading
import time
import traceback
from urllib.parse import parse_qs, urlparse
import uuid

import psutil

ROOT = Path(__file__).resolve().parents[2]
MAX_SECONDS = 55
PAGES = ("article-table", "unique-mutation")
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Fixture(BaseHTTPRequestHandler):
    observations = []
    lock = threading.Lock()

    def log_message(self, *_):
        pass

    def do_GET(self):
        query = parse_qs(urlparse(self.path).query)
        mode, role = query.get("mode", [""])[0], query.get("role", ["direct"])[0]
        if mode not in PAGES or role not in ("user", "worker", "direct"):
            self.send_error(404)
            return
        ready = f"document.documentElement.dataset.ready='1';fetch('/ready?mode={mode}&role={role}',{{method:'POST'}});"
        if mode == PAGES[0]:
            body = "<!doctype html><meta charset=utf-8><title>Owned article table</title><article><h1>Owned article</h1><table><tbody>" + "".join(
                f"<tr><td>field-{i % 16}</td><td>value-{i % 8}</td></tr>" for i in range(1000)
            ) + "</tbody></table></article><script>" + ready + "</script>"
        else:
            body = """<!doctype html><meta charset=utf-8><title>Owned unique mutation</title>
<main id=work><h1>Owned mutation</h1></main><script>
const root=document.querySelector('#work');
for(let i=0;i<1500;i++){const p=document.createElement('p');p.textContent='unique paragraph '+i+' with fixed deterministic content';root.append(p)}
let n=0;const timer=setInterval(()=>{const p=document.createElement('span');p.textContent='mutation '+n;root.append(p);if(++n===300){clearInterval(timer);READY}},4);
</script>""".replace("READY", ready)
        payload = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        mode, role = query.get("mode", [""])[0], query.get("role", [""])[0]
        if parsed.path != "/ready" or mode not in PAGES or role not in ("user", "worker", "direct"):
            self.send_error(404)
            return
        with self.lock:
            self.observations.append({"mode": mode, "role": role, "timestamp": time.time()})
        self.send_response(204)
        self.end_headers()


def closure(root_pid):
    errors, identities = [], {}
    try:
        root = psutil.Process(root_pid)
        candidates = [root, *root.children(recursive=True)]
        for process in candidates:
            try:
                identities[(process.pid, process.create_time())] = process
            except psutil.Error as error:
                errors.append({"pid": process.pid, "error": str(error)})
    except psutil.Error as error:
        errors.append({"pid": root_pid, "error": str(error)})
    return identities, errors


def alive(identities):
    result = []
    for pid, created in identities:
        try:
            process = psutil.Process(pid)
            if process.create_time() == created and process.is_running():
                result.append(pid)
        except psutil.NoSuchProcess:
            pass
    return result


def stop_owned(identities):
    targets = []
    for pid, created in identities:
        try:
            process = psutil.Process(pid)
            if process.create_time() == created:
                process.terminate()
                targets.append(process)
        except psutil.NoSuchProcess:
            pass
    _, remaining = psutil.wait_procs(targets, timeout=3)
    for process in remaining:
        expected = next((created for pid, created in identities if pid == process.pid), None)
        try:
            if expected is not None and psutil.Process(process.pid).create_time() == expected:
                process.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(remaining, timeout=2)


def os_snapshot(root_pid, known, deadline):
    probe = load("ciwg_ram_accounting", "tests/performance/ram_probe.py")
    attempts = []
    while True:
        before, errors = closure(root_pid)
        known.update(before)
        snapshot = probe.account(list(before.values()))
        after, after_errors = closure(root_pid)
        known.update(after)
        errors += after_errors + snapshot["errors"]
        if before.keys() != after.keys():
            errors.append({"error": "PID/create-time population changed while sampling"})
        snapshot.update({"timestamp": time.time(), "errors": errors, "complete": not errors and bool(before)})
        if snapshot["complete"]:
            return {"snapshot": snapshot, "rejectedAttempts": attempts}
        for field in ("privateResidentMiB", "privateCommitMiB", "summedWorkingSetMiB"):
            snapshot[field] = None
        attempts.append(snapshot)
        if time.monotonic() >= deadline:
            raise RuntimeError(f"No complete process snapshot: {errors}")
        time.sleep(.1)


def memory_report(client, require_children=True):
    result = client.execute_async_script("""
const done=arguments[arguments.length-1];
try {
 const manager=Components.classes['@mozilla.org/memory-reporter-manager;1'].getService(Components.interfaces.nsIMemoryReporterManager);
 const rows=[]; const mainPid=Services.appinfo.processID;
 const started=Date.now();
 function handleReport(process,path,kind,units,amount,description){rows.push({process:process||`Main Process (pid ${mainPid})`,rawProcess:process,path,kind,units,amount,description})}
 function displayReports(){done({available:true,mainPid,started,finished:Date.now(),rows})}
 manager.getReports(handleReport,null,displayReports,null,false);
} catch(error) { done({available:false,error:String(error),rows:[]}); }
""")
    if not isinstance(result, dict):
        raise RuntimeError("Missing Gecko memory report")
    rows = result.get("rows", [])
    valid = bool(result.get("available")) and bool(rows) and all(
        isinstance(row.get("process"), str) and row["process"] and isinstance(row.get("path"), str) and row["path"]
        and isinstance(row.get("amount"), (int, float)) and not isinstance(row["amount"], bool)
        and isinstance(row.get("kind"), int) and isinstance(row.get("units"), int)
        for row in rows)
    labels = sorted({row["process"] for row in rows}) if valid else []
    result.update({"valid": valid, "processLabels": labels,
                   "reportedPids": sorted({int(match.group(1)) for label in labels if (match := re.search(r"\bpid[ =](\d+)", label))})})
    if not valid:
        raise RuntimeError(f"Malformed or empty Gecko reports: {result.get('error')}")
    if require_children and len(labels) < 2:
        raise RuntimeError("All-process reporter did not return child-process coverage")
    return result


def wait_marionette(port, profile, deadline):
    from marionette_driver.marionette import Marionette
    client = Marionette(host="127.0.0.1", port=port, socket_timeout=2)
    while time.monotonic() < deadline:
        try:
            client.start_session(capabilities={"pageLoadStrategy": "none"})
        except Exception:
            time.sleep(.15)
            continue
        actual = Path(client.session_capabilities["moz:profile"]).resolve()
        if actual != profile.resolve():
            # Never send quit or any further command to an unexpected profile.
            raise RuntimeError(f"Unexpected Marionette profile: {actual}")
        client.socket_timeout = 10
        client.timeout.script = 8
        return client
    raise TimeoutError("Owned Marionette startup deadline")


def wait_dom(client, url, deadline):
    while time.monotonic() < deadline:
        value = client.execute_script("""let e=0,t=0;const w=document.createTreeWalker(document,NodeFilter.SHOW_ELEMENT|NodeFilter.SHOW_TEXT);while(w.nextNode()){if(w.currentNode.nodeType===1)e++;else t++}return {url:location.href,elementNodes:e,textNodes:t,ready:document.readyState==='complete'&&(location.href==='about:blank'||document.documentElement.dataset.ready==='1')};""")
        if isinstance(value, dict) and value.get("ready") and value.get("url") == url:
            return value
        time.sleep(.1)
    raise TimeoutError("Synthetic DOM readiness deadline")


def export_corpus(client, path):
    nodes = client.execute_script("""
const result=[{name:'#document',text:'',parent:null}], ids=new Map([[document,0]]);
const walker=document.createTreeWalker(document,NodeFilter.SHOW_ELEMENT|NodeFilter.SHOW_TEXT);
while(walker.nextNode()) { const n=walker.currentNode;ids.set(n,result.length);result.push({name:n.nodeType===3?'#text':n.localName,text:n.nodeType===3?n.data:'',parent:ids.get(n.parentNode)});if(result.length>100000)throw new Error('snapshot node bound'); }
return result;
""")
    if not nodes or len(nodes) > 100_000:
        raise RuntimeError("Snapshot outside node budget")
    with path.open("xb") as stream:
        stream.write(b"CIWG01\n")
        stream.write(struct.pack("<I", len(nodes)))
        for index, node in enumerate(nodes):
            parent = node["parent"]
            if (index == 0 and parent is not None) or (index > 0 and (parent is None or not 0 <= parent < index)):
                raise RuntimeError("Malformed snapshot parent relation")
            stream.write(struct.pack("<I", 0xffffffff if parent is None else parent))
            for field in ("name", "text"):
                value = node[field].encode("utf-8")
                stream.write(struct.pack("<I", len(value)))
                stream.write(value)
    return {"path": str(path), "nodes": len(nodes), "bytes": path.stat().st_size,
            "fields": ["ordered element/text topology", "node name", "text-node data"],
            "omits": ["attributes", "event handlers", "JS heap", "style/layout", "native wrappers"]}


def runtime_phase(report, origin, root, known):
    launcher = load("ciwg_runtime_launch", "tooling/runtime/launch_windows.py")
    probe = load("ciwg_runtime_account", "tests/performance/ram_probe.py")
    session = root / "kadasta-runtime"
    phase = report["kadastaRuntime"] = {"session": str(session), "success": False}
    process, status = None, None
    try:
        process = launcher.launch(session, user_url=f"{origin}/?mode={PAGES[0]}&role=user",
                                  worker_url=f"{origin}/?mode={PAGES[1]}&role=worker", seconds=28)
        phase["managerPid"] = process.pid
        identities, _ = closure(process.pid)
        known.update(identities)
        status = probe.wait_status(session, process, lambda s: s["user"]["state"] == s["worker"]["state"] == "ready", seconds=22)
        deadline = time.monotonic() + 4
        while True:
            identities, _ = closure(process.pid)
            known.update(identities)
            with Fixture.lock:
                observed = list(Fixture.observations)
            if {(PAGES[0], "user"), (PAGES[1], "worker")} <= {(x["mode"], x["role"]) for x in observed}:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("Actual-runtime fixture readiness")
            time.sleep(.1)
        phase["observations"] = observed
        phase["status"] = probe.read_status(session)
        phase["osMemory"] = probe.owned_memory(phase["status"])
        known.update(closure(process.pid)[0])
        phase["success"] = phase["osMemory"]["complete"]
    except Exception as error:
        phase["error"] = f"{type(error).__name__}: {error}"
        if status is None:
            try:
                status = probe.read_status(session)
            except Exception:
                pass
        raise
    finally:
        if process:
            try:
                if process.poll() is None:
                    if status and status.get("user", {}).get("hostPid"):
                        probe.close_owned(process, status)
                    else:
                        process.terminate()
                        process.wait(timeout=3)
            except Exception as error:
                phase["shutdownError"] = str(error)
            phase["exitCode"] = process.returncode
            try:
                final = probe.read_status(session)
                phase["finalStatus"] = final
                phase["ownedJobsEmpty"] = final["userJobProcesses"] == final["workerJobProcesses"] == 0
            except Exception as error:
                phase["finalStatusError"] = str(error)
                phase["ownedJobsEmpty"] = False
            phase["success"] = phase["success"] and phase["ownedJobsEmpty"] and process.returncode == 0


def run(run_id, runtime_source=None):
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("Invalid run identifier")
    output = ROOT / "artifacts/performance/ciwg-profile" / f"{run_id}.json"
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite {output}")
    started = time.monotonic()
    deadline = started + MAX_SECONDS
    root = ROOT / "work/ciwg-profile" / f"{run_id}-{uuid.uuid4().hex}"
    profile = root / "profile"
    report = {"schema": "kadasta.ciwg-profile/1", "run": run_id, "profile": str(profile), "pages": [], "success": False, "errors": [],
              "scope": "actual manager+user+worker OS totals followed by separate direct headless host Gecko attribution; reporter instrumentation is not identical to normal runtime"}
    server = process = client = None
    known = {}
    try:
        profile.mkdir(parents=True)
        (profile / "kadasta-profile.json").write_text(json.dumps({"stage": 0, "scenario": "normal", "instanceId": str(uuid.uuid4())}), encoding="utf-8")
        server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{server.server_port}"
        stage = load("ciwg_stage0", "tooling/stage0/launch_windows.py")
        installation = stage.verify_runtime()
        binary = stage.host_executable(installation)
        report["binary"] = str(binary)
        if runtime_source is None:
            runtime_phase(report, origin, root, known)
        else:
            source = Path(runtime_source).resolve()
            if ROOT / "artifacts/performance/ciwg-profile" not in source.parents:
                raise RuntimeError("Runtime source must be a preserved owned profile artifact")
            original = json.loads(source.read_text(encoding="utf-8"))
            prior = original.get("kadastaRuntime", {})
            if not prior.get("success") or not prior.get("ownedJobsEmpty") or not prior.get("osMemory", {}).get("complete"):
                raise RuntimeError("Prior actual-runtime observation is incomplete")
            report["kadastaRuntime"] = prior
            report["priorRuntimeArtifact"] = {"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
            report["scope"] += "; actual-runtime observation reused with provenance; this follow-up launches only one direct host"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        preferences = {"marionette.port": port, "remote.prefs.recommended": False,
                       "browser.shell.checkDefaultBrowser": False, "browser.aboutwelcome.enabled": False,
                       "browser.startup.homepage_override.mstone": "ignore", "browser.startup.page": 0,
                       "browser.sessionstore.resume_from_crash": False}
        (profile / "user.js").write_text("".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in preferences.items()), encoding="utf-8")
        with (root / "stdout.log").open("wb") as stdout, (root / "stderr.log").open("wb") as stderr:
            process = subprocess.Popen([str(binary), "-app", str(installation / "browser/application.ini"), "-headless", "-no-remote", "--marionette", "--remote-allow-system-access", "-profile", str(profile), "-new-window", "about:blank"], stdout=stdout, stderr=stderr, creationflags=subprocess.CREATE_NO_WINDOW)
        known.update(closure(process.pid)[0])
        client = wait_marionette(port, profile, min(deadline - 20, time.monotonic() + 10))
        actual_pid = client.session_capabilities["moz:processID"]
        report["directHostPid"] = actual_pid
        report["marionetteProfileVerified"] = True
        report["directHostHeadless"] = True
        client.set_context("chrome")
        report["resourcePolicy"] = client.execute_script("return {fission:Services.appinfo.fissionAutostart,sandbox:Services.prefs.getIntPref('security.sandbox.content.level',-1),headlessEnvironment:Services.env.get('MOZ_HEADLESS')==='1'};")
        for mode in ("blank", *PAGES):
            client.set_context("content")
            url = "about:blank" if mode == "blank" else f"{origin}/?mode={mode}&role=direct"
            client.navigate(url)
            dom = wait_dom(client, url, min(deadline - 12, time.monotonic() + 5))
            # Collect detailed reports before exporting the document snapshot.
            client.set_context("chrome")
            reporter = memory_report(client, require_children=mode != "blank")
            os_memory = os_snapshot(actual_pid, known, min(deadline - 10, time.monotonic() + 2))
            phase = {"mode": mode, "dom": dom, "geckoMemory": reporter, "osMemory": os_memory,
                     "reporterPidsWithoutOsSnapshot": sorted(set(reporter["reportedPids"]) - {r["pid"] for r in os_memory["snapshot"]["processes"]})}
            report["pages"].append(phase)
            if mode != "blank":
                client.set_context("content")
                corpus_path = root / f"{mode}.ciwg"
                phase["corpus"] = export_corpus(client, corpus_path)
        report["success"] = report["kadastaRuntime"]["success"] and len(report["pages"]) == 3
    except Exception as error:
        report["errors"].append(f"{type(error).__name__}: {error}")
        report["traceback"] = traceback.format_exc(limit=5)
    finally:
        if process and process.poll() is None:
            known.update(closure(process.pid)[0])
        if client:
            try:
                if report.get("marionetteProfileVerified"):
                    client.set_context("chrome")
                    client.execute_script("Services.startup.quit(Ci.nsIAppStartup.eAttemptQuit);")
            except Exception as error:
                # The browser may close its control socket before replying to quit.
                # Completion is checked by owned process disappearance below.
                report["normalCloseReply"] = str(error)
        if process:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                report["cleanupFallback"] = True
        if alive(known):
            report["cleanupFallback"] = True
            try:
                stop_owned(known)
            except Exception as error:
                report["errors"].append(f"owned cleanup: {error}")
        report["remainingOwnedPids"] = alive(known)
        if server:
            server.shutdown()
            server.server_close()
        report["elapsedSeconds"] = time.monotonic() - started
        report["success"] = report["success"] and not report["errors"] and not report["remainingOwnedPids"] and report["elapsedSeconds"] < MAX_SECONDS
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    result = run(args.run)
    print(json.dumps({"success": result["success"], "report": str(ROOT / 'artifacts/performance/ciwg-profile' / f'{args.run}.json'), "errors": result["errors"]}))
    raise SystemExit(0 if result["success"] else 1)
