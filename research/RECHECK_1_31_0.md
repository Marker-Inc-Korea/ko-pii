# 1.31.0 한국어 탐지·출력 회귀 검사

2026-12-22, Python 3.12. 기존 PyPI 1.30.1과 1.31.0 소스를 같은 평가 도구와
동일한 문서 순서로 비교했습니다. 개발 중 오류 분석에 사용한 표본을 포함하므로
블라인드 평가가 아닙니다. 고객 업무나 법적 익명성에 대한 보증이 아닙니다.

## 기본 엔진

모델과 추가 금융 필드 치환을 끈 상태입니다. 각 행은 500건, 시작 순위는 0부터
셉니다. F1과 오탐은 라벨과 양 끝 위치를 모두 맞추는 micro 집계입니다.
미치환은 STRICT/redact 최종 출력에서 완전히 치환되지 않은 정답 구간 수입니다.
탐지와 치환은 다릅니다. 더 넓은 구간을 가려도 위치가 다르면 오탐으로 집계될 수
있고, 정답을 맞혀도 REVIEW로 남으면 미치환입니다.

| 표본 / 시작 순위 | F1 (기존 → 변경) | 오탐 | 미치환 | 새 미치환 |
|---|---:|---:|---:|---:|
| K-PII-Bench A / 17000 | 0.6137 → 0.6394 | 785 → 625 | 830 → 830 | 0 |
| K-PII-Bench A / 20000 | 0.5930 → 0.6123 | 782 → 661 | 837 → 837 | 0 |
| BC Card domain / 0 | 0.1107 → 0.2501 | 2844 → 1025 | 256 → 238 | 0 |
| BC Card domain / 500 | 0.1071 → 0.2377 | 2858 → 1076 | 288 → 266 | 0 |
| BC Card openpii-1.5m-ko / 0 | 0.3257 → 0.3958 | 613 → 583 | 1277 → 1162 | 0 |
| BC Card openpii-1.5m-ko / 500 | 0.2924 → 0.3785 | 629 → 615 | 1324 → 1181 | 0 |

K-PII-Bench에서는 오탐만 줄고 완전 치환 수는 같았습니다. BC Card에서는 298개
구간을 더 가렸지만, 여전히 미치환이 많습니다. 특히 서술형 성명, 표기 형식과
식별번호 검증 조건에 따라 결과가 다릅니다. 두 출처는 라벨 집합이 다르므로
한 점수로 평균하지 않습니다. 같은 표본에서 새 미치환이 없었다는 사실도
다른 문서에서 회귀가 없다는 의미는 아닙니다.

출처와 재현 방법:

- K-PII-Bench Track A는 [기존 출처와 해시](external-protocol.json), 14개 매핑 라벨을
  사용합니다. 이전 릴리스의 동결 약속은 해당 시점의 기록입니다.
- [BC Card, privacy-filter-openpii-masking](https://huggingface.co/datasets/BCCard/privacy-filter-openpii-masking/tree/737666e3be7d46d0aeed6a9d677935ebcd70d6fa/data)
  (CC BY 4.0)의 validation-00000-of-00001.parquet에서 한국어만 선택했습니다.
  uid의 SHA-256 오름차순으로 subset별 표본을 만들고 이름, 주민번호, 이메일, 전화,
  주소, 여권, 운전면허, 카드, 계좌 9개 라벨만 매핑했습니다. 원문을 재배포하지 않습니다.
  이 표는 CVC 등의 **선택적** 치환 성능을 측정한 것이 아닙니다.

저장소 루트에서 두 환경의 Python 경로를 OLD와 NEW로 지정합니다. 두 환경 모두
평가용으로만 pyarrow를 설치합니다. CACHE는 Track A 파일을 보관할 디렉터리,
BC는 직접 받은 validation parquet 파일입니다. 첫 K-PII 실행에는 다운로드를
허용할 경우에만 `--download`를 추가하세요. 출력 파일은 덮어쓰지 않습니다.

```bash
for start in 17000 20000; do
  "$OLD" scripts/evaluate_external.py --cache "$CACHE" --rank-start "$start" --output "old-$start.json"
  "$NEW" scripts/evaluate_external.py --cache "$CACHE" --rank-start "$start" --output "new-$start.json" \
    --baseline "old-$start.json" --fail-on-new-retained
done
for subset in domain openpii-1.5m-ko; do
  for start in 0 500; do
    key="$subset-$start"
    "$OLD" scripts/evaluate_finance.py --source "$BC" --subset "$subset" --rank-start "$start" --output "old-$key.json"
    "$NEW" scripts/evaluate_finance.py --source "$BC" --subset "$subset" --rank-start "$start" --output "new-$key.json" \
      --baseline "old-$key.json" --fail-on-new-retained
  done
done
```

## 선택적 Veil INT8

1.31.0, K-PII-Bench A [17000, 17200), 성명·주소 353구간.
동일한 [고정 체크포인트](../docs/CONTEXTUAL_DETECTION.md)를 사용했습니다.
아래 새 미치환은 이전 버전이 아니라 **같은 버전의 규칙 단독 출력**과 비교한 값입니다.

| 설정 | 완전 치환 | 새 미치환 | 정확한 구간 기준 오탐 |
|---|---:|---:|---:|
| role_split | 343 | 성명 2, 주소 2 | 40 |
| protected_split | 347 | 0 | 121 |

보호 옵션은 모델에 위임한 범위에서 기존 규칙 차단을 우선 보존합니다. 오탐 비용이
크므로 기본값을 변경하지 않았습니다. 전체 3,000건에 대한 모델 결과가 아닙니다.

```bash
for mode in role_split protected_split; do
  "$NEW" scripts/evaluate_context.py --cache "$CACHE" --model "$VEIL" --backend veil \
    --rank-start 17000 --count 200 --merge-mode "$mode"
done
```
