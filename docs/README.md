# 문서 목차 / Documentation

시작하기는 [한국어 README](../README.md) 또는 [English README](../README.en.md)를
사용하세요. 상세 가이드는 현재 한국어 중심이며 Python/CLI 예제를 함께 제공합니다.

## 현재 기능

- [재사용 정책과 알려진 값 탐지](POLICY_PROFILES.md)
- [JSON/JSONL·필드·배열 처리](STRUCTURED_PROCESSING.md)
- [사용자 탐지기와 설명 추적](SCOPED_RULES_AND_TRACE.md)
- [파일 처리 범위와 실패 경계](FILE_PROCESSING.md)
- [Vault·키·권한·복원](VAULT_SECURITY.md)
- [이메일 및 Vault 마이그레이션](EMAIL_AND_VAULT_MIGRATION.md)
- [식별번호 검증 숫자의 범위와 FRN 출력 변경](IDENTIFIER_VALIDATION.md)
- [직접 변환 API의 원문·좌표 검증](TRANSFORMATION_API.md)
- [자기 문서 평가와 실제 출력 잔존 측정](DOMAIN_EVALUATION.md)
- [라벨 검토 및 회귀 사례](REVIEW_AND_REGRESSION.md)
- [HTML 원문 검토와 위치별 피드백 다운로드](HTML_REVIEW.md)
- [브라우저 로컬 데모](BROWSER_DEMO.md)
- [별도 TypeScript 포트 비교](INTEROPERABILITY.md)
- [공개 API와 저장 형식 호환성](COMPATIBILITY.md)
- [기여·CI·배포](../CONTRIBUTING.md)

## 선택적 연동

- [LLM 전송 전 텍스트 검사와 선택적 금융 필드 치환](PRE_FORWARD.md)

- [LangChain/LlamaIndex의 RAG 처리 경계](RAG_BOUNDARIES.md)
- [Presidio](integration_presidio.md)
- [MCP](integration_mcp.md)
- [외부 모델 어댑터](integration_openai_privacy_filter.md)

선택적 모델 연동은 기본 코어의 설치·실행 요건이 아닙니다.
모델 기반 분류기나 학습 파이프라인 확장은 이번 정비 범위에 포함하지 않습니다.

## 평가·과거 기록

[연구 목차](../research/README.md)에서 현재 외부 측정과 역사적 결과를 구분합니다.
BENCHMARK, EVALUATION_REPORT, HYBRID_NER, domain_fit_report 및 presentation 자료의
과거 수치를 최신 패키지의 성능 보증으로 해석하지 마세요. `showcase.html`과
`user_megademo.html`도 과거 생성 결과이며 현재 출력 예제가 아닙니다. 과거 여권 종류
코드를 번호로 사용한 예시는 [현재 형식 설명](pattern_analysis.md)을 기준으로 확인하세요.
