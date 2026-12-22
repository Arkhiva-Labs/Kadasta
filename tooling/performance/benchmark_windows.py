"""Bounded local Windows measurements; owns every session and test page.

No personal profiles, remote websites, OS cache flushing or product changes.
Fresh profiles are not OS-cold starts. Page paint beacons are proxies, not
optical measurements. Memory is summed private commit, not unique resident RAM.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import platform
import statistics
import threading
import time
import urllib.parse
import uuid

import psutil

ROOT = Path(__file__).resolve().parents[2]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


launcher = module("performance_launcher", ROOT / "tooling/runtime/launch_windows.py")
helpers = module("performance_windows", ROOT / "tests/runtime/smoke_windows.py")


class Fixture(BaseHTTPRequestHandler):
    rows = []
    lock = threading.Lock()

    def log_message(self, *_):
        pass

    def do_GET(self):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        if self.path.startswith("/favicon.ico"):
            self.send_response(204); self.end_headers(); return
        token = query.get("trial", [""])[0]
        role = query.get("role", [""])[0]
        stage = int(query.get("stage", ["0"])[0])
        if not token or role not in ("user", "worker") or stage not in range(5):
            self.send_error(400); return
        cards = "".join(f"<article><h2>Card {i}</h2><p>Deterministic local content {i * 17}</p><button>Open {i}</button></article>" for i in range(300))
        script = """
