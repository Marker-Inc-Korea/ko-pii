"""Compare rules and local contextual PII on a fixed public synthetic sample."""
from __future__ import annotations

import argparse
from collections import Counter
from importlib.metadata import version
import json
from pathlib import Path
import statistics
import tempfile
from time import perf_counter

from evaluate_external import PROTOCOL, select_rows, sha256
from ko_pii import Anonymizer, __version__
from ko_pii.eval.external import load_k_pii_bench
from ko_pii.eval.metrics import score_document
from ko_pii.eval.output import assess_output
from ko_pii.eval.synth import GoldDocument
from ko_pii.integrations.gliner2_context import GLiNER2ContextAdapter
from ko_pii.integrations.veil_context import MODEL_REVISION, VeilContextAdapter


LABELS = ("PERSON", "ADDRESS")
TRACK_C = {
    "spacing_noise": (150062239, "bcaa4146abe67969700e7947a216ae907a43012eb1d3d0cfb5cfeed694095eca"),
    "josa_variation": (146398238, "b5d4cd6ef9fbd9a50706f4880143513cae4d5343b73533b603c3438fd668cba7"),
}


def evaluate(anonymizer, documents):
    counts = {label: Counter(tp=0, fp=0, fn=0) for label in LABELS}
    output = {label: Counter() for label in LABELS}
    times = []
    incomplete = set()
    masked_non_gold = non_gold_chars = 0
    for doc in documents:
        text = doc.gold.text
        gold = GoldDocument(text, [span for span in doc.gold.spans if span.label in LABELS])
        start = perf_counter()
        result = anonymizer.process(text)
        times.append((perf_counter() - start) * 1000)
        predictions = [r.detection for r in result.detections if r.detection.label in LABELS]
        for label, item in score_document(gold, predictions, mode="strict").items():
            counts[label].update(tp=item.tp, fp=item.fp, fn=item.fn)
        for span in assess_output(doc.gold, result, "redact"):
            label, state = span["label"], span["state"]
            if label in LABELS:
                output[label][state] += 1
            if state != "replaced":
                incomplete.add((doc.id, label, span["start"], span["end"]))
        marked = bytearray(len(text))
        for span in doc.gold.spans:
            marked[span.start:span.end] = b"\1" * (span.end - span.start)
        non_gold_chars += marked.count(0)
        masked_non_gold += sum(marked[s.start:s.end].count(0) for s in result.substitutions)
    for stats in counts.values():
        tp, fp, fn = (stats[key] for key in ("tp", "fp", "fn"))
        stats["f1"] = round(2 * tp / max(1, 2 * tp + fp + fn), 4)
    return {
        "strict": counts,
        "output": output,
        "non_gold_characters": non_gold_chars,
        "masked_non_gold_characters": masked_non_gold,
        "masked_non_gold_per_1000": round(1000 * masked_non_gold / max(1, non_gold_chars), 2),
        "median_ms": round(statistics.median(times), 2),
        "p95_ms": round(sorted(times)[(95 * len(times) + 99) // 100 - 1], 2),
    }, incomplete


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True, help="directory prepared by evaluate_external.py")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--backend", choices=("gliner2", "veil"), default="gliner2")
    parser.add_argument("--track", choices=("a", *TRACK_C), default="a")
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--rank-start", type=int, default=0)
    parser.add_argument("--threshold", type=float, help="GLiNER2 threshold (default 0.5)")
    parser.add_argument("--context-labels", nargs="+", choices=LABELS)
    parser.add_argument("--merge-mode", choices=("enrich_primary", "role_split", "protected_split"),
                        default="enrich_primary")
    args = parser.parse_args()
    if args.backend == "veil" and args.threshold is not None:
        parser.error("--threshold is only supported by the GLiNER2 backend")
    protocol = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    if (not 1 <= args.count <= protocol["sample_size"]
            or not 0 <= args.rank_start <= protocol["population"] - args.count):
        parser.error("sample must be within the pinned population and count limit")
    if args.track == "a":
        source = args.cache / "k-pii-bench-track-a.jsonl"
        size, digest = protocol["source_bytes"], protocol["source_sha256"]
    else:
        source = args.cache / "data" / "splits" / "track_c" / f"{args.track}_test.jsonl"
        size, digest = TRACK_C[args.track]
    if not source.is_file() or source.stat().st_size != size or sha256(source) != digest:
        parser.error("missing or mismatched pinned public synthetic dataset")
    rows, _ = select_rows(source, args.count, offset=args.rank_start)
    with tempfile.TemporaryDirectory() as work:
        selected = Path(work) / "selected.jsonl"
        with selected.open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        documents, _ = load_k_pii_bench(selected)
    labels = args.context_labels or (LABELS if args.backend == "veil" else ("PERSON",))
    if args.backend == "veil":
        adapter = VeilContextAdapter(args.model, labels=labels)
        backend = {"onnxruntime_version": version("onnxruntime"), "checkpoint_revision": MODEL_REVISION}
        artifact = "model.int8.onnx"
    else:
        threshold = args.threshold if args.threshold is not None else 0.5
        adapter = GLiNER2ContextAdapter(args.model, labels=labels, threshold=threshold)
        backend = {"gliner2_version": version("gliner2"), "threshold": threshold}
        artifact = "model.safetensors"
    list(adapter.detect("Synthetic warm-up."))
    rules, rule_gaps = evaluate(Anonymizer(strategy="redact"), documents)
    context, context_gaps = evaluate(
        Anonymizer(strategy="redact", secondary_detector=adapter,
                   merge_mode=args.merge_mode, role_split_labels=labels), documents,
    )
    new = Counter(row[1] for row in context_gaps - rule_gaps)
    resolved = Counter(row[1] for row in rule_gaps - context_gaps)
    print(json.dumps({
        "scope": "Public synthetic sample; not a production or blind evaluation",
        "dataset_revision": protocol["dataset_revision"],
        "dataset_sha256": digest,
        "track": args.track,
        "rank_range": [args.rank_start, args.rank_start + args.count],
        "ko_pii_version": __version__,
        "backend": args.backend,
        **backend,
        "checkpoint_sha256": sha256(args.model / artifact),
        "context_labels": labels,
        "merge_mode": args.merge_mode,
        "rules": rules,
        "context": context,
        "new_context_incomplete": {k: v for k, v in new.items() if k in LABELS},
        "resolved_context_incomplete": {k: v for k, v in resolved.items() if k in LABELS},
        "new_non_context_incomplete": {k: v for k, v in new.items() if k not in LABELS},
        "resolved_non_context_incomplete": {k: v for k, v in resolved.items() if k not in LABELS},
    }, indent=2))


if __name__ == "__main__":
    main()
