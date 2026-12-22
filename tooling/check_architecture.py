"""Check local design links, draft 2020-12 schemas, and contract boundaries.

Run: uv run --no-project --with jsonschema==4.25.1 python tooling/check_architecture.py
This does not launch a browser or establish runtime/security correctness.
"""

from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "spec/protocol/v1"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    schemas = {name: load(SPEC / f"{name}.schema.json") for name in ("agent-command", "receipt")}
    for schema in schemas.values():
        Draft202012Validator.check_schema(schema)
    validators = {name: Draft202012Validator(schema) for name, schema in schemas.items()}
    checks = []

    def check(name, schema, value, expected):
        accepted = validators[schema].is_valid(value)
        checks.append({"name": name, "expected": expected, "accepted": accepted, "pass": accepted == expected})

    for example in sorted((SPEC / "examples").glob("*.json")):
        schema = "agent-command" if example.name.endswith(".command.json") else "receipt"
        check(f"example:{example.name}", schema, load(example), True)

    base = load(SPEC / "examples/observe.command.json")
    operations = [
        {"op": "navigate", "pageId": "page_demo", "url": "https://example.test/", "until": "commit"},
        {"op": "readText", "pageId": "page_demo", "ref": "ref_demo", "maxBytes": 1024},
        {"op": "fill", "pageId": "page_demo", "ref": "ref_demo", "value": "synthetic input"},
        {"op": "scroll", "pageId": "page_demo", "ref": "ref_demo", "deltaX": 0, "deltaY": -200},
        {"op": "press", "pageId": "page_demo", "ref": "ref_demo", "key": "Tab", "modifiers": ["Shift"]},
        {"op": "observe", "pageId": "page_demo", "scope": {"kind": "subtree", "rootRef": "ref_demo"}},
    ]
    for operation in operations:
        check(f"valid:{operation['op']}:{operation.get('scope', {}).get('kind', '')}", "agent-command", {**base, "operation": operation}, True)

    for name, field, value in [
        ("unknown-version", "protocol", "kadasta/2"),
        ("zero-deadline", "timeoutMs", 0),
        ("unbounded-deadline", "timeoutMs", 30001),
        ("fractional-epoch", "controlEpoch", 1.5),
        ("unsafe-integer-epoch", "controlEpoch", 9007199254740992),
        ("oversized-id", "commandId", "a" * 129),
        ("trusted-flag", "trusted", True),
        ("inline-credential", "token", "must-not-be-here"),
    ]:
        check(name, "agent-command", {**base, field: value}, False)

    for op in ("eval", "resume", "cookies", "fetch", "createGrant"):
        check(f"forbidden-op:{op}", "agent-command", {**base, "operation": {"op": op, "pageId": "page_demo"}}, False)

    missing = copy.deepcopy(base)
    del missing["grantId"]
    check("missing-grant", "agent-command", missing, False)
    check("subtree-without-ref", "agent-command", {**base, "operation": {"op": "observe", "pageId": "page_demo", "scope": {"kind": "subtree"}}}, False)
    check("file-navigation", "agent-command", {**base, "operation": {"op": "navigate", "pageId": "page_demo", "url": "file:///private", "until": "commit"}}, False)
    check("unexpected-input-code", "agent-command", {**base, "operation": {"op": "fill", "pageId": "page_demo", "ref": "ref_demo", "value": "x", "script": "code"}}, False)

    completed = load(SPEC / "examples/completed.receipt.json")
    uncertain = load(SPEC / "examples/uncertain.receipt.json")
    check("completed-not-terminal", "receipt", {**completed, "terminal": False}, False)
    check("uncertain-no-effect", "receipt", {**uncertain, "dispatch": "no"}, False)
    check("uncertain-safe-retry", "receipt", {**uncertain, "error": {**uncertain["error"], "retry": "safe-new-command"}}, False)
    check("completed-with-error", "receipt", {**completed, "error": uncertain["error"]}, False)
    check("rejected-after-dispatch", "receipt", {**completed, "state": "rejected"}, False)
    check("receipt-native-handle", "receipt", {**completed, "nativeHandle": "private"}, False)
    check("unknown-terminal-state", "receipt", {**completed, "state": "success-guaranteed"}, False)

    output = ROOT / "artifacts/architecture/design-validation.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"passed": False, "scope": "Validation in progress"}) + "\n", encoding="utf-8")
    documents = [
        ROOT / "README.md",
        *sorted((ROOT / "docs").glob("*.md")),
        *sorted((ROOT / "docs/architecture").rglob("*.md")),
        ROOT / "docs/research/gecko-framework/evidence.md",
        ROOT / "docs/research/ram-footprint/results.md",
        ROOT / "tooling/ego-compat/README.md",
        SPEC / "README.md",
    ]
    links = []
    for document in documents:
        for target in re.findall(r"\]\(([^)]+)\)", document.read_text(encoding="utf-8")):
            if target.startswith(("http:", "https:", "#")):
                continue
            path = (document.parent / target.split("#", 1)[0]).resolve()
            confined = path == ROOT or ROOT in path.parents
            links.append({"source": document.relative_to(ROOT).as_posix(), "target": target, "exists": confined and path.exists()})

    passed = all(item["pass"] for item in checks) and all(item["exists"] for item in links)
    result = {
        "passed": passed,
        "scope": "Draft 2020-12 schema/meta-schema and synthetic contract checks; local file/directory link existence only",
        "schemaCount": len(schemas),
        "contractChecks": checks,
        "localLinks": links,
        "notEstablished": ["browser implementation", "runtime authorization or framing", "native Windows/Linux support", "security qualification", "speed or memory measurements"],
    }
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": passed, "schemas": len(schemas), "contractChecks": len(checks), "localLinks": len(links), "failedChecks": [c["name"] for c in checks if not c["pass"]], "missingLinks": [x for x in links if not x["exists"]]}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
