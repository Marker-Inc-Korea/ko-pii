"""Maintenance gates are tested without network access or real personal data."""
import importlib.util
import io
import json
import re
import sys
import tarfile
from pathlib import Path
from urllib.parse import unquote

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_finance_selection_validates_offsets_and_does_not_export_raw_ids(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    module = load_script("evaluate_finance")
    monkeypatch.setitem(module.POPULATION, "domain", 2)
    rows = [
        {"language": "ko", "source_dataset": "domain", "uid": uid, "source_text": "abc",
         "privacy_mask": [{"label": "ACCOUNT_NUMBER", "start": 0, "end": 3, "value": "abc"}]}
        for uid in ("uid-1", "uid-2")
    ]
    docs = module.select_documents(rows, "domain", 0, 2)
    assert docs == module.select_documents(reversed(rows), "domain", 0, 2)
    assert docs[0].gold.spans[0].label == "ACCOUNT" and "uid" not in docs[0].id
    rows[0]["privacy_mask"][0]["end"] = 1
    with pytest.raises(ValueError, match="offsets"):
        module.select_documents(rows, "domain", 0, 2)


def test_external_selection_is_order_independent(tmp_path):
    select_rows = load_script("evaluate_external").select_rows
    rows = [{"doc_id": f"synthetic-{n}"} for n in range(30)]
    path = tmp_path / "source.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    selected, count = select_rows(path, 7)
    path.write_text("".join(json.dumps(row) + "\n" for row in reversed(rows)), encoding="utf-8")
    assert select_rows(path, 7) == (selected, count)
    assert count == 30
    next_rows, next_count = select_rows(path, 7, offset=7)
    assert (selected + next_rows, next_count) == select_rows(path, 14)
    assert {row["doc_id"] for row in selected}.isdisjoint(row["doc_id"] for row in next_rows)
    path.write_text(json.dumps(rows[0]) + "\n" + json.dumps(rows[0]), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        select_rows(path, 1)


@pytest.mark.parametrize("count,offset", [(0, 0), (-1, 0), (1, -1), (31, 0), (30, 1)])
def test_invalid_external_sample_range_is_not_silently_shortened(tmp_path, count, offset):
    path = tmp_path / "source.jsonl"
    path.write_text("".join(json.dumps({"doc_id": str(n)}) + "\n" for n in range(30)), encoding="utf-8")
    with pytest.raises(ValueError):
        load_script("evaluate_external").select_rows(path, count, offset=offset)


@pytest.mark.parametrize("offset", ["-1", "28143", "invalid"])
def test_external_cli_rejects_invalid_ranks_without_network_or_output(tmp_path, monkeypatch, offset):
    module = load_script("evaluate_external")
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: pytest.fail("unexpected network"))
    cache, output = tmp_path / "cache", tmp_path / "out.json"
    monkeypatch.setattr(sys, "argv", [
        "evaluate_external", "--cache", str(cache), "--output", str(output),
        "--download", "--rank-start", offset,
    ])
    with pytest.raises(SystemExit) as error:
        module.main()
    assert error.value.code == 2
    assert not cache.exists() and not output.exists()


def workflow(name):
    return yaml.load(
        (ROOT / ".github/workflows" / name).read_text(encoding="utf-8"),
        Loader=yaml.BaseLoader,
    )


def test_release_uses_same_checks_and_tested_artifact():
    ci, release, checks = [workflow(name) for name in ("ci.yml", "release.yml", "checks.yml")]
    assert ci["jobs"]["validate"]["uses"] == release["jobs"]["validate"]["uses"]
    assert release["jobs"]["validate"]["uses"] == "./.github/workflows/checks.yml"
    assert "workflow_call" in checks["on"]
    assert release["permissions"] == checks["permissions"] == {"contents": "read"}
    publish = release["jobs"]["publish"]
    assert publish["needs"] == "validate"
    assert publish["environment"]["name"] == "pypi"
    assert publish["permissions"]["id-token"] == "write"
    steps = publish["steps"]
    download = next(step for step in steps if step.get("uses", "").startswith("actions/download-artifact@"))
    upload = next(step for step in checks["jobs"]["quality"]["steps"]
                  if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert download["with"]["name"] == upload["with"]["name"]
    assert "distribution-manifest.json" in upload["with"]["path"]
    verification = next(i for i, step in enumerate(steps)
                        if "release_bundle.py verify" in step.get("run", ""))
    publishing = next(i for i, step in enumerate(steps)
                      if step.get("uses", "").startswith("pypa/gh-action-pypi-publish@"))
    assert verification < publishing
    assert not any("python -m build" in step.get("run", "") for step in steps)
    assert steps[publishing]["with"]["packages-dir"] == "tested-bundle/dist/"


def test_readme_example_is_exact():
    source = (ROOT / "examples/quickstart.py").read_text(encoding="utf-8").strip()
    for name in ("README.md", "README.en.md"):
        assert f"```python\n{source}\n```" in (ROOT / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", [
    "README.md", "README.en.md", "CONTRIBUTING.md", "SECURITY.md",
    "docs/README.md", "docs/COMPATIBILITY.md", "research/README.md",
    "research/EXTERNAL_EVALUATION_20261026.md",
])
def test_maintained_navigation_targets_exist(name):
    path = ROOT / name
    for target in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
        if "://" not in target and not target.startswith("#"):
            assert (path.parent / unquote(target.split("#")[0])).exists(), (name, target)


@pytest.mark.parametrize("failure", ["oversize", "digest"])
def test_failed_external_download_is_cleaned_up(tmp_path, monkeypatch, failure):
    module = load_script("evaluate_external")
    protocol = tmp_path / "protocol.json"
    protocol.write_text(json.dumps({
        "url": "https://example.invalid/data",
        "source_bytes": 1 if failure == "oversize" else 10,
        "source_sha256": "0" * 64,
        "population": 2, "sample_size": 1,
    }), encoding="utf-8")
    monkeypatch.setattr(module, "PROTOCOL", protocol)
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"test"))
    cache = tmp_path / "cache"
    monkeypatch.setattr(sys, "argv", [
        "evaluate_external", "--cache", str(cache), "--output", str(tmp_path / "out.json"),
        "--download",
    ])
    with pytest.raises(ValueError):
        module.main()
    assert list(cache.iterdir()) == []
    assert not (tmp_path / "out.json").exists()


