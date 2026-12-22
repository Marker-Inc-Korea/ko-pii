import pytest

from ko_pii.forward import forward_messages, prepare_messages, redact_financial_fields


def test_explicit_fields_only_and_unicode_offsets():
    value = "A" * 86 + "=="
    source = f"CVV2: １\u200b２３４, 카드 유효 기간=12/2030 아이핀 번호: 123456-1234567 CI: {value}."
    assert redact_financial_fields(source) == (
        "CVV2: [CVC], 카드 유효 기간=[CARD_EXPIRY] 아이핀 번호: [IPIN] CI: [CI]."
    )


@pytest.mark.parametrize("text", [
    "123 12/29 1234567890123", "CVC:\n123", "CVV=12345", "ICVC 123", "CI: build",
    "만료일: 03/27", "카드 유효기간 13/23", "IPIN: 12345678901234", "CI: " + "a" * 86,
])
def test_financial_redactor_rejects_weak_or_partial_fields(text):
    assert redact_financial_fields(text) == text


def test_forward_uses_new_redacted_batch_and_returns_sender_result():
    source = [{"role": "system", "content": "Hello"},
              {"role": "user", "content": "테스트@example.com CVC: 321"}]
    sent = []

    def send(messages):
        sent.append(messages)
        return "response"

    assert forward_messages(source, send, financial_fields=True) == "response"
    assert sent == [[source[0], {"role": "user", "content": "[이메일] CVC: [CVC]"}]]
    assert sent[0][0] is not source[0]
    assert prepare_messages(source)[1]["content"] == "[이메일] CVC: 321"
    assert source[1]["content"] == "테스트@example.com CVC: 321"


@pytest.mark.parametrize("bad", [
    {"role": "tool", "content": "secret"},
    {"role": "user", "content": [{"text": "secret"}]},
    {"role": "user", "content": "secret", "tool_calls": []},
    {"role": "user", "content": "x" * 32768},
    {"role": "user", "content": "승시나는"},
])
def test_no_callback_or_original_in_error_if_later_message_invalid_or_unresolved(bad):
    sent = []
    with pytest.raises(ValueError) as exc:
        forward_messages([{"role": "user", "content": "secret@example.com"}, bad], sent.append)
    assert not sent and "secret" not in str(exc.value) and "승시나" not in str(exc.value)


def test_bounds_and_financial_opt_in_are_strict():
    message = {"role": "developer", "content": "help"}
    for batch in ([], [message] * 129):
        with pytest.raises(ValueError):
            prepare_messages(batch)
    with pytest.raises(ValueError):
        prepare_messages([message], financial_fields=1)
