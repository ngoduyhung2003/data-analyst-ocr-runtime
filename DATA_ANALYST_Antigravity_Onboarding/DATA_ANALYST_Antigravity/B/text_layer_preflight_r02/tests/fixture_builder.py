"""Deterministic pure-Python synthetic PDF fixture builder (stdlib only).

Builds minimal, standards-compliant PDF 1.4 binary fixtures for isolated testing
of PDF Text-Layer Preflight Core without external PDF generation packages or
real issuer financial statements.
"""

from __future__ import annotations

import zlib
from pathlib import Path
from typing import Iterable


def _assemble_pdf(objects: list[bytes], *, encrypt_obj_num: int | None = None) -> bytes:
    """Assemble numbered PDF objects into a valid PDF 1.4 byte stream with xref."""
    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f"{idx} 0 obj\n".encode("ascii"))
        buf.extend(body)
        if not body.endswith(b"\n"):
            buf.extend(b"\n")
        buf.extend(b"endobj\n")

    xref_pos = len(buf)
    count = len(objects) + 1
    buf.extend(f"xref\n0 {count}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    encrypt_part = f" /Encrypt {encrypt_obj_num} 0 R" if encrypt_obj_num is not None else ""
    buf.extend(
        (
            f"trailer\n<< /Size {count} /Root 1 0 R{encrypt_part} >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(buf)


def _escape_pdf_literal(text: str) -> bytes:
    """Escape ASCII text for a PDF literal string (...)."""
    out = bytearray()
    for ch in text:
        if ch in ("\\", "(", ")"):
            out.extend(b"\\")
        out.extend(ch.encode("latin-1"))
    return bytes(out)


def _make_tounicode_cmap_and_hex(lines: list[tuple[float, float, str]]) -> tuple[bytes, bytes]:
    """Build a deterministic Type0 /ToUnicode CMap and content stream for arbitrary Unicode text."""
    # Map each unique character in lines to a 2-byte glyph ID starting at 0x0001
    char_to_gid: dict[str, int] = {}
    next_gid = 1
    for _, _, text in lines:
        for ch in text:
            if ch not in char_to_gid:
                char_to_gid[ch] = next_gid
                next_gid += 1

    # Build bfchar entries in chunks of <= 100 per PDF CMap spec
    items = sorted(char_to_gid.items(), key=lambda kv: kv[1])
    bf_sections: list[str] = []
    for i in range(0, len(items), 100):
        chunk = items[i : i + 100]
        rows = []
        for ch, gid in chunk:
            utf16_hex = ch.encode("utf-16-be").hex().upper()
            rows.append(f"<{gid:04X}> <{utf16_hex}>")
        bf_sections.append(
            f"{len(chunk)} beginbfchar\n" + "\n".join(rows) + "\nendbfchar"
        )

    cmap = (
        "/CIDInit /ProcSet findresource begin\n"
        "12 dict begin\n"
        "begincmap\n"
        "/CIDSystemInfo << /Registry (Synthetic) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Synthetic-UTF16 def\n"
        "/CMapType 2 def\n"
        "1 begincodespacerange\n"
        "<0000> <FFFF>\n"
        "endcodespacerange\n"
        + "\n".join(bf_sections)
        + "\nendcmap\n"
        "CMapName currentdict /CMap defineresource pop\n"
        "end\n"
        "end\n"
    ).encode("ascii")

    ops: list[str] = ["BT", "/F1 12 Tf"]
    for x, y, text in lines:
        hex_str = "".join(f"{char_to_gid[ch]:04X}" for ch in text)
        ops.append(f"1 0 0 1 {x:.2f} {y:.2f} Tm <{hex_str}> Tj")
    ops.append("ET\n")
    content = "\n".join(ops).encode("ascii")
    return cmap, content


def build_text_pdf(pages_lines: list[list[tuple[float, float, str]]]) -> bytes:
    """Build a clean ASCII text-layer PDF with explicit (x, y) coordinates."""
    # 1: Catalog, 2: Pages, 3: Font, then per page: Page obj + Content stream
    page_refs = []
    page_objs: list[bytes] = []
    obj_num = 4
    for lines in pages_lines:
        page_id = obj_num
        content_id = obj_num + 1
        obj_num += 2
        page_refs.append(f"{page_id} 0 R")

        ops = [b"BT", b"/F1 12 Tf"]
        for x, y, text in lines:
            ops.append(
                f"1 0 0 1 {x:.2f} {y:.2f} Tm (".encode("ascii")
                + _escape_pdf_literal(text)
                + b") Tj"
            )
        ops.append(b"ET")
        stream = b"\n".join(ops) + b"\n"

        page_objs.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        page_objs.append(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream"
        )

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(page_refs)}] /Count {len(page_refs)} >>".encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        *page_objs,
    ]
    return _assemble_pdf(objects)


def build_unicode_pdf(lines: list[tuple[float, float, str]]) -> bytes:
    """Build a synthetic Unicode (Vietnamese / arbitrary BMP) PDF using Type0 + /ToUnicode CMap."""
    cmap_bytes, content_bytes = _make_tounicode_cmap_and_hex(lines)
    # 1: Catalog, 2: Pages, 3: Page, 4: Content, 5: Type0 Font, 6: CIDFont, 7: ToUnicode stream
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(content_bytes)} >>\nstream\n".encode("ascii") + content_bytes + b"\nendstream",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /SyntheticUni /Encoding /Identity-H /DescendantFonts [6 0 R] /ToUnicode 7 0 R >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /SyntheticUni /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /DW 600 >>",
        f"<< /Length {len(cmap_bytes)} >>\nstream\n".encode("ascii") + cmap_bytes + b"\nendstream",
    ]
    return _assemble_pdf(objects)


