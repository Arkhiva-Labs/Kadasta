"""Launch only Kadasta's local pinned host, using a dedicated marked profile."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def runtime_directory():
    pin = json.loads((ROOT / "upstream/firefox-esr.lock.json").read_text())
    return ROOT / f"dist/kadasta-win64-{pin['release']}"


def host_executable(runtime=None):
    runtime = runtime or runtime_directory()
    manifest = json.loads((runtime / "kadasta/runtime.json").read_text())
    name = manifest.get("engineExecutable", "firefox.exe")
    executable = (runtime / name).resolve()
    if runtime.resolve() not in executable.parents or not executable.is_file():
        raise RuntimeError("Invalid assembled engine executable")
    return executable


def verify_runtime():
    runtime = runtime_directory()
    manifest = json.loads((runtime / "kadasta/runtime.json").read_text())
    broker = runtime / "kadasta/kadasta-core.exe"
    engine_hash = manifest.get("engineSha256", manifest.get("firefoxSha256"))
    if hashlib.file_digest(host_executable(runtime).open("rb"), "sha256").hexdigest() != engine_hash:
        raise RuntimeError("Kadasta engine executable changed since runtime assembly")
    if hashlib.file_digest(broker.open("rb"), "sha256").hexdigest() != manifest["brokerSha256"]:
        raise RuntimeError("Broker changed since the assembled runtime was recorded")
    if "runtimeManagerSha256" in manifest and hashlib.file_digest((runtime / "kadasta/kadasta-runtime.exe").open("rb"), "sha256").hexdigest() != manifest["runtimeManagerSha256"]:
        raise RuntimeError("Runtime manager changed since assembly")
    for name, digest in manifest["overlayFiles"].items():
        file = (runtime / name).resolve()
        if runtime.resolve() not in file.parents or hashlib.file_digest(file.open("rb"), "sha256").hexdigest() != digest:
            raise RuntimeError("Privileged overlay changed; rebuild the development runtime")
    return runtime


def launch(profile: Path, scenario="normal", headless=False):
    runtime = verify_runtime()
    profile = profile.resolve()
    if ROOT / "work" not in profile.parents:
        raise RuntimeError("Stage 0 launcher profiles must be inside this repository's work directory")
    profile.mkdir(parents=True, exist_ok=True)
    if (profile / "parent.lock").exists():
        raise RuntimeError("Profile may already be in use; do not launch another host into it")
    marker = profile / "kadasta-profile.json"
    if not marker.exists() and any(profile.iterdir()):
        raise RuntimeError("Refusing to adopt an existing unmarked browser profile")
    marker.write_text(json.dumps({"stage": 0, "scenario": scenario, "instanceId": str(uuid.uuid4())}), encoding="utf-8")
    preferences = {
        "browser.shell.checkDefaultBrowser": False, "browser.aboutwelcome.enabled": False,
        "browser.startup.homepage_override.mstone": "ignore", "browser.startup.page": 0,
        "datareporting.policy.dataSubmissionEnabled": False, "toolkit.telemetry.enabled": False,
        "browser.sessionstore.resume_from_crash": False, "browser.tabs.warnOnClose": False,
    }
    (profile / "user.js").write_text("\n".join(f"user_pref({json.dumps(key)}, {json.dumps(value)});" for key, value in preferences.items()) + "\n", encoding="utf-8")
    args = [str(host_executable(runtime)), "-app", str(runtime / "browser/application.ini")]
    if headless:
        args.append("-headless")
    args.extend(["-no-remote", "-profile", str(profile), "-new-window", "about:blank"])
    stdout = (profile / "host-stdout.log").open("wb")
    stderr = (profile / "host-stderr.log").open("wb")
    process = subprocess.Popen(args, stdout=stdout, stderr=stderr, creationflags=subprocess.CREATE_NO_WINDOW)
    stdout.close(); stderr.close()
    return process, profile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    process, profile = launch(ROOT / "work/stage0/profiles" / str(uuid.uuid4()), headless=args.headless)
    print(json.dumps({"launcherPid": process.pid, "profile": str(profile), "report": str(profile / "kadasta-stage0.json")}, indent=2))


if __name__ == "__main__":
    main()
