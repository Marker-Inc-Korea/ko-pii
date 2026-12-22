"""Local, text-only redaction before a caller-owned model request."""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, TypeVar

from ko_pii.anonymizer import Anonymizer
from ko_pii.core.modes import Action, ProcessingMode
from ko_pii.core.types import DetectionResult, RiskLevel
from ko_pii.core.unicode_norm import normalize_unicode, remap_to_source
from ko_pii.modes._apply import apply_substitutions
from ko_pii.modes.redact import label_to_hangul

_T = TypeVar("_T")
_ROLES = frozenset({"system", "developer", "user", "assistant"})
# Context-only substitutions are useful for local display, but cannot by
# themselves authorize delivery. Keep their review decision separate.
_CONTEXT_REVIEW = frozenset({
    "pattern:person_honorific", "pattern:person_speaker", "pattern:person_introduction",
    "pattern:person_mail_header", "pattern:address_residence", "pattern:address_street_field",
})
_FIELDS = {
    "CVC": (
        r"(?:CV[CV]2?|보안[ \t]*코드[ \t]*\([ \t]*CV[CV]2?[ \t]*\))(?:[ \t]*번호)?",
        r"[0-9]{3,4}",
    ),
    # An explicitly named field is redacted, not asserted to pass Luhn.
    "CARD": (
        r"(?:(?:신용|체크)[ \t]*)?카드[ \t]*번호|card[ \t]+number",
        r"(?:[0-9]{13,19}|(?:[0-9]{4}[- ]){3}[0-9]{1,7}|[0-9]{4}[- ][0-9]{6}[- ][0-9]{4,5})"
        r"(?![- ][0-9])",
    ),
    "CARD_EXPIRY": (
        r"카드[ \t]*유효[ \t]*기간|card[ \t]+exp(?:iry|iration)",
        r"(?:0[1-9]|1[0-2])[ \t]*[/.-][ \t]*(?:20)?[0-9]{2}",
    ),
    "IPIN": (r"(?:아이핀|I-?PIN)(?:[ \t]*번호)?", r"[0-9]{6}-?[0-9]{7}"),
    "CI": (r"CI|연계정보", r"[A-Za-z0-9+/]{86}=="),
}
_PATTERNS = {
    label: re.compile(
        r"(?<![a-zA-Z0-9_])(?:" + anchor + r")(?:[ \t]*[:=][ \t]*|[ \t]+)"
        r"(?P<value>" + value + r")(?![a-zA-Z0-9_])",
        re.IGNORECASE | re.ASCII,
    )
    for label, (anchor, value) in _FIELDS.items()
}


def _financial_spans(text: str) -> list[DetectionResult]:
    normalized, offsets = normalize_unicode(text, fold_numeric=False)
    found = [
        DetectionResult(label, m["value"], *m.span("value"), RiskLevel.CRITICAL)
        for label, pattern in _PATTERNS.items()
        for m in pattern.finditer(normalized)
    ]
    return remap_to_source(found, offsets, text) if offsets else found


def redact_financial_fields(text: str) -> str:
    """Replace explicitly labelled card numbers, CVC/CVV, expiry, I-PIN and CI values.

    This is a separate opt-in redactor, not a general PII scan or a validator.
    """
    if not isinstance(text, str):
        raise TypeError("financial field input must be a string")
    return apply_substitutions(text, _financial_spans(text), lambda d: f"[{label_to_hangul(d.label)}]")


UnresolvedPolicy = Literal["review", "redact_low_risk", "redact_all"]


@dataclass(frozen=True)
class MessageIssue:
    message_index: int
    label: str
    action: str
    risk: str


@dataclass(frozen=True)
class ForwardCheck:
    """Value-free findings. Ready means the detected candidates were handled."""

    message_count: int
    masked: int
    issues: tuple[MessageIssue, ...]

    @property
    def ready(self) -> bool:
        return not self.issues


class ForwardReviewRequired(ValueError):
    def __init__(self, check: ForwardCheck):
        super().__init__("message contains unresolved detections; manual review required")
        self.check = check


