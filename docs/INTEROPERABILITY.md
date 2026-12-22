# Browser and TypeScript interoperability

This repository maintains the Python distribution
on [PyPI](https://pypi.org/project/ko-pii/). The browser demo uses that same wheel
through a WebAssembly Python runtime, not a second implementation of the rules.

[Mineru98/ko-pii](https://github.com/Mineru98/ko-pii) is an independent MIT
TypeScript port, also distributed as [ko-pii on npm](https://www.npmjs.com/package/ko-pii).
We appreciate the port. Its releases, dependencies and security support have
separate maintainers. A matching package name or repository link is not a
guarantee of the same publisher or release behavior.

## Reproducing a comparison

A small synthetic [contract corpus](../tests/contracts/fixtures/interop_cases.json)
exercises identifiers, Unicode, contextual names, address boundaries and
invalid inputs in STRICT and PARANOID modes. With a reviewed local ESM port:

```bash
PYTHONPATH=src python scripts/compare_typescript.py \
  --module /path/to/ko-pii/dist/index.mjs --port-version your-version
```

The probe checks text and actions/spans, translating JS UTF-16 indices into
Python character indices after validating the source slice. Reports contain
case IDs and mismatch flags, not input or output. This is not a sandbox for
untrusted code or a comprehensive conformance suite.

In the initial review on Node 22.19, npm 1.16.0 matched 30/56 cases; fork
revision `8077c10b532955560558ff1fbbcff2a9fe5bbe99` (1.27.0 source) matched
38/56. The cases include newer Python regression scenarios, so differences
are not necessarily defects in the historical port. The fork's typecheck
and build succeeded; 4,264 of its 4,308 tests passed in this environment,
with failures in extraction, batch/CLI and symlink parity. The npm 1.16.0
package's dependencies also emitted an engine warning on Node 20.

Do not advertise full current-version parity or automatically replace one
package with the other. The fixture is a starting point for collaboration,
not an accuracy benchmark.
