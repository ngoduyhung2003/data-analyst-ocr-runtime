"""Pre-parse binary inspection: SHA-256, size bounds, PDF magic, and EOF checks.

Runs before invoking any PDF parser so oversized, empty, non-PDF, or obviously
truncated files fail closed with bounded memory usage.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import PreflightLimits

_CHUNK_SIZE = 65_536
_HEADER_SCAN_BYTES = 1024
_TAIL_SCAN_BYTES = 4096
_PDF_VERSION_RE = re.compile(rb"^%PDF-(\d+\.\d+)")


@dataclass(frozen=True)
class StructuralInspection:
    """Pre-parse binary facts for a candidate PDF file."""

    path: str
    sha256: str | None
    size_bytes: int
    has_pdf_magic: bool
    pdf_header_version: str | None
    has_eof_marker: bool
    has_startxref_marker: bool
    eof_offset: int | None
    raw_encrypt_token_seen: bool
    rejection_reasons: list[str]

    def to_file_info(
        self,
        *,
        is_encrypted: bool | None = None,
        encryption_info: dict[str, Any] | None = None,
        page_count: int | None = None,
    ) -> dict[str, Any]:
        return {
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "has_pdf_magic": self.has_pdf_magic,
            "pdf_header_version": self.pdf_header_version,
            "has_eof_marker": self.has_eof_marker,
            "has_startxref_marker": self.has_startxref_marker,
            "eof_offset": self.eof_offset,
            "raw_encrypt_token_seen": self.raw_encrypt_token_seen,
            "is_encrypted": is_encrypted,
            "encryption_info": encryption_info,
            "page_count": page_count,
        }


def inspect_pdf_structure(pdf_path: str | os.PathLike[str], limits: PreflightLimits) -> StructuralInspection:
    """Stream-hash file and verify basic PDF framing before invoking pypdf."""
    p = Path(pdf_path)
    if not p.exists() or not p.is_file():
        return StructuralInspection(
            path=str(p),
            sha256=None,
            size_bytes=0,
            has_pdf_magic=False,
            pdf_header_version=None,
            has_eof_marker=False,
            has_startxref_marker=False,
            eof_offset=None,
            raw_encrypt_token_seen=False,
            rejection_reasons=["FILE_NOT_FOUND"],
        )

    size_bytes = p.stat().st_size
    if size_bytes == 0:
        return StructuralInspection(
            path=str(p),
            sha256=hashlib.sha256(b"").hexdigest(),
            size_bytes=0,
            has_pdf_magic=False,
            pdf_header_version=None,
            has_eof_marker=False,
            has_startxref_marker=False,
            eof_offset=None,
            raw_encrypt_token_seen=False,
            rejection_reasons=["EMPTY_FILE"],
        )

    if size_bytes > limits.max_file_bytes:
        # Compute streaming SHA-256 without loading file into memory only if bounded,
        # or avoid reading arbitrarily huge files by capping hash read?
        # Here we still stream-hash only up to reject? Wait: for auditability we should
        # NOT read a 10 GB malicious file; skip full hash when over max_file_bytes!
        return StructuralInspection(
            path=str(p),
            sha256=None,
            size_bytes=size_bytes,
            has_pdf_magic=False,
            pdf_header_version=None,
            has_eof_marker=False,
            has_startxref_marker=False,
            eof_offset=None,
            raw_encrypt_token_seen=False,
            rejection_reasons=["FILE_SIZE_LIMIT_EXCEEDED"],
        )

    hasher = hashlib.sha256()
    header = b""
    tail_buf = b""
    total_read = 0
    raw_encrypt_seen = False
    overlap = b""

    with p.open("rb") as f:
        while True:
            chunk = f.read(_CHUNK_SIZE)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > limits.max_file_bytes:
                return StructuralInspection(
                    path=str(p),
                    sha256=None,
                    size_bytes=total_read,
                    has_pdf_magic=header.startswith(b"%PDF-"),
                    pdf_header_version=None,
                    has_eof_marker=False,
                    has_startxref_marker=False,
                    eof_offset=None,
                    raw_encrypt_token_seen=raw_encrypt_seen,
                    rejection_reasons=["FILE_SIZE_LIMIT_EXCEEDED"],
                )
            hasher.update(chunk)
            if len(header) < _HEADER_SCAN_BYTES:
                header += chunk[: _HEADER_SCAN_BYTES - len(header)]
            window = overlap + chunk
            if not raw_encrypt_seen and b"/Encrypt" in window:
                raw_encrypt_seen = True
            overlap = chunk[-16:]
            tail_buf = (tail_buf + chunk)[-_TAIL_SCAN_BYTES:]

    digest = hasher.hexdigest()
    has_pdf_magic = header.startswith(b"%PDF-")
    ver_match = _PDF_VERSION_RE.match(header)
    pdf_header_version = ver_match.group(1).decode("ascii") if ver_match else None

    eof_idx = tail_buf.rfind(b"%%EOF")
    has_eof_marker = eof_idx != -1
    eof_offset = (total_read - len(tail_buf) + eof_idx) if has_eof_marker else None
    has_startxref_marker = b"startxref" in tail_buf

    reasons: list[str] = []
    if not has_pdf_magic:
        reasons.append("PDF_MAGIC_MISSING")
    if pdf_header_version is None and has_pdf_magic:
        reasons.append("PDF_HEADER_VERSION_INVALID")
    if not has_eof_marker:
        reasons.append("PDF_EOF_MARKER_MISSING")
    if not has_startxref_marker:
        reasons.append("PDF_STARTXREF_MISSING")

    return StructuralInspection(
        path=str(p),
        sha256=digest,
        size_bytes=total_read,
        has_pdf_magic=has_pdf_magic,
        pdf_header_version=pdf_header_version,
        has_eof_marker=has_eof_marker,
        has_startxref_marker=has_startxref_marker,
        eof_offset=eof_offset,
        raw_encrypt_token_seen=raw_encrypt_seen,
        rejection_reasons=reasons,
    )
