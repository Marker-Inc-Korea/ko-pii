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
  REVIEW 또는 ALLOW가 있으면 `ValueError`로 중단합니다. 한 건이라도 실패하면
  `forward_messages`는 전송 함수를 한 번도 호출하지 않습니다. 원문 전송으로
  대체하지 마세요. 전송 함수 자체의 오류는 호출자가 처리하며 자동 재시도하지 않습니다.
- `financial_fields=True`는 같은 원문에서 추가 필드를 탐색합니다. 일반 규칙과
  겹치면 두 구간을 모두 가립니다. Vault 저장이나 복원 기능은 없습니다.
  `redact_financial_fields`만 호출하면 아래 필드만 처리합니다. 기존 33종 탐지,
  카드번호 검증 및 통합 위험도에 라벨을 추가하지 않습니다.

| 명시적 필드 예시 | 지원하는 값 |
|---|---|
| CVC, CVV, CVC2, CVV2 | 숫자 3~4자리 |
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
