"""PDF Text-Layer Preflight Core (R01).

Standalone, deterministic, read-only PDF text-layer preflight module for
DATA ANALYST Stage 3 / Luong B. Performs no OCR, no LLM API calls, no
financial data writes, and never produces VERIFIED financial status.
"""

from .config import PreflightLimits
from .extractor import preflight_pdf
from .models import Classification, PagePreflightResult, PreflightReport, TextSpan
from .runner import run_preflight_isolated

__all__ = [
    "Classification",
    "PagePreflightResult",
    "PreflightLimits",
    "PreflightReport",
    "TextSpan",
    "preflight_pdf",
    "run_preflight_isolated",
]

__version__ = "0.1.0-r01"