const trial=TRIAL, role=ROLE, stage=STAGE;
addEventListener('load', () => {
  let sent=false;
  const send=(method)=>{if(sent)return;sent=true;
    const n=performance.getEntriesByType('navigation')[0];
    const paints=performance.getEntriesByType('paint');
    const result={trial,role,stage,method,visibility:document.visibilityState,
      domContentLoadedMs:n.domContentLoadedEventEnd,loadMs:n.loadEventEnd,
      responseMs:n.responseEnd,frameBoundaryMs:performance.now(),
      firstContentfulPaintMs:paints.find(p=>p.name==='first-contentful-paint')?.startTime??null};
    fetch('/measure',{method:'POST',body:JSON.stringify(result)}).then(()=>{
      if(stage<4){const next=new URL(location.href);next.searchParams.set('stage',stage+1);location.assign(next);}
    });
  };
  requestAnimationFrame(()=>requestAnimationFrame(()=>send('double-raf')));
  setTimeout(()=>send('timer-fallback'),350);
},{once:true});
""".replace("TRIAL", json.dumps(token)).replace("ROLE", json.dumps(role)).replace("STAGE", str(stage))
        body = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Kadasta local speed fixture</title>"
                "<style>body{font:14px system-ui;margin:24px;background:#faf9f5}main{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}article{border:1px solid #ccd;padding:8px;background:white}h2{font-size:16px}</style>"
                f"<h1>Kadasta local speed fixture</h1><main>{cards}</main><script>{script}</script>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        if self.path != "/measure" or not 0 < length <= 4096:
            self.send_error(400); return
        data = json.loads(self.rfile.read(length))
        data["receivedMonotonic"] = time.perf_counter()
        with self.lock:
            self.rows.append(data)
        self.send_response(204); self.end_headers()


def observations(token):
    with Fixture.lock:
        return [dict(row) for row in Fixture.rows if row["trial"] == token]


def process_snapshot(pid, hosts):
    result, processes = [], {}
    # Windows' launcher can re-parent a browser. Product registration supplies
    # its actual PID; do not assume every host stays a manager descendant.
    for root_pid in {pid} | {host[key] for host in hosts for key in ("hostPid", "launcherPid", "linkPid") if host.get(key)}:
        try:
            root = psutil.Process(root_pid)
            for process in [root] + root.children(recursive=True):
                processes[process.pid] = process
        except psutil.NoSuchProcess:
            pass
    for process in processes.values():
        try:
            memory = process.memory_info()
            cpu = process.cpu_times()
            io = process.io_counters()
            result.append({"pid": process.pid, "created": process.create_time(), "name": process.name(),
                           "privateBytes": memory.private, "workingSetBytes": memory.rss,
                           "cpuSeconds": cpu.user + cpu.system, "writeBytes": io.write_bytes,
                           "writeCount": io.write_count})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return result


def trial(mode, profile_state, session, origin, idle_seconds):
    token = str(uuid.uuid4())
    expected_roles = ("worker",) if mode == "single-visible" else ("user", "worker")
    started, wall_started = time.perf_counter(), time.time()
    process = launcher.launch(session, login=mode == "single-visible",
                              user_url=f"{origin}/?trial={token}&role=user",
                              worker_url=f"{origin}/?trial={token}&role=worker", seconds=60)
    launch_returned = time.perf_counter()
    record = {"mode": mode, "profileState": profile_state, "session": str(session),
              "launcherBeforeProcessMs": (launch_returned - started) * 1000,
              "stateObservations": {}, "success": False}
    latest = None
    try:
        deadline = time.perf_counter() + 25
        while time.perf_counter() < deadline:
            try:
                latest = json.loads((session / "runtime-status.json").read_text())
                if latest.get("runtimePid") != process.pid:
                    time.sleep(.02)
                    continue
                for role in expected_roles:
                    host = latest.get(role) or {}
                    key = f"{role}:{host.get('state')}"
                    record["stateObservations"].setdefault(key, (time.perf_counter() - started) * 1000)
                ready = all((latest.get(role) or {}).get("state") == "ready" for role in expected_roles)
                rows = observations(token)
                loaded = all(any(row["role"] == role and row["stage"] == 4 for row in rows) for role in expected_roles)
                if ready and loaded:
                    break
            except (OSError, ValueError):
                pass
            if process.poll() is not None:
                raise RuntimeError(f"Runtime exited during measurement: {process.returncode}")
            time.sleep(.02)
        else:
            raise TimeoutError(f"Runtime/page readiness deadline: {latest}")
        record["pages"] = [{**row, "sinceLaunchMs": (row["receivedMonotonic"] - started) * 1000}
                           for row in observations(token)]
        for row in record["pages"]:
            del row["receivedMonotonic"]
        record["hostProcessCreatedMs"] = {role: (psutil.Process(latest[role]["hostPid"]).create_time() - wall_started) * 1000 for role in expected_roles}
        hosts = [latest[role] for role in expected_roles]
        time.sleep(3)
        before = process_snapshot(process.pid, hosts)
        status_paths = [session / "runtime-status.json"] + [Path(host["profile"]) / "kadasta-runtime-host.json" for host in hosts]
        mtimes_before = {str(path): path.stat().st_mtime_ns for path in status_paths}
        cpu_start = time.perf_counter()
        time.sleep(idle_seconds)
        after = process_snapshot(process.pid, hosts)
        elapsed = time.perf_counter() - cpu_start
        old = {(item["pid"], item["created"]): item for item in before}
        cpu = writes = write_count = 0
        for item in after:
            previous = old.get((item["pid"], item["created"]))
            if previous:
                cpu += max(0, item["cpuSeconds"] - previous["cpuSeconds"])
                writes += max(0, item["writeBytes"] - previous["writeBytes"])
                write_count += max(0, item["writeCount"] - previous["writeCount"])
        record["idle"] = {"seconds": elapsed, "processCount": len(after),
                          "privateMiB": sum(p["privateBytes"] for p in after) / 2**20,
                          "summedWorkingSetMiB": sum(p["workingSetBytes"] for p in after) / 2**20,
                          "cpuPercentOfOneCore": cpu / elapsed * 100,
                          "cpuPercentOfMachine": cpu / elapsed / psutil.cpu_count() * 100,
                          "writeBytesPerSecond": writes / elapsed, "writeCallsPerSecond": write_count / elapsed,
                          "processes": after,
                          "reportFilesChanged": {str(path): path.stat().st_mtime_ns != mtimes_before[str(path)] for path in status_paths}}
        shutdown_start = time.perf_counter()
        helpers.close_browser(latest["worker" if mode == "single-visible" else "user"]["hostPid"])
        process.wait(timeout=20)
        record["shutdownMs"] = (time.perf_counter() - shutdown_start) * 1000
        if process.returncode != 0:
            raise RuntimeError(f"Runtime shutdown exit code {process.returncode}")
        record["success"] = True
    except Exception as error:
        record["error"] = str(error)
    finally:
        if process.poll() is None:
            process.terminate(); process.wait(timeout=10)
    return record


def describe(values):
    return {"n": len(values), "median": statistics.median(values), "min": min(values), "max": max(values)} if values else None


def main():
    if platform.system() != "Windows":
        raise RuntimeError("Native Windows fixture")
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--idle-seconds", type=float, default=3)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 5 or not 2 <= args.idle_seconds <= 10:
        raise ValueError("Keep this diagnostic bounded")
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    root = ROOT / "work/performance" / run_id
    output = ROOT / "artifacts/performance" / run_id
    output.mkdir(parents=True)
    runtime = launcher.stage0.runtime_directory()
    manifest = json.loads((runtime / "kadasta/runtime.json").read_text())
    report = {"platform": platform.platform(), "logicalProcessors": psutil.cpu_count(),
              "physicalMemoryGiB": psutil.virtual_memory().total / 2**30,
              "systemCpuPercentBefore": psutil.cpu_percent(interval=1),
              "buildId": manifest["buildId"], "runtimeVersion": manifest["runtimeVersion"],
              "runId": run_id, "trials": [], "verification": [],
              "limitations": ["OS/file caches are not flushed; fresh profile is not cold boot.",
                              "Three repeats per group by default; use median/range, not tail-latency claims.",
                              "Local synthetic page: 300 cards, 5 navigations/host; no Internet website benchmark.",
                              "Startup page beacon follows two animation callbacks; not an optical first-paint measurement.",
                              "Readiness observed through product status report, sampled every 20ms; product report updates can lag transitions.",
                              "Memory uses sum of private committed bytes; summed working sets include shared-page double counting.",
                              "Single-visible means worker-login mode (one visible host); full means user plus headless worker.",
                              "Early-idle CPU and process writes are sampled for a short interval after a 3s settle.",
                              "Registered host/launcher/link PIDs and their descendants are deduplicated; Windows can re-parent browser hosts.",
                              "Background/occluded pages can report hidden and throttle RAF/timers; beacons do not establish visible paint speed.",
                              "Process write counters include pipe/device I/O, not just physical disk writes.",
                              "CPU/write deltas include surviving processes present in both snapshots; memory/count use the final snapshot.",
                              "Repeated navigations within a host are not independent startup trials."]}
    # Verification itself warms file caches, as the public launcher does.
    for _ in range(5):
        start = time.perf_counter(); launcher.stage0.verify_runtime()
        report["verification"].append((time.perf_counter() - start) * 1000)
    report["hashedFileBytes"] = sum((runtime / name).stat().st_size for name in manifest["overlayFiles"]) + sum((runtime / name).stat().st_size for name in [manifest["engineExecutable"], "kadasta/kadasta-core.exe", "kadasta/kadasta-runtime.exe"])
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    try:
        sessions = {}
        for state in ("fresh", "reused"):
            for index in range(args.repeats):
                # Alternate order to reduce systematic time/order bias.
                modes = ("full", "single-visible") if index % 2 == 0 else ("single-visible", "full")
                for mode in modes:
                    session = root / f"{mode}-{index}"
                    if state == "fresh": sessions[(mode, index)] = session
                    result = trial(mode, state, session, origin, args.idle_seconds)
                    report["trials"].append(result)
                    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
                    print(json.dumps({"mode": mode, "profile": state, "success": result["success"],
                                      "readyMs": result["stateObservations"], "error": result.get("error")}), flush=True)
                    if not result["success"]:
                        raise RuntimeError("Stop after failed diagnostic; see recorded evidence")
    finally:
        server.shutdown(); server.server_close()
    summary = {"verificationMs": describe(report["verification"]), "groups": {}}
    for mode in ("full", "single-visible"):
        for state in ("fresh", "reused"):
            trials = [r for r in report["trials"] if r["success"] and r["mode"] == mode and r["profileState"] == state]
            metrics = {"launcherMs": describe([r["launcherBeforeProcessMs"] for r in trials]),
                       "allHostsReadyMs": describe([max(v for k, v in r["stateObservations"].items() if k.endswith(":ready")) for r in trials]),
                       "privateMiB": describe([r["idle"]["privateMiB"] for r in trials]),
                       "processes": describe([r["idle"]["processCount"] for r in trials]),
                       "cpuPercentOneCore": describe([r["idle"]["cpuPercentOfOneCore"] for r in trials]),
                       "writesPerSecond": describe([r["idle"]["writeBytesPerSecond"] for r in trials]),
                       "shutdownMs": describe([r["shutdownMs"] for r in trials])}
            for role in (("user", "worker") if mode == "full" else ("worker",)):
                metrics[f"{role}FirstPageMs"] = describe([p["sinceLaunchMs"] for r in trials for p in r["pages"] if p["role"] == role and p["stage"] == 0])
                metrics[f"{role}SubsequentLoadEventEndMs"] = describe([p["loadMs"] for r in trials for p in r["pages"] if p["role"] == role and p["stage"] > 0])
            summary["groups"][f"{mode}/{state}"] = metrics
    report["summary"] = summary
    report["systemCpuPercentAfter"] = psutil.cpu_percent(interval=1)
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"output": str(output / "report.json"), "summary": summary}, indent=2))


if __name__ == "__main__": main()
