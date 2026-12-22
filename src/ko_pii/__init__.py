"""ko-pii — rule-based PII detection for Korean public-sector documents.

Public API
----------
- ``Anonymizer`` / ``ProcessingMode`` / ``Action`` — high-level orchestration.
- ``ReversibleVault`` — reversible pseudonymization storage.
- ``detect_all`` — run every detector at once.
- ``DetectionResult`` / ``RiskLevel`` — core data types.
- ``tokenize`` / ``redact`` / ``hashed`` — substitution primitives.
"""
from collections.abc import Iterable

from ko_pii.analytics import (
    AttributeClass, CombinedRiskReport,
    classify_attribute, score_combined_risk,
    KAnonymityReport, k_anonymity, evaluate_dataset,
)
from ko_pii.integrations import (
    SecondaryDetector,
    CallableDetector,
    RegexDetector,
    LiteralDetector,
    MockSecondaryDetector,
    MergeMode,
    merge_detections,
    get_privacy_filter_adapter,
)
from ko_pii.anonymizer import Anonymizer, AnonymizationResult, DetectionRecord
from ko_pii.core.modes import Action, ProcessingMode
from ko_pii.core.types import DetectionResult, RiskLevel
from ko_pii.detect import detect_all
from ko_pii.modes.fpe import fpe
from ko_pii.modes.hashed import hashed
from ko_pii.modes.partial import partial, mask_value
from ko_pii.modes.redact import redact
from ko_pii.modes.tokenize import tokenize
from ko_pii.streaming import (
    PreForwardAnonymizer,
    StreamBufferClosed,
    StreamBufferLimitExceeded,
    StreamBufferStatus,
)
from ko_pii.vault.reversible import AuditFailurePolicy, ReversibleVault, VaultEntry
from ko_pii.structured import StructuredLimits, StructuredResult, anonymize_json, anonymize_jsonl, loads_json
from ko_pii.field_rules import EACH, FieldRule
from ko_pii.profile import PolicyProfile

__version__ = "1.32.0"  # pyproject.toml 과 동기화 (tests/unit/test_version.py 가드)


def mask(text: str, *, include: Iterable[str] | None = None) -> str:
    """Redact STRICT blocks only. REVIEW, ALLOW and undetected text remain."""
    return Anonymizer(mode=ProcessingMode.STRICT, strategy="redact", include=include).process(text).text


def contains(text: str, *, include: Iterable[str] | None = None) -> bool:
    """Whether any candidate was detected, regardless of its processing action."""
    return bool(detect_all(text, include=include))


__all__ = [
    "mask",
    "contains",
    "Anonymizer",
    "PolicyProfile",
    "anonymize_json",
    "anonymize_jsonl",
    "loads_json",
    "StructuredLimits",
    "StructuredResult",
    "EACH",
    "FieldRule",
    "AnonymizationResult",
    "DetectionRecord",
    "Action",
    "ProcessingMode",
    "DetectionResult",
    "RiskLevel",
    "detect_all",
    "tokenize",
    "redact",
    "hashed",
    "partial",
    "mask_value",
    "fpe",
    "ReversibleVault",
    "VaultEntry",
    "AuditFailurePolicy",
    "PreForwardAnonymizer",
    "StreamBufferClosed",
    "StreamBufferLimitExceeded",
    "StreamBufferStatus",
    # analytics
    "AttributeClass",
    "CombinedRiskReport",
    "classify_attribute",
    "score_combined_risk",
    "KAnonymityReport",
    "k_anonymity",
    "evaluate_dataset",
    # integrations
    "SecondaryDetector",
    "CallableDetector",
    "RegexDetector",
    "LiteralDetector",
    "MockSecondaryDetector",
    "MergeMode",
    "merge_detections",
    "get_privacy_filter_adapter",
    "__version__",
]
