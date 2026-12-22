"""Build a locally unsigned Kadasta product from verified upstream Gecko inputs."""
from __future__ import annotations

import configparser
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

from rebrand_omni import rebrand_file
from windows_resources import rebrand_executable

INPUTS = ("firefox.exe", "application.ini", "platform.ini", "omni.ja", "browser/omni.ja")
OBSOLETE = (
    "firefox.exe", "firefox.exe.sig", "firefox.VisualElementsManifest.xml",
    "private_browsing.VisualElementsManifest.xml", "default-browser-agent.exe",
    "maintenanceservice.exe", "maintenanceservice_installer.exe", "updater.exe",
    "updater.ini", "update-settings.ini",
)


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def cache_inputs(root: Path, output: Path, pin: dict, previous: dict | None) -> tuple[Path, dict]:
    cache = root / f".upstream/cache/kadasta-product-{pin['release']}-{pin['buildId']}"
    if previous and "upstreamInputs" in previous:
        for name, digest in previous["upstreamInputs"].items():
            if name not in INPUTS or sha256(cache / name) != digest:
                raise RuntimeError(f"Pristine upstream input changed: {name}")
        return cache, previous["upstreamInputs"]
    cache.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for name in INPUTS:
        source = output / name
        target = cache / name
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = sha256(source)
        if target.exists() and sha256(target) != digest:
            raise RuntimeError(f"Conflicting cached upstream input: {name}")
        if not target.exists():
            shutil.copy2(source, target)
        hashes[name] = digest
    return cache, hashes


def build_product(root: Path, output: Path, pin: dict, previous: dict | None = None) -> dict:
    output = output.resolve()
    if (root / "dist").resolve() not in output.parents:
        raise RuntimeError("Product output must remain inside this checkout's dist directory")
    source, hashes = cache_inputs(root, output, pin, previous)
    powershell = shutil.which("pwsh")
    if not powershell:
        raise RuntimeError("PowerShell 7 is required to verify the pristine upstream input")
    verified = subprocess.run(
        [powershell, "-NoProfile", "-File", str(root / "tooling/branding/verify_upstream.ps1"),
         "-Binary", str(source / "firefox.exe")],
        capture_output=True, text=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    signature = json.loads(verified.stdout)
    product = json.loads((root / "browser/kadasta/product.json").read_text())
    assets = root / "browser/kadasta/branding"
    wordmark = root / "design/brand/current/kadasta-wordmark.svg"
    if not wordmark.is_file():
        raise FileNotFoundError(f"Missing Kadasta wordmark: {wordmark}")
    audit_directory = root / "artifacts/branding"
    pe = rebrand_executable(source / "firefox.exe", output / product["engineExecutable"], assets / "kadasta.ico")
    audits = {}
    for name, label in (("omni.ja", "toolkit"), ("browser/omni.ja", "browser")):
        audits[label] = rebrand_file(source / name, output / name,
                                     audit_directory / f"{label}-resources.json", assets, wordmark)

    ini = configparser.ConfigParser(interpolation=None)
    ini.optionxform = str
    ini.read(source / "application.ini", encoding="utf-8")
    ini["App"]["Name"] = product["name"]
    ini["App"]["Vendor"] = product["vendor"]
    ini["App"]["RemotingName"] = product["remotingName"]
    # Retain the engine's application ID for its registered components/add-on compatibility.
    ini["XRE"]["EnableProfileMigrator"] = "0"
    ini["Crash Reporter"]["Enabled"] = "0"
    ini["Crash Reporter"].pop("ServerURL", None)
    ini.remove_section("AppUpdate")
    for destination in (output / product["applicationIni"], output / "application.ini"):
        with destination.open("w", encoding="utf-8", newline="\n") as stream:
            ini.write(stream, space_around_delimiters=False)
    preferences = output / "defaults/pref/kadasta-product.js"
    shutil.copy2(root / "browser/kadasta/bootstrap/kadasta-product.js", preferences)
    shutil.copy2(preferences, output / "kadasta/branding/kadasta-product.js")
    manifest = {
        "product": product["name"], "engineExecutable": product["engineExecutable"],
        "applicationIni": product["applicationIni"], "engineSha256": sha256(output / product["engineExecutable"]),
        "upstreamInputs": hashes, "upstreamSignature": signature,
        "productSignature": "NotSigned", "nativeResourceVerification": pe,
    }
    # Explicit obsolete packaging files only; pristine copies remain in the input cache.
    removed = []
    for name in OBSOLETE:
        target = output / name
        if output not in target.resolve().parents:
            raise RuntimeError(f"Refusing to remove a path outside the product: {target}")
        if target.is_file():
            target.unlink()
            removed.append(name)
    manifest["removedUpstreamPackaging"] = removed
    manifest["resourceAuditFiles"] = ["artifacts/branding/toolkit-resources.json", "artifacts/branding/browser-resources.json"]
    return manifest
