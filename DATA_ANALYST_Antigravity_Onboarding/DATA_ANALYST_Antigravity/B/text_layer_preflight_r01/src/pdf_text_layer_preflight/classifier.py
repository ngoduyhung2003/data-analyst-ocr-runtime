"""Deterministic text-layer quality metrics and page/document classification.

Never guesses missing text, never repairs garbled characters, never runs OCR
or LLM calls. Ambiguous evidence fails conservatively to NEEDS_REVIEW.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from .config import PreflightLimits
from .models import Classification, PagePreflightResult

_CID_TOKEN_RE = re.compile(r"\(cid:\d+\)")

# Common UTF-8-decoded-as-Latin-1 / CP1252 mojibake markers seen in corrupted
# Vietnamese and UTF-8 PDF text layers (detected as signals, never repaired).
_MOJIBAKE_RE = re.compile(
    r"(?:Ã[\x80-\xbf]|Â[\x80-\xbf]|Ä[\x80-\xbf]|Æ[\x80-\xbf]|áº[\x80-\xbf]|á»[\x80-\xbf]|â€[\x80-\xbf])"
)

# Valid Vietnamese precomposed vowels/consonants (Latin-1 Supplement subset + Latin Extended-A/Additional)
_VIETNAMESE_CHARS = frozenset(
    "ÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚÝàáâãèéêìíòóôõùúý"
    "ĂăĐđĨĩŨũƠơƯư"
    "ẠạẢảẤấẦầẨẩẪẫẬậẮắẰằẲẳẴẵẶặ"
    "ẸẹẺẻẼẽẾếỀềỂểỄễỆệ"
    "ỈỉỊịỌọỎỏỐốỒồỔổỖỗỘộỚớỜờỞởỠỡỢợ"
    "ỤụỦủỨứỪừỬửỮữỰựỲỳỴỵỶỷỸỹ"
)

_ALLOWED_CONTROL = frozenset("\t\n\r\f")


def compute_text_quality_metrics(raw_text: str, span_count: int = 0) -> dict[str, Any]:
    """Compute transparent, deterministic Unicode & reliability metrics on raw_text."""
    total_chars = len(raw_text)
    non_ws = 0
    alnum = 0
    valid_combining = 0
    orphan_combining = 0
    replacement = 0
    pua = 0
    control = 0
    vietnamese_diacritics = 0
    consecutive_combining = 0
    prev_is_base_letter = False

    for ch in raw_text:
        if ch.isspace():
            consecutive_combining = 0
            prev_is_base_letter = False
            continue
        non_ws += 1
        cp = ord(ch)
        cat = unicodedata.category(ch)

        if ch == "\ufffd":
            replacement += 1
            consecutive_combining = 0
            prev_is_base_letter = False
            continue
        if cat in ("Cc", "Cs") and ch not in _ALLOWED_CONTROL:
            control += 1
            consecutive_combining = 0
            prev_is_base_letter = False
            continue
        if cat == "Co" or (0xE000 <= cp <= 0xF8FF):
            pua += 1
            consecutive_combining = 0
            prev_is_base_letter = False
            continue
        if cat == "Mn":
            consecutive_combining += 1
            if prev_is_base_letter and consecutive_combining <= 2:
                valid_combining += 1
            else:
                orphan_combining += 1
            continue

        consecutive_combining = 0
        if ch.isalnum():
            alnum += 1
            prev_is_base_letter = ch.isalpha()
            if ch in _VIETNAMESE_CHARS:
                vietnamese_diacritics += 1
        else:
            prev_is_base_letter = False

    cid_matches = _CID_TOKEN_RE.findall(raw_text)
    cid_pattern_count = len(cid_matches)
    cid_char_count = sum(len(m) for m in cid_matches)

    mojibake_matches = _MOJIBAKE_RE.findall(raw_text)
    mojibake_signal_count = len(mojibake_matches)
    mojibake_char_count = sum(len(m) for m in mojibake_matches)

    garbled_numerator = (
        replacement
        + control
        + pua
        + orphan_combining
        + cid_char_count
        + mojibake_char_count
    )
    garbled_ratio = round(min(1.0, garbled_numerator / non_ws), 6) if non_ws > 0 else 0.0
    alnum_ratio = round((alnum + valid_combining) / non_ws, 6) if non_ws > 0 else 0.0

    return {
        "total_chars": total_chars,
        "non_whitespace_chars": non_ws,
        "alnum_chars": alnum,
        "valid_combining_chars": valid_combining,
        "vietnamese_diacritic_chars": vietnamese_diacritics,
        "replacement_char_count": replacement,
        "pua_char_count": pua,
        "control_char_count": control,
        "orphan_combining_count": orphan_combining,
        "cid_pattern_count": cid_pattern_count,
        "mojibake_signal_count": mojibake_signal_count,
        "alnum_ratio": alnum_ratio,
        "garbled_ratio": garbled_ratio,
        "span_count": span_count,
    }


def classify_page(
    *,
    raw_text: str,
    image_xobject_count: int,
    inline_image_detected: bool,
    limits: PreflightLimits,
    span_count: int = 0,
    parse_error: str | None = None,
) -> tuple[Classification, list[str], dict[str, Any]]:
    """Classify a single page conservatively based on text quality and image presence."""
    metrics = compute_text_quality_metrics(raw_text, span_count=span_count)
    reasons: list[str] = []

    if parse_error is not None:
        reasons.append(f"PAGE_PARSE_ERROR:{parse_error}")
        return Classification.NEEDS_REVIEW, reasons, metrics

    non_ws = metrics["non_whitespace_chars"]
    has_images = image_xobject_count > 0 or inline_image_detected
    garbled_ratio = metrics["garbled_ratio"]
    alnum_ratio = metrics["alnum_ratio"]
    mojibake_signals = metrics["mojibake_signal_count"]

    if image_xobject_count > 0:
        reasons.append("IMAGE_XOBJECT_PRESENT")
    if inline_image_detected:
        reasons.append("INLINE_IMAGE_PRESENT")

    if non_ws == 0:
        if has_images:
            reasons.append("NO_TEXT_LAYER_IMAGE_ONLY")
            return Classification.IMAGE_SCAN, reasons, metrics
        reasons.append("EMPTY_PAGE_NO_TEXT_NO_IMAGE")
        return Classification.NEEDS_REVIEW, reasons, metrics

    # Assess text reliability whenever any non-whitespace text is present
    is_garbled = False
    is_uncertain = False

    if garbled_ratio >= limits.garbled_ratio_threshold:
        is_garbled = True
        reasons.append("GARBLED_RATIO_EXCEEDS_THRESHOLD")
    elif garbled_ratio > limits.max_garbled_ratio_clean:
        is_uncertain = True
        reasons.append("GARBLED_RATIO_BORDERLINE")

    if metrics["replacement_char_count"] > 0:
        reasons.append("UNICODE_REPLACEMENT_CHAR_PRESENT")
    if metrics["pua_char_count"] > 0:
        reasons.append("PRIVATE_USE_AREA_GLYPHS_PRESENT")
    if metrics["control_char_count"] > 0:
        reasons.append("CONTROL_CHARS_PRESENT")
    if metrics["cid_pattern_count"] > 0:
        reasons.append("UNMAPPED_CID_TOKENS_PRESENT")
    if metrics["orphan_combining_count"] > 0:
        reasons.append("ORPHAN_COMBINING_MARKS_PRESENT")

    if mojibake_signals >= limits.mojibake_signal_garbled_threshold:
        is_garbled = True
        reasons.append("MOJIBAKE_PATTERN_GARBLED")
    elif mojibake_signals >= limits.mojibake_signal_review_threshold:
        is_uncertain = True
        reasons.append("MOJIBAKE_PATTERN_SUSPECTED")

    if non_ws >= 10 and alnum_ratio < limits.min_alnum_ratio_clean:
        is_garbled = True
        reasons.append("LOW_ALNUM_RATIO_UNRELIABLE_TEXT")

    # Combine reliability with sparsity and image presence
    if is_garbled:
        return Classification.TEXT_GARBLED, reasons, metrics

    if is_uncertain:
        reasons.append("TEXT_QUALITY_UNCERTAIN")
        return Classification.NEEDS_REVIEW, reasons, metrics

    if non_ws < limits.min_meaningful_chars_per_page:
        if has_images:
            reasons.append("SPARSE_TEXT_WITH_IMAGE")
            return Classification.MIXED, reasons, metrics
        reasons.append("SPARSE_TEXT_BELOW_THRESHOLD")
        return Classification.NEEDS_REVIEW, reasons, metrics

    if has_images:
        reasons.append("CLEAN_TEXT_WITH_IMAGE")
        return Classification.MIXED, reasons, metrics

    reasons.append("CLEAN_TEXT_LAYER_NO_IMAGES")
    return Classification.TEXT_CLEAN, reasons, metrics


def classify_document(pages: list[PagePreflightResult]) -> tuple[Classification, list[str], dict[str, int]]:
    """Aggregate per-page classifications conservatively into a document classification."""
    summary: dict[str, int] = {c.value: 0 for c in Classification}
    for p in pages:
        summary[p.classification.value] += 1

    if not pages:
        return Classification.NEEDS_REVIEW, ["ZERO_PAGES"], summary

    present = {p.classification for p in pages}
    reasons: list[str] = []

    if Classification.NEEDS_REVIEW in present:
        reasons.append("CONTAINS_NEEDS_REVIEW_PAGES")
        return Classification.NEEDS_REVIEW, reasons, summary

    if present == {Classification.TEXT_CLEAN}:
        reasons.append("ALL_PAGES_TEXT_CLEAN")
        return Classification.TEXT_CLEAN, reasons, summary

    if present == {Classification.IMAGE_SCAN}:
        reasons.append("ALL_PAGES_IMAGE_SCAN")
        return Classification.IMAGE_SCAN, reasons, summary

    if present == {Classification.TEXT_GARBLED}:
        reasons.append("ALL_PAGES_TEXT_GARBLED")
        return Classification.TEXT_GARBLED, reasons, summary

    if present == {Classification.MIXED}:
        reasons.append("ALL_PAGES_MIXED")
        return Classification.MIXED, reasons, summary

    if Classification.TEXT_GARBLED in present and Classification.TEXT_CLEAN in present:
        reasons.append("MIXED_CLEAN_AND_GARBLED_PAGES_REQUIRES_REVIEW")
        return Classification.NEEDS_REVIEW, reasons, summary

    if Classification.TEXT_GARBLED in present and Classification.IMAGE_SCAN in present:
        reasons.append("MIXED_GARBLED_AND_SCAN_PAGES_REQUIRES_REVIEW")
        return Classification.NEEDS_REVIEW, reasons, summary

    if present <= {Classification.TEXT_CLEAN, Classification.IMAGE_SCAN, Classification.MIXED}:
        reasons.append("HETEROGENEOUS_TEXT_AND_IMAGE_PAGES")
        return Classification.MIXED, reasons, summary

    reasons.append("UNRESOLVED_MIXED_DOCUMENT_STATE")
    return Classification.NEEDS_REVIEW, reasons, summary
