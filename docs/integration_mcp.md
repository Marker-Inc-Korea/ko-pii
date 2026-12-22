# MCP Server (Model Context Protocol)

[MCP](https://modelcontextprotocol.io) 는 Anthropic 이 표준화한 LLM 도구
인터페이스. Claude·OpenAI·기타 호환 클라이언트가 ko-pii 를 *함수* 로 호출할
수 있게 함.

## 설치

```bash
python -m pip install '.[mcp]'
```

현재 소스 체크아웃에서 실행합니다. 새로 연결하는 경우 원문 탐지·복원 도구가
없는 `--profile redact`를 권장합니다. 설치 확인은 실제 문서를 사용하지 않습니다.

```bash
ko-pii-mcp-server --profile redact --check
```

정상이면 서버가 대기하지 않고 `profile: redact`, `detector: rules` 등이 담긴
JSON을 출력한 뒤 종료합니다. 호스트에서 시작할 때는 `--check`를 빼세요.
모델까지 켜려면 `.[mcp,veil]`을 설치하고 [고정 모델 파일](CONTEXTUAL_DETECTION.md)을
준비한 뒤 `--profile redact --veil-model /absolute/path/to/veil-model`을 사용합니다.
설치 확인에도 같은 인자를 쓰면 합성 문장으로 로딩과 추론을 확인합니다.
모델이 잘못되면 자동으로 룰 모드로 돌아가지 않습니다.

모델이 이름·주소를 더 짧게 잡거나 놓쳐도 규칙이 차단할 구간을 유지하려면
`--veil-protect-rules`를 추가하세요. `--veil-model`이 필요하며, `--check`와
`status`의 `merge_mode`는 `protected_split`이 됩니다. 기본은 `role_split`입니다.
규칙의 오탐도 유지될 수 있습니다.

## Codex 연결

```bash
codex mcp add ko-pii -- /absolute/path/to/venv/bin/ko-pii-mcp-server --profile redact
codex mcp list
```

경로를 설치한 실행 파일의 절대경로로 바꾸고 새 세션에서 `status`를 호출하세요.
Windows 가상환경에서는 `Scripts/ko-pii-mcp-server.exe`를 사용합니다.
[Codex MCP 설정 안내](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).
이미 같은 이름으로 등록했다면 **기존 설정과 별도 프로필을 중복 등록하지 말고**
연결 인자를 확인하세요.

## Claude Desktop 통합

`~/Library/Application Support/Claude/claude_desktop_config.json`
(macOS) 또는 `%APPDATA%\Claude\claude_desktop_config.json` (Windows):

```json
{
  "mcpServers": {
    "ko-pii": {
      "command": "/absolute/path/to/venv/bin/ko-pii-mcp-server",
      "args": ["--profile", "redact"]
    }
  }
}
```

## 마스킹 전용 도구

- `status()`: 파일이나 사용자 원문을 읽지 않고 실행 모드, 탐지기, 모델 리비전을 확인합니다.
- `redact_text(text)`: 최대 32,768자에 대해 PARANOID/redact로 처리합니다.
  서버 Vault를 만들지 않습니다. 탐지한 항목 중 치환하지 않은 항목이 있으면
  `review_required`와 건수만 반환하고 `text`는 `null`입니다.

`processed`는 개인정보가 없거나 외부 전송이 승인됐다는 뜻이 아닙니다. 탐지하지
못한 내용은 남을 수 있습니다. 사용자가 호스트의 모델 입력에 붙여 넣은 원문은
MCP 호출보다 먼저 모델로 전달될 수 있습니다. **원문을 외부로 보내면 안 되는
문서는 먼저 로컬 CLI로 처리한 뒤 결과만 전달하세요.**

## 기존 호환 도구

인수 없이 실행하거나 `--profile legacy`를 선택할 때만 아래 도구를 제공하며,
종전 도구 이름·입력·정상 응답은 유지합니다.

### 1. `detect_pii(text)`
PII 검출만 (가명화 X). 라벨·위치·신뢰도·법적 근거 반환.

```json
{
  "name": "detect_pii",
  "arguments": {"text": "홍길동 880101-1234568"}
}
```

응답:
```json
{
  "count": 2,
  "detections": [
    {
      "label": "PERSON",
      "text": "홍길동",
      "start": 0, "end": 3,
      "risk_level": "HIGH",
      "confidence": 0.65,
      "legal_basis": "개인정보보호법 제2조"
    },
    {
      "label": "RRN", ...
    }
  ]
}
```

### 2. `anonymize(text, mode, strategy, vault_id)`
검출 + 가명화. `vault_id` 가 있으면 같은 세션의 vault 재사용 (같은 사람 →
같은 토큰).

```json
{
  "name": "anonymize",
  "arguments": {
    "text": "신청인 홍길동 880101-1234568",
    "mode": "STRICT",
    "strategy": "tokenize"
  }
}
```

응답:
```json
{
  "text": "신청인 <PERSON_1> <RRN_1>",
  "vault_id": "abc-123-...",
  "combined_risk": "CRITICAL",
  "summary": {...}
}
```

### 3. `reveal(token, vault_id)`
토큰 → 원본 복원 (권한 검사 필요한 환경에서는 별도 wrapping).

```json
{
  "name": "reveal",
  "arguments": {"token": "<RRN_1>", "vault_id": "abc-123-..."}
}
```

### 4. `combined_risk(text)`
결합 위험도 평가 (가이드라인 기준).

## 사용 시나리오

### 호스트에서 도구를 호출하는 흐름과 주의점

```
원문 파일 → 로컬 CLI (ko-pii --strategy redact) → 가명본 확인 → 필요한 부분만 모델에 전달
```

### 이점

- **로컬 처리**: ko-pii 서버 자체는 모델이나 외부 API를 호출하지 않음
- **전송 경계는 별도**: 이미 모델에 입력한 원문을 사후에 가명화해도 이전 전송은 취소되지 않음
- **법적 근거 보존**: detect_pii 응답에 한국 법조항 부착
- **토큰 일관성**: 같은 Vault에서 같은 라벨/값은 같은 토큰 사용

이 MCP 서버는 외부 전송 전 필터가 아닙니다. detect_pii의 text/evidence와 reveal의
original은 원문을 포함할 수 있으며 호스트가 도구 결과를 모델에 보낼 수 있습니다.
모델 호출 전에 별도 로컬 Python/CLI 전처리를 수행하고 가명본만 전달해야 원문의
전송을 줄일 수 있습니다. 미탐은 가능하며 공급자의 학습·보관 정책을 이 도구가
통제하거나 보증하지 않습니다. 비밀 원문으로 호스트 연결을 시험하지 마세요.

## 실행 (수동 테스트)

```bash
# stdio 서버 실행
ko-pii-mcp-server --profile redact

# JSON-RPC 메시지를 stdin 으로 전달 (테스트용)
```

## 보안 주의

- `reveal` 도구는 *권한 검사 없이* 동작. Production 에서는 wrapping 필수.
- 세션 vault 는 *in-memory* — 프로세스 재시작 시 소실.
  `ReversibleVault.save()`는 원본 PII가 담긴 평문 JSON이므로 운영 영구 저장에는
  `[security]` extra의 암호화 vault 또는 별도 보안 저장소를 사용.
- actor/context는 감사 메타데이터일 뿐 인증된 사용자 신원을 증명하지 않음.
- `KPII_VAULT_PASSWORD`에 의한 MCP Vault 자동 로드/저장은 구현되어 있지 않습니다.

## 검증 범위

1.22.17부터 `mcp>=1.28.1,<3`를 지원합니다. SDK 1.x의 데코레이터와 SDK 2.x의
`on_*` 등록 방식을 구분하며 기존 4개 도구의 입력 스키마와 정상 JSON 응답은 유지합니다.
1.28.1보다 오래된 SDK는 extra 설치 시 갱신해야 합니다. 1.x를 유지해야 하는 환경은
`pip install 'ko-pii[mcp]' 'mcp>=1.28.1,<2'`로 설치할 수 있습니다.

CI는 최소 지원 1.28.1, 최신 1.x, 2.0.0, 최신 2.x를 검사합니다. 실제 stdio 서버
프로세스를 시작해 초기화, 도구 목록, 탐지·가명화·위험도·복원, Vault 재사용과 잘못된
입력 이후 정상 호출을 합성 입력으로 확인합니다. SDK 내부 핸들러 테이블에 의존하지 않습니다.

잘못된 인자, 알 수 없는 도구/Vault, 실행 오류는 `isError: true`로 반환합니다.
거부된 입력이나 예외 본문을 오류 응답에 복사하지 않습니다. 이는 정상 `detect_pii`와
`reveal` 응답까지 숨긴다는 뜻이 아닙니다. 두 도구는 여전히 원문을 반환합니다.

각 호스트의 로그인·권한 승인·모델 전송 설정, HTTP 배포나 다중 사용자 격리까지
보증하지 않습니다. Vault는 서버 프로세스의 메모리에 있으며 ID는 접근 권한이 아닙니다.
호스트 버전별 설정을 확인하고 원문 복원 도구는 승인 없이 자동 실행하지 마세요.

SDK 전환 근거: [공식 v1→v2 마이그레이션 안내](https://py.sdk.modelcontextprotocol.io/migration/).
