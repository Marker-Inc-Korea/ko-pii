# LLM 전송 전 텍스트 검사 / Pre-forward redaction

네트워크 호출이나 모델 계정 없이 동작합니다. 일반 텍스트 메시지를 앱에서 보내기
**전에** 호출하세요. MCP 서버를 실행하는 것만으로 다른 앱의 요청을 가로채지는 않습니다.

```python
from ko_pii.forward import prepare_messages, forward_messages, redact_financial_fields

messages = [{"role": "user", "content": "문의: 테스트@example.org CVC: 321"}]
safe = prepare_messages(messages, financial_fields=True)
assert safe[0]["content"] == "문의: [이메일] CVC: [CVC]"

# A local example. Replace append with your own sender, not a raw-message retry.
sent = []
forward_messages(messages, sent.append, financial_fields=True)
assert sent == [safe]
assert redact_financial_fields("카드 유효기간: 09/28") == "카드 유효기간: [CARD_EXPIRY]"
```

- 입력은 1~128개 메시지의 list 또는 tuple, 본문 합계 32,768자 이하입니다.
  각 메시지는 `role`(system/developer/user/assistant)과 문자열 `content`만 허용합니다.
  도구 호출, 첨부, 이미지, 추가 키는 무시하지 않고 거절합니다.
- 원본은 수정하지 않습니다. 본문별로 STRICT/redact를 적용하고, 탐지 결과 중
  기본적으로 REVIEW 또는 ALLOW가 있으면 `ValueError`로 중단합니다. 한 건이라도 실패하면
  `forward_messages`는 전송 함수를 한 번도 호출하지 않습니다. 원문 전송으로
  대체하지 마세요. 전송 함수 자체의 오류는 호출자가 처리하며 자동 재시도하지 않습니다.
- `financial_fields=True`는 같은 원문에서 추가 필드를 탐색합니다. 일반 규칙과
  겹치면 두 구간을 모두 가립니다. Vault 저장이나 복원 기능은 없습니다.
  `redact_financial_fields`만 호출하면 아래 필드만 처리합니다. 기존 33종 탐지,
  카드번호 검증 및 통합 위험도에 라벨을 추가하지 않습니다.

| 명시적 필드 예시 | 지원하는 값 |
|---|---|
| 카드번호, 신용카드 번호, card number | 13~19자리 또는 4-4-4-(1~7), 4-6-(4~5) 그룹. 발급·체크섬 검증과 별개 |
| CVC, CVV, CVC2, CVV2, CVC 번호, 보안코드(CVV) | 숫자 3~4자리 |
| 카드 유효기간, card expiry, card expiration | MM/YY 또는 MM/20YY, 구분자 / . - |
| 아이핀, I-PIN, IPIN | 13자리 숫자, 6번째 뒤 하이픈 선택 |
| CI, 연계정보 | Base64 문자 86개와 마지막 == |

필드명과 값 사이는 공백, 콜론 또는 등호가 필요합니다. 형식 기반 치환이지 실제 발급
검증이 아닙니다. 필드명 없는 숫자, 다른 포맷, 여러 메시지에 나뉜 값, 일반 탐지기의
미탐은 그대로 나갈 수 있습니다. 시스템 로그, 전송 헤더와 응답은 검사하지 않습니다.
스트리밍 청크는 이 API에 따로 보내지 말고 완결된 본문으로 조립하세요.

Only plain-text role/content pairs are supported. A rejected batch never reaches
the callback. This is not a proxy: missed values and identifiers split across
messages can pass through. Never retry with unredacted input.

## 보류 사유 확인하기

```python
from ko_pii.forward import check_messages, prepare_messages, ForwardReviewRequired

batch = [{"role": "user", "content": "https://example.org"}]
check = check_messages(batch)
assert not check.ready and check.issues[0].message_index == 0
try:
    prepare_messages(batch)
except ForwardReviewRequired as error:  # ValueError의 하위 클래스
    assert error.check == check

# INFO/LOW 후보까지 가립니다. 가리지 않고 전송하는 옵션이 아닙니다.
assert prepare_messages(batch, on_unresolved="redact_low_risk")[0]["content"] == "[URL]"
```

`check_messages`는 메시지 개수, 치환 구간 수와 미해결 항목의 0부터 시작하는 메시지
번호·라벨·판정·위험도만 반환합니다. 실제 전송도 필요하면 두 번 검사하지 않고
`forward_messages`에서 `ForwardReviewRequired.check`를 받아도 됩니다.
`on_unresolved` 기본값은 `review`입니다. `redact_low_risk`는 위험도 INFO/LOW만,
`redact_all`은 남은 탐지 후보 모두를 추가 치환합니다. 오탐도 치환될 수 있습니다.
일반 마스킹과 달리 전송 검사는 업무 표현과 동명이인일 수 있는 약한 이름 후보도
보수적으로 유지합니다. 호칭·화자명·자기소개·메일 헤더 및 건물번호 없는 거주 표현 등
새 문맥 규칙으로만 찾은 후보는 치환된 뒤에도 기본적으로 검토를 요청합니다. 따라서
`masked`가 1 이상이어도 `ready=False`일 수 있습니다. `redact_all`은 이 추가 보류까지
해제하므로 오탐과 미탐을 확인한 뒤 사용하세요.
`ready=True`는 탐지 후보 처리가 끝났다는 뜻이지 전송 허가나
미탐이 없다는 보증이 아닙니다. 오류 메시지와 검사 결과에 본문을 넣지 않더라도
호출자의 요청 로그나 예외 지역 변수 수집에는 원문이 남을 수 있습니다.
