"""Opt-in local, schema-conditioned PERSON and ADDRESS detection."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Iterator

from ko_pii.core.types import DetectionResult, RiskLevel
from ko_pii.core.validation import validated_detection
from ko_pii.labels import validate_label_filter

_NATIVE_LABELS = {"PERSON": "person", "ADDRESS": "address"}
_RISK_LEVELS = {"PERSON": RiskLevel.HIGH, "ADDRESS": RiskLevel.MEDIUM}
_MAX_CHARS = 100_000


class GLiNER2ContextAdapter:
    """Find contextual candidates with a trusted, complete local GLiNER2 checkpoint.

    No checkpoint is fetched by the adapter. Use `ko-pii[context]` and a directory
    prepared separately. Scores are model outputs, not guarantees of redaction.
    """

    name = "gliner2-context"

    def __init__(
        self,
        model_path: str | Path,
        *,
        device: str = "cpu",
        labels: Iterable[str] = ("PERSON",),
        threshold: float = 0.5,
    ) -> None:
        selected = validate_label_filter(labels, name="labels")
        if not selected or not set(selected) <= _NATIVE_LABELS.keys():
            raise ValueError("context labels must select PERSON and/or ADDRESS")
        if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
            raise ValueError("threshold must be between 0 and 1")
        self.model_path = Path(model_path).expanduser()
        self.device = device
        self.threshold = threshold
        self._labels = {value: key for key, value in _NATIVE_LABELS.items() if key in selected}
        self._model: Any = None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        if not self.model_path.is_dir():
            raise ValueError("GLiNER2 requires an existing local model directory")
        files = ("config.json", "model.safetensors", "tokenizer.json", "encoder_config/config.json")
        if (self.model_path.joinpath("adapter_config.json").exists()
                or not all(self.model_path.joinpath(name).is_file() for name in files)):
            raise ValueError("GLiNER2 requires a complete local safetensors checkpoint")
        try:
            from gliner2 import AutoExtractor
        except ImportError as exc:
            raise ImportError("Install ko-pii[context] for local GLiNER2 support") from exc
        model = AutoExtractor.from_pretrained(str(self.model_path.resolve()), local_files_only=True)
        self._model = model.to(self.device).eval()

    def detect(self, text: str) -> Iterator[DetectionResult]:
        if len(text) > _MAX_CHARS:
            raise ValueError("GLiNER2 input exceeds the 100,000-character limit")
        if not text.strip():
            return
        self._ensure_loaded()
        try:
            raw = self._model.extract_entities_long(
                text, list(self._labels), threshold=self.threshold,
                chunk_size=128, chunk_overlap=32, batch_size=4,
                include_confidence=True, include_spans=True,
            )
            yield from self._decode(text, raw)
        except Exception:
            raise ValueError("GLiNER2 failed or returned invalid source-bound results") from None

    def _decode(self, text: str, raw: Any) -> list[DetectionResult]:
        entities = raw["entities"]
        if not isinstance(entities, dict) or not entities.keys() <= self._labels.keys():
            raise ValueError("invalid GLiNER2 entity labels")
        found: dict[tuple[int, int, str], DetectionResult] = {}
        for native, rows in entities.items():
            if not isinstance(rows, list):
                raise ValueError("invalid GLiNER2 entity list")
            label = self._labels[native]
            for row in rows:
                detection = validated_detection(DetectionResult(
                    label=label, text=row["text"], start=row["start"], end=row["end"],
                    risk_level=_RISK_LEVELS[label], confidence=row["confidence"],
                    evidence=[f"source:{self.name}", "method:schema_conditioned_span"],
                    extra={"source": self.name},
                ), text)
                if detection.confidence < self.threshold or not detection.text.strip():
                    continue
                key = (detection.start, detection.end, label)
                if key not in found or detection.confidence > found[key].confidence:
                    found[key] = detection
        return [found[key] for key in sorted(found)]
