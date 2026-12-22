"""Compare a separately installed TypeScript port against this Python version.

Only checked-in synthetic cases are sent to the child process. Execute a
reviewed local module, not a URL. The report contains case IDs, not text.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from ko_pii import Anonymizer, ProcessingMode, __version__

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/contracts/fixtures/interop_cases.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", type=Path, required=True, help="reviewed port's built index.mjs")
    parser.add_argument("--node", default="node")
    parser.add_argument("--port-version", required=True, help="version/revision of module under test")
    args = parser.parse_args()
    module = args.module.resolve(strict=True)
    if module.name != "index.mjs":
        parser.error("expected a built ESM index.mjs")
    entries = json.loads(FIXTURE.read_text(encoding="utf-8"))
    cases = [{**case, "id": f"{case['id']}:{mode}", "mode": mode}
             for mode in ("STRICT", "PARANOID") for case in entries]
    expected = {}
    for case in cases:
        result = Anonymizer(mode=ProcessingMode(case["mode"]), strategy="redact").process(case["text"])
        expected[case["id"]] = {
            "text": result.text,
            "spans": sorted([r.detection.label, r.detection.start, r.detection.end, r.action.value]
                            for r in result.detections),
        }
    package_root = module.parent.parent
    access = [str(ROOT / "scripts/typescript_probe.mjs"), str(package_root)]
    if package_root.parent.name == "node_modules":
        access.append(str(package_root.parent))
    with tempfile.TemporaryDirectory(prefix="ko-pii-ts-probe-") as tmp:
        completed = subprocess.run(
            [args.node, "--experimental-permission", *[f"--allow-fs-read={p}" for p in access],
             str(ROOT / "scripts/typescript_probe.mjs"), str(module)],
            input=json.dumps(cases, ensure_ascii=False), text=True, capture_output=True, check=True,
            timeout=90, encoding="utf-8", cwd=tmp, env={"PATH": os.defpath, "HOME": tmp},
        )
    actual = json.loads(completed.stdout)
    if (not isinstance(actual, list) or len(actual) != len(cases)
            or {row["id"] for row in actual} != set(expected)):
        raise ValueError("invalid TypeScript probe response")
    differences = []
    for row in actual:
        identity = row["id"]
        if "error" in row:
            differences.append({"id": identity, "error": row["error"]})
            continue
        value = expected[identity]
        text_match = row["text"] == value["text"]
        span_match = sorted(row["spans"]) == value["spans"]
        if not (text_match and span_match):
            differences.append({"id": identity, "text_match": text_match, "spans_match": span_match})
    print(json.dumps({"python_version": __version__, "port_version": args.port_version,
                      "cases": len(cases), "matched": len(cases) - len(differences),
                      "differences": differences}, ensure_ascii=False, indent=2))
    return int(bool(differences))


if __name__ == "__main__":
    raise SystemExit(main())
