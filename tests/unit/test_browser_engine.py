import json
from pathlib import Path
import runpy

import pytest


process_json = runpy.run_path(str(Path(__file__).resolve().parents[2] / "demo/browser/engine.py"))["process_json"]


def test_browser_engine_reports_source_spans_and_outputs():
    value = "😀 문의 라미소: demo@example.com / 010-2345-6789"
    result = json.loads(process_json(json.dumps({"text": value, "mode": "STRICT", "strategy": "redact"})))
    assert "demo@example.com" not in result["text"]
    assert "010-2345-6789" not in result["text"]
    email, = [s for s in result["spans"] if s["label"] == "EMAIL"]
    assert value[email["start"]:email["end"]] == "demo@example.com"
    assert set(result) == {"version", "text", "labels", "actions", "spans"}


@pytest.mark.parametrize("extra", [
    {"text": "x" * 32769}, {"text": None}, {"mode": "demo@example.com"}, {"strategy": "bad"},
])
def test_browser_error_never_returns_input(extra):
    payload = {"text": "demo@example.com", "mode": "STRICT", "strategy": "redact", **extra}
    assert json.loads(process_json(json.dumps(payload))) == {"error": "processing_failed"}
