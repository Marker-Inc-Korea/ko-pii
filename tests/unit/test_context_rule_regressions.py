import pytest

from ko_pii import Anonymizer
from ko_pii.detect import ALL_LABELS, _DETECTOR_LABELS, _detect_candidates


@pytest.mark.parametrize("label,value,source", [
    ("ACCOUNT", "123-12-123456", "입금받은 계좌가 123-12-123456인데 확인 부탁드립니다."),
    ("ACCOUNT", "123-12-123456", "자동이체 계좌인 123-12-123456에서 출금됩니다."),
    ("ACCOUNT", "123-12-123456", "환불은 123-12-123456가 계좌로 진행됩니다."),
    ("ACCOUNT", "123-12-123456", "환불은 123-12-123456 계좌로 진행됩니다."),
    ("ACCOUNT", "123-12-123456", "기납부 이용료는 123-12-123456을 계좌로 환불합니다."),
    ("ACCOUNT", "123-12-123456", "123-12-123456를 계좌에서 확인합니다."),
    ("DT_BIRTH", "1996년 4월 5일", "1996년 4월 5일에 태어나신 분의 예약입니다."),
    ("DT_BIRTH", "1996.4.5", "1996.4.5에 태어난 신청인의 예약입니다."),
    ("DT_BIRTH", "3년 4월 5일", "확인한 생년월일은 3년 4월 5일입니다."),
    ("DT_BIRTH", "8년 8월 17일", "환자는 8년 8월 17일에 태어나신 분입니다."),
    ("ADDRESS", "강원도 강릉시 주문진읍 주문북로 21",
     "교육장은 강원도 강릉시 주문진읍 주문북로 21에서 찾아보세요."),
    ("ADDRESS", "전라북도 부안군 주산면 인천길 12-3",
     "지정 장소는 전라북도 부안군 주산면 인천길 12-3에 있습니다."),
])
def test_contextual_rule_masks_only_the_labeled_span(label, value, source):
    result = Anonymizer(strategy="redact", include=[label]).process(source)
    candidates = [r.detection for r in result.detections]
    assert len(candidates) == 1
    det = candidates[0]
    assert det.label == label and det.text == value
    assert source[det.start:det.end] == value
    applied, = result.substitutions
    assert (applied.start, applied.end) == (det.start, det.end)


@pytest.mark.parametrize("label,source", [
    ("ACCOUNT", "자동이체 처리 후 123-12-123456건이 접수되었습니다."),
    ("ACCOUNT", "일련번호 123123123456 계좌로 전송하지 마십시오."),
    ("ACCOUNT", "환불 계좌인 123-12-123456789012345를 확인하세요."),
    ("ACCOUNT", "택배 123-12-123456\n계좌로 보내지 마세요."),
    ("DT_BIRTH", "1996년 4월 5일에 발표한 내용입니다."),
    ("DT_BIRTH", "이계용, 3년 4월 5일 동안 근무했습니다."),
    ("DT_BIRTH", "생년월일 3년 2월 30일"),
    ("DT_BIRTH", "태어날 예정일 1996년 2월 30일에 태어나신 분"),
    ("ADDRESS", "경기도 강남구 주문진읍 주문북로 21"),
    ("ADDRESS", "강원도 강릉시 허구가상읍 주문북로 21"),
])
def test_contextual_rule_does_not_accept_weak_or_invalid_evidence(label, source):
    assert not _detect_candidates(source, include=[label])


@pytest.mark.parametrize("source", [
    "문의 demo@example.com, 담당자 김다은\v주소: 강원도 강릉시 주문진읍 주문북로 21",
    "수신: demo＠example.com / 연락처 ０１０-２３４５-６７８９ / 88년 7월 4일생",
    "서랍 주소: 암호 없는 https://example.com/ 값 및 네트워크 abcd::abcd",
    "신청인 김다은 자료 전달 국적 대한민국",
])
def test_dispatch_matches_post_filtering_of_all_candidates(source):
    assert set().union(*_DETECTOR_LABELS.values()) == set(ALL_LABELS)
    full = _detect_candidates(source)
    for label in ALL_LABELS:
        assert _detect_candidates(source, include=[label]) == [d for d in full if d.label == label]
    excluded = {"PERSON", "ADDRESS", "EMAIL"}
    assert _detect_candidates(source, exclude=excluded) == [d for d in full if d.label not in excluded]


def test_digitless_view_does_not_disable_ipv6_or_at_sign_recognizers():
    source = "관리자 demo@example.com 연결 주소 abcd::abcd"
    assert {d.label for d in _detect_candidates(source, include=["IP", "EMAIL"])} == {"IP", "EMAIL"}


@pytest.mark.parametrize(("source", "term"), [
    ("010-5555-1234로 전화 주십시오.", "주십시오"),
    ("첨부 파일은 demo@example.com으로 송부하십시오.", "송부하십시오"),
    ("지도교수 김다은의 승인이 필요합니다. demo@example.com", "지도"),
    ("문의: 010-5555-1234\n진료과: 소아과", "진료"),
    ("010-5555-1234\n연수 이수증 발급을 요청합니다.", "연수"),
])
def test_workflow_prose_is_not_masked_as_person(source, term):
    result = Anonymizer(strategy="redact").process(source)
    assert term in result.text
    assert all(r.detection.text != term for r in result.detections if r.detection.label == "PERSON")


def test_name_field_preserves_precedence_over_workflow_term():
    source = "성명: 연수\n연락처: 010-5555-1234"
    result = Anonymizer(strategy="redact").process(source)
    assert any(r.detection.label == "PERSON" and r.detection.text == "연수" for r in result.detections)
    assert "연수" not in result.text


@pytest.mark.parametrize("field", ["예금주", "명의자", "피보험자", "보험계약자", "운전자"])
def test_financial_and_insurance_name_fields(field):
    source = f"{field}: 라미소\n연락처: 010-2345-6789"
    result = Anonymizer(strategy="redact").process(source)
    assert any(r.detection.label == "PERSON" and r.detection.text == "라미소" for r in result.detections)
    assert "라미소" not in result.text


def test_financial_role_without_explicit_separator_is_not_a_name_field():
    from ko_pii.context.name_fields import name_field_before

    source = "피보험자 라미소"
    assert name_field_before(source, source.index("라미소")) is None
