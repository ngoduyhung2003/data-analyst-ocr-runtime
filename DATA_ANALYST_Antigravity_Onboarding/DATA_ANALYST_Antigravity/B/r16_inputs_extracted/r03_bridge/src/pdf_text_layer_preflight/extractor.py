"""Core PDF text-layer preflight extractor using pypdf (pure Python, zero extras).

Enforces pre-parse SHA-256/magic/size/EOF validation, tightened pypdf filter
decompression caps, page/char/span/time budgets, cycle-safe XObject image
metadata inspection (zero pixel decoding), and coordinate-preserving text
extraction. Never invokes OCR, LLMs, or financial writers.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import sys
import time
import tracemalloc
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pypdf
import pypdf.errors as pypdf_errors
from pypdf import PdfReader
from pypdf.generic import DictionaryObject, IndirectObject

from .classifier import classify_document, classify_page
from .config import PreflightLimits
from .models import (
    SCHEMA_VERSION,
    Classification,
    PagePreflightResult,
    PreflightReport,
    TextSpan,
)
from .structure import StructuralInspection, inspect_pdf_structure


class _PreflightLimitExceeded(Exception):
    """Internal exception raised when a preflight resource limit is tripped."""

    def __init__(self, reason_code: str, detail: str) -> None:
        super().__init__(detail)
        self.reason_code = reason_code
        self.detail = detail


def _get_process_rss_bytes() -> int | None:
    """Return current process RSS (Windows) or VmHWM (Linux) using stdlib only."""
    if sys.platform == "win32":
        try:
            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            kernel32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi.GetProcessMemoryInfo.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_ulong,
            ]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return int(counters.PeakWorkingSetSize)
        except Exception:
            return None
    elif sys.platform.startswith("linux"):
        try:
            with open("/proc/self/status", encoding="ascii", errors="ignore") as f:
                for line in f:
                    if line.startswith("VmHWM:"):
                        return int(line.split()[1]) * 1024
        except OSError:
            return None
    return None


@contextlib.contextmanager
def _scoped_pypdf_filter_limits(limits: PreflightLimits) -> Iterator[None]:
    """Apply thread/context-safe pypdf 7.x Configuration limits for this parse."""
    cap = limits.max_decompressed_stream_bytes
    work_cap = min(cap * 4, 100_000_000)
    with pypdf.apply_configuration(
        disable_legacy_handling=True,
        zlib_maximum_output_length=cap,
        lzw_maximum_output_length=cap,
        run_length_maximum_output_length=cap,
        ascii85_maximum_output_length=cap,
        brotli_maximum_output_length=cap,
        jbig2_maximum_output_length=cap,
        array_based_stream_maximum_output_length=cap,
        maximum_declared_stream_length=cap,
        image_maximum_buffer_size=cap,
        stream_decoding_work_maximum_length=work_cap,
        embedded_files_maximum_count=0,
        embedded_files_maximum_output_length=0,
        xfa_decoding_work_maximum_length=0,
        page_tree_maximum_depth=64,
        page_tree_maximum_entries=max(limits.max_pages * 4, 2000),
        xform_maximum_invocations_per_extraction=2000,
    ):
        yield


def _resolve_dict(obj: Any) -> DictionaryObject | None:
    """Safely dereference an IndirectObject to a DictionaryObject without decoding streams."""
    if isinstance(obj, IndirectObject):
        try:
            obj = obj.get_object()
        except Exception:
            return None
    return obj if isinstance(obj, DictionaryObject) else None


def _count_image_xobjects(
    resources_obj: Any,
    *,
    max_depth: int,
    _depth: int = 0,
    _visited: set[tuple[int, int]] | None = None,
) -> int:
    """Count /XObject entries with /Subtype /Image without decoding pixel streams."""
    if _depth > max_depth:
        return 0
    if _visited is None:
        _visited = set()

    resources = _resolve_dict(resources_obj)
    if resources is None:
        return 0

    xobjs_raw = resources.get("/XObject")
    xobjs = _resolve_dict(xobjs_raw)
    if xobjs is None:
        return 0

    count = 0
    for key in xobjs:
        raw_val = xobjs.raw_get(key) if hasattr(xobjs, "raw_get") else xobjs.get(key)
        if isinstance(raw_val, IndirectObject):
            ref_id = (raw_val.idnum, raw_val.generation)
            if ref_id in _visited:
                continue
            _visited.add(ref_id)
        xobj = _resolve_dict(raw_val)
        if xobj is None:
            continue
        subtype = str(xobj.get("/Subtype", ""))
        if subtype == "/Image":
            count += 1
        elif subtype == "/Form":
            sub_res = xobj.get("/Resources")
            if sub_res is not None:
                count += _count_image_xobjects(
                    sub_res,
                    max_depth=max_depth,
                    _depth=_depth + 1,
                    _visited=_visited,
                )
    return count


def _extract_encryption_info(reader: PdfReader) -> dict[str, Any] | None:
    """Return non-sensitive encryption dictionary metadata if present."""
    if not reader.is_encrypted:
        return None
    info: dict[str, Any] = {"is_encrypted": True}
    try:
        enc = _resolve_dict(reader.trailer.get("/Encrypt"))
        if enc is not None:
            for field_name in ("/Filter", "/V", "/R", "/Length", "/P"):
                if field_name in enc:
                    info[field_name.lstrip("/").lower()] = str(enc[field_name])
    except Exception:
        pass
    return info


def _matrix_to_floats(mat: Any) -> list[float]:
    if isinstance(mat, (list, tuple)) and len(mat) == 6:
        return [round(float(v), 4) for v in mat]
    return [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]


def _extract_font_name(font_dict: Any) -> str | None:
    if isinstance(font_dict, dict):
        base = font_dict.get("/BaseFont") or font_dict.get("/Name")
        if base is not None:
            return str(base)
    return None


def _build_rejected_report(
    *,
    inspection: StructuralInspection,
    limits: PreflightLimits,
    reasons: list[str],
    errors: list[dict[str, str]],
    start_monotonic: float,
    peak_tracemalloc: int,
    is_encrypted: bool | None = None,
    encryption_info: dict[str, Any] | None = None,
    page_count: int | None = None,
    pages: list[PagePreflightResult] | None = None,
    status: str = "REJECTED",
    executed_in_subprocess: bool = False,
) -> PreflightReport:
    page_list = pages or []
    summary = {c.value: 0 for c in Classification}
    for p in page_list:
        summary[p.classification.value] += 1

    return PreflightReport(
        schema_version=SCHEMA_VERSION,
        parser={"name": "pypdf", "version": pypdf.__version__},
        file_info=inspection.to_file_info(
            is_encrypted=is_encrypted,
            encryption_info=encryption_info,
            page_count=page_count,
        ),
        classification=Classification.NEEDS_REVIEW,
        status=status,
        verification_status="NOT_PERFORMED",
        reasons=reasons,
        limits_applied=limits.to_dict(),
        page_summary=summary,
        pages=page_list,
        telemetry={
            "elapsed_seconds": round(time.monotonic() - start_monotonic, 6),
            "peak_tracemalloc_bytes": peak_tracemalloc,
            "process_rss_bytes": _get_process_rss_bytes(),
            "executed_in_subprocess": executed_in_subprocess,
        },
        errors=errors,
    )


def preflight_pdf(
    pdf_path: str | os.PathLike[str],
    limits: PreflightLimits | None = None,
    *,
    _executed_in_subprocess: bool = False,
) -> PreflightReport:
    """Execute deterministic, bounded PDF text-layer preflight on a local PDF file."""
    cfg = limits or PreflightLimits()
    start = time.monotonic()
    deadline = start + cfg.max_wall_seconds

    was_tracing = tracemalloc.is_tracing()
    if not was_tracing:
        tracemalloc.start()
    else:
        tracemalloc.reset_peak()

    def _peak_mem() -> int:
        _, peak = tracemalloc.get_traced_memory()
        if not was_tracing and tracemalloc.is_tracing():
            tracemalloc.stop()
        return int(peak)

    inspection = inspect_pdf_structure(pdf_path, cfg)
    if inspection.rejection_reasons:
        return _build_rejected_report(
            inspection=inspection,
            limits=cfg,
            reasons=list(inspection.rejection_reasons),
            errors=[
                {
                    "stage": "structure_preflight",
                    "code": code,
                    "message": f"Failed pre-parse structural check: {code}",
                }
                for code in inspection.rejection_reasons
            ],
            start_monotonic=start,
            peak_tracemalloc=_peak_mem(),
            executed_in_subprocess=_executed_in_subprocess,
        )

    errors: list[dict[str, str]] = []
    pages_out: list[PagePreflightResult] = []

    try:
        with _scoped_pypdf_filter_limits(cfg):
            with warnings.catch_warnings(record=True) as caught_warnings:
                warnings.simplefilter("always")
                with Path(pdf_path).open("rb") as fh:
                    reader = PdfReader(
                        fh,
                        strict=False,
                        root_object_recovery_limit=cfg.root_object_recovery_limit,
                        xref_stream_maximum_entries=cfg.xref_maximum_entries,
                        xref_rebuild_maximum_entries=cfg.xref_maximum_entries,
                    )

                    if reader.is_encrypted:
                        enc_info = _extract_encryption_info(reader)
                        return _build_rejected_report(
                            inspection=inspection,
                            limits=cfg,
                            reasons=["ENCRYPTED_PDF"],
                            errors=[
                                {
                                    "stage": "encryption_check",
                                    "code": "ENCRYPTED_PDF",
                                    "message": "PDF is encrypted; preflight does not decrypt or pull cryptography extras.",
                                }
                            ],
                            start_monotonic=start,
                            peak_tracemalloc=_peak_mem(),
                            is_encrypted=True,
                            encryption_info=enc_info,
                            page_count=None,
                            executed_in_subprocess=_executed_in_subprocess,
                        )

                    page_count = len(reader.pages)
                    if page_count == 0:
                        return _build_rejected_report(
                            inspection=inspection,
                            limits=cfg,
                            reasons=["ZERO_PAGES"],
                            errors=[
                                {
                                    "stage": "page_count_check",
                                    "code": "ZERO_PAGES",
                                    "message": "PDF declares zero pages.",
                                }
                            ],
                            start_monotonic=start,
                            peak_tracemalloc=_peak_mem(),
                            is_encrypted=False,
                            page_count=0,
                            executed_in_subprocess=_executed_in_subprocess,
                        )

                    if page_count > cfg.max_pages:
                        return _build_rejected_report(
                            inspection=inspection,
                            limits=cfg,
                            reasons=["PAGE_COUNT_LIMIT_EXCEEDED"],
                            errors=[
                                {
                                    "stage": "page_count_check",
                                    "code": "PAGE_COUNT_LIMIT_EXCEEDED",
                                    "message": f"Page count {page_count} exceeds max_pages={cfg.max_pages}.",
                                }
                            ],
                            start_monotonic=start,
                            peak_tracemalloc=_peak_mem(),
                            is_encrypted=False,
                            page_count=page_count,
                            executed_in_subprocess=_executed_in_subprocess,
                        )

                    total_chars_accum = 0

                    for idx in range(page_count):
                        if time.monotonic() > deadline:
                            raise _PreflightLimitExceeded(
                                "TIMEOUT_EXCEEDED",
                                f"Wall-clock budget {cfg.max_wall_seconds}s exceeded before page {idx + 1}.",
                            )

                        page = reader.pages[idx]
                        try:
                            mb = page.mediabox
                            page_rect = [
                                round(float(mb.left), 2),
                                round(float(mb.bottom), 2),
                                round(float(mb.right), 2),
                                round(float(mb.top), 2),
                            ]
                        except Exception:
                            page_rect = None

                        try:
                            rotation = int(page.rotation)
                        except Exception:
                            rotation = None

                        image_xobj_count = _count_image_xobjects(
                            page.get("/Resources"),
                            max_depth=cfg.max_xobject_recursion_depth,
                        )

                        inline_image_detected = False
                        spans_collected: list[dict[str, Any]] = []
                        spans_truncated = False
                        page_chars_seen = 0

                        def _visitor_op(op: Any, args: Any, cm: Any, tm: Any) -> None:
                            nonlocal inline_image_detected
                            if time.monotonic() > deadline:
                                raise _PreflightLimitExceeded(
                                    "TIMEOUT_EXCEEDED",
                                    f"Wall-clock budget {cfg.max_wall_seconds}s exceeded during page {idx + 1}.",
                                )
                            if op == b"BI":
                                inline_image_detected = True

                        def _visitor_text(
                            text: str, cm: Any, tm: Any, font_dict: Any, font_size: Any
                        ) -> None:
                            nonlocal spans_truncated, page_chars_seen
                            if time.monotonic() > deadline:
                                raise _PreflightLimitExceeded(
                                    "TIMEOUT_EXCEEDED",
                                    f"Wall-clock budget {cfg.max_wall_seconds}s exceeded during text extraction on page {idx + 1}.",
                                )
                            if not text:
                                return
                            page_chars_seen += len(text)
                            if page_chars_seen > cfg.max_chars_per_page:
                                raise _PreflightLimitExceeded(
                                    "PAGE_CHAR_LIMIT_EXCEEDED",
                                    f"Page {idx + 1} exceeded max_chars_per_page={cfg.max_chars_per_page}.",
                                )
                            if total_chars_accum + page_chars_seen > cfg.max_total_chars:
                                raise _PreflightLimitExceeded(
                                    "TOTAL_CHAR_LIMIT_EXCEEDED",
                                    f"Document exceeded max_total_chars={cfg.max_total_chars}.",
                                )
                            if cfg.include_coordinates and text.strip():
                                if len(spans_collected) < cfg.max_spans_per_page:
                                    cm_f = _matrix_to_floats(cm)
                                    tm_f = _matrix_to_floats(tm)
                                    eff_x = round(cm_f[0] * tm_f[4] + cm_f[2] * tm_f[5] + cm_f[4], 2)
                                    eff_y = round(cm_f[1] * tm_f[4] + cm_f[3] * tm_f[5] + cm_f[5], 2)
                                    fs = round(float(font_size), 2) if font_size is not None else None
                                    span = TextSpan(
                                        text=text,
                                        x=eff_x,
                                        y=eff_y,
                                        tm=tm_f,
                                        cm=cm_f,
                                        font_name=_extract_font_name(font_dict),
                                        font_size=fs,
                                    )
                                    spans_collected.append(span.to_dict())
                                else:
                                    spans_truncated = True

                        parse_error_code: str | None = None
                        raw_text = ""
                        try:
                            raw_text = page.extract_text(
                                visitor_text=_visitor_text,
                                visitor_operand_before=_visitor_op,
                            ) or ""
                        except _PreflightLimitExceeded:
                            raise
                        except pypdf_errors.LimitReachedError as exc:
                            raise _PreflightLimitExceeded(
                                "DECOMPRESSION_OR_PARSER_LIMIT_EXCEEDED",
                                f"pypdf limit reached on page {idx + 1}: {exc}",
                            ) from exc
                        except pypdf_errors.FileNotDecryptedError as exc:
                            return _build_rejected_report(
                                inspection=inspection,
                                limits=cfg,
                                reasons=["ENCRYPTED_PDF"],
                                errors=[
                                    {
                                        "stage": "page_extract",
                                        "code": "ENCRYPTED_PDF",
                                        "message": str(exc),
                                    }
                                ],
                                start_monotonic=start,
                                peak_tracemalloc=_peak_mem(),
                                is_encrypted=True,
                                page_count=page_count,
                                executed_in_subprocess=_executed_in_subprocess,
                            )
                        except (
                            pypdf_errors.PyPdfError,
                            ValueError,
                            TypeError,
                            KeyError,
                            IndexError,
                            RecursionError,
                        ) as exc:
                            parse_error_code = type(exc).__name__
                            errors.append(
                                {
                                    "stage": f"page_{idx + 1}_extract",
                                    "code": parse_error_code,
                                    "message": str(exc)[:300],
                                }
                            )

                        if len(raw_text) > cfg.max_chars_per_page:
                            raise _PreflightLimitExceeded(
                                "PAGE_CHAR_LIMIT_EXCEEDED",
                                f"Extracted raw_text on page {idx + 1} exceeded max_chars_per_page={cfg.max_chars_per_page}.",
                            )
                        total_chars_accum += len(raw_text)
                        if total_chars_accum > cfg.max_total_chars:
                            raise _PreflightLimitExceeded(
                                "TOTAL_CHAR_LIMIT_EXCEEDED",
                                f"Total extracted characters exceeded max_total_chars={cfg.max_total_chars}.",
                            )

                        page_cls, page_reasons, metrics = classify_page(
                            raw_text=raw_text,
                            image_xobject_count=image_xobj_count,
                            inline_image_detected=inline_image_detected,
                            limits=cfg,
                            span_count=len(spans_collected),
                            parse_error=parse_error_code,
                        )

                        pages_out.append(
                            PagePreflightResult(
                                page_index=idx,
                                page_number=idx + 1,
                                classification=page_cls,
                                reasons=page_reasons,
                                page_rect_pt=page_rect,
                                rotation=rotation,
                                raw_text=raw_text,
                                char_count=metrics["total_chars"],
                                non_whitespace_char_count=metrics["non_whitespace_chars"],
                                image_xobject_count=image_xobj_count,
                                inline_image_detected=inline_image_detected,
                                text_quality_metrics=metrics,
                                spans=spans_collected if cfg.include_coordinates else [],
                                spans_truncated=spans_truncated,
                            )
                        )

                # Capture parser warnings without silently ignoring severe structural damage
                for w in caught_warnings:
                    msg = str(w.message)[:240]
                    if issubclass(w.category, pypdf_errors.PdfReadWarning):
                        errors.append(
                            {
                                "stage": "parser_warning",
                                "code": w.category.__name__,
                                "message": msg,
                            }
                        )

    except _PreflightLimitExceeded as exc:
        return _build_rejected_report(
            inspection=inspection,
            limits=cfg,
            reasons=[exc.reason_code],
            errors=errors
            + [{"stage": "resource_guard", "code": exc.reason_code, "message": exc.detail}],
            start_monotonic=start,
            peak_tracemalloc=_peak_mem(),
            is_encrypted=False,
            page_count=None,
            pages=pages_out,
            status="REJECTED",
            executed_in_subprocess=_executed_in_subprocess,
        )
    except pypdf_errors.LimitReachedError as exc:
        return _build_rejected_report(
            inspection=inspection,
            limits=cfg,
            reasons=["DECOMPRESSION_OR_PARSER_LIMIT_EXCEEDED"],
            errors=errors
            + [
                {
                    "stage": "parser_limit",
                    "code": "DECOMPRESSION_OR_PARSER_LIMIT_EXCEEDED",
                    "message": str(exc)[:300],
                }
            ],
            start_monotonic=start,
            peak_tracemalloc=_peak_mem(),
            is_encrypted=False,
            executed_in_subprocess=_executed_in_subprocess,
        )
    except (
        pypdf_errors.PyPdfError,
        ValueError,
        EOFError,
        OSError,
        RecursionError,
        MemoryError,
    ) as exc:
        code = "MEMORY_EXHAUSTION" if isinstance(exc, MemoryError) else "MALFORMED_OR_CORRUPT_PDF"
        return _build_rejected_report(
            inspection=inspection,
            limits=cfg,
            reasons=[code],
            errors=errors + [{"stage": "pdf_parse", "code": code, "message": str(exc)[:300]}],
            start_monotonic=start,
            peak_tracemalloc=_peak_mem(),
            is_encrypted=None,
            executed_in_subprocess=_executed_in_subprocess,
        )

    doc_cls, doc_reasons, page_summary = classify_document(pages_out)

    # If severe structural warnings occurred (e.g., broken xref rebuilt), surface conservatively
    if any(e["stage"] == "parser_warning" for e in errors):
        doc_reasons.append("PDF_PARSER_WARNINGS_RECORDED")

    return PreflightReport(
        schema_version=SCHEMA_VERSION,
        parser={"name": "pypdf", "version": pypdf.__version__},
        file_info=inspection.to_file_info(
            is_encrypted=False,
            encryption_info=None,
            page_count=len(pages_out),
        ),
        classification=doc_cls,
        status="OK",
        verification_status="NOT_PERFORMED",
        reasons=doc_reasons,
        limits_applied=cfg.to_dict(),
        page_summary=page_summary,
        pages=pages_out,
        telemetry={
            "elapsed_seconds": round(time.monotonic() - start, 6),
            "peak_tracemalloc_bytes": _peak_mem(),
            "process_rss_bytes": _get_process_rss_bytes(),
            "executed_in_subprocess": _executed_in_subprocess,
        },
        errors=errors,
    )
