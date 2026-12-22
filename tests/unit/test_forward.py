import pytest

from ko_pii.forward import (
    ForwardReviewRequired, MessageIssue, check_messages, forward_messages, prepare_messages,
    redact_financial_fields,
)


def test_explicit_fields_only_and_unicode_offsets():
    value = "A" * 86 + "=="
    source = f"CVV2: １\u200b２３４, 카드 유효 기간=12/2030 아이핀 번호: 123456-1234567 CI: {value}."
    assert redact_financial_fields(source) == (
        "CVV2: [CVC], 카드 유효 기간=[CARD_EXPIRY] 아이핀 번호: [IPIN] CI: [CI]."
    )


@pytest.mark.parametrize("text", [
    "123 12/29 1234567890123", "CVC:\n123", "CVV=12345", "ICVC 123", "CI: build",
    "만료일: 03/27", "카드 유효기간 13/23", "IPIN: 12345678901234", "CI: " + "a" * 86,
    "카드번호: 1111-1111-1111-1111-11", "카드 번호: 12345678901234567890",
    "카드번호: 123456789012", "보안코드 123", "카드번호:\n1111111111111111",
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


def test_explicit_card_fields_without_requiring_a_valid_checksum():
    text = "신용카드 번호: １１１１-1111-1111-1111 보안코드(CVV): 321 CVC 번호: 432"
    expected = "신용카드 번호: [카드번호] 보안코드(CVV): [CVC] CVC 번호: [CVC]"
    assert redact_financial_fields(text) == expected
    messages = [{"role": "user", "content": text}]
    assert prepare_messages(messages, financial_fields=True)[0]["content"] == expected
    assert check_messages(messages, financial_fields=True).masked == 3
    assert "321" in prepare_messages(messages)[0]["content"]


def test_check_and_error_explain_entire_batch_without_values():
    batch = [{"role": "system", "content": "private@example.org"},
             {"role": "user", "content": "https://example.org"},
             {"role": "user", "content": "승시나는"}]
    check = check_messages(batch)
    assert (check.message_count, check.masked, check.ready) == (3, 1, False)
    assert check.issues == (MessageIssue(1, "URL", "ALLOW", "INFO"),
                            MessageIssue(2, "PERSON", "REVIEW", "HIGH"))
    sent = []
    with pytest.raises(ForwardReviewRequired) as error:
        forward_messages(batch, sent.append)
    assert error.value.check == check and not sent
    assert all(s not in repr(check) + repr(error.value) for s in ("example.org", "승시나"))
    limited = check_messages(batch, on_unresolved="redact_low_risk")
    assert limited.issues == check.issues[1:] and limited.masked == 2
    assert prepare_messages(batch[:2], on_unresolved="redact_low_risk")[1]["content"] == "[URL]"
    forward_messages(batch, sent.append, on_unresolved="redact_all")
    assert [m["content"] for m in sent[0]] == ["[이메일]", "[URL]", "[성명]는"]
    assert batch[2]["content"] == "승시나는"
    with pytest.raises(ValueError):
        forward_messages(batch, sent.append, on_unresolved="ignore")
    assert len(sent) == 1


def test_prose_disambiguation_does_not_silently_open_the_forward_gate():
    messages = [{"role": "user", "content": "안내사항을 확인합니다."}]
    assert not check_messages(messages).ready
    sent = []
    with pytest.raises(ForwardReviewRequired):
        forward_messages(messages, sent.append)
    assert not sent
    assert "안내사항" not in prepare_messages(messages, on_unresolved="redact_all")[0]["content"]


@pytest.mark.parametrize("text,label", [
    ("김다은님, 안녕하세요.", "PERSON"),
    ("주소는 역삼동입니다.", "ADDRESS"),
])
def test_context_only_blocks_still_require_forward_review(text, label):
    messages = [{"role": "user", "content": text}]
    check = check_messages(messages)
    assert not check.ready and check.masked == 1
    assert check.issues[0].action == "REVIEW" and check.issues[0].label == label
    sent = []
    with pytest.raises(ForwardReviewRequired):
        forward_messages(messages, sent.append, on_unresolved="redact_low_risk")
    assert not sent
    forward_messages(messages, sent.append, on_unresolved="redact_all")
    assert sent[0][0]["content"] != text
