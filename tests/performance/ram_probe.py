"""APORIA-approved owned-profile probes; never launch or operate Ego.

Modes are separate, frozen <=60s experiments. Windows USS, private commit,
and summed working set stay distinct. No working-set trimming or cache purge.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import statistics
import subprocess
import threading
import time
import traceback
import urllib.parse
import uuid

import psutil

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/performance/ram-footprint"
META_READ_RETRIES = 0


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helpers = load("ram_native", ROOT / "tests/runtime/smoke_windows.py")
launcher = helpers.launcher


def read_json(path):
    global META_READ_RETRIES
    deadline = time.monotonic() + .5
    while True:
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            if time.monotonic() >= deadline:
                raise
            META_READ_RETRIES += 1
            time.sleep(.02)


def read_status(session):
    return read_json(session / "runtime-status.json")


def wait_status(session, process, predicate, seconds=15):
    end = time.monotonic() + seconds
    latest = None
    while time.monotonic() < end:
        if process.poll() is not None:
            raise RuntimeError(f"Owned runtime exited: {process.returncode}")
        try:
            latest = read_status(session)
            if latest.get("runtimePid") == process.pid and predicate(latest):
                return latest
        except (OSError, ValueError):
            pass
        time.sleep(.04)
    raise TimeoutError(f"Owned runtime deadline; state={latest}")


def account(processes, provenance=None):
    rows, errors = [], []
    for process in processes:
        try:
            created = process.create_time()
            basic, full = process.memory_info(), process.memory_full_info()
            if not process.is_running():
                raise RuntimeError("PID identity changed while accounting")
            identity = (process.pid, created)
            row = {"pid": process.pid, "created": created, "name": process.name(),
                         "parentPid": process.ppid(), "executable": process.exe(),
                         "privateResidentBytes": full.uss, "privateCommitBytes": basic.private,
                         "workingSetBytes": basic.rss}
            if provenance is not None:
                row["provenance"] = sorted(provenance.get(identity, ()))
            rows.append(row)
        except (psutil.Error, RuntimeError) as error:
            errors.append({"pid": process.pid, "error": type(error).__name__})
    result = {"complete": not errors, "processCount": len(rows), "errors": errors, "processes": rows}
    for key, field in [("privateResidentMiB", "privateResidentBytes"), ("privateCommitMiB", "privateCommitBytes"), ("summedWorkingSetMiB", "workingSetBytes")]:
        result[key] = sum(row[field] for row in rows) / 2**20 if not errors else None
    return result


def collect_owned(status):
    roots = []
    errors = []

    def add_root(role, pid, required):
        if pid:
            roots.append((role, pid, required))
        elif required:
            errors.append({"error": "Required root PID missing", "role": role})

    add_root("manager", status.get("runtimePid"), True)
    for role in ("user", "worker"):
        host = status.get(role) or {}
        ready = host.get("state") == "ready"
        add_root(f"{role}:host", host.get("hostPid"), ready)
        add_root(f"{role}:link", host.get("linkPid"), ready)
        # Launchers may exit after handing off. If still alive, retain them and
        # their descendants in the closure, but never require their presence.
        add_root(f"{role}:launcher", host.get("launcherPid"), False)

    processes, provenance, identities = {}, {}, set()
    for role, pid, required in roots:
        try:
            parent = psutil.Process(pid)
            candidates = [parent] + parent.children(recursive=True)
        except psutil.NoSuchProcess:
            if not (role.endswith(":launcher") and not required):
                errors.append({"error": "Required or registered root disappeared", "role": role, "pid": pid})
            continue
        except psutil.Error as error:
            errors.append({"error": type(error).__name__, "role": role, "pid": pid})
            continue
        for process in candidates:
            try:
                identity = (process.pid, process.create_time())
                existing = identities.difference({identity})
                if any(item[0] == process.pid for item in existing):
                    errors.append({"error": "PID identity changed during collection", "pid": process.pid})
                    continue
                identities.add(identity)
                processes[identity] = process
                provenance.setdefault(identity, set()).add(role)
            except psutil.Error as error:
                errors.append({"error": type(error).__name__, "pid": process.pid})
    return processes, provenance, identities, errors


def owned_memory(status):
    first_processes, first_provenance, first_ids, first_errors = collect_owned(status)
    snapshot = account(list(first_processes.values()), first_provenance)
    _, _, second_ids, second_errors = collect_owned(status)
    errors = list(first_errors) + list(second_errors) + snapshot["errors"]
    if first_ids != second_ids:
        errors.append({"error": "Process closure changed while accounting",
                       "before": sorted(first_ids), "after": sorted(second_ids)})
    snapshot["reportedUserJobProcesses"] = status["userJobProcesses"]
    snapshot["reportedWorkerJobProcesses"] = status["workerJobProcesses"]
    snapshot["closureProcessCount"] = len(first_ids)
    snapshot["workerJobProcesses"] = status["workerJobProcesses"]
    snapshot["workerState"] = status["worker"]["state"]
    snapshot["userPid"] = status["user"]["hostPid"]
    snapshot["errors"] = errors
    snapshot["complete"] = not errors and snapshot["processCount"] == len(first_ids)
    if not snapshot["complete"]:
        for key in ("privateResidentMiB", "privateCommitMiB", "summedWorkingSetMiB"):
            snapshot[key] = None
    return snapshot


def ego_existing_memory():
    expected = r"C:\Program Files\Citro Labs\ego lite\Application\ego.exe".lower()
    processes = []
    for process in psutil.process_iter(["name", "exe"]):
        if (process.info.get("exe") or "").lower() == expected:
            processes.append(process)
    result = account(processes)
    result["scope"] = "Existing Ego processes only. Workload unmatched; no launch, tabs, navigation or profile access."
    return result


class Fixture(BaseHTTPRequestHandler):
    observations = []
    lock = threading.Lock()

    def log_message(self, *_): pass

    def do_GET(self):
        role = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("role", [""])[0]
        if role not in ("user", "worker"):
            self.send_response(204); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if role == "worker":
            self.send_header("Set-Cookie", "kadasta_ram_probe=synthetic; Max-Age=3600; Path=/; HttpOnly; SameSite=Lax")
        self.end_headers()
        script = """const role=ROLE,cookieBefore=COOKIE_BEFORE,pageId=performance.timeOrigin;
