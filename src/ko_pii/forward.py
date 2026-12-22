"""Local, text-only redaction before a caller-owned model request."""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import TypeVar

from ko_pii.anonymizer import Anonymizer
from ko_pii.core.modes import Action, ProcessingMode
from ko_pii.core.types import DetectionResult, RiskLevel
from ko_pii.core.unicode_norm import normalize_unicode, remap_to_source
from ko_pii.modes._apply import apply_substitutions

_T = TypeVar("_T")
_ROLES = frozenset({"system", "developer", "user", "assistant"})
_FIELDS = {
    "CVC": (r"CV[CV]2?", r"[0-9]{3,4}"),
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
    """Replace only explicitly labelled CVC/CVV, card expiry, I-PIN and CI values.

    This is a separate opt-in redactor, not a general PII scan or a validator.
    """
    if not isinstance(text, str):
        raise TypeError("financial field input must be a string")
    return apply_substitutions(text, _financial_spans(text), lambda d: f"[{d.label}]")


def prepare_messages(
    messages: Sequence[Mapping[str, str]], *, financial_fields: bool = False,
) -> list[dict[str, str]]:
    """Prepare a fresh plain-text batch; reject ambiguous or unsupported inputs.

    No tools, media, attachments, extra metadata, cross-message detection or
    streaming. Undetected text still passes through. No network or Vault writes.
    """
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

    scanner = Anonymizer(mode=ProcessingMode.STRICT, strategy="redact")
    for message in batch:
        source = message["content"]
        result = scanner.process(source)
        if any(item.action != Action.BLOCK for item in result.detections):
            raise ValueError("message contains unresolved detections; manual review required")
        if not financial_fields:
            message["content"] = result.text
            continue
        # Scan the same source twice. A first replacement can hide the anchor
        # of another field, and a shorter overlapping match can leave a suffix.
        spans = [(s.start, s.end, result.text[s.output_start:s.output_end])
                 for s in result.substitutions]
        spans.extend((d.start, d.end, f"[{d.label}]") for d in _financial_spans(source))
        parts: list[str] = []
        cursor = 0
        for start, end, replacement in sorted(spans):
            if start >= cursor:
                parts.extend((source[cursor:start], replacement))
            cursor = max(cursor, end)
        message["content"] = "".join(parts) + source[cursor:]
    return batch


def forward_messages(
    messages: Sequence[Mapping[str, str]],
    send: Callable[[list[dict[str, str]]], _T],
    *,
    financial_fields: bool = False,
) -> _T:
    """Call send once, only after the entire text batch has passed preparation."""
    return send(prepare_messages(messages, financial_fields=financial_fields))
