"""Offline PERSON/ADDRESS detection using a pinned Veil INT8 checkpoint.

The adapter consumes model data only. It does not import the provider's
Python decoder or download files. See docs/CONTEXTUAL_DETECTION.md.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable, Iterator

from ko_pii.core.types import DetectionResult, RiskLevel
from ko_pii.labels import validate_label_filter

MODEL_ID = "1T/veil-pii-ko-lite"
MODEL_REVISION = "a8343030ef774ad78d6f0481a6877a971cef759d"
_FILES = {
    "model.int8.onnx": (142980906, "35f8fd66a328b32b67b79f93a4c29d790dddaa8f094a165efc095ef5e312194d"),
    "tokenizer.json": (814950, "6849f7236f75a1c86d5ce5ca28ef30ffeaa1addf5eb7ebf97302840e0f957e4a"),
    "config.json": (6894, "edf420fb9cb569823a096ff58f9d65a11b6ff94470537527555fbcee754084d2"),
}
_RISK = {"PERSON": RiskLevel.HIGH, "ADDRESS": RiskLevel.MEDIUM}
_MAX_TOKENS = 512
_OVERLAP = 128
_MAX_CHARS = 32_768


def eligible_labels(
    labels: Iterable[str], include: Iterable[str] | None, exclude: Iterable[str] | None,
) -> frozenset[str]:
    """Compute the CLI's model scope before passing an adapter to Anonymizer."""
    selected = frozenset(labels)
    if include is not None:
        selected = selected.intersection(include)
    return selected.difference(exclude or ())


def _verify_artifacts(directory: Path) -> None:
    for name, (size, expected) in _FILES.items():
        path = directory / name
        if not path.is_file() or path.stat().st_size != size:
            raise ValueError(f"missing or incompatible Veil artifact: {name}")
        digest = sha256()
        with path.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                digest.update(block)
        if digest.hexdigest() != expected:
            raise ValueError(f"Veil artifact checksum mismatch: {name}")


class _BIOESDecoder:
    """Maximum-score path with BIOES transitions, not per-token argmax."""

    def __init__(self, tags: list[str], np: Any) -> None:
        self.tags = tags
        self.np = np
        groups = sorted({tag[2:] for tag in tags if tag != "O"})
        starts, inside, ends, singles = (
            np.array([tags.index(f"{prefix}-{label}") for label in groups])
            for prefix in ("B", "I", "E", "S")
        )
        self.outside = tags.index("O")
        self.starts = starts
        self.inside = inside
        self.ends = ends
        self.opening = np.sort(np.concatenate(([self.outside], starts, singles)))
        self.closing = np.sort(np.concatenate(([self.outside], ends, singles)))

    def decode(self, scores: Any) -> tuple[list[int], list[float]]:
        np = self.np
        size, classes = scores.shape
        if not size or classes != len(self.tags) or not np.isfinite(scores).all():
            raise ValueError("invalid Veil model logits")
        back = np.empty((size, classes), dtype=np.int16)
        state = np.full(classes, -np.inf, dtype=np.float32)
        state[self.opening] = scores[0, self.opening]
        for t in range(1, size):
            closed = self.closing[state[self.closing].argmax()]
            ongoing = np.where(state[self.starts] >= state[self.inside], self.starts, self.inside)
            back[t, self.opening] = closed
            back[t, self.inside] = ongoing
            back[t, self.ends] = ongoing
            state = state[back[t]] + scores[t]
        last = int(self.closing[state[self.closing].argmax()])
        path = [last]
        for t in range(size - 1, 0, -1):
            last = int(back[t, last])
            path.append(last)
        path.reverse()
        centered = scores - scores.max(axis=1, keepdims=True)
        probs = np.exp(centered)
        confidence = probs[np.arange(size), path] / probs.sum(axis=1)
        return path, confidence.tolist()


