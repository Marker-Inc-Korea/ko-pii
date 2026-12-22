"""Build a same-origin static demo from a selected pure Python wheel.

No network calls. Supply the pinned Pyodide npm archive and upstream licenses
from the URLs in docs/BROWSER_DEMO.md. The output directory must be new.
"""
from __future__ import annotations

import argparse
import base64
from email.parser import BytesParser
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PYODIDE_VERSION = "314.0.8"
PYODIDE_INTEGRITY = "74Wq1kXOC+CCEzAfxuRAO701nAcCMLjf8NrwvWpu8S41dVMXwXmLQ05dYB+F4e46AdnGo0oq7YHSVUpHsoarLQ=="
RUNTIME_FILES = (
    "pyodide.mjs", "pyodide.mjs.map", "pyodide.asm.mjs", "pyodide.asm.wasm",
    "pyodide-lock.json", "python_stdlib.zip",
)
LICENSE_DIGESTS = {
    "PYODIDE-LICENSE.txt": "1f256ecad192880510e84ad60474eab7589218784b9a50bc7ceee34c2b91f1d5",
    "PYTHON-LICENSE.txt": "b0e25a78cffb43f4d92de8b61ccfa1f1f98ecbc22330b54b5251e7b6ba010231",
}


def build(wheel: Path, runtime: Path, licenses: Path, output: Path) -> dict:
    if output.exists():
        raise ValueError("output directory must not already exist")
    archive_bytes = runtime.read_bytes()
    if base64.b64encode(hashlib.sha512(archive_bytes).digest()).decode() != PYODIDE_INTEGRITY:
        raise ValueError("Pyodide archive integrity mismatch")
    for name, digest in LICENSE_DIGESTS.items():
        if hashlib.sha256((licenses / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"upstream license mismatch: {name}")
    with zipfile.ZipFile(wheel) as archive:
        metadata = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
        if len(metadata) != 1:
            raise ValueError("expected one wheel metadata file")
        info = BytesParser().parsebytes(archive.read(metadata[0]))
        version = info["Version"]
        if info["Name"] != "ko-pii" or not version or wheel.name != f"ko_pii-{version}-py3-none-any.whl":
            raise ValueError("expected a ko-pii universal wheel")
    output.mkdir(parents=True)
    with tarfile.open(runtime, "r:gz") as archive:
        runtime_root = output / "runtime"
        runtime_root.mkdir()
        for name in RUNTIME_FILES:
            member = archive.getmember(f"package/{name}")
            if not member.isfile():
                raise ValueError("invalid runtime archive member")
            with archive.extractfile(member) as source, (runtime_root / name).open("wb") as destination:
                shutil.copyfileobj(source, destination)
    for source_path in (ROOT / "demo/browser").iterdir():
        if source_path.is_file():
            shutil.copyfile(source_path, output / source_path.name)
    shutil.copyfile(wheel, output / wheel.name)
    shutil.copyfile(ROOT / "LICENSE", output / "LICENSE")
    for name in LICENSE_DIGESTS:
        shutil.copyfile(licenses / name, output / name)
    manifest = {
        "version": version, "wheel": wheel.name,
        "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "runtime": PYODIDE_VERSION,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (output / "README.md").write_text(
        "---\ntitle: Ko Pii Demo\nemoji: 🔒\ncolorFrom: green\ncolorTo: gray\n"
        "sdk: static\napp_file: index.html\nlicense: mit\n---\n\n"
        f"Browser-only text demo using ko-pii {version}. No server-side input processing.\n\n"
        "Source: https://github.com/Marker-Inc-Korea/ko-pii/tree/main/demo/browser\n\n"
        "Runtime: see THIRD_PARTY.md. Do not use detection counts as a privacy guarantee.\n",
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("wheel", "runtime", "licenses", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.wheel, args.runtime, args.licenses, args.output)))


if __name__ == "__main__":
    main()
