"""Minimal, in-memory browser entry point for the canonical Python engine."""
import json
from collections import Counter

from ko_pii import Anonymizer, ProcessingMode, __version__

MAX_CHARS = 32_768
STRATEGIES = frozenset({"redact", "partial", "tokenize"})


def process_json(payload: str) -> str:
    try:
        args = json.loads(payload)
        text = args["text"]
        strategy = args["strategy"]
        mode = ProcessingMode(args["mode"])
        if not isinstance(text, str) or len(text) > MAX_CHARS or strategy not in STRATEGIES:
            raise ValueError
        result = Anonymizer(mode=mode, strategy=strategy).process(text)
        counts = Counter(record.detection.label for record in result.detections)
        actions = Counter(record.action.value for record in result.detections)
        return json.dumps({
            "version": __version__,
            "text": result.text,
            "labels": dict(counts),
            "actions": dict(actions),
            "spans": [
                {"label": r.detection.label, "start": r.detection.start, "end": r.detection.end,
                 "action": r.action.value}
                for r in result.detections
            ],
        }, ensure_ascii=False)
    except Exception:
        # Never return exception messages that could contain a user's input.
        return json.dumps({"error": "processing_failed"})
