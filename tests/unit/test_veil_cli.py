import io
import json
from pathlib import Path
import sys

import pytest

from ko_pii.cli import main
from ko_pii.core.types import DetectionResult, RiskLevel


@pytest.mark.parametrize("protect", [False, True])
def test_veil_option_masks_text_and_keeps_structural_rules(tmp_path, monkeypatch, capsys, protect):
    from ko_pii.integrations import veil_context

    source = "온라인 문의 담당 라미소 010-2345-6789"
    monkeypatch.setattr(sys, "stdin", io.StringIO(source))
    prepared = []

    class Detector:
        name = "veil-context-int8"
        model_revision = veil_context.MODEL_REVISION
        labels = frozenset({"PERSON", "ADDRESS"})
        max_text_chars = 32_768

        def __init__(self, directory, threads):
            self.directory = directory
            self.threads = threads

        def prepare(self):
            prepared.append(Path(self.directory))

        def detect(self, value):
            assert value == source
            start = value.index("라미소")
            yield DetectionResult("PERSON", "라미소", start, start + 3, RiskLevel.HIGH, 0.99)

    monkeypatch.setattr(veil_context, "VeilContextAdapter", Detector)
    assert main(["-", "--veil-model", str(tmp_path), "--veil-threads", "8",
                 *(["--veil-protect-rules"] if protect else []),
                 "--strategy", "redact", "--json-summary"]) == 0
    captured = capsys.readouterr()
    assert prepared == [tmp_path]
    assert "라미소" not in captured.out and "010-2345-6789" not in captured.out
    assert json.loads(captured.err)["context_detector"] == {
        "name": "veil-context-int8", "labels": ["ADDRESS", "PERSON"],
        "eligible_labels": ["ADDRESS", "PERSON"],
        "model_revision": veil_context.MODEL_REVISION,
        "threads": 8,
        **({"merge_mode": "protected_split"} if protect else {}),
    }


def test_veil_protection_requires_a_model():
    with pytest.raises(SystemExit) as exc:
        main(["-", "--veil-protect-rules"])
    assert exc.value.code == 2


def test_invalid_veil_setup_does_not_produce_output_or_create_vault(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("synthetic@example.com"))
    output = tmp_path / "output.txt"
    output.write_text("previous", encoding="utf-8")
    vault = tmp_path / "vault.json"
    assert main([
        "-", "--veil-model", str(tmp_path / "missing"), "--output", str(output),
        "--vault", str(vault), "--json-summary",
    ]) != 0
    captured = capsys.readouterr()
    summary = json.loads(captured.err)
    assert summary["error"] == "veil_setup_failed"
    assert captured.out == "" and "synthetic@example.com" not in captured.err
    assert output.read_text(encoding="utf-8") == "previous"
    assert not vault.exists()


@pytest.mark.parametrize("flags", [
    ["--batch", "--workers", "2"], ["--batch", "--format", "json"], ["--policy", "policy.json"],
    ["--with-privacy-filter"], ["--merge-mode", "union"], ["--privacy-filter-device", "cpu"],
    ["--veil-threads", "0"], ["--veil-threads", "33"],
])
def test_veil_option_rejects_unsupported_combinations(flags, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("secret@example.com"))
    with pytest.raises(SystemExit) as exc:
        main(["-", "--veil-model", "local-model", *flags])
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "secret@example.com" not in captured.err


def test_veil_batch_reuses_model_without_sharing_file_state(tmp_path, monkeypatch, capsys):
    from ko_pii.integrations import veil_context

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    outputs = tmp_path / "masked"
    for filename, name in (("a.txt", "라미소"), ("b.txt", "강한별")):
        (inputs / filename).write_text(f"{name} 010-2345-6789", encoding="utf-8")
    (inputs / "c.txt").write_text("x" * 33, encoding="utf-8")
    (inputs / "d.txt").write_text("synthetic@example.com", encoding="utf-8")
    prepared = []
    seen = []

    class Detector:
        name = "veil-context-int8"
        labels = frozenset({"PERSON", "ADDRESS"})
        model_revision = veil_context.MODEL_REVISION
        max_text_chars = 32

        def __init__(self, directory, threads):
            self.threads = threads

        def prepare(self):
            prepared.append(self)

        def detect(self, value):
            if "@" in value:
                raise ValueError(value)
            seen.append(self)
            yield DetectionResult("PERSON", value[:3], 0, 3, RiskLevel.HIGH, 0.99)

    monkeypatch.setattr(veil_context, "VeilContextAdapter", Detector)
    assert main([str(inputs), "--batch", "--output-dir", str(outputs),
                 "--veil-model", str(tmp_path), "--veil-threads", "8", "--json-summary"]) == 1
    captured = capsys.readouterr()
    summary = json.loads(captured.err)
    assert captured.out == "" and "synthetic@example.com" not in captured.err
    assert len(prepared) == 1 and seen == prepared * 2
    assert (summary["succeeded"], summary["failed"]) == (2, 2)
    assert summary["context_detector"]["threads"] == 8
    assert [item["error_code"] for item in summary["results"]] == [
        None, None, "veil_input_too_large", "processing_failed",
    ]
    assert sorted(p.name for p in outputs.iterdir()) == ["a.txt", "b.txt"]
    for filename in ("a.txt", "b.txt"):
        assert (outputs / filename).read_text(encoding="utf-8") == "<PERSON_1> <PHONE_1>"


