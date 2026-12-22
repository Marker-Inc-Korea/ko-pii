"""Opt-in, pinned-source synthetic evaluation; does not modify product rules."""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import platform
import tempfile
import urllib.request
from pathlib import Path

from ko_pii import ProcessingMode
from ko_pii.eval.domain import MAX_REPORT_BYTES, _read_json_file, compare_reports, evaluate
from ko_pii.eval.external import K_PII_LABELS, load_k_pii_bench
from ko_pii.structured import StructuredLimits, loads_json

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = ROOT / "research/external-protocol.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def select_rows(path: Path, count: int, *, offset: int = 0) -> tuple[list[dict], int]:
    if count < 1 or offset < 0:
        raise ValueError("sample count must be positive and rank offset nonnegative")
    seen = set()

    def records():
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                identity = row["doc_id"]
                if not isinstance(identity, str) or identity in seen:
                    raise ValueError("invalid or duplicate upstream document ID")
                seen.add(identity)
                yield hashlib.sha256(identity.encode()).hexdigest(), identity, row

    selected = heapq.nsmallest(count + offset, records(), key=lambda x: (x[0], x[1]))
    if len(selected) != count + offset:
        raise ValueError("dataset is smaller than the fixed sample")
    return [row for _, _, row in selected[offset:]], len(seen)


def compare_baseline(report: dict, path: Path) -> dict:
    baseline = loads_json(
        _read_json_file(path, MAX_REPORT_BYTES),
        limits=StructuredLimits(max_chars=MAX_REPORT_BYTES, max_nodes=MAX_REPORT_BYTES),
    )
    if (not isinstance(baseline, dict)
            or baseline.get("protocol_sha256") != report["protocol_sha256"]
            or not isinstance(baseline.get("external_sample"), dict)
            or baseline["external_sample"].get("rank_range") != report["external_sample"]["rank_range"]
            or baseline.get("adapter") != report["adapter"]):
        raise ValueError("baseline requires the same source protocol, rank slice and label mapping")
    comparison = compare_reports(report, baseline)
    if "output" not in comparison:
        raise ValueError("baseline requires final output evaluation")
    return comparison


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--download", action="store_true", help="explicit network opt-in")
    parser.add_argument("--rank-start", type=int, default=0,
                        help="zero-based start in the fixed hash ordering; not a blind-evaluation claim")
    parser.add_argument("--baseline", type=Path, help="previous full report for the same rank slice")
    parser.add_argument("--fail-on-new-retained", action="store_true",
                        help="exit 1 if a previously fully replaced span is no longer fully replaced")
    args = parser.parse_args()
    if args.fail_on_new_retained and args.baseline is None:
        parser.error("--fail-on-new-retained requires --baseline")
    if args.output.exists():
        parser.error("output already exists; preserve previous measurements")
    protocol = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    if not 0 <= args.rank_start <= protocol["population"] - protocol["sample_size"]:
        parser.error("rank-start is outside the pinned population")
    args.cache.mkdir(parents=True, exist_ok=True)
    source = args.cache / "k-pii-bench-track-a.jsonl"
    if not source.exists():
        if not args.download:
            parser.error("dataset absent: use --download to fetch the pinned source")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=args.cache, delete=False) as stream:
                temporary = Path(stream.name)
                with urllib.request.urlopen(protocol["url"], timeout=120) as response:
                    size = 0
                    while block := response.read(1024 * 1024):
                        size += len(block)
                        if size > protocol["source_bytes"]:
                            raise ValueError("download exceeds pinned dataset size")
                        stream.write(block)
            if sha256(temporary) != protocol["source_sha256"]:
                raise ValueError("download digest does not match pinned source")
            temporary.replace(source)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    if source.stat().st_size != protocol["source_bytes"] or sha256(source) != protocol["source_sha256"]:
        raise ValueError("cached dataset does not match pinned source")
    rows, population = select_rows(source, protocol["sample_size"], offset=args.rank_start)
    if population != protocol["population"]:
        raise ValueError("source document count changed")
    with tempfile.TemporaryDirectory() as work:
        subset = Path(work) / "selected.jsonl"
        subset.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                          encoding="utf-8")
        documents, adapter = load_k_pii_bench(subset)
        report = evaluate(documents, labels=[x for x in K_PII_LABELS.values() if x],
                          output_mode=ProcessingMode.STRICT, output_strategy="redact")
    report["external_protocol"] = protocol
    report["external_sample"] = {
        "rank_range": [args.rank_start, args.rank_start + protocol["sample_size"]],
        "warning": "Disjoint ranks do not prove unseen data or customer-domain safety. "
                   "The original maintenance-release commitments describe the historical source protocol.",
    }
    report["protocol_sha256"] = sha256(PROTOCOL)
    report["runner_sha256"] = sha256(Path(__file__))
    report["adapter"] = adapter
    return save_report(report, args)


def save_report(report: dict, args: argparse.Namespace) -> int:
    report["python"] = platform.python_version()
    delta = None
    if args.baseline:
        report["comparison"] = compare_baseline(report, args.baseline)
        delta = report["comparison"]["output"]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    summary = {"documents": report["document_count"], "micro": report["micro"],
               "not_fully_replaced": report["output_evaluation"]["not_fully_replaced"]}
    if delta is not None:
        summary.update({key: delta[key] for key in ("new_not_fully_replaced", "resolved_not_fully_replaced")})
    print(json.dumps(summary))
    return int(bool(args.fail_on_new_retained and delta and delta["new_not_fully_replaced"]))


if __name__ == "__main__":
    raise SystemExit(main())