def build_image_scan_pdf(num_pages: int = 1) -> bytes:
    """Build a synthetic scanned PDF with /Subtype /Image XObject(s) and zero text."""
    # 1: Catalog, 2: Pages, 3: Image XObject (1x1 grayscale synthetic pixel)
    img_bytes = b"\x80"
    img_obj = (
        f"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 "
        f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Length {len(img_bytes)} >>\n"
        f"stream\n"
    ).encode("ascii") + img_bytes + b"\nendstream"

    page_refs = []
    page_objs: list[bytes] = []
    obj_num = 4
    for _ in range(num_pages):
        pid = obj_num
        cid = obj_num + 1
        obj_num += 2
        page_refs.append(f"{pid} 0 R")
        content = b"q 595 0 0 842 0 0 cm /Im1 Do Q\n"
        page_objs.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Resources << /XObject << /Im1 3 0 R >> >> /Contents {cid} 0 R >>"
            ).encode("ascii")
        )
        page_objs.append(
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"\nendstream"
        )

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(page_refs)}] /Count {len(page_refs)} >>".encode("ascii"),
        img_obj,
        *page_objs,
    ]
    return _assemble_pdf(objects)


def build_mixed_single_page_pdf(lines: list[tuple[float, float, str]]) -> bytes:
    """Build a single-page PDF containing both clean text and an embedded image XObject."""
    img_bytes = b"\xff"
    img_obj = (
        f"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 "
        f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Length {len(img_bytes)} >>\n"
        f"stream\n"
    ).encode("ascii") + img_bytes + b"\nendstream"

    ops = [b"q 100 0 0 50 40 760 cm /Im1 Do Q", b"BT", b"/F1 12 Tf"]
    for x, y, text in lines:
        ops.append(
            f"1 0 0 1 {x:.2f} {y:.2f} Tm (".encode("ascii")
            + _escape_pdf_literal(text)
            + b") Tj"
        )
    ops.append(b"ET")
    content = b"\n".join(ops) + b"\n"

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> /XObject << /Im1 5 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        img_obj,
        f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"\nendstream",
    ]
    return _assemble_pdf(objects)


def build_mixed_multipage_pdf(lines: list[tuple[float, float, str]]) -> bytes:
    """Build a 2-page PDF: Page 1 is clean text, Page 2 is image scan."""
    img_bytes = b"\x40"
    img_obj = (
        f"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 "
        f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Length {len(img_bytes)} >>\n"
        f"stream\n"
    ).encode("ascii") + img_bytes + b"\nendstream"

    ops = [b"BT", b"/F1 12 Tf"]
    for x, y, text in lines:
        ops.append(
            f"1 0 0 1 {x:.2f} {y:.2f} Tm (".encode("ascii")
            + _escape_pdf_literal(text)
            + b") Tj"
        )
    ops.append(b"ET")
    text_stream = b"\n".join(ops) + b"\n"
    scan_stream = b"q 595 0 0 842 0 0 cm /Im1 Do Q\n"

    # 1 Catalog, 2 Pages, 3 Font, 4 Image, 5 Page1, 6 Content1, 7 Page2, 8 Content2
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [5 0 R 7 0 R] /Count 2 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        img_obj,
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents 6 0 R >>",
        f"<< /Length {len(text_stream)} >>\nstream\n".encode("ascii") + text_stream + b"\nendstream",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /XObject << /Im1 4 0 R >> >> /Contents 8 0 R >>",
        f"<< /Length {len(scan_stream)} >>\nstream\n".encode("ascii") + scan_stream + b"\nendstream",
    ]
    return _assemble_pdf(objects)


def build_encrypted_pdf_stub() -> bytes:
    """Build a valid PDF structure with a standard /Encrypt dictionary (no crypto lib required)."""
    content = b"BT /F1 12 Tf 72 720 Td (Encrypted placeholder payload) Tj ET\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"\nendstream",
        (
            b"<< /Filter /Standard /V 4 /R 4 /Length 128 /P -3904 "
            b"/O <0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF> "
            b"/U <FEDCBA9876543210FEDCBA9876543210FEDCBA9876543210FEDCBA9876543210> >>"
        ),
    ]
    return _assemble_pdf(objects, encrypt_obj_num=6)


def build_flate_decompression_bomb_pdf(uncompressed_bytes: int = 16_000_000) -> bytes:
    """Build a tiny valid PDF whose FlateDecode content stream expands to uncompressed_bytes."""
    # Highly compressible repeated whitespace + valid BT/ET framing (~16 KB compressed -> 16 MB expanded)
    payload = b"BT /F1 12 Tf " + (b" " * uncompressed_bytes) + b"(bomb) Tj ET\n"
    compressed = zlib.compress(payload, level=9)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        (
            f"<< /Filter /FlateDecode /Length {len(compressed)} >>\nstream\n".encode("ascii")
            + compressed
            + b"\nendstream"
        ),
    ]
    return _assemble_pdf(objects)


def build_empty_page_pdf() -> bytes:
    """Build a valid PDF with 1 page containing neither text nor images."""
    content = b"\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R >>",
        f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"\nendstream",
    ]
    return _assemble_pdf(objects)


def write_fixture(directory: Path, name: str, data: bytes) -> Path:
    path = directory / name
    path.write_bytes(data)
    return path
