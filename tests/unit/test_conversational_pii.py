"""Dialogue and mail boundaries must survive masking and Vault recovery."""
import unicodedata

import pytest

from ko_pii import Anonymizer, ProcessingMode, mask


@pytest.mark.parametrize("before, name, after", [
    ("", "김다은", "님께서 확인해 주세요."),
    ("문의: ", "홍길동", " 님, 안녕하세요."),
    ("", "남궁다은", "님께서는 확인하셨나요?"),
    ("보낸 사람: ", "김다은", " <demo@example.org>"),
    ("받는 사람: ", "박보라", "님"),
    ("저는 ", "이수진", "입니다."),
    ("송금한 사람은 ", "김다은", "입니다."),
])
@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_name_boundaries(before, name, after, form):
    raw_name = unicodedata.normalize(form, name)
    source = before + raw_name + after
    result = Anonymizer(strategy="redact", include=["PERSON"]).process(source)
    assert result.text == before + "[성명]" + after
    assert len(result.detections) == 1
    d = result.detections[0].detection
    assert d.text == source[d.start:d.end] == raw_name


def test_chat_speakers_keep_labels_and_reuse_tokens():
    source = "김다은: 안녕하세요.\n홍길동: 네.\n김다은: 감사합니다."
    result = Anonymizer(include=["PERSON"]).process(source)
    assert result.text == "<PERSON_1>: 안녕하세요.\n<PERSON_2>: 네.\n<PERSON_1>: 감사합니다."
    assert result.vault.reveal("<PERSON_1>") == "김다은"
    assert result.vault.reveal("<PERSON_2>") == "홍길동"


def test_dialogue_exclusions_audit_and_adjacent_email():
    source = "보낸 사람: 김다은 <demo@example.org>\n김다은님께 전달"
    assert mask(source) == "보낸 사람: [성명] <[이메일]>\n[성명]님께 전달"
    scoped = Anonymizer(person_exclusions=["김다은"], include=["PERSON"])
    assert scoped.process(source).text == source
    result = Anonymizer(mode=ProcessingMode.AUDIT).process(source)
    assert result.text == source and not result.substitutions


@pytest.mark.parametrize("source", [
    "관리자님, 고객님, 선생님, 담당자님께 전달 바랍니다.",
    "저는 직장인입니다.", "저는 김과장입니다.", "김다은: 제목",
    "신청인: 없음\n담당자: 미등록", "보낸 사람: 운영팀",
    "전화번호: 미등록\n연락처: 미등록", "김다은님표 서비스",
])
def test_titles_headings_and_compounds_are_not_names(source):
    assert mask(source, include=["PERSON"]) == source


@pytest.mark.parametrize("before, address, after", [
    ("", "서울 강남구 테헤란로 152 3층", "에서 만나요."),
    ("", "부산 해운대구 우동 123-4번지", "에 살아요."),
    ("저는 ", "서울 강남구 역삼동", "에 살고 있어요."),
    ("", "경기도 성남시 분당구 판교동", "에 살고 있어요."),
    ("", "부산 해운대구 우동", "에 살고 있어요."),
    ("거주지: ", "서울 강남구", ""),
    ("주소는 ", "역삼동", "입니다."),
    ("주소는 ", "테헤란로", "입니다."),
    ("주소: ", "서울 강남구 테헤란로", ""),
    ("배송지: ", "테헤란로 152", ""),
    ("", "강남구", "로 이사했어요."),
])
def test_residential_phrases_preserve_surrounding_text(before, address, after):
    source = before + address + after
    assert mask(source) == before + "[주소]" + after
    result = Anonymizer(include=["ADDRESS"]).process(source)
    assert result.vault.reveal("<ADDRESS_1>") == address


@pytest.mark.parametrize("source", [
    "강남구 테헤란로", "주소는 이메일로.", "주소는 별도로.", "주소는 기본으로.",
    "주소: 경기도 강남구 테헤란로 152", "주소: 경기도 강남구 신사동",
    "우동에 살고 있습니다.", "강남구 행사 일정", "서울 강남구에서 회의",
])
def test_unanchored_and_contradictory_addresses_are_not_blocked(source):
    assert mask(source, include=["ADDRESS"]) == source


def test_delivery_fields_do_not_include_other_records():
    text = "배송지: 서울 강남구 테헤란로 152\n받는 사람: 김다은\n연락처: 010-2345-6789"
    assert mask(text) == "배송지: [주소]\n받는 사람: [성명]\n연락처: [전화번호]"


def test_residence_does_not_hide_nearby_loose_address_evidence():
    result = Anonymizer(include=["ADDRESS"], strategy="redact").process(
        "예전에 살던 강남구, 지금은 갈월동에 살고 있어요."
    )
    assert [(r.detection.text, r.action.value) for r in result.detections] == [
        ("강남구", "REVIEW"), ("갈월동", "BLOCK"),
    ]
