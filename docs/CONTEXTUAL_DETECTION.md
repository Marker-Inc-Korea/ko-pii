# Optional contextual detection

The rule-based core remains the default. Optional contextual detectors return
character spans rather than rewriting the document. The existing ko-pii policy
decides what to mask. Structured identifiers remain the core's responsibility.

## Veil INT8 for Korean text

`VeilContextAdapter` is experimental and requires Python 3.11+ and an ONNX
Runtime CPU wheel for your platform. The ko-pii core still supports Python
3.10. Install the extra and prepare the three model files independently.
The second command requires the Hugging Face `hf` CLI and network access;
neither is needed when ko-pii runs.

```bash
python -m pip install 'ko-pii[veil]'
hf download 1T/veil-pii-ko-lite config.json tokenizer.json model.int8.onnx \
  --revision a8343030ef774ad78d6f0481a6877a971cef759d --local-dir ./veil-model
```

On a source checkout use `python -m pip install '.[veil]'` instead. The adapter
validates SHA-256 hashes, reads no Python code from the checkpoint, and uses
overlapping token windows with a constrained decoder. It rejects inputs over
32,768 source characters instead of returning an incomplete result. It does not
download models or fall back to an external service. The
[Veil checkpoint](https://huggingface.co/1T/veil-pii-ko-lite) is distributed
separately under Apache-2.0 per its model card; the ko-pii wheel bundles no weights.

You can also use the CLI without writing Python:

```bash
ko-pii input.txt --veil-model ./veil-model --strategy redact -o masked.txt
ko-pii documents/ --batch --recursive --veil-model ./veil-model --strategy redact --output-dir masked/
ko-pii requests.jsonl --format jsonl --veil-model ./veil-model --strategy redact -o masked.jsonl
```

Use `-` instead of the single input file to read stdin. JSON/JSONL mode
reuses one model across values; explicit field labels are still asserted
without model inference. Each string, including object keys in structural
validation, is limited to 32,768 characters. Keys are not screened for PII.
Invalid input or failed inference does not write output or save the Vault.
Policy files and conflicting model flags cannot be combined with Veil. Batch mode
loads the model once with `--workers 1` (the default) and keeps token state
separate for each file. There is no output if model setup fails. Files with
more than 32,768 extracted characters or failed inference are reported without
writing their results, while other files can complete. A nonzero exit code means
the batch is incomplete. Add `--json-summary` to confirm the backend, labels, and
per-file status on stderr. For MCP opt-in use the [redaction profile](integration_mcp.md).

In the CLI a label scope outside PERSON/ADDRESS still verifies model setup,
but skips irrelevant inference. The JSON summary includes `eligible_labels`
(eligible model labels, not a claim that every value was inferred). For a short
synthetic PHONE-only input, warmed four-thread model processing took 12.47 ms
median over 20 calls versus 0.08 ms for the same rule-only scope. This measures
unnecessary inference overhead, not a speedup for requests that need the model.
The general secondary-detector API still validates all supplied adapter outputs.

`--veil-threads N` is accepted by the CLI and the redaction-only
MCP profile. It defaults to 4. On the test host, 8 threads reduced median
latency for 48 short synthetic documents from 67 to 45 ms with the same spans
and redacted output, but used about 32% more CPU time per document. Benchmark
on your own CPU before changing it on a shared machine. For repeated calls,
reuse the loaded adapter instead of starting a fresh CLI process for each file.

```python
from ko_pii import Anonymizer, ProcessingMode
from ko_pii.integrations.veil_context import VeilContextAdapter

text = "수령 담당자 라미소에게 연락해 주세요. 연락처: 010-2345-6789"
detector = VeilContextAdapter("./veil-model")
options = dict(secondary_detector=detector, merge_mode="role_split",
               role_split_labels=detector.labels)

rule_summary = Anonymizer(mode=ProcessingMode.AUDIT).process(text).summary
context_summary = Anonymizer(mode=ProcessingMode.AUDIT, **options).process(text).summary
# AUDIT does not change text. Inspect only aggregate summaries here.
result = Anonymizer(strategy="redact", **options).process(text)
```

With this explicit role split, the model handles only PERSON and ADDRESS;
it may suppress a rule's detection for those two labels, not just add detections.
Policy and structured identifiers still come from ko-pii. Compare outputs on
your own representative documents first. Public place names and postal addresses
can still be confused. AUDIT text and individual detections can contain raw PII.

### Measured behavior

On a previously unused rank slice of 400 public K-PII-Bench Track A synthetic
documents (ranks 3000 through 3399), the adapter with role split yielded:

| Metric | Rules | Rules + Veil role split |
|---|---:|---:|
| PERSON completely replaced (of 619) | 196 | 611 |
| ADDRESS completely replaced (of 84) | 19 | 77 |
| Masked characters outside gold per 1,000 | 10.75 | 3.14 |
| Median CPU time (ms, warmed, four threads) | 1.38 | 69.77 |

No new incomplete replacements were observed for other annotated labels. The
outside-gold count is an annotation-based proxy, not verified loss of useful
text. This is neither an independently held-out customer dataset nor a guarantee
that the checkpoint's training data did not overlap with the benchmark.
`KR_LOCATION` is mapped to ADDRESS for this comparison; it is not an exact
semantic equivalent.

We also measured two 150-document Track C perturbation slices at ranks
3000 through 3149. With spacing noise, complete PERSON replacements went
from 55 to 228 (of 239), and ADDRESS from 6 to 27 (of 31). Outside-gold
masking slightly increased from 6.54 to 6.92 characters per 1,000. With
particle variation, complete replacements went from 74 to 235 for PERSON
and 7 to 30 for ADDRESS, while outside-gold masking fell from 10.56 to 3.03.
Neither slice showed a new incomplete replacement for another annotated label.

```bash
python scripts/evaluate_context.py --backend veil --merge-mode role_split \
  --cache /path/to/public-dataset-cache --model ./veil-model --rank-start 3000 --count 400
```

For the perturbations, put the pinned dataset's `data/splits/track_c/…_test.jsonl`
files under the cache directory with their original paths. Use
`--track spacing_noise` or `--track josa_variation` with `--count 150`.

### Retain rule blocks when delegating

Veil still defaults to `role_split`. To retain rule candidates that the current
policy would block even when the model misses them, use
`ko-pii input.txt --veil-model ./veil --veil-protect-rules --strategy redact`.
The flag works for single inputs and single-worker batches. In Python, use
`merge_mode="protected_split", role_split_labels=detector.labels` with the same
secondary detector. For `process_paths`, set `veil_protect_rules=True`.

This is not a vote between detectors. Nondelegated labels remain rule-only.
Overlap resolution still applies; use full replacement such as `redact` for
coverage, not partial masking. Rule false positives can return. On a
[200-document diagnostic sample](../research/RECHECK_1_31_0.md) this avoided
four new incomplete replacements but added 81 strict false positives.

## Alternative: GLiNER2

Use the current source checkout, and obtain a trusted complete GLiNER2 safetensors
checkpoint separately. The adapter takes a local path, not a Hub ID or an API
key. It does not fetch weights.

```bash
python -m pip install '.[context]'
```

```python
from ko_pii import Anonymizer
from ko_pii.integrations.gliner2_context import GLiNER2ContextAdapter

detector = GLiNER2ContextAdapter("/path/to/local/checkpoint")
anonymizer = Anonymizer(strategy="redact", secondary_detector=detector,
                        merge_mode="enrich_primary")
result = anonymizer.process("수령 담당: 라미소 / 문의: demo@example.com")
```

`enrich_primary` keeps primary candidates and admits new model spans where the
primary has no overlapping candidate. The adapter requests PERSON by default;
opt into ADDRESS explicitly with `labels=("PERSON", "ADDRESS")`. The model can still add false positives
or miss an entity; it does not correct every boundary or override the output
policy. Overlapping windows are processed by GLiNER2 and coordinates are
checked against the original text before they can affect masking. Documents over
100,000 characters are rejected. Windowing does not guarantee correct spans
across boundaries, especially on long uninterrupted text.

The published [Fastino PII checkpoint](https://huggingface.co/fastino/gliner2-privacy-filter-PII-multi)
does not list Korean among its training languages. Don't use it to approve
external release. Treat its scores as uncalibrated for your domain and verify
both missed redactions and unnecessary redactions on representative examples.

## Measure before enabling

Run against an existing verified K-PII-Bench Track A cache prepared by
[`evaluate_external.py`](../scripts/evaluate_external.py). You can force the
Hugging Face stack to remain offline as well:

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python scripts/evaluate_context.py \
  --cache /path/to/public-dataset-cache --model /path/to/local/checkpoint
```

The script compares the two configurations on the same rank sample and emits
aggregate PERSON/ADDRESS exact-span counts, final output states, and warmed-up
median runtime. This is a public synthetic smoke benchmark, not a blind,
customer-domain, or production-acceptance test.

With `--context-labels PERSON ADDRESS`, GLiNER2 2.2.0, checkpoint revision
`bb79244e189b0b5ae62b0abe00922b5931800864` and the first 50 ranks, the hybrid's
exact PERSON F1 rose from 0.225 to 0.389 and full PERSON redactions from 18 to 52
(of 68). Non-exact PERSON detections rose from 82 to 106. Exact ADDRESS F1 fell
from 0.154 to 0.105, despite more fully covered ADDRESS spans (1 to 5 of 11).
These are two distinct metrics: partially overlapping or differently labeled
detections can affect output coverage without being exact matches. Median CPU
time per document was 1.4 ms for rules and 174 ms with the model in this run.

On the next 50 ranks (50 through 99), using only PERSON in the model, full
PERSON redactions improved from 31 to 55 of 64. Exact PERSON F1 rose from 0.356
to 0.374, while non-exact PERSON detections rose from 79 to 110. Median CPU time
was 1.4 ms versus 186 ms (four OpenMP threads). These trade-offs are why the
model is opt-in and not a replacement for the rule pipeline.

## Existing OpenAI Privacy Filter adapter

The existing optional adapter now parses the official checkpoint's BIOES tags.
The native generic account, date, and secret categories are not converted by
default: their meaning does not match a single ko-pii category. This adapter
does not reproduce the vendor's calibrated sequence decoder. Use
`transformers>=5.6,<6` with the official checkpoint.

The token limit now rejects over-length inputs instead of returning detections
for a truncated prefix. Set `max_length` as appropriate for your memory budget,
or split input before invoking the adapter. Use `local_files_only=True` in
Python to load only a prepared directory or cached model.