def test_external_release_gate_detects_new_retention_and_rejects_another_slice(tmp_path, monkeypatch):
    from ko_pii import Anonymizer

    module = load_script("evaluate_external")
    source = tmp_path / "k-pii-bench-track-a.jsonl"
    source.write_text(json.dumps({
        "doc_id": "synthetic", "text": "user@example.com",
        "entities": [{"type": "EMAIL_ADDRESS", "start": 0, "end": 16}],
    }) + "\n", encoding="utf-8")
    protocol = tmp_path / "protocol.json"
    protocol.write_text(json.dumps({
        "source_bytes": source.stat().st_size, "source_sha256": module.sha256(source),
        "population": 1, "sample_size": 1,
    }), encoding="utf-8")
    monkeypatch.setattr(module, "PROTOCOL", protocol)
    baseline, output = tmp_path / "before.json", tmp_path / "after.json"
    common = ["evaluate_external", "--cache", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", [*common, "--output", str(baseline)])
    assert module.main() == 0

    monkeypatch.setattr(Anonymizer, "_apply", lambda self, text, to_block, trace: text)
    monkeypatch.setattr(sys, "argv", [
        *common, "--output", str(output), "--baseline", str(baseline), "--fail-on-new-retained",
    ])
    assert module.main() == 1
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["comparison"]["output"]["new_not_fully_replaced"] == 1
    assert report["comparison"]["counts"]["new_false_negatives"] == 0
    report["external_sample"]["rank_range"] = [1, 2]
    with pytest.raises(ValueError, match="same source protocol, rank slice"):
        module.compare_baseline(report, baseline)


def test_research_corpus_is_rejected_in_source_archive():
    check = load_script("check_distributions").check_source
    names = [
        "README.md", "README.en.md", "CONTRIBUTING.md", "SECURITY.md",
        "docs/HTML_REVIEW.md",
        "examples/quickstart.py", "examples/policy.json", "examples/input.txt",
        "examples/request.json", "scripts/check_examples.py", "scripts/release_bundle.py",
        ".github/workflows/checks.yml", "tests/contracts/fixtures/1.22.0.json",
        "tests/contracts/fixtures/interop_cases.json", "demo/browser/engine.py",
        "demo/browser/index.html", "demo/browser/worker.js", "demo/browser/app.js",
        "demo/browser/style.css", "demo/browser/THIRD_PARTY.md",
        "scripts/build_browser_demo.py", "scripts/check_browser_demo.cjs",
        "scripts/compare_typescript.py", "scripts/typescript_probe.mjs",
    ]
    names = ["ko_pii-1.22.1/" + name for name in names]
    check(names)
    with pytest.raises(ValueError, match="historical research"):
        check(names + ["ko_pii-1.22.1/data/kdpii/test.json"])
    with pytest.raises(ValueError, match="missing"):
        check(names[:-1])


@pytest.mark.parametrize("name,kind", [("../escape", tarfile.REGTYPE),
                                      ("pkg/link", tarfile.SYMTYPE)])
def test_sdist_runner_rejects_unsafe_members(tmp_path, name, kind):
    module = load_script("check_sdist")
    archive = tmp_path / "source.tar.gz"
    with tarfile.open(archive, "w:gz") as output:
        info = tarfile.TarInfo(name)
        info.type = kind
        info.linkname = "../../outside" if kind == tarfile.SYMTYPE else ""
        output.addfile(info)
    with pytest.raises(ValueError, match="relative regular"):
        module.extract_source(archive, tmp_path / "unpacked")


def test_ci_checks_sdist_and_keeps_research_gate():
    checks = workflow("checks.yml")
    assert any("--run-research" in step.get("run", "") for step in checks["jobs"]["test"]["steps"])
    assert any("check_sdist.py" in step.get("run", "") for step in checks["jobs"]["quality"]["steps"])
    assert any("test_mcp_server.py" in step.get("run", "") for step in checks["jobs"]["rag"]["steps"])


def test_mcp_ci_covers_supported_sdk_generations():
    job = workflow("checks.yml")["jobs"]["rag"]
    versions = {entry["mcp"] for entry in job["strategy"]["matrix"]["include"]}
    assert versions == {"mcp==1.28.1", "mcp>=1.28.1,<2", "mcp==2.0.0", "mcp>=2,<3"}
    assert any("pip check" in step.get("run", "") for step in job["steps"])