def _validated_batch(
    messages: Sequence[Mapping[str, str]], financial_fields: bool,
) -> list[dict[str, str]]:
    if (type(financial_fields) is not bool or not isinstance(messages, (tuple, list))
            or not 1 <= len(messages) <= 128):
        raise ValueError("expected 1 to 128 text messages and a boolean financial_fields flag")
    batch: list[dict[str, str]] = []
    total = 0
    for message in messages:
        if not isinstance(message, Mapping) or set(message) != {"role", "content"}:
            raise ValueError("expected only role and content")
        role, content = message["role"], message["content"]
        if type(role) is not str or role not in _ROLES or type(content) is not str:
            raise ValueError("unsupported role or non-text content")
        total += len(content)
        if total > 32768:
            raise ValueError("message batch exceeds 32768 characters")
        batch.append({"role": role, "content": content})
    return batch


def _prepare(
    messages: Sequence[Mapping[str, str]], financial_fields: bool, on_unresolved: UnresolvedPolicy,
) -> tuple[ForwardCheck, list[dict[str, str]]]:
    if type(on_unresolved) is not str or on_unresolved not in ("review", "redact_low_risk", "redact_all"):
        raise ValueError("invalid unresolved detection policy")
    batch = _validated_batch(messages, financial_fields)
    issues: list[MessageIssue] = []
    masked = 0

    scanner = Anonymizer(mode=ProcessingMode.STRICT, strategy="redact")
    for index, message in enumerate(batch):
        source = message["content"]
        # Prose disambiguation optimizes ordinary masking, not permission to
        # send. Keep weak name evidence in the pre-forward decision.
        result = scanner._process_with_exclusions(source, scanner.person_exclusions, conservative_names=True)
        # Scan the same source twice. A first replacement can hide the anchor
        # of another field, and a shorter overlapping match can leave a suffix.
        spans = [(s.start, s.end, result.text[s.output_start:s.output_end])
                 for s in result.substitutions]
        for item in result.detections:
            d = item.detection
            if item.action == Action.BLOCK:
                if on_unresolved != "redact_all" and not _CONTEXT_REVIEW.isdisjoint(d.evidence):
                    issues.append(MessageIssue(index, d.label, Action.REVIEW.value, d.risk_level.name))
                continue
            if on_unresolved == "redact_all" or (
                on_unresolved == "redact_low_risk" and d.risk_level <= RiskLevel.LOW
            ):
                spans.append((d.start, d.end, f"[{label_to_hangul(d.label)}]"))
            else:
                issues.append(MessageIssue(index, d.label, item.action.value, d.risk_level.name))
        if financial_fields:
            spans.extend((d.start, d.end, f"[{label_to_hangul(d.label)}]") for d in _financial_spans(source))
        parts: list[str] = []
        cursor = 0
        for start, end, replacement in sorted(spans):
            if start >= cursor:
                parts.extend((source[cursor:start], replacement))
                masked += 1
            cursor = max(cursor, end)
        message["content"] = "".join(parts) + source[cursor:]
    check = ForwardCheck(len(batch), masked, tuple(issues))
    return check, batch if check.ready else []


def check_messages(
    messages: Sequence[Mapping[str, str]], *, financial_fields: bool = False,
    on_unresolved: UnresolvedPolicy = "review",
) -> ForwardCheck:
    """Report unresolved candidates by message without returning any input text."""
    return _prepare(messages, financial_fields, on_unresolved)[0]


def prepare_messages(
    messages: Sequence[Mapping[str, str]], *, financial_fields: bool = False,
    on_unresolved: UnresolvedPolicy = "review",
) -> list[dict[str, str]]:
    """Prepare a fresh plain-text batch. Undetected text still passes through.

    By default, withhold the entire batch on unresolved detections. The opt-in
    policies redact extra candidates rather than forwarding their raw values.
    """
    check, batch = _prepare(messages, financial_fields, on_unresolved)
    if not check.ready:
        raise ForwardReviewRequired(check)
    return batch


def forward_messages(
    messages: Sequence[Mapping[str, str]],
    send: Callable[[list[dict[str, str]]], _T],
    *,
    financial_fields: bool = False,
    on_unresolved: UnresolvedPolicy = "review",
) -> _T:
    """Call send once, only after the entire text batch has passed preparation."""
    return send(prepare_messages(
        messages, financial_fields=financial_fields, on_unresolved=on_unresolved,
    ))
