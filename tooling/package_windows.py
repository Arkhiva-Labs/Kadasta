"""Package the verified Windows host with its native launcher and no browser profiles."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True, help="New portable bundle directory")
    parser.add_argument("--seven-zip", type=Path, default=Path(r"C:\Program Files\7-Zip\7z.exe"))
    args = parser.parse_args()
    output = args.output.resolve()
    archive = output.with_suffix(".zip")
    if output.exists() or archive.exists():
        raise RuntimeError("Refusing to overwrite an existing bundle or archive")
    if not args.seven_zip.is_file():
        raise RuntimeError("7-Zip is required to create the portable archive")
    spec = importlib.util.spec_from_file_location("package_stage0", ROOT / "tooling/stage0/launch_windows.py")
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    source = launcher.verify_runtime()
    if source.resolve() in output.parents:
        raise RuntimeError("Package output must be outside the source runtime")

    runtime = output / "dist" / source.name
    shutil.copytree(source, runtime)
    # Local development shortcuts store absolute paths. The portable bundle uses
    # its root native executable and carries no machine-specific shortcut.
    shortcut = runtime / "Kadasta.lnk"
    if shortcut.is_file():
        shortcut.unlink()
    manifest_path = runtime / "kadasta/runtime.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["overlayFiles"].pop("Kadasta.lnk", None)
    manifest["packaging"] = "portable-windows-x64"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    shutil.copy2(runtime / "Kadasta.exe", output / "Kadasta.exe")
    (output / "README.txt").write_text(
        "Kadasta for Windows x64\n\n"
        "Extract this entire folder, then double-click Kadasta.exe.\n"
        "Keep the dist folder beside Kadasta.exe. Python and Rust are not needed to run it.\n"
        "Use a writable folder. Your profile and local logs are created in work beside dist.\n"
        "Human Rooms and agent pages share one login profile by default.\n"
        "The portable bundle starts with a new profile and includes no personal browser data.\n"
        "To use an existing development profile, run Kadasta.exe in the repository's dist folder.\n\n"
        f"Engine: Gecko ESR {manifest['release']}; Windows x64 development build.\n"
        "Locally built and unsigned. Upstream licenses remain in the runtime folder.\n",
        encoding="utf-8",
    )
    subprocess.run([str(args.seven_zip), "a", "-tzip", "-mx=5", "-bso0", "-bsp0", str(archive), output.name],
                   cwd=output.parent, check=True)
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    print(json.dumps({"directory": str(output), "executable": str(output / "Kadasta.exe"),
                      "archive": str(archive), "bytes": archive.stat().st_size, "sha256": digest}, indent=2))


if __name__ == "__main__":
    main()
