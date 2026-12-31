"""Resource limits and classification thresholds for PDF Text-Layer Preflight."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class PreflightLimits:
    """Explicit fail-closed resource and quality budgets for PDF preflight."""

    # File & structural bounds (aligned with Luong B app.py / page_ocr.py)
    max_file_bytes: int = 45_000_000
    max_pages: int = 300

    # Parser decompression & xref bounds (tighter than pypdf 75 MB defaults)
    max_decompressed_stream_bytes: int = 10_000_000
    root_object_recovery_limit: int = 1_000
    xref_maximum_entries: int = 200_000
    max_xobject_recursion_depth: int = 10

    # Extraction output & time bounds
    max_chars_per_page: int = 200_000
    max_total_chars: int = 5_000_000
    max_spans_per_page: int = 50_000
    max_wall_seconds: float = 30.0
    include_coordinates: bool = True

    # Deterministic text-quality classification thresholds (never guesses content)
    min_meaningful_chars_per_page: int = 20
    max_garbled_ratio_clean: float = 0.05
    garbled_ratio_threshold: float = 0.15
    min_alnum_ratio_clean: float = 0.35
    mojibake_signal_review_threshold: int = 2
    mojibake_signal_garbled_threshold: int = 5

    def __post_init__(self) -> None:
        if self.max_file_bytes < 1:
            raise ValueError("max_file_bytes must be >= 1")
        if self.max_pages < 1:
            raise ValueError("max_pages must be >= 1")
        if self.max_decompressed_stream_bytes < 1024:
            raise ValueError("max_decompressed_stream_bytes must be >= 1024")
        if self.max_chars_per_page < 1 or self.max_total_chars < 1:
            raise ValueError("char limits must be >= 1")
        if self.max_spans_per_page < 0:
            raise ValueError("max_spans_per_page must be >= 0")
        if self.max_wall_seconds <= 0:
            raise ValueError("max_wall_seconds must be > 0")
        if not (0.0 <= self.max_garbled_ratio_clean <= self.garbled_ratio_threshold <= 1.0):
            raise ValueError("invalid garbled ratio thresholds")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