def test_invalid_veil_batch_does_not_write_output(tmp_path, capsys):
    source = tmp_path / "input.txt"
    source.write_text("synthetic@example.com", encoding="utf-8")
    output_dir = tmp_path / "masked"
    assert main([str(source), "--batch", "--output-dir", str(output_dir),
                 "--veil-model", str(tmp_path / "missing"), "--json-summary"]) == 1
    captured = capsys.readouterr()
    summary = json.loads(captured.err)
    assert summary["error"] == "veil_setup_failed" and summary["output_state"] == "not_written"
    assert captured.out == "" and "synthetic@example.com" not in captured.err
    assert not output_dir.exists()


@pytest.mark.parametrize("format_name", ["json", "jsonl"])
def test_veil_structured_preserves_keys_and_explicit_fields(format_name, tmp_path, monkeypatch, capsys):
    from ko_pii.integrations import veil_context

    prepared = []
    detected = []

    class Detector:
        name = "veil-context-int8"
        labels = frozenset({"PERSON", "ADDRESS"})
        model_revision = veil_context.MODEL_REVISION
        max_text_chars = 32

        def __init__(self, directory, threads):
            self.threads = threads

        def prepare(self):
            prepared.append(self)

        def detect(self, value):
            detected.append(value)
            if value.startswith("라미소"):
                yield DetectionResult("PERSON", "라미소", 0, 3, RiskLevel.HIGH, 0.99)

    monkeypatch.setattr(veil_context, "VeilContextAdapter", Detector)
    source = {"name": "테스트", "message": "라미소 010-2345-6789"}
    raw = json.dumps(source, ensure_ascii=False)
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw if format_name == "json" else raw + "\n" + raw))
    assert main(["-", "--format", format_name, "--veil-model", str(tmp_path),
                 "--field-label", "/name=PERSON", "--strategy", "redact", "--json-summary"]) == 0
    captured = capsys.readouterr()
    output = [json.loads(captured.out)] if format_name == "json" else [
        json.loads(line) for line in captured.out.splitlines()
    ]
    assert all(item == {"name": "[성명]", "message": "[성명] [전화번호]"} for item in output)
    assert len(prepared) == 1 and detected == [source["message"]] * len(output)
    assert json.loads(captured.err)["context_detector"]["model_revision"] == veil_context.MODEL_REVISION

    # Reject an oversized string during structured validation, not after a
    # first record has already been sent to the model or written.
    detected.clear()
    long_raw = json.dumps({"name": "테스트", "message": "x" * 33}, ensure_ascii=False)
    monkeypatch.setattr(sys, "stdin", io.StringIO(long_raw if format_name == "json" else raw + "\n" + long_raw))
    assert main(["-", "--format", format_name, "--veil-model", str(tmp_path), "--json-summary"]) != 0
    captured = capsys.readouterr()
    assert captured.out == "" and not detected
    assert json.loads(captured.err)["output_state"] == "not_written"


@pytest.mark.parametrize("batch", [False, True])
def test_veil_setup_still_validated_but_disjoint_cli_scope_skips_inference(batch, tmp_path, monkeypatch, capsys):
    from ko_pii.integrations import veil_context

    prepared = []

    class Detector:
        name = "veil-context-int8"
        labels = frozenset({"PERSON", "ADDRESS"})
        model_revision = veil_context.MODEL_REVISION
        max_text_chars = 32_768

        def __init__(self, directory, threads):
            self.threads = threads

        def prepare(self):
            prepared.append(self)

        def detect(self, text):
            pytest.fail("no requested model labels")

    monkeypatch.setattr(veil_context, "VeilContextAdapter", Detector)
    source = tmp_path / "input.txt"
    source.write_text("010-2345-6789", encoding="utf-8")
    output = tmp_path / "out"
    flags = ["--batch", "--output-dir", str(output)] if batch else []
    assert main([str(source), "--include", "PHONE", "--veil-model", str(tmp_path),
                 "--strategy", "redact", "--json-summary", *flags]) == 0
    captured = capsys.readouterr()
    assert len(prepared) == 1
    assert json.loads(captured.err)["context_detector"]["eligible_labels"] == []
    assert "[전화번호]" in ((output / source.name).read_text(encoding="utf-8") if batch else captured.out)
