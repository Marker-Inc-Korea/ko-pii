"""두 검출기 (primary + secondary) 결과 병합 로직.

병합 모드:
- ``UNION``: 양쪽 검출 결과 *합산* (overlap 해소) — 가장 일반적 (Method A)
- ``INTERSECTION``: 양쪽 모두 찾은 것만 인정 (높은 신뢰도, Method B 일부)
- ``CROSS_VALIDATION``: 일치 시 보강, secondary 단독 결과는 신뢰도 감점 후 모드 정책 적용
- ``ENRICH_PRIMARY``: primary 우선, secondary 가 *놓친 영역* 만 보강 (Method C)
- ``FALLBACK_SECONDARY``: primary 의 REVIEW 만 secondary 에 위임 (Method D)
- ``PROTECTED_SPLIT``: 위임한 라벨도 현재 정책이 차단하는 룰 후보는 유지.
- ``ROLE_SPLIT``: **역할 분담** — 퍼지 카테고리(이름·주소·직책 등)는 secondary(ML)가
  *교체* 담당, 나머지(결정적 ID 등)는 primary(룰)만 담당 (Method E).
  ``docs/HYBRID_NER.md`` 에 평가된 하이브리드 구성이 이 모드다. 특정 평가셋의
  결과가 모든 도메인에서 union 보다 우수함을 보장하지는 않는다.

Overlap 해소: ``core.overlap.resolve_overlaps`` 단일 구현 사용
(위험도 → 확신도 → 길이 순; policy가 있으면 그 전에 BLOCK 후보를 우선).
"""
from __future__ import annotations

from enum import Enum
from dataclasses import replace
from typing import Iterable, Optional

from ko_pii.core.types import DetectionResult
from ko_pii.core.modes import Action, ModePolicy, ProcessingMode, policy_for
from ko_pii.core.trace import OverlapTrace
from ko_pii.labels import validate_label_filter
# 겹침 해소는 core.overlap 단일 구현 사용 — detect_all 과 동일 우선순위로 통일해
# 병합 경로에서 늦게 시작하는 고위험 PII(주민·전화)가 누출되던 회귀를 차단.
from ko_pii.core.overlap import resolve_overlaps as _resolve_overlaps


class MergeMode(str, Enum):
    UNION = "union"
    INTERSECTION = "intersection"
    CROSS_VALIDATION = "cross_validation"
    ENRICH_PRIMARY = "enrich_primary"
    FALLBACK_SECONDARY = "fallback_secondary"
    ROLE_SPLIT = "role_split"
    PROTECTED_SPLIT = "protected_split"


#: ROLE_SPLIT 기본 위임 라벨 — secondary(ML)가 교체 담당하는 퍼지 카테고리.
#: 룰이 체크섬·패턴으로 강한 결정적 ID(RRN/CARD/PHONE/EMAIL 등)는 primary 유지.
#: (HYBRID_NER.md 의 하이브리드 정의와 동일한 10종.)
DEFAULT_ROLE_SPLIT_LABELS: frozenset[str] = frozenset({
    "PERSON", "ADDRESS", "POSITION", "EDUCATION", "MAJOR",
    "NATIONALITY", "AGE", "DT_BIRTH", "HEIGHT", "WEIGHT",
})


def validate_merge_config(
    mode: str, labels: Iterable[str] | None,
) -> tuple[MergeMode, frozenset[str] | None]:
    try:
        selected = MergeMode(mode)
        validated = validate_label_filter(labels, name="role_split_labels")
    except (TypeError, ValueError):
        raise ValueError("invalid merge_mode or role_split_labels; use registered modes and labels") from None
    return selected, frozenset(validated) if validated is not None else None


def _spans_overlap(a: DetectionResult, b: DetectionResult) -> bool:
    return a.start < b.end and b.start < a.end


def _same_label(a: DetectionResult, b: DetectionResult) -> bool:
    # ko-pii 의 카테고리 호환 — 동일 라벨이면 일치
    return a.label == b.label


def _prefer(a: DetectionResult, b: DetectionResult) -> DetectionResult:
    """Overlap 해소 — 위험도 > 길이 > confidence > primary 우선."""
    if int(a.risk_level) != int(b.risk_level):
        return a if int(a.risk_level) > int(b.risk_level) else b
    la = a.end - a.start
    lb = b.end - b.start
    if la != lb:
        return a if la > lb else b
    if a.confidence != b.confidence:
        return a if a.confidence > b.confidence else b
    return a  # tie → primary 우선


def _enrich_with_secondary_info(
    primary: DetectionResult, secondary: DetectionResult
) -> DetectionResult:
    """primary 에 secondary 의 신뢰도·증거 추가."""
    new_extra = dict(primary.extra)
    new_extra["secondary_confirmed_by"] = secondary.evidence
    new_extra["secondary_label"] = secondary.label
    new_evidence = list(primary.evidence) + [
        f"corroborated_by:secondary({secondary.label})"
    ]
    return DetectionResult(
        label=primary.label,
        text=primary.text,
        start=primary.start,
        end=primary.end,
        risk_level=primary.risk_level,
        confidence=min(1.0, primary.confidence + 0.05),  # 약간 부스트
        evidence=new_evidence,
        legal_basis=primary.legal_basis,
        extra=new_extra,
        rule_id=primary.rule_id,
        normalized=primary.normalized,
        subrule_id=primary.subrule_id,
    )


