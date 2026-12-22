"""All-detector entry point — 모든 카테고리 검출기를 한 번에 실행."""
from __future__ import annotations

import re
from typing import Iterable, Optional

from ko_pii.core.types import DetectionResult
from ko_pii.core.trace import OverlapTrace
from ko_pii.labels import ALL_LABELS, validate_label_filter
from ko_pii.core.overlap import resolve_overlaps as _resolve_overlaps
from ko_pii.core.unicode_norm import (
    needs_normalization,
    normalize_unicode,
    remap_to_source,
)
from ko_pii.domain import civil_petition as _dom_petition
from ko_pii.domain import government as _dom_gov
from ko_pii.domain import hr as _dom_hr
from ko_pii.patterns import (
    account,
    address,
    birth,
    business_reg,
    card,
    corp_reg,
    court_case,
    driver_license,
    edi_drug,
    email,
    fax,
    frn,
    ip,
    medical_insurance,
    nationality,
    passport,
    person,
    personal_attr,
    phone,
    pnu,
    postal_code,
    prescription,
    rrn,
    url,
    vehicle,
)

_DETECTOR_MODULES = (
    rrn, frn, business_reg, corp_reg, driver_license, passport, card,
    medical_insurance, prescription, pnu, fax, phone, email, postal_code,
    ip, vehicle, url, address, nationality, account, person, edi_drug,
    court_case, birth, personal_attr, _dom_gov, _dom_petition, _dom_hr,
)
DETECTORS = tuple(module.detect for module in _DETECTOR_MODULES)
_DETECTOR_LABELS = {
    module.detect: (
        frozenset({"EDUCATION", "MAJOR", "POSITION", "AGE", "HEIGHT", "WEIGHT"})
        if module is personal_attr else frozenset({module.LABEL})
    )
    for module in _DETECTOR_MODULES
}
# These detectors cannot emit a candidate without a digit in the input view.
# Leave mixed recognizers (e.g. IPv6, PERSON, and loose ADDRESS) unfiltered.
_REQUIRE_DECIMAL = frozenset(module.detect for module in (
    rrn, frn, business_reg, corp_reg, driver_license, passport, card,
    medical_insurance, pnu, fax, postal_code, vehicle, account, birth,
))
_DECIMAL = re.compile(r"\d")

# 영숫자 런(ASCII + 전각). 원본 재검사 필요 여부 판정용 — invisible 제거가 이 '런의 모양'
# (길이 시퀀스)을 바꿨다면 두 PII 가 경계 융합/분리됐다는 뜻이라 원본도 봐야 한다.
_PII_RUN = re.compile(r"[0-9A-Za-z０-９Ａ-Ｚａ-ｚ]+")
# These line separators are removed by numeric anti-evasion normalization.
_EMAIL_LINE_CONTROLS = re.compile(r"[\x0b\x0c\x1c-\x1e\x85]")


def _run_shape(s: str) -> list[int]:
    return [m.end() - m.start() for m in _PII_RUN.finditer(s)]


def _run_detectors(
    text: str,
    person_exclusions: frozenset[str],
    *,
    active_labels: frozenset[str] | None = None,
    include_person: bool = True,
    include_email: bool = True,
    conservative_names: bool = False,
) -> list[DetectionResult]:
    raw: list[DetectionResult] = []
    has_digit = _DECIMAL.search(text) is not None
    for fn in DETECTORS:
        if not has_digit and fn in _REQUIRE_DECIMAL:
            continue
        if active_labels is not None:
            labels = _DETECTOR_LABELS.get(fn)
            if labels is not None and labels.isdisjoint(active_labels):
                continue
        if fn is person.detect:
            if include_person:
                raw.extend(person.detect(text, exclusions=person_exclusions, conservative=conservative_names))
        elif fn is email.detect and not include_email:
            continue
        else:
            raw.extend(fn(text))
    return raw


def detect_all(
    text: str,
    include: Optional[Iterable[str]] = None,
    exclude: Optional[Iterable[str]] = None,
    *,
    normalize: bool = True,
    person_exclusions: Optional[Iterable[str]] = None,
    trace: OverlapTrace | None = None,
) -> list[DetectionResult]:
    """Run every detector and return a merged, conflict-resolved list.

    Overlapping spans are resolved by higher risk level, then higher confidence,
    then longer span, then earlier start. This detection-only API has no output
    policy; Anonymizer resolves candidates after applying its processing policy.

    ``include`` / ``exclude`` filter on the resulting DetectionResult labels.

    ``normalize`` (기본 True): 전각/호환문자 폴딩 + 제로폭 문자 제거로 검출
    우회를 차단한다. 결과 offset 은 원본 ``text`` 기준으로 역매핑된다.
    ASCII 입력도 숫자 닮은꼴 문자나 자릿수 분할 공백이 있으면 정규화한다.

    ``person_exclusions``: 이 호출에서 PERSON 으로 검출하지 않을 도메인 용어.
    패키지 내장 사전을 수정하지 않으며 다른 호출에 영향을 주지 않는다.

    ``trace`` optionally collects bounded common-overlap metadata. Use a fresh
    OverlapTrace per input; it does not trace detector-internal rejections.
    """
    return _resolve_overlaps(
        _detect_candidates(
            text, include, exclude, normalize=normalize,
            person_exclusions=person_exclusions,
        ),
        trace=trace,
    )


