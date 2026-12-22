"""Source-bound Korean contact fields and context-model fallback."""
import pytest

from ko_pii import Anonymizer
from ko_pii.core.types import DetectionResult, RiskLevel


@pytest.mark.parametrize("label, source, value", [
    ("EMAIL", "메일: 테스트abc@example.org으로", "테스트abc@example.org"),
    ("EMAIL", "메일 한글@한글.kr", "한글@한글.kr"),
    ("EMAIL", "메일 고객 [at] example [dot] org", "고객 [at] example [dot] org"),
    ("PHONE", "공일공일이삼사오육칠팔입니다", "공일공일이삼사오육칠팔"),
    ("PHONE", "공일공-일이삼사-오육칠팔", "공일공-일이삼사-오육칠팔"),
    ("PHONE", "전화 (+82) 10-1234-5678", "(+82) 10-1234-5678"),
    ("PHONE", "전화 (+82) 2 123 4567", "(+82) 2 123 4567"),
    ("ACCOUNT", "환불금의 이체 목적지: 123456789012", "123456789012"),
    ("ADDRESS", "행복아파트 103동 901호에서", "행복아파트 103동 901호"),
    ("PASSPORT", "여권 번호: m 123 a 4567", "m 123 a 4567"),
    ("PASSPORT", "passport no. m12345678", "m12345678"),
])
def test_source_bound_redaction(label, source, value):
    result = Anonymizer(strategy="redact").process(source)
    records = [r.detection for r in result.blocked_items()]
    assert [d.label for d in records] == [label]
    assert records[0].text == value == source[records[0].start:records[0].end]
    assert value not in result.text


@pytest.mark.parametrize("label, text", [
    ("PASSPORT", "code: m12345678"), ("PASSPORT", "여권: m00000000"),
    ("PHONE", "공일공일이삼사오육칠팔구"), ("ACCOUNT", "목적지: 123456789012"),
    ("ADDRESS", "행복아파트 101동"), ("PERSON", "원거래와 원거래의 이체 목적지를 확인"),
])
def test_new_formats_require_strong_context(label, text):
    result = Anonymizer(strategy="redact").process(text)
    assert not any(r.detection.label == label for r in result.blocked_items())


def test_explicit_person_and_repeated_name_keep_evidence():
    anon = Anonymizer(strategy="redact")
    assert anon.process("성명: 문단").text == "성명: [성명]"
    assert anon.process("승시나는 산책을 했다. 승시나에게 문의하세요.").text.endswith("[성명]에게 문의하세요.")


@pytest.mark.parametrize("partial", [True, False])
def test_protected_split_retains_rule_blocks_even_when_context_is_shorter(partial):
    class Model:
        def detect(self, text):
            if partial:
                start = text.index("홍길")
                yield DetectionResult("PERSON", "홍길", start, start + 2, RiskLevel.HIGH)
            yield DetectionResult("EMAIL", "성명", 0, 2, RiskLevel.HIGH)

    options = dict(strategy="redact", secondary_detector=Model(), role_split_labels=["PERSON"])
    text = "성명: 홍길동"
    protected = Anonymizer(**options, merge_mode="protected_split").process(text)
    assert protected.text.startswith("성명: ") and all(c not in protected.text for c in "홍길동")
    assert Anonymizer(**options, merge_mode="role_split").process(text).text.endswith("동")
