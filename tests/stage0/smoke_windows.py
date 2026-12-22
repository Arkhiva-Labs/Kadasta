"""Native Windows Firefox -> privileged module -> Rust pipe integration checks.

Every launched profile/process is owned by this test; no existing Firefox is attached.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import importlib.util
import json
import os
import platform
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("stage0_launch", ROOT / "tooling/stage0/launch_windows.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]


def alive(pid):
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
    finally:
        kernel.CloseHandle(handle)


def terminate_owned(pid, expected):
    handle = kernel.OpenProcess(0x1001, False, pid)
    if not handle:
        return
    try:
        length = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(length.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
            raise RuntimeError("Cannot verify owned process image")
        if os.path.normcase(str(Path(buffer.value).resolve())) != os.path.normcase(str(expected.resolve())):
            raise RuntimeError("Refusing to terminate an unexpected process image")
        if not kernel.TerminateProcess(handle, 7):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def wait_for(profile, predicate, timeout=25):
    end = time.monotonic() + timeout
    latest = None
    while time.monotonic() < end:
        try:
            latest = json.loads((profile / "kadasta-stage0.json").read_text(encoding="utf-8"))
            if predicate(latest):
                return latest
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
    error_log = (profile / "host-stderr.log").read_text(encoding="utf-8", errors="replace")[-3000:]
    raise AssertionError(f"Native bridge deadline; last report={latest!r}; stderr={error_log}")


def wait_dead(pid, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not alive(pid):
            return
        time.sleep(0.1)
    raise AssertionError(f"Owned process {pid} did not exit")


def scenario(name, headless):
    profile = ROOT / "work/stage0/tests" / f"{name}-{uuid.uuid4()}"
    process, profile = launcher.launch(profile, name, headless)
    report = None
    main_pid = None
    broker_pid = None
    try:
        if name == "mismatch":
            report = wait_for(profile, lambda r: r["state"] == "incompatible" and "exitCode" in r)
            assert report["error"] == "PROTOCOL_MISMATCH"
            assert "ready" not in report["received"]
        else:
            report = wait_for(profile, lambda r: r.get("pong") and r.get("hostAccepted") and r.get("pagesAccepted"))
            broker_pid = report["brokerPid"]
            assert report["protocol"] == "kadasta.host/0"
            assert report["pageCount"] >= 1
            assert report["host"]["os"] == "WINNT"
            if name == "abrupt":
                terminate_owned(broker_pid, launcher.runtime_directory() / "kadasta/kadasta-core.exe")
                report = wait_for(profile, lambda r: r["state"] == "disconnected" and "exitCode" in r)
                wait_dead(broker_pid)
            elif name == "graceful":
                report = wait_for(profile, lambda r: r["state"] == "stopped" and r.get("shutdownAcknowledged") and r.get("exitCode") == 0)
                wait_dead(broker_pid)
        main_pid = report["host"]["processId"]
        assert alive(main_pid), "Human browser died after broker condition"
        assert report["humanPageCount"] >= 1
        assert report["statusButtonCount"] >= 1
        assert report["agentDispatchEnabled"] is False
        return {"scenario": name, "passed": True, "headless": headless, "report": report}
    finally:
        # Re-read only this launch's marked profile to recover its actual parent PID.
        if main_pid is None:
            try:
                last = json.loads((profile / "kadasta-stage0.json").read_text())
                main_pid = last["host"]["processId"]
                broker_pid = last.get("brokerPid")
            except (OSError, ValueError):
                pass
        if main_pid:
            terminate_owned(main_pid, launcher.host_executable())
            wait_dead(main_pid)
        if process.poll() is None:
            terminate_owned(process.pid, launcher.host_executable())
        process.wait(timeout=10)
        if broker_pid:
            try:
                wait_dead(broker_pid)
            except AssertionError:
                terminate_owned(broker_pid, launcher.runtime_directory() / "kadasta/kadasta-core.exe")
                raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    if platform.system() != "Windows":
        raise RuntimeError("This test qualifies native Windows only")
    results = []
    for name in ("normal", "mismatch", "abrupt", "graceful"):
        result = scenario(name, args.headless)
        results.append(result)
        print(json.dumps({"scenario": name, "passed": True}), flush=True)
    output = ROOT / ("artifacts/stage0/windows-smoke-headless.json" if args.headless else "artifacts/stage0/windows-smoke.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"passed": True, "platform": platform.platform(), "scope": "Native Windows packaged ESR + privileged AutoConfig development overlay + compiled Rust sidecar. Gecko C++ not compiled; no agent mutation API or Linux qualification.", "results": results}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": True, "scenarios": len(results), "evidence": str(output)}, indent=2))


if __name__ == "__main__":
    main()
