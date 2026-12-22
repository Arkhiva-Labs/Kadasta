"""Verified entrypoint for persistent user/worker sessions; no profile copying."""
from __future__ import annotations
import argparse
import importlib.util
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("stage0_launch", ROOT / "tooling/stage0/launch_windows.py")
stage0 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage0)


def launch(session: Path, *, login=False, isolated=False, user_url="about:blank", worker_url=None, seconds=0, monitor_smoke=False, defer_worker=False, monitor_cycle_smoke=False):
    runtime = stage0.verify_runtime()
    session = session.resolve()
    if ROOT / "work" not in session.parents:
        raise RuntimeError("Session must be inside this repository's work directory")
    arguments = [str(runtime / "kadasta/kadasta-runtime.exe"), "--installation", str(runtime), "--session", str(session), "--user-url", user_url]
    if worker_url is not None:
        arguments.extend(["--worker-url", worker_url])
    if defer_worker:
        arguments.append("--defer-worker")
    if login:
        arguments.append("--login-worker")
    if isolated:
        arguments.append("--isolated-worker")
    if seconds:
        arguments.extend(["--run-seconds", str(seconds)])
    if monitor_smoke:
        arguments.append("--monitor-smoke")
    if monitor_cycle_smoke:
        arguments.append("--monitor-cycle-smoke")
    logs = ROOT / "work/runtime-logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / f"{session.name}.stdout.log").open("wb") as stdout, (logs / f"{session.name}.stderr.log").open("wb") as stderr:
        return subprocess.Popen(arguments, stdout=stdout, stderr=stderr, creationflags=subprocess.CREATE_NO_WINDOW)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", type=Path, default=ROOT / "work/runtime/default")
    parser.add_argument("--login-worker", action="store_true")
    parser.add_argument("--isolated-worker", action="store_true")
    parser.add_argument("--worker-url", help="Isolated mode: initial worker URL and eager start. Shared mode uses agent navigate.")
    parser.add_argument("--defer-worker", action="store_true", help="Isolated mode: keep an explicitly configured worker off until Start worker")
    parser.add_argument("--user-url", default="about:blank")
    args = parser.parse_args()
    process = launch(args.session, login=args.login_worker, isolated=args.isolated_worker, user_url=args.user_url, worker_url=args.worker_url, defer_worker=args.defer_worker)
    print(f"Kadasta runtime PID {process.pid}; session {args.session.resolve()}")
    print("Worker login mode: sign in, then close the window." if args.login_worker else "User browser with an isolated headless worker." if args.isolated_worker else "Human Rooms and agent pages share one live login profile. Use Start/Stop to manage the agent workspace; close the human browser to stop the runtime.")
    raise SystemExit(process.wait())


if __name__ == "__main__":
    main()
