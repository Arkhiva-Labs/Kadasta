"""Compare pristine/product newtab behavior using owned Marionette profiles.

The pristine baseline retains upstream branding. This diagnostic reports
readiness independently of product-branding assertions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from product_ui import run_ui_smoke

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pristine-only", action="store_true")
    args = parser.parse_args()
    runtime = ROOT / "dist/kadasta-win64-153.5.1esr"
    manifest = json.loads((runtime / "kadasta/runtime.json").read_text())
    expected = manifest["upstreamInputs"]["firefox.exe"]
    pristine = next((path for path in ROOT.glob(".upstream/cache/firefox-extract-*/core/firefox.exe")
                     if hashlib.sha256(path.read_bytes()).hexdigest() == expected), None)
    if pristine is None:
        raise RuntimeError("No extracted pristine runtime matches the verified product input")
    targets = [("pristine", pristine, "Firefox", False)]
    if not args.pristine_only:
        targets.append(("kadasta", runtime / manifest["engineExecutable"], "Kadasta", True))
    results = []
    for label, binary, product_name, use_app in targets:
        output = ROOT / "artifacts/branding" / f"newtab-{label}"
        report = run_ui_smoke(binary, output, pages=("about:newtab",),
                              expected_name=product_name, use_app=use_app)
        results.append({"label": label, "rendered": report["pages"][0]["ready"],
                        "profileOwnershipVerified": report["profileOwnershipVerified"],
                        "page": report["pages"][0], "report": str(output / "report.json")})
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
