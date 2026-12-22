# Browser text lab / 브라우저 로컬 데모

Try the [hosted demo](https://huggingface.co/spaces/modak000/ko-pii-demo).
This static app runs the same pure Python ko-pii wheel in a Web Worker using
Pyodide. It does not use the separate TypeScript port or call a masking API.
Once the runtime is loaded, processing also works with networking disabled.

초기에는 런타임과 패키지 파일을 내려받습니다. 앱은 원문·결과를 업로드하거나
브라우저 스토리지에 저장하지 않습니다. 호스팅 서비스의 정적 파일 접속 기록,
브라우저 확장 프로그램, 사용자가 다른 서비스에 복사하는 행위는 통제 밖입니다.

- Rules only, up to 32,768 characters. No file parsing or ML models.
- Tokenize is per call; the demo does not retain or expose a restoration Vault.
- Review, allowed and undetected text can remain. Partial preserves some
  characters; AUDIT does not transform content.
- Feedback drafts contain version and settings only. Submit synthetic examples.

## Reproducible build

Use a verified universal wheel. Obtain the pinned, unmodified runtime and its
upstream license texts; the builder checks their digests before copying them.

```bash
python -m build
mkdir -p /tmp/ko-pii-demo-assets
curl -fL https://registry.npmjs.org/pyodide/-/pyodide-314.0.8.tgz -o /tmp/ko-pii-demo-assets/pyodide.tgz
curl -fL https://raw.githubusercontent.com/pyodide/pyodide/314.0.8/LICENSE -o /tmp/ko-pii-demo-assets/PYODIDE-LICENSE.txt
curl -fL https://raw.githubusercontent.com/python/cpython/v3.14.2/LICENSE -o /tmp/ko-pii-demo-assets/PYTHON-LICENSE.txt
python scripts/build_browser_demo.py --wheel dist/ko_pii-1.31.1-py3-none-any.whl \
  --runtime /tmp/ko-pii-demo-assets/pyodide.tgz --licenses /tmp/ko-pii-demo-assets \
  --output /tmp/ko-pii-browser
python -m http.server 8787 --bind 127.0.0.1 --directory /tmp/ko-pii-browser
```

Replace the wheel filename with the desired version. The generated directory
must be new. Serve it via localhost or HTTPS. The worker verifies the wheel
SHA-256 against the build manifest before unpacking.

With Playwright and Chromium installed, run
`node scripts/check_browser_demo.cjs http://127.0.0.1:8787/`.
The smoke test disables networking after initialization and checks masking,
oversized input rejection, value-free feedback and mobile layout. It is not
a security audit of the browser or hosting service.
