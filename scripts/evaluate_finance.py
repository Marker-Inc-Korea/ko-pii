"""Compare ko-pii core releases on a pinned local BC Card validation sample."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from evaluate_external import save_report, sha256
from ko_pii import ProcessingMode
from ko_pii.eval.domain import LabeledDocument, evaluate
from ko_pii.eval.synth import GoldDocument, GoldSpan

SOURCE = {
    "dataset": "BCCard/privacy-filter-openpii-masking",
    "revision": "737666e3be7d46d0aeed6a9d677935ebcd70d6fa",
    "source_sha256": "44a8152dc1f262907222f997865411eb1b94ca2f74ad9f4b514a32f9e498d9b1",
    "source_bytes": 49363693,
    "split": "validation", "language": "ko", "order": "sha256(uid)", "sample_size": 500,
}
POPULATION = {"domain": 2283, "openpii-1.5m-ko": 8460}
LABELS = {k: k for k in ("PERSON", "RRN", "EMAIL", "PHONE", "ADDRESS", "PASSPORT", "DRIVER_LICENSE")}
LABELS.update(CARD_NUMBER="CARD", ACCOUNT_NUMBER="ACCOUNT")


def select_documents(rows, subset: str, offset: int, count: int) -> list[LabeledDocument]:
    selected = {}
    for row in rows:
        if row["language"] != "ko" or row["source_dataset"] != subset:
            continue
        uid = row["uid"]
        if not isinstance(uid, str) or not uid:
            raise ValueError("missing upstream identifier")
        digest = hashlib.sha256(uid.encode()).hexdigest()
        if digest in selected:
            raise ValueError("duplicate upstream identifier")
        selected[digest] = row
    if len(selected) != POPULATION[subset] or offset < 0 or count < 1 or offset + count > len(selected):
        raise ValueError("unexpected upstream population or sample bounds")
    documents = []
    for digest in sorted(selected)[offset:offset + count]:
        row = selected[digest]
        text = row["source_text"]
        expected = set()
        for item in row["privacy_mask"]:
            start, end = item["start"], item["end"]
            if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
                    or text[start:end] != item["value"]):
                raise ValueError("invalid upstream offsets or surface")
            if item["label"] in LABELS:
                expected.add((start, end, LABELS[item["label"]]))
        spans = [GoldSpan(label, a, b, text[a:b]) for a, b, label in sorted(expected)]
        documents.append(LabeledDocument(digest, GoldDocument(text, spans), subset))
    return documents


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="local validation parquet")
    parser.add_argument("--subset", choices=tuple(POPULATION), default="domain")
    parser.add_argument("--rank-start", type=int, default=0)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--fail-on-new-retained", action="store_true")
    args = parser.parse_args()
    if args.fail_on_new_retained and not args.baseline:
        parser.error("--fail-on-new-retained requires --baseline")
    if args.output.exists():
        parser.error("output already exists")
    if (args.source.stat().st_size != SOURCE["source_bytes"]
            or sha256(args.source) != SOURCE["source_sha256"]):
        parser.error("validation file does not match the pinned source")
    import pyarrow.parquet as pq

    columns = ["uid", "language", "source_dataset", "source_text", "privacy_mask"]
    rows = pq.ParquetFile(args.source).read(columns=columns).to_pylist()
    count = SOURCE["sample_size"]
    documents = select_documents(rows, args.subset, args.rank_start, count)
    protocol = {**SOURCE, "subset": args.subset, "labels": LABELS}
    report = evaluate(documents, labels=list(LABELS.values()),
                      output_mode=ProcessingMode.STRICT, output_strategy="redact")
    report["external_protocol"] = protocol
    report["protocol_sha256"] = hashlib.sha256(json.dumps(protocol, sort_keys=True).encode()).hexdigest()
    report["external_sample"] = {"rank_range": [args.rank_start, args.rank_start + count]}
    report["runner_sha256"] = sha256(Path(__file__))
    report["adapter"] = {"mapping": LABELS, "subset": args.subset}
    return save_report(report, args)


if __name__ == "__main__":
    raise SystemExit(main())
