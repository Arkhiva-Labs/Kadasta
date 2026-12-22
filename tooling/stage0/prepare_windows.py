"""Assemble a repo-local development host from a pinned, verified Mozilla package.

This compiles no Gecko C++ and installs nothing globally. Build kadasta-core first.
"""
from __future__ import annotations

import argparse
import configparser
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tooling/branding"))
from product import build_product
from windows_resources import brand_launcher


def read_ini(path):
    value = configparser.ConfigParser(interpolation=None)
    value.read(path, encoding="utf-8")
    return value


def install_overlay(output, pin, digest, previous=None):
    broker = ROOT / "target/release/kadasta-core.exe"
    if not broker.is_file():
        raise RuntimeError("Run cargo build --locked --release -p kadasta-core first")
    modules = output / "kadasta/modules"
    shutil.copytree(ROOT / "browser/kadasta/modules", modules, dirs_exist_ok=True)
    branding = output / "kadasta/branding"
    source_branding = ROOT / "browser/kadasta/branding"
    if (source_branding / "kadasta.png").read_bytes() != (ROOT / "design/brand/current/kadasta-logo.png").read_bytes():
        raise RuntimeError("Branding is stale; run node tooling/branding/generate_icons.mjs")
    shutil.copytree(source_branding, branding, dirs_exist_ok=True)
    native_icons = output / "browser/chrome/icons/default"
    native_icons.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_branding / "kadasta.ico", native_icons / "kadasta.ico")
    shutil.copy2(broker, output / "kadasta/kadasta-core.exe")
    runtime_manager = ROOT / "target/release/kadasta-runtime.exe"
    if not runtime_manager.is_file():
        raise RuntimeError("Build kadasta-runtime before assembling the runtime")
    shutil.copy2(runtime_manager, output / "kadasta/kadasta-runtime.exe")
    defaults = output / "defaults/pref"
    defaults.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "browser/kadasta/bootstrap/kadasta-autoconfig.js", defaults)
    shutil.copy2(ROOT / "browser/kadasta/bootstrap/kadasta.cfg", output)
    distribution = output / "distribution"
    distribution.mkdir(exist_ok=True)
    (distribution / "policies.json").write_text(json.dumps({"policies": {
        "DisableAppUpdate": True, "DisableTelemetry": True, "DontCheckDefaultBrowser": True,
        "OverrideFirstRunPage": "", "OverridePostUpdatePage": "", "DisableFirefoxAccounts": True,
    }}, indent=2) + "\n", encoding="utf-8")
    product_manifest = build_product(ROOT, output, pin, previous)
    launcher = ROOT / "target/release/Kadasta.exe"
    if not launcher.is_file():
        raise RuntimeError("Build kadasta-runtime before assembling the native Kadasta.exe launcher")
    launcher_proof = brand_launcher(launcher, output / "Kadasta.exe", source_branding / "kadasta.ico",
                                    output / product_manifest["engineExecutable"])
    powershell = shutil.which("pwsh")
    if not powershell:
        raise RuntimeError("PowerShell 7 is required to create the local Kadasta shortcut")
    subprocess.run([powershell, "-NoProfile", "-File", str(ROOT / "tooling/branding/create_shortcut.ps1"),
                    "-Runtime", str(output)],
                   check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    overlay_files = [*sorted(modules.glob("*.mjs")), *sorted(branding.glob("*")), native_icons / "kadasta.ico",
                     output / "Kadasta.exe", output / "Kadasta.lnk", output / "kadasta.cfg", defaults / "kadasta-autoconfig.js", distribution / "policies.json",
                     defaults / "kadasta-product.js", output / "application.ini", output / "browser/application.ini",
                     output / "omni.ja", output / "browser/omni.ja"]
    manifest = {"buildMode": "rebranded-gecko-binary-product", "release": pin["release"],
                "runtimeVersion": pin["runtimeVersion"], "buildId": pin["buildId"],
                "sourceRevision": pin["source"]["revision"], "sourceRepository": pin["source"]["repository"],
                "archiveSha512": digest, "brokerSha256": hashlib.file_digest(broker.open("rb"), "sha256").hexdigest(),
                "runtimeManagerSha256": hashlib.file_digest(runtime_manager.open("rb"), "sha256").hexdigest(),
                **product_manifest,
                "launcherExecutable": "Kadasta.exe", "launcherResourceVerification": launcher_proof,
                "overlayFiles": {file.relative_to(output).as_posix(): hashlib.file_digest(file.open("rb"), "sha256").hexdigest()
                                 for file in overlay_files}}
    (output / "kadasta/runtime.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "release": pin["release"], "buildMode": manifest["buildMode"], "manifest": str(output / "kadasta/runtime.json")}, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--refresh-overlay", action="store_true", help="Refresh local modules/artwork in an already verified assembled runtime")
    parser.add_argument("--seven-zip", type=Path, default=Path(r"C:\Program Files\7-Zip\7z.exe"))
    args = parser.parse_args()
    pin = json.loads((ROOT / "upstream/firefox-esr.lock.json").read_text())
    artifact = pin["artifacts"]["windows-x86_64"]
    if args.refresh_overlay:
        if args.archive:
            parser.error("--archive and --refresh-overlay are mutually exclusive")
        from launch_windows import verify_runtime
        output = verify_runtime()
        previous = json.loads((output / "kadasta/runtime.json").read_text())
        if (previous["archiveSha512"] != artifact["sha512"] or previous["sourceRevision"] != pin["source"]["revision"]
                or previous["buildId"] != pin["buildId"]):
            raise RuntimeError("Existing runtime differs from the current pin; perform a full build")
        install_overlay(output, pin, previous["archiveSha512"], previous)
        return
    cache = ROOT / ".upstream/cache"
    cache.mkdir(parents=True, exist_ok=True)
    archive = args.archive.resolve() if args.archive else cache / artifact["fileName"]
    if not archive.exists():
        with urllib.request.urlopen(artifact["url"], timeout=120) as response, archive.with_suffix(".part").open("wb") as output:
            shutil.copyfileobj(response, output)
        archive.with_suffix(".part").replace(archive)
    digest = hashlib.file_digest(archive.open("rb"), "sha512").hexdigest()
    if digest != artifact["sha512"]:
        raise RuntimeError("Firefox archive does not match the pinned official SHA512")
    if not args.seven_zip.is_file():
        raise RuntimeError("7-Zip is required to extract the official installer without running it")
    extraction = Path(tempfile.mkdtemp(prefix="firefox-extract-", dir=cache))
    subprocess.run([str(args.seven_zip), "x", str(archive), f"-o{extraction}", "-y", "-bso0", "-bsp0"], check=True)
    original = extraction / "core"
    app = read_ini(original / "application.ini")["App"]
    platform = read_ini(original / "platform.ini")["Build"]
    for value in (app, platform):
        if value["BuildID"] != pin["buildId"] or value["SourceStamp"] != pin["source"]["revision"] or value["SourceRepository"] != pin["source"]["repository"]:
            raise RuntimeError("Extracted source/build metadata differs from the pin")
    if app["Version"] != pin["runtimeVersion"]:
        raise RuntimeError("Extracted Firefox version differs from the pin")
    output = ROOT / f"dist/kadasta-win64-{pin['release']}"
    shutil.copytree(original, output, dirs_exist_ok=True)
    install_overlay(output, pin, digest)


if __name__ == "__main__":
    main()
