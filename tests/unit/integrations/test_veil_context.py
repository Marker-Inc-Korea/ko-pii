from hashlib import sha256
from itertools import product
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ko_pii import Anonymizer
from ko_pii.integrations import veil_context as veil


@pytest.mark.parametrize("options", [
    {"labels": ["RRN"]}, {"labels": []}, {"labels": "PERSON"},
    {"threads": True}, {"threads": 0}, {"threads": 33},
])
def test_rejects_invalid_constructor_policy(tmp_path, options):
    with pytest.raises(ValueError):
        veil.VeilContextAdapter(tmp_path, **options)


def test_refuses_missing_or_tampered_artifacts_before_optional_imports(tmp_path, monkeypatch):
    manifest = {"model.int8.onnx": (4, sha256(b"good").hexdigest())}
    monkeypatch.setattr(veil, "_FILES", manifest)
    detector = veil.VeilContextAdapter(tmp_path)
    assert list(detector.detect(" ")) == []
    with pytest.raises(ValueError, match="32,768"):
        list(detector.detect("x" * 32_769))
    with pytest.raises(ValueError, match="missing or incompatible"):
        list(detector.detect("synthetic"))
    (tmp_path / "model.int8.onnx").write_bytes(b"evil")
    with pytest.raises(ValueError, match="checksum mismatch"):
        list(detector.detect("synthetic"))
    (tmp_path / "model.int8.onnx").write_bytes(b"good")
    veil._verify_artifacts(tmp_path)


def test_decoder_agrees_with_exhaustive_valid_bioes_paths():
    np = pytest.importorskip("numpy")
    tags = ["O"] + [f"{p}-{label}" for label in ("PERSON", "ADDRESS") for p in "BIES"]
    decode = veil._BIOESDecoder(tags, np)

    def valid(path):
        open_label = None
        for i in path:
            prefix, _, label = tags[i].partition("-")
            if open_label is not None:
                if prefix not in ("I", "E") or label != open_label:
                    return False
                if prefix == "E":
                    open_label = None
            elif prefix == "B":
                open_label = label
            elif prefix not in ("O", "S"):
                return False
        return open_label is None

    for seed in range(5):
        logits = np.random.default_rng(seed).normal(size=(3, len(tags))).astype(np.float32)
        path, confidences = decode.decode(logits)
        assert valid(path)
        assert sum(logits[t, i] for t, i in enumerate(path)) == pytest.approx(
            max(sum(logits[t, i] for t, i in enumerate(p))
                for p in product(range(len(tags)), repeat=3) if valid(p))
        )
        assert all(0 <= score <= 1 for score in confidences)


def test_overlap_token_ownership_and_shape_validation(monkeypatch):
    np = pytest.importorskip("numpy")
    monkeypatch.setattr(veil, "_OVERLAP", 4)

    def window(start, stop):
        ids = [90, *range(start, stop), 91]
        return SimpleNamespace(
            ids=ids, offsets=[(0, 0), *((i, i + 1) for i in range(start, stop)), (0, 0)],
            special_tokens_mask=[1, *([0] * (stop - start)), 1],
            attention_mask=[1] * len(ids), type_ids=[0] * len(ids), overflowing=[],
        )

    first = window(0, 8)
    first.overflowing = [window(4, 11)]
    tokenizer = SimpleNamespace(encode=lambda text: first)
    session = Mock()
    session.run.side_effect = lambda output, inputs: [inputs["input_ids"][:, :, None]]
    offsets, logits = veil._stitch_logits("x" * 11, np, tokenizer, session)
    assert offsets == [(i, i + 1) for i in range(11)]
    assert logits[:, 0].tolist() == list(range(11))
    first.overflowing = [window(5, 11)]
    with pytest.raises(ValueError, match="window overlap"):
        veil._stitch_logits("x" * 11, np, tokenizer, session)


def test_selected_spans_use_original_offsets_and_protect_phone(tmp_path, monkeypatch):
    detector = veil.VeilContextAdapter(tmp_path, labels=("PERSON",))
    text = "의뢰인은 라미소, 연락처 010-5555-1234"
    tags = ["B-PERSON", "E-PERSON", "S-ADDRESS"]
    decoder = SimpleNamespace(tags=tags, decode=lambda logits: ([0, 1, 2], [0.9, 0.9, 0.99]))
    monkeypatch.setattr(detector, "_load", lambda: (None, None, None, decoder))
    start = text.index("라미소")
    monkeypatch.setattr(veil, "_stitch_logits", lambda *args: (
        [(start, start + 1), (start + 1, start + 3), (0, 3)], None,
    ))
    spans = list(detector.detect(text))
    assert [(span.label, span.start, span.end, span.text) for span in spans] == [
        ("PERSON", start, start + 3, "라미소"),
    ]
    assert spans[0].extra["model_revision"] == veil.MODEL_REVISION
    result = Anonymizer(strategy="redact", secondary_detector=detector,
                        merge_mode="role_split", role_split_labels=detector.labels).process(text)
    assert "라미소" not in result.text
    assert "010-5555-1234" not in result.text


def test_errors_do_not_echo_input(tmp_path, monkeypatch):
    detector = veil.VeilContextAdapter(tmp_path)
    monkeypatch.setattr(detector, "_load", lambda: (None, None, None, None))

    def fail(text, *args):
        raise RuntimeError(text)

    monkeypatch.setattr(veil, "_stitch_logits", fail)
    with pytest.raises(ValueError, match="Veil inference failed") as error:
        list(detector.detect("private synthetic source"))
    assert "private synthetic source" not in str(error.value)
