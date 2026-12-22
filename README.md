# ko-pii

[English](README.en.md) · [PyPI](https://pypi.org/project/ko-pii/) · [브라우저 데모](https://huggingface.co/spaces/modak000/ko-pii-demo) · [변경 이력](CHANGELOG.md)

**Rule-based Korean PII detection and reversible pseudonymization (no ML required).**

한국어 개인정보를 탐지하고 가역적으로 가명화하는 Python 라이브러리입니다.
기본 탐지 엔진은 규칙·사전·형식 검증으로 동작하며, ML 모델이나 외부 API가 필요하지 않습니다.
문맥 기반 탐지를 위한 로컬 모델 연동은 선택 기능으로 제공합니다.
Python 3.10 이상, 코드 MIT 라이선스, 코어 런타임 의존성 없음.

[브라우저 데모](docs/BROWSER_DEMO.md)는 동일한 Python 엔진으로 원문을 서버에 전송하지
않고 처리합니다. 설치 없는 텍스트 검사용이며, 모델 연동과 파일 파서는 CLI/Python에서 사용하세요.

## 먼저 사용하기

```bash
python -m pip install ko-pii
```

아래 예제는 [실행 파일](examples/quickstart.py)과 동일하며 CI에서 설치한 wheel로 검사합니다.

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

`tokenize`는 원문을 없애지 않고 Vault로 옮깁니다. Vault에 접근할 수 있는 코드는
원문을 복원할 수 있으므로 출력과 분리 보관하세요. 인증·인가는 호출 애플리케이션의 책임입니다.

**간편 API**: 복원이 필요 없으면 `ko_pii.mask(text)`로 STRICT의 BLOCK 항목만
항목명으로 바꿀 수 있습니다. `ko_pii.contains(text)`는 REVIEW·ALLOW까지 포함한 탐지 여부입니다.
두 함수 모두 `include=["PHONE", "EMAIL"]`처럼 범위를 좁힐 수 있습니다. 검사하지 않은
라벨이나 미탐까지 안전하다는 뜻은 아닙니다.

```python
from ko_pii import contains, mask

text = "김다은님, 배송지: 서울 강남구 테헤란로 152"
assert contains(text)
assert mask(text) == "[성명]님, 배송지: [주소]"
```

## 무엇을 처리하나

- 주민등록번호·전화번호·이메일·카드 등 구조적 식별자와 한국어 이름·주소 등 33개 라벨.
- 토큰 치환, 일부 마스킹, 삭제형 치환 등 처리 전략과 라벨별 정책.
- JSON/JSONL의 필드·배열 경로별 설정과 명시적 필드 라벨.
- 재사용 가능한 `PolicyProfile`, 정책 변경 전후 비교, 값 없는 설명 보고서.
- 알려진 값의 `LiteralDetector`와 신뢰된 코드용 정규식·콜백 확장 지점.
- 선택적 문서 형식 처리와 Vault 암호화. ML/RAG 연동은 별도 extras이며 코어에 필요하지 않습니다.

최신 릴리스의 정확한 변경 범위는 [CHANGELOG](CHANGELOG.md)를 확인하세요.
한 줄 양식의 항목 경계와 생년월일·Unicode 표 헤더는 [실행 예제](examples/form_fields.py)와
[표 처리 안내](docs/STRUCTURED_PROCESSING.md)에서 확인할 수 있습니다.

## CLI와 같은 정책 재사용

`ko-pii` 명령을 찾지 못하면 설치할 때 쓴 Python에서 `python -m ko_pii --help`를
실행하세요. 아래 명령의 `ko-pii`도 `python -m ko_pii`로 바꿔 사용할 수 있습니다.

저장소의 [정책 예제](examples/policy.json)는 EMAIL과 PHONE을 STRICT/redact로 처리합니다.
아래 명령은 저장소 루트에서 실행하며, 입력 예제와 정책을 함께 제공합니다.

```bash
ko-pii examples/input.txt --policy examples/policy.json --output masked.txt
ko-pii examples/request.json --format json --policy examples/policy.json --output masked.json
```

명령 사용법은 `ko-pii --help`, 상세한 설정은 [정책 안내](docs/POLICY_PROFILES.md)를
참고하세요. JSON 처리와 필드 규칙은 [구조화 처리](docs/STRUCTURED_PROCESSING.md)에 있습니다.

`ko-pii --doctor`로 로컬 설치를 점검하고
`ko-pii input.txt --preset redact --fail-on-unresolved`로 검토할 후보가 남으면
출력을 보류할 수 있습니다. [내장 정책과 종료 코드](docs/POLICY_PROFILES.md#presets)를 참고하세요.

## LLM에 보내기 전

`ko_pii.forward.prepare_messages()`로 텍스트 메시지를 로컬에서 먼저 가릴 수 있습니다.
판단이 보류된 탐지 항목이나 지원하지 않는 입력이 있으면 전체 요청을 중단합니다.
명시적인 카드번호·CVC·카드 유효기간·아이핀·CI 필드는 `financial_fields=True`로 추가 검사합니다.
`check_messages()`는 원문 없이 메시지별 보류 사유를 알려줍니다.
[전송 전 검사 예제와 한계](docs/PRE_FORWARD.md)를 확인하세요. 미탐은 남을 수 있습니다.

## 도입 전에 확인할 것

이 라이브러리는 모든 개인정보의 제거, 법적 익명성 또는 규정 준수를 보장하지 않습니다.
형식·체크섬 검증이 있어도 미탐과 오탐이 가능합니다. 이름·비정형 주소는 특히 도메인에
의존합니다. 위험도는 보조 휴리스틱이지 법적 판정이 아닙니다.

자기 문서에서 필요한 라벨을 정하고 **탐지 성능과 실제 출력에 남는 값**을 따로 검증하세요.
샘플 몇십 건의 성공은 낮은 유출률의 통계적 증명이 아닙니다. 공개·외부 전송 전에는
업무별 검토와 승인 정책이 필요합니다. 테스트·버그 보고에는 실제 개인정보를 넣지 마세요.

[외부 평가 프로토콜과 결과](research/README.md)는 데이터 리비전·라벨 범위·표본 선정법을
함께 공개합니다. 과거 F1/속도 수치는 당시 조건의 기록이며 현재 버전이나 고객 환경의
성능 보증으로 쓰지 않습니다.

## 문서

| 필요 | 안내 |
|---|---|
| 기능별 문서 찾기 | [문서 목차](docs/README.md) |
| 파일 형식·추출 한계 | [파일 처리](docs/FILE_PROCESSING.md) |
| Vault·키·권한 경계 | [Vault 보안](docs/VAULT_SECURITY.md) |
| 사용자 규칙·추적 | [확장과 설명](docs/SCOPED_RULES_AND_TRACE.md) |
| 선택적 문맥 탐지 (실험) | [로컬 모델 연동과 비교](docs/CONTEXTUAL_DETECTION.md) |
| 브라우저·별도 TypeScript 포트 | [호환 범위](docs/INTEROPERABILITY.md) |
| Codex·Claude 연결 | [MCP 마스킹 전용 설정](docs/integration_mcp.md) |
| 도메인 검증·회귀 비교 | [평가](docs/DOMAIN_EVALUATION.md) |
| API·CLI·저장 형식 호환성 | [호환성 정책](docs/COMPATIBILITY.md) |
| 개발·배포 검사 | [기여 안내](CONTRIBUTING.md) |
| 취약점 비공개 보고 | [보안 정책](SECURITY.md) |

오탐·미탐은 [합성 최소 재현 사례](https://github.com/Marker-Inc-Korea/ko-pii/issues/new/choose)로
알려주세요. 데모에서 원문을 포함하지 않는 피드백 양식을 만들 수 있습니다.

## 개발 상태와 자료 구분

Ubuntu Python 3.10/3.12/3.14, Windows/macOS CLI, 선택적 RAG 연동을 CI에서 검사합니다.
배포 태그도 같은 검증을 다시 실행하며, 설치 테스트를 통과한 배포 파일만 PyPI로 보냅니다.
이 검사는 패키지 동작에 대한 것으로 실제 개인정보 제거율을 보증하지 않습니다.

`src/`는 제품 코드, `tests/`와 `examples/`는 유지되는 검증 대상입니다.
`data/`의 과거 연구 스크립트·결과는 별도 [목록](research/catalog.json)으로 관리하며
PyPI 패키지에 포함하지 않습니다. 데이터 라이선스는 코드 MIT와 별개입니다.
이전 긴 소개는 [1.22.0 README](https://github.com/Marker-Inc-Korea/ko-pii/blob/v1.22.0/README.md)에 보존되어 있습니다.