const send=data=>fetch('/observe',{method:'POST',body:JSON.stringify({role,cookieBefore,pageId,...data})});
send({stage:'script-start'});
try{const before=localStorage.getItem('kadasta_ram_probe');
if(role==='worker')localStorage.setItem('kadasta_ram_probe','synthetic-worker');
send({stage:'storage-complete',before});
}catch(error){send({stage:'storage-error',error:error.name+': '+error.message});}""".replace("ROLE", json.dumps(role)).replace("COOKIE_BEFORE", json.dumps("kadasta_ram_probe=synthetic" in self.headers.get("Cookie", "")))
        self.wfile.write(("<!doctype html><meta charset=utf-8><title>Kadasta owned memory fixture</title><h1>Owned memory fixture</h1><script>" + script + "</script>").encode())

    def do_POST(self):
        size = int(self.headers.get("Content-Length", "0"))
        if self.path != "/observe" or not 0 < size <= 1024:
            self.send_error(400); return
        value = json.loads(self.rfile.read(size))
        value["syntheticCookiePresent"] = "kadasta_ram_probe=synthetic" in self.headers.get("Cookie", "")
        with self.lock: self.observations.append(value)
        self.send_response(204); self.end_headers()


def close_owned(process, status):
    if process.poll() is None:
        helpers.close_browser(status["user"]["hostPid"])
        process.wait(timeout=8)
        if process.returncode != 0:
            raise RuntimeError(f"Owned runtime shutdown exit={process.returncode}")


def cycle(run):
    OUT.mkdir(parents=True, exist_ok=True)
    report = {"run": run, "success": False, "phases": {}, "measurement": "Registered process-tree Windows USS; private commit and summed working set separate. Job membership is not independently enumerated."}
    path = OUT / f"cycle-{run}-v6.json"
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    process = None
    try:
        # Verify the public default, with no --worker-url/defer flag.
        base = ROOT / "work/ram-footprint" / f"{run}-{uuid.uuid4().hex}"
        process = launcher.launch(base / "default", user_url=f"{origin}/?role=user", seconds=50)
        status = wait_status(base / "default", process, lambda r: r["user"]["state"] == "ready" and r["worker"]["state"] == "standby")
        assert status["workerJobProcesses"] == 0 and status["worker"]["hostPid"] is None
        time.sleep(1)
        standby_deadline = time.monotonic() + 6
        while True:
            report["defaultStandby"] = owned_memory(read_status(base / "default"))
            if report["defaultStandby"]["complete"]:
                break
            report.setdefault("incompleteSnapshots", []).append({"phase": "defaultStandby", **report["defaultStandby"]})
            if time.monotonic() >= standby_deadline:
                raise TimeoutError(f"Default standby coverage deadline: {report['defaultStandby']['errors']}")
            time.sleep(.25)
        close_owned(process, status); process = None
        # Same synthetic user/worker origin; only trusted real-button commands
        # may activate the worker. Two independent process generations.
        session = base / "cycle"
        process = launcher.launch(session, user_url=f"{origin}/?role=user", worker_url=f"{origin}/?role=worker", defer_worker=True, monitor_cycle_smoke=True, seconds=50)
        status = wait_status(session, process, lambda r: r["user"]["state"] == "ready")
        original_user = status["user"]["hostPid"]
        phase_seen, next_sample = {}, {}
        end = time.monotonic() + 42
        while time.monotonic() < end:
            if process.poll() is not None:
                raise RuntimeError(f"Cycle runtime exited={process.returncode}")
            status = read_status(session)
            host = read_json(session / "user-profile/kadasta-runtime-host.json")
            state = host.get("smokeCycle") or {}
            phase = state.get("phase")
            now = time.monotonic()
            if phase in ("standby", "active", "released", "restarted", "complete"):
                phase_seen.setdefault(phase, now)
                next_sample.setdefault(phase, now + 1)
                rows = report["phases"].setdefault(phase, [])
                if now >= next_sample[phase] and len(rows) < 2:
                    assert status["user"]["hostPid"] == original_user and status["user"]["state"] == "ready"
                    if phase in ("standby", "released", "complete"):
                        state_matches = status["workerJobProcesses"] == 0 and status["worker"]["hostPid"] is None
                    else:
                        state_matches = status["worker"]["state"] == "ready" and status["workerJobProcesses"] > 0
                    if not state_matches:
                        # Browser and manager reports are separate atomic files;
                        # allow delivery lag without measuring the wrong phase.
                        report.setdefault("incompleteSnapshots", []).append({"phase": phase, "complete": False, "errors": [{"error": "Lifecycle reports not yet consistent"}], "worker": status["worker"], "workerJobProcesses": status["workerJobProcesses"]})
                        next_sample[phase] = time.monotonic() + .25
                        continue
                    snapshot = owned_memory(status)
                    if snapshot["complete"]:
                        rows.append(snapshot)
                        next_sample[phase] = time.monotonic() + 1
                    else:
                        report.setdefault("incompleteSnapshots", []).append({"phase": phase, **snapshot})
                        # Retry inside the existing five-second phase hold.
                        next_sample[phase] = time.monotonic() + .25
                if phase == "complete" and len(rows) == 2:
                    assert state["starts"] == state["stops"] == 2
                    assert len(set(state["workerPids"])) == 2
                    report["cycle"] = state
                    break
            time.sleep(.05)
        else:
            raise TimeoutError(f"Cycle phase deadline; last={host}")
        for phase in ("standby", "active", "released", "restarted", "complete"):
            assert len(report["phases"].get(phase, [])) == 2, phase
        report["measurementComplete"] = True
        report["phaseMediansMiB"] = {phase: {key: statistics.median(row[key] for row in rows) for key in ("privateResidentMiB", "privateCommitMiB", "summedWorkingSetMiB")} for phase, rows in report["phases"].items()}
        with Fixture.lock: observations = list(Fixture.observations)
        report["syntheticObservations"] = observations
        close_owned(process, status); process = None
        final_status = read_status(session)
        report["finalOwnedJobsEmpty"] = final_status["userJobProcesses"] == final_status["workerJobProcesses"] == 0
        assert report["finalOwnedJobsEmpty"], "Final owned Windows jobs must be empty"
        report["egoExistingSnapshot"] = ego_existing_memory()
        completed = [r for r in observations if r.get("stage") == "storage-complete"]
        worker = [r for r in completed if r["role"] == "worker"]
        assert len(worker) >= 2, f"Two worker page observations required: {observations}"
        assert worker[0]["before"] is None, f"Fresh worker localStorage was not empty: {worker[0]}"
        assert not worker[0]["cookieBefore"], f"Fresh worker cookie was not empty: {worker[0]}"
        assert worker[1]["before"] == "synthetic-worker", f"Worker localStorage did not persist across Stop/Start: {worker[1]}"
        assert worker[1]["cookieBefore"] and worker[1]["syntheticCookiePresent"], f"Worker persistent cookie did not survive Stop/Start: {worker[1]}"
        assert all(r["before"] is None and not r["syntheticCookiePresent"] for r in completed if r["role"] == "user"), f"User storage isolation failed: {observations}"
        report["syntheticStoragePersistenceAndIsolation"] = True
        report["success"] = True
    except Exception as error:
        report["error"] = f"{type(error).__name__}: {error}"
        report["traceback"] = traceback.format_exc(limit=3)
    finally:
        with Fixture.lock: report["syntheticObservations"] = list(Fixture.observations)
        report["metadataReadRetries"] = META_READ_RETRIES
        if process and process.poll() is None:
            process.terminate(); process.wait(timeout=5)
        server.shutdown(); server.server_close()
        path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"success": report["success"], "report": str(path), "phases": report.get("phaseMediansMiB"), "error": report.get("error")}))
    return report["success"]


def contracts():
    commands = [["cargo", "test", "-p", "kadasta-runtime"],
                ["node", "--experimental-vm-modules", "--test", "tests/performance/resource-policy.test.mjs", "tests/performance/runtime-reporting.test.mjs", "tests/runtime/wire.test.mjs"],
                [__import__("sys").executable, "tests/runtime/smoke_windows.py"]]
    for args in commands:
        subprocess.run(args, cwd=ROOT, check=True, timeout=50)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("contracts", "cycle"), required=True)
    parser.add_argument("--run", choices=("a", "b"), default="a")
    args = parser.parse_args()
    raise SystemExit(0 if (contracts() if args.mode == "contracts" else cycle(args.run)) else 1)
