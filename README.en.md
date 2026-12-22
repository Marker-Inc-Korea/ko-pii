# ko-pii

[한국어](README.md) · [PyPI](https://pypi.org/project/ko-pii/) · [Browser demo](https://huggingface.co/spaces/modak000/ko-pii-demo) · [Changelog](CHANGELOG.md)

**Rule-based Korean PII detection and reversible pseudonymization (no ML required).**

The core uses rules, dictionaries and format validation, with no model downloads
or external API calls. Local contextual models are optional.
Python 3.10+, MIT-licensed code, zero core runtime dependencies.

The [browser demo](docs/BROWSER_DEMO.md) runs the same Python engine without
sending input text to a server. It is a text-only playground; use Python
or the CLI for model inference and file extraction.

## Quick Start

```bash
python -m pip install ko-pii
```

This exact [example](examples/quickstart.py) is executed against the installed wheel in CI.

```python
from ko_pii import Anonymizer, ProcessingMode

result = Anonymizer(
    mode=ProcessingMode.STRICT,
    strategy="tokenize",
    include={"EMAIL", "PHONE"},
).process("Email: demo@example.com / Tel: 010-2345-6789")

print(result.text)
assert "demo@example.com" not in result.text
assert "010-2345-6789" not in result.text
assert result.vault.reveal("<EMAIL_1>") == "demo@example.com"
```

Tokenization moves originals into a Vault; it does not destroy them. Code with access to the
Vault can restore values. Store it separately from outputs. Authentication and authorization
belong to the calling application.

`ko_pii.mask(text)` redacts STRICT blocks without a Vault.
`ko_pii.contains(text)` checks for any candidate, even REVIEW or ALLOW. Both take
an optional `include=["PHONE", "EMAIL"]`. Skipped labels and missed values can remain.

## Scope

- 33 labels covering Korean structural identifiers, names, addresses and related fields.
- Tokenization, partial masking, redaction and per-label processing policies.
- JSON/JSONL field and array rules, including explicit field-label assertions.
- Reusable `PolicyProfile`, before/after policy comparisons and value-free explanation reports.
- `LiteralDetector` for known values, plus regex and callback extension points for trusted code.
- Optional document processing and encrypted Vault storage. ML/RAG adapters are extras, not core requirements.

See the [changelog](CHANGELOG.md) for the exact scope of each release.

## CLI and Reusable Policies

If the console command isn't on PATH, run `python -m ko_pii --help` with the
interpreter you used to install the package. Both entry points take the same arguments.

The repository includes a [policy](examples/policy.json) for STRICT/redact on EMAIL and PHONE.
Run these examples from the repository root after installation:

```bash
ko-pii examples/input.txt --policy examples/policy.json --output masked.txt
ko-pii examples/request.json --format json --policy examples/policy.json --output masked.json
```

Use `ko-pii --help` for options. See [profiles](docs/POLICY_PROFILES.md) and
[structured processing](docs/STRUCTURED_PROCESSING.md) for field-level settings.
Detailed guides currently contain Korean explanations with executable Python/CLI examples.

Run `ko-pii --doctor` for a local smoke test or
`ko-pii input.txt --preset redact --fail-on-unresolved` to withhold output
on detected REVIEW/ALLOW values (exit 3). See [presets and limits](docs/POLICY_PROFILES.md#presets).

## Before Sending Text to an LLM

Use `ko_pii.forward.prepare_messages()` to redact a batch of plain-text messages
locally. Unresolved detections and unsupported inputs stop the batch. Explicit
card number, CVC, card expiry, I-PIN and CI field checks are opt-in with `financial_fields=True`.
Use `check_messages()` for value-free reasons by message index. By default, new
context-only name and address matches require review even after masking.
Undetected text still passes through. See [examples and limits](docs/PRE_FORWARD.md).

## Before Deployment

No guarantee of complete PII removal, legal anonymity or compliance is made.
Even format/checksum-based detection can miss values or produce false positives.
Names and unstructured addresses are especially domain-dependent.
Risk levels are supporting heuristics, not legal determinations.

Evaluate the labels relevant to your own documents, and measure **actual output retention**
separately from detection accuracy. A few dozen successful samples do not statistically
establish a low leakage rate. Apply your own review and approval policy before public release
or external transmission. Do not include real personal data in issues or tests.

The [external evaluation protocol and results](research/README.md) disclose dataset revisions,
label scope and sample selection. Historical F1/throughput figures describe their original
conditions, not the current release or a customer's environment.

## Documentation

| Need | Guide |
|---|---|
| Feature navigation | [Documentation index](docs/README.md) |
| Input formats and extraction limits | [File processing](docs/FILE_PROCESSING.md) |
| Vault, keys and authorization boundary | [Vault security](docs/VAULT_SECURITY.md) |
| Custom rules and traces | [Extensions](docs/SCOPED_RULES_AND_TRACE.md) |
| Domain evaluation and regression comparison | [Evaluation](docs/DOMAIN_EVALUATION.md) |
| Optional local contextual detection (experimental) | [Model integrations and evaluation](docs/CONTEXTUAL_DETECTION.md) |
| Browser demo and independent TypeScript port | [Interoperability](docs/INTEROPERABILITY.md) |
| Codex and Claude integrations | [Redaction-only MCP setup](docs/integration_mcp.md) |
| API, CLI and storage compatibility | [Compatibility policy](docs/COMPATIBILITY.md) |
| Development and release checks | [Contributing](CONTRIBUTING.md) |
| Private vulnerability reports | [Security policy](SECURITY.md) |

Report reproducible false positives and misses using [synthetic examples](https://github.com/Marker-Inc-Korea/ko-pii/issues/new/choose).
The demo can draft feedback without including input or output text.

## Maintenance Boundaries

CI checks Ubuntu Python 3.10/3.12/3.14, Windows/macOS CLI behavior, and optional RAG adapters.
Release tags run the same validation; only the tested distribution files are published.
These checks validate package behavior, not universal PII removal performance.

`src/` is product code; `tests/` and `examples/` are maintained verification assets.
Historical research in `data/` has an explicit [inventory](research/catalog.json) and is not
shipped on PyPI. Data licenses are separate from the code's MIT license.
The previous long introduction remains in the
[1.22.0 README](https://github.com/Marker-Inc-Korea/ko-pii/blob/v1.22.0/README.en.md).