def _merge_candidates(
    primary: Iterable[DetectionResult],
    secondary: Iterable[DetectionResult],
    mode: str = MergeMode.UNION,
    role_split_labels: Optional[Iterable[str]] = None,
    *, policy: ModePolicy | None = None,
) -> list[DetectionResult]:
    """Apply merge eligibility and confidence changes before overlap selection.

    Parameters
    ----------
    role_split_labels :
        ``ROLE_SPLIT`` 모드에서 secondary 가 담당할 라벨 집합.
        미지정 시 :data:`DEFAULT_ROLE_SPLIT_LABELS` (퍼지 10종).
    policy :
        Optional transformation policy for block-first overlap resolution.
        FALLBACK_SECONDARY uses STRICT when omitted; it raises confidence only
        for REVIEW primary spans fully covered by a same-label secondary span.

    Returns
    -------
    list[DetectionResult] — eligible candidates; overlaps are retained.
    """
    mode, validated_labels = validate_merge_config(mode, role_split_labels)
    primary_list = list(primary)
    secondary_list = list(secondary)

    if mode in (MergeMode.ROLE_SPLIT, MergeMode.PROTECTED_SPLIT):
        # Keep nondelegated labels rule-only. The protected variant also
        # retains rule BLOCKs that a delegated detector would have dropped.
        delegated = (validated_labels if validated_labels is not None
                     else DEFAULT_ROLE_SPLIT_LABELS)
        block_policy = policy or policy_for(ProcessingMode.STRICT)
        out: list[DetectionResult] = [
            p for p in primary_list if p.label not in delegated or (
                mode == MergeMode.PROTECTED_SPLIT
                and block_policy.decide(p.risk_level, p.confidence) == Action.BLOCK
            )
        ]
        out += [s for s in secondary_list if s.label in delegated]
        return out

    if mode == MergeMode.INTERSECTION:
        # 양쪽 모두 찾은 것만 인정
        out = []
        for p in primary_list:
            for s in secondary_list:
                if _spans_overlap(p, s) and _same_label(p, s):
                    out.append(_enrich_with_secondary_info(p, s))
                    break
        return out

    if mode == MergeMode.ENRICH_PRIMARY:
        # Corroborate each original primary once, never an already enriched copy.
        ordered = sorted(secondary_list, key=lambda s: (
            -s.confidence, -int(s.risk_level), -(s.end - s.start), s.start, s.end, s.label,
        ))
        out = []
        for p in primary_list:
            best = next((s for s in ordered if _spans_overlap(p, s) and _same_label(p, s)), None)
            out.append(_enrich_with_secondary_info(p, best) if best is not None else p)
        out.extend(s for s in ordered if not any(_spans_overlap(s, p) for p in primary_list))
        return out

    if mode == MergeMode.CROSS_VALIDATION:
        # The penalty is not an action override: STRICT can still block 1.0 * 0.7.
        out = []
        # One secondary source can confirm each primary only once. Added
        # secondary candidates must never masquerade as primary evidence.
        ordered_secondary = sorted(secondary_list, key=lambda s: (
            -int(s.risk_level), -s.confidence, -(s.end - s.start), s.start, s.end, s.label,
        ))
        for p in primary_list:
            best = max((s for s in ordered_secondary if _spans_overlap(p, s) and _same_label(p, s)),
                       key=lambda s: s.confidence, default=None)
            out.append(_enrich_with_secondary_info(p, best) if best is not None else p)
        for s in ordered_secondary:
            if not any(_spans_overlap(p, s) and _same_label(p, s) for p in primary_list):
                # secondary 단독 검출 — 신뢰도 낮춤 (cross-val 미통과)
                lowered = DetectionResult(
                    label=s.label,
                    text=s.text,
                    start=s.start,
                    end=s.end,
                    risk_level=s.risk_level,
                    confidence=s.confidence * 0.7,  # cross-val 미통과 페널티
                    evidence=list(s.evidence) + ["uncorroborated:primary_missed"],
                    legal_basis=s.legal_basis,
                    extra={**dict(s.extra), "cross_val": "secondary_only"},
                    rule_id=s.rule_id, normalized=s.normalized, subrule_id=s.subrule_id,
                )
                out.append(lowered)
        return out

    if mode == MergeMode.FALLBACK_SECONDARY:
        selected_policy = policy or policy_for(ProcessingMode.STRICT)
        out = []
        for p in primary_list:
            if selected_policy.decide(p.risk_level, p.confidence) == Action.REVIEW:
                confirmations = [s for s in secondary_list if s.label == p.label
                                 and s.start <= p.start and s.end >= p.end
                                 and s.confidence > p.confidence]
                if confirmations:
                    best = max(confirmations, key=lambda s: s.confidence)
                    # Preserve the primary span; partial matches cannot endorse
                    # the entire value and secondary-only guesses are ignored.
                    p = replace(_enrich_with_secondary_info(p, best), confidence=best.confidence)
            out.append(p)
        return out

    # UNION (기본)
    return primary_list + secondary_list


def merge_detections(
    primary: Iterable[DetectionResult],
    secondary: Iterable[DetectionResult],
    mode: str = MergeMode.UNION,
    role_split_labels: Optional[Iterable[str]] = None,
    *, trace: OverlapTrace | None = None, policy: ModePolicy | None = None,
) -> list[DetectionResult]:
    """Merge with mode-specific eligibility, then return sorted disjoint spans."""
    return _resolve_overlaps(
        _merge_candidates(primary, secondary, mode, role_split_labels, policy=policy),
        trace=trace, stage="hybrid", policy=policy,
    )


# _resolve_overlaps 는 상단 import 의 core.overlap.resolve_overlaps (정본).
# (이전엔 여기서 start-우선 단일커서로 따로 구현돼, 늦게 시작하는 고위험 PII 가
#  먼저 시작한 저위험 span 에 가려 평문 누출되는 회귀가 있었음 — 정본으로 통일해 해결.)
