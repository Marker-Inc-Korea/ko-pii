import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ko_pii import Anonymizer
from ko_pii.integrations.gliner2_context import GLiNER2ContextAdapter


def test_lazy_load_requires_an_explicit_local_checkpoint(tmp_path, monkeypatch):
    loader = Mock()
    monkeypatch.setitem(sys.modules, "gliner2", SimpleNamespace(AutoExtractor=loader))

    adapter = GLiNER2ContextAdapter(tmp_path / "fastino" / "checkpoint")
    assert list(adapter.detect(" ")) == []
    with pytest.raises(ValueError, match="existing local model directory"):
        list(adapter.detect("synthetic"))
    with pytest.raises(ValueError, match="100,000-character"):
        list(adapter.detect("x" * 100_001))
    loader.from_pretrained.assert_not_called()

    adapter = GLiNER2ContextAdapter(tmp_path)
    with pytest.raises(ValueError, match="complete local safetensors"):
        list(adapter.detect("synthetic"))
    (tmp_path / "encoder_config").mkdir()
    for filename in ("config.json", "model.safetensors", "tokenizer.json", "encoder_config/config.json"):
        (tmp_path / filename).touch()

    model = loader.from_pretrained.return_value
    model.to.return_value = model
    model.eval.return_value = model
    model.extract_entities_long.return_value = {"entities": {"person": []}}
    assert list(adapter.detect("synthetic")) == []
    assert list(adapter.detect("synthetic")) == []
    loader.from_pretrained.assert_called_once_with(str(tmp_path), local_files_only=True)
    model.to.assert_called_once_with("cpu")
    assert model.extract_entities_long.call_args.args == ("synthetic", ["person"])


@pytest.mark.parametrize("kwargs", [
    {"labels": ("RRN",)}, {"labels": []}, {"labels": "PERSON"},
    {"threshold": True}, {"threshold": float("nan")}, {"threshold": 1.1},
])
def test_rejects_invalid_scope_and_threshold(tmp_path, kwargs):
    with pytest.raises(ValueError):
        GLiNER2ContextAdapter(tmp_path, **kwargs)


def test_contextual_span_is_bound_to_long_source_and_preserves_primary(tmp_path):
    name = "라미소"
    phone = "010-5555-1234"
    source = "내용 " * 800 + f"송신자 {name} 연락처 {phone}"
    start = source.index(name)
    row = {"text": name, "start": start, "end": start + len(name), "confidence": 0.92}
    adapter = GLiNER2ContextAdapter(tmp_path, labels=("PERSON", "ADDRESS"), threshold=0.6)
    extract = Mock(return_value={
        "entities": {"person": [dict(row, confidence=0.82), row], "address": []},
    })
    adapter._model = SimpleNamespace(extract_entities_long=extract)

    candidates = list(adapter.detect(source))
    assert [(d.start, d.end, d.confidence) for d in candidates] == [(start, start + len(name), 0.92)]
    extract.assert_called_once_with(
        source, ["person", "address"], threshold=0.6,
        chunk_size=128, chunk_overlap=32, batch_size=4,
        include_confidence=True, include_spans=True,
    )
    pure = Anonymizer(strategy="redact").process(source)
    hybrid = Anonymizer(strategy="redact", secondary_detector=adapter,
                        merge_mode="enrich_primary").process(source)
    assert name in pure.text
    assert name not in hybrid.text
    assert phone not in hybrid.text
    assert any(r.detection.label == "PHONE" for r in hybrid.detections)


@pytest.mark.parametrize("fields", [
    {"text": "wrong"}, {"start": True}, {"end": 7}, {"confidence": float("nan")},
])
def test_rejects_invalid_backend_output_without_partial_results(tmp_path, fields):
    adapter = GLiNER2ContextAdapter(tmp_path)
    valid = {"text": "Synthetic", "start": 0, "end": 9, "confidence": 0.9}
    adapter._model = SimpleNamespace(extract_entities_long=lambda *a, **kw: {
        "entities": {"person": [valid, {**valid, **fields}]},
    })
    with pytest.raises(ValueError, match="invalid source-bound") as exc:
        next(adapter.detect("Synthetic"))
    assert "Synthetic" not in str(exc.value)


def test_does_not_silently_accept_an_unrequested_native_label(tmp_path):
    adapter = GLiNER2ContextAdapter(tmp_path, labels=("PERSON",))
    adapter._model = SimpleNamespace(extract_entities_long=lambda *a, **kw: {
        "entities": {"address": []},
    })
    with pytest.raises(ValueError, match="invalid source-bound"):
        list(adapter.detect("Synthetic"))