class VeilContextAdapter:
    """Detect selected contextual labels with a local CPU-only ONNX model.

    Install ``ko-pii[veil]`` on Python 3.11+ and prepare the pinned model
    files separately. The adapter has no effect unless explicitly supplied
    to an Anonymizer. It neither chooses a merge policy nor certifies output.
    """

    name = "veil-context-int8"
    model_revision = MODEL_REVISION
    max_text_chars = _MAX_CHARS

    def __init__(
        self,
        model_path: str | Path,
        *,
        labels: Iterable[str] = ("PERSON", "ADDRESS"),
        threads: int = 4,
    ) -> None:
        selected = validate_label_filter(labels, name="labels")
        if not selected or not set(selected) <= _RISK.keys():
            raise ValueError("Veil labels must select PERSON and/or ADDRESS")
        if type(threads) is not int or not 1 <= threads <= 32:
            raise ValueError("threads must be an integer between 1 and 32")
        self.labels = frozenset(selected)
        self.model_path = Path(model_path).expanduser().resolve()
        self.threads = threads
        self._runtime: tuple[Any, Any, Any, _BIOESDecoder] | None = None

    def _load(self) -> tuple[Any, Any, Any, _BIOESDecoder]:
        if self._runtime is not None:
            return self._runtime
        _verify_artifacts(self.model_path)
        try:
            import numpy as np
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise ImportError("Install ko-pii[veil] for Veil on Python 3.11+") from exc
        config = json.loads((self.model_path / "config.json").read_text(encoding="utf-8"))
        tags = [config["id2label"][str(i)] for i in range(len(config["id2label"]))]
        tokenizer = Tokenizer.from_file(str(self.model_path / "tokenizer.json"))
        tokenizer.no_padding()
        tokenizer.enable_truncation(max_length=_MAX_TOKENS, stride=_OVERLAP)
        options = ort.SessionOptions()
        options.intra_op_num_threads = self.threads
        options.inter_op_num_threads = 1
        session = ort.InferenceSession(
            str(self.model_path / "model.int8.onnx"), sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self._runtime = (np, tokenizer, session, _BIOESDecoder(tags, np))
        return self._runtime

    def prepare(self) -> None:
        """Verify and load the local checkpoint without consuming user text."""
        self._load()

    def detect(self, text: str) -> Iterator[DetectionResult]:
        if len(text) > _MAX_CHARS:
            raise ValueError("Veil input exceeds the 32,768-character limit")
        if not text.strip():
            return
        np, tokenizer, session, decoder = self._load()
        try:
            offsets, logits = _stitch_logits(text, np, tokenizer, session)
            if offsets:
                indices, scores = decoder.decode(logits)
                yield from self._spans(text, offsets, [decoder.tags[i] for i in indices], scores)
        except Exception:
            raise ValueError("Veil inference failed or returned invalid source offsets") from None

    def _spans(
        self, text: str, offsets: list[tuple[int, int]], tags: list[str], scores: list[float],
    ) -> list[DetectionResult]:
        out: list[DetectionResult] = []
        for end_index, tag in enumerate(tags):
            prefix, _, label = tag.partition("-")
            if label not in self.labels or prefix not in ("E", "S"):
                continue
            first = end_index
            if prefix == "E":
                first -= 1
                while first >= 0 and tags[first] == f"I-{label}":
                    first -= 1
                if first < 0 or tags[first] != f"B-{label}":
                    raise ValueError("incoherent Veil tags")
            left, right = offsets[first][0], offsets[end_index][1]
            start = right - len(text[left:right].lstrip())
            value = text[start:right].rstrip()
            if value:
                out.append(DetectionResult(
                    label=label, text=value, start=start, end=start + len(value),
                    risk_level=_RISK[label],
                    confidence=sum(scores[first:end_index + 1]) / (end_index - first + 1),
                    evidence=[f"source:{self.name}", "method:constrained_bioes"],
                    extra={"source": self.name, "model_revision": MODEL_REVISION},
                ))
        return out


def _stitch_logits(text: str, np: Any, tokenizer: Any, session: Any) -> tuple[list[tuple[int, int]], Any]:
    """Choose central logits for each overlap token before decoding globally."""
    first = tokenizer.encode(text)
    windows = [first, *first.overflowing]
    offsets: list[tuple[int, int]] = []
    logits = []
    previous: list[tuple[int, tuple[int, int]]] = []
    for i, window in enumerate(windows):
        ids = window.ids
        positions = window.offsets
        idx = [j for j, special in enumerate(window.special_tokens_mask) if not special]
        anchored = [(ids[j], tuple(positions[j])) for j in idx]
        if not anchored:
            if len(windows) == 1:
                return [], None
            raise ValueError("empty Veil window")
        if i and (len(anchored) <= _OVERLAP or previous[-_OVERLAP:] != anchored[:_OVERLAP]):
            raise ValueError("inconsistent Veil window overlap")
        if any(not 0 <= a < b <= len(text) for _, (a, b) in anchored):
            raise ValueError("invalid Veil tokenizer offset")
        begin = _OVERLAP // 2 if i else 0
        end = len(anchored) - (_OVERLAP // 2 if i + 1 < len(windows) else 0)
        if begin >= end:
            raise ValueError("empty Veil window ownership")
        feeds = {
            "input_ids": np.asarray([ids], dtype=np.int64),
            "attention_mask": np.asarray([window.attention_mask], dtype=np.int64),
            "token_type_ids": np.asarray([window.type_ids], dtype=np.int64),
        }
        scores = np.asarray(session.run(["logits"], feeds)[0], dtype=np.float32)
        if scores.ndim != 3 or scores.shape[:2] != (1, len(ids)):
            raise ValueError("unexpected Veil logits shape")
        logits.append(scores[0, idx[begin:end]])
        offsets.extend(offset for _, offset in anchored[begin:end])
        previous = anchored
    return offsets, np.concatenate(logits, axis=0)
