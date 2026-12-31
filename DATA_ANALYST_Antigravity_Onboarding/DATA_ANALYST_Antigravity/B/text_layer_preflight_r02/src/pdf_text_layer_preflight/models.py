"""Data models and deterministic JSON schema for PDF Text-Layer Preflight."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


SCHEMA_VERSION = "pdf-text-layer-preflight-v1"


class Classification(StrEnum):
    """Canonical page and document text-layer preflight classifications."""

    TEXT_CLEAN = "TEXT_CLEAN"
    TEXT_GARBLED = "TEXT_GARBLED"
    IMAGE_SCAN = "IMAGE_SCAN"
    MIXED = "MIXED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


@dataclass(frozen=True)
class TextSpan:
    """Raw text fragment with user-space coordinates from parser matrices."""

    text: str
    x: float
    y: float
    tm: list[float]
    cm: list[float]
    font_name: str | None = None
    font_size: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PagePreflightResult:
    """Preflight output for a single PDF page (no guessing, no OCR)."""

    page_index: int
    page_number: int
    classification: Classification
    reasons: list[str]
    page_rect_pt: list[float] | None
    rotation: int | None
    raw_text: str
    char_count: int
    non_whitespace_char_count: int
    image_xobject_count: int
    inline_image_detected: bool
    text_quality_metrics: dict[str, Any]
    spans: list[dict[str, Any]] = field(default_factory=list)
    spans_truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["classification"] = str(self.classification.value)
        return d


@dataclass(frozen=True)
class PreflightReport:
    """Complete deterministic PDF Text-Layer Preflight report."""

    schema_version: str
    parser: dict[str, str]
    file_info: dict[str, Any]
    classification: Classification
    status: str  # "OK" | "REJECTED" | "PARTIAL"
    verification_status: str  # Always "NOT_PERFORMED"
    reasons: list[str]
    limits_applied: dict[str, Any]
    page_summary: dict[str, int]
    pages: list[PagePreflightResult]
    telemetry: dict[str, Any]
    errors: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "parser": dict(self.parser),
            "file_info": dict(self.file_info),
            "classification": str(self.classification.value),
            "status": self.status,
            "verification_status": self.verification_status,
            "reasons": list(self.reasons),
            "limits_applied": dict(self.limits_applied),
            "page_summary": dict(self.page_summary),
            "pages": [p.to_dict() for p in self.pages],
            "telemetry": dict(self.telemetry),
            "errors": list(self.errors),
        }