def _detect_candidates(
    text: str,
    include: Optional[Iterable[str]] = None,
    exclude: Optional[Iterable[str]] = None,
    *,
    normalize: bool = True,
    person_exclusions: Optional[Iterable[str]] = None,
    conservative_names: bool = False,
) -> list[DetectionResult]:
    """Collect source-bound candidates without discarding policy/merge evidence."""
    if not isinstance(text, str):
        raise TypeError(f"detect_all() expects str, got {type(text).__name__}")
    inc = validate_label_filter(include, name="include")
    exc = validate_label_filter(exclude, name="exclude")
    normalized_exclusions = person.normalize_exclusions(person_exclusions)
    active_labels = frozenset(inc if inc is not None else ALL_LABELS).difference(exc or ()) if (
        inc is not None or exc
    ) else None
    if active_labels is not None and not active_labels:
        return []
    source = text
    offset_map: Optional[list[int]] = None
    if normalize and needs_normalization(text):
        norm, omap = normalize_unicode(text)
        if norm != text:
            text, offset_map = norm, omap

    line_controls = normalize and bool(_EMAIL_LINE_CONTROLS.search(source))
    separate_email = line_controls and (active_labels is None or "EMAIL" in active_labels)
    separate_person = line_controls and (active_labels is None or "PERSON" in active_labels)
    raw = _run_detectors(text, normalized_exclusions, active_labels=active_labels,
                         conservative_names=conservative_names,
                         include_email=not separate_email)

    if offset_map is not None:
        # 정규화가 텍스트를 바꿨다(전각 폴딩/보이지 않는 문자 제거 등).
        # 정규화본 검출 offset 을 원본으로 역매핑한 뒤, **원본에도 검출을 한 번 더
        # 수행해 합집합**한다. 보이지 않는 문자(ZWSP·소프트하이픈 등) 제거가 인접
        # PII 두 개(예: RRN​전화)를 하나의 숫자열로 융합시켜 양쪽 검출기의 경계
        # 가드가 둘 다 거부하던 누출을 막는다 — 원본에서는 그 문자가 경계 역할을
        # 해 둘 다 검출된다. 정상 PII 중복은 아래 겹침 해소가 합쳐준다.
        raw = remap_to_source(raw, offset_map, source)
        # 원본 재검사는 invisible 제거가 '영숫자 런 모양'을 바꾼 경우(=PII 경계 융합/분리)만
        # 한다. 한글/공백/이모지 사이의 제로폭 떡칠은 모양이 그대로라 융합이 없으므로
        # 더블패스(검출기 28개 2회)를 건너뛴다 — 제로폭 1자로 비용을 2배 만드는 DoS 완화.
        if _run_shape(source) != _run_shape(text):
            # PERSON은 정규화본에서 이미 검사했다. 원문 패스에서 보이지 않는
            # 문자로 잘린 이름 조각을 다시 PERSON으로 올리지 않는다.
            raw.extend(
                _run_detectors(
                    source,
                    normalized_exclusions,
                    active_labels=active_labels,
                    include_person=False,
                    include_email=not separate_email,
                )
            )

    if separate_email or separate_person:
        line_text, line_offsets = normalize_unicode(_EMAIL_LINE_CONTROLS.sub("\n", source))
    if separate_email:
        # Keep email line boundaries without weakening numeric control-injection
        # detection. Replacement is one-to-one, so offsets still refer to source.
        email_results = list(email.detect(line_text))
        email_results = remap_to_source(email_results, line_offsets, source)
        raw.extend(email_results)
        raw.extend(email.detect(source))

    if separate_person:
        # Numeric anti-evasion removes these controls and can fuse a name with
        # the next field label. Add a line-aware PERSON view without dropping
        # existing protection for controls inserted inside names or identifiers.
        person_results = list(person.detect(line_text, exclusions=normalized_exclusions,
                                            conservative=conservative_names))
        raw.extend(remap_to_source(person_results, line_offsets, source))

    if offset_map is not None and (inc is None or "PASSPORT" in inc) and "PASSPORT" not in (exc or ()):
        # Numeric anti-evasion folds can erase valid passport letters (S/O/G).
        # Only this detector needs the literal-letter view, not a second full pass.
        passport_text, passport_offsets = normalize_unicode(source, fold_numeric=False)
        if passport_text != text:
            raw.extend(remap_to_source(list(passport.detect(passport_text)), passport_offsets, source))

    if inc is not None:
        raw = [d for d in raw if d.label in inc]
    if exc:
        raw = [d for d in raw if d.label not in exc]

    for detection in raw:
        detection.rule_id = f"ko-pii.{detection.label.lower()}.v1"
    return raw
