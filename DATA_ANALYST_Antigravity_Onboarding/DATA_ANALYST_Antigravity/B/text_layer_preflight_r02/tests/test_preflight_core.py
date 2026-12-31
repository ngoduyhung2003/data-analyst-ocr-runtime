"""Isolated automated test suite for PDF Text-Layer Preflight Core (R01).

Covers all 8 required test scenarios (plus security & subprocess guards) using
deterministic synthetic fixtures only. Scope: PASS_ISOLATED (not real BCTC).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

# Allow running directly without installing into site-packages
_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from pdf_text_layer_preflight import (  # noqa: E402
    Classification,
    PreflightLimits,
    preflight_pdf,
    run_preflight_isolated,
)
from fixture_builder import (  # noqa: E402
    build_empty_page_pdf,
    build_encrypted_pdf_stub,
    build_flate_decompression_bomb_pdf,
    build_image_scan_pdf,
    build_mixed_multipage_pdf,
    build_mixed_single_page_pdf,
    build_text_pdf,
    build_unicode_pdf,
    write_fixture,
)


class TestPreflightCoreIsolated(unittest.TestCase):
    """Comprehensive isolated tests across all 8 required PDF categories."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="da-preflight-r01-")
        self.tmp = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    # 1. Valid text-layer PDF
    def test_01_valid_text_layer_pdf(self) -> None:
        data = build_text_pdf(
            [
                [
                    (72.0, 760.0, "SYNTHETIC STATEMENT FIXTURE"),
                    (72.0, 730.0, "Total Assets Example 1234567890"),
                    (72.0, 700.0, "Net Revenue Example 987654321"),
                ]
            ]
        )
        path = write_fixture(self.tmp, "01_valid_text.pdf", data)
        expected_sha = hashlib.sha256(data).hexdigest()

        report = preflight_pdf(path)
        self.assertEqual(report.status, "OK")
        self.assertEqual(report.verification_status, "NOT_PERFORMED")
        self.assertEqual(report.classification, Classification.TEXT_CLEAN)
        self.assertEqual(report.file_info["sha256"], expected_sha)
        self.assertEqual(report.file_info["size_bytes"], len(data))
        self.assertEqual(report.file_info["pdf_header_version"], "1.4")
        self.assertEqual(report.file_info["page_count"], 1)
        self.assertFalse(report.file_info["is_encrypted"])

        page = report.pages[0]
        self.assertEqual(page.page_index, 0)
        self.assertEqual(page.page_number, 1)
        self.assertEqual(page.classification, Classification.TEXT_CLEAN)
        self.assertIn("SYNTHETIC STATEMENT FIXTURE", page.raw_text)
        self.assertIn("Total Assets Example 1234567890", page.raw_text)
        self.assertEqual(page.image_xobject_count, 0)
        self.assertGreaterEqual(len(page.spans), 3)
        # Verify coordinates preserved accurately
        xs = [s["x"] for s in page.spans]
        ys = [s["y"] for s in page.spans]
        self.assertIn(72.0, xs)
        self.assertIn(760.0, ys)
        self.assertIn(730.0, ys)
        self.assertIn(700.0, ys)

    # 2. Vietnamese Unicode PDF
    def test_02_vietnamese_unicode_pdf(self) -> None:
        lines = [
            (60.0, 780.0, "Báo cáo tài chính hợp nhất giả lập"),
            (60.0, 750.0, "Doanh thu thuần về bán hàng và cung cấp dịch vụ: 1.250.000.000 đồng"),
            (60.0, 720.0, "Lợi nhuận sau thuế thu nhập doanh nghiệp — Đơn vị tính: VND"),
        ]
        data = build_unicode_pdf(lines)
        path = write_fixture(self.tmp, "02_vietnamese_unicode.pdf", data)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "OK")
        self.assertEqual(report.classification, Classification.TEXT_CLEAN)
        self.assertEqual(report.verification_status, "NOT_PERFORMED")

        page = report.pages[0]
        self.assertEqual(page.classification, Classification.TEXT_CLEAN)
        self.assertIn("Báo cáo tài chính hợp nhất giả lập", page.raw_text)
        self.assertIn("Doanh thu thuần", page.raw_text)
        self.assertIn("Lợi nhuận sau thuế", page.raw_text)
        self.assertIn("Đơn vị tính: VND", page.raw_text)
        self.assertGreater(page.text_quality_metrics["vietnamese_diacritic_chars"], 20)
        self.assertEqual(page.text_quality_metrics["garbled_ratio"], 0.0)
        self.assertEqual(page.text_quality_metrics["replacement_char_count"], 0)
        self.assertGreaterEqual(len(page.spans), 3)
        self.assertEqual(page.spans[0]["x"], 60.0)
        self.assertEqual(page.spans[0]["y"], 780.0)

    # 3. Scanned image-only PDF
    def test_03_image_scan_pdf(self) -> None:
        data = build_image_scan_pdf(num_pages=2)
        path = write_fixture(self.tmp, "03_image_scan.pdf", data)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "OK")
        self.assertEqual(report.classification, Classification.IMAGE_SCAN)
        self.assertEqual(report.page_summary["IMAGE_SCAN"], 2)
        for idx, page in enumerate(report.pages):
            self.assertEqual(page.page_index, idx)
            self.assertEqual(page.classification, Classification.IMAGE_SCAN)
            self.assertEqual(page.non_whitespace_char_count, 0)
            self.assertEqual(page.image_xobject_count, 1)
            self.assertEqual(page.raw_text.strip(), "")

    # 4a. Mixed single-page PDF (text + image XObject on same page)
    def test_04a_mixed_single_page_pdf(self) -> None:
        data = build_mixed_single_page_pdf(
            [
                (72.0, 700.0, "Mixed Page Synthetic Financial Notes"),
                (72.0, 675.0, "Contains both clean text layer and embedded image"),
            ]
        )
        path = write_fixture(self.tmp, "04a_mixed_single_page.pdf", data)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "OK")
        self.assertEqual(report.classification, Classification.MIXED)
        self.assertEqual(report.pages[0].classification, Classification.MIXED)
        self.assertEqual(report.pages[0].image_xobject_count, 1)
        self.assertIn("Mixed Page Synthetic Financial Notes", report.pages[0].raw_text)

    # 4b. Mixed multi-page PDF (Page 1 clean text, Page 2 image scan)
    def test_04b_mixed_multipage_pdf(self) -> None:
        data = build_mixed_multipage_pdf(
            [(72.0, 720.0, "Page one has clean extractable text layer content")]
        )
        path = write_fixture(self.tmp, "04b_mixed_multipage.pdf", data)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "OK")
        self.assertEqual(report.classification, Classification.MIXED)
        self.assertEqual(report.pages[0].classification, Classification.TEXT_CLEAN)
        self.assertEqual(report.pages[1].classification, Classification.IMAGE_SCAN)
        self.assertEqual(report.page_summary["TEXT_CLEAN"], 1)
        self.assertEqual(report.page_summary["IMAGE_SCAN"], 1)

    # 5a. Truncated PDF (missing %%EOF and startxref)
    def test_05a_truncated_pdf(self) -> None:
        valid = build_text_pdf([[(72.0, 720.0, "This PDF will be truncated mid-stream")]])
        truncated = valid[: len(valid) // 2]
        path = write_fixture(self.tmp, "05a_truncated.pdf", truncated)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "REJECTED")
        self.assertEqual(report.classification, Classification.NEEDS_REVIEW)
        self.assertIn("PDF_EOF_MARKER_MISSING", report.reasons)
        self.assertEqual(report.file_info["sha256"], hashlib.sha256(truncated).hexdigest())
        self.assertEqual(len(report.pages), 0)

    # 5b. Corrupted PDF body (valid magic + valid EOF trailer but broken xref/objects)
    def test_05b_corrupted_pdf_structure(self) -> None:
        corrupt = b"%PDF-1.4\n1 0 obj\n<< /Broken /Junk\nstartxref\n999999\n%%EOF\n"
        path = write_fixture(self.tmp, "05b_corrupted.pdf", corrupt)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "REJECTED")
        self.assertEqual(report.classification, Classification.NEEDS_REVIEW)
        self.assertIn("MALFORMED_OR_CORRUPT_PDF", report.reasons)

    # 5c. Non-PDF magic & empty file
    def test_05c_non_pdf_and_empty_file(self) -> None:
        non_pdf = write_fixture(self.tmp, "05c_not_a_pdf.pdf", b"<html><body>Not a PDF</body></html>")
        rep_html = preflight_pdf(non_pdf)
        self.assertEqual(rep_html.status, "REJECTED")
        self.assertEqual(rep_html.classification, Classification.NEEDS_REVIEW)
        self.assertIn("PDF_MAGIC_MISSING", rep_html.reasons)

        empty_pdf = write_fixture(self.tmp, "05d_empty.pdf", b"")
        rep_empty = preflight_pdf(empty_pdf)
        self.assertEqual(rep_empty.status, "REJECTED")
        self.assertEqual(rep_empty.classification, Classification.NEEDS_REVIEW)
        self.assertIn("EMPTY_FILE", rep_empty.reasons)

    # 6. Encrypted PDF
    def test_06_encrypted_pdf(self) -> None:
        data = build_encrypted_pdf_stub()
        path = write_fixture(self.tmp, "06_encrypted.pdf", data)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "REJECTED")
        self.assertEqual(report.classification, Classification.NEEDS_REVIEW)
        self.assertIn("ENCRYPTED_PDF", report.reasons)
        self.assertTrue(report.file_info["is_encrypted"])
        self.assertEqual(len(report.pages), 0)

    # 7a. Exceeding file size limit (rejected pre-parse)
    def test_07a_file_size_limit_exceeded(self) -> None:
        data = build_text_pdf([[(72.0, 720.0, "Synthetic document exceeding small byte limit")]])
        path = write_fixture(self.tmp, "07a_oversized.pdf", data)
        tight = PreflightLimits(max_file_bytes=128)

        report = preflight_pdf(path, limits=tight)
        self.assertEqual(report.status, "REJECTED")
        self.assertEqual(report.classification, Classification.NEEDS_REVIEW)
        self.assertIn("FILE_SIZE_LIMIT_EXCEEDED", report.reasons)
        self.assertIsNone(report.file_info["sha256"])

    # 7b. Exceeding page count limit
    def test_07b_page_count_limit_exceeded(self) -> None:
        pages = [[(72.0, 720.0, f"Synthetic page number {i} content")] for i in range(6)]
        data = build_text_pdf(pages)
        path = write_fixture(self.tmp, "07b_too_many_pages.pdf", data)
        tight = PreflightLimits(max_pages=3)

        report = preflight_pdf(path, limits=tight)
        self.assertEqual(report.status, "REJECTED")
        self.assertEqual(report.classification, Classification.NEEDS_REVIEW)
        self.assertIn("PAGE_COUNT_LIMIT_EXCEEDED", report.reasons)
        self.assertEqual(report.file_info["page_count"], 6)

    # 7c. FlateDecode decompression bomb blocked by tightened pypdf filter cap
    def test_07c_decompression_bomb_blocked(self) -> None:
        # ~16 KB compressed file expanding to 16 MB > 1 MB configured cap
        data = build_flate_decompression_bomb_pdf(uncompressed_bytes=16_000_000)
        self.assertLess(len(data), 50_000)  # tiny file on disk
        path = write_fixture(self.tmp, "07c_decompression_bomb.pdf", data)
        tight = PreflightLimits(max_decompressed_stream_bytes=1_000_000)

        report = preflight_pdf(path, limits=tight)
        self.assertEqual(report.status, "REJECTED")
        self.assertEqual(report.classification, Classification.NEEDS_REVIEW)
        self.assertIn("DECOMPRESSION_OR_PARSER_LIMIT_EXCEEDED", report.reasons)

    # 7d. Page character limit exceeded
    def test_07d_page_char_limit_exceeded(self) -> None:
        long_line = "SyntheticDataToken " * 100
        data = build_text_pdf([[(72.0, 720.0, long_line)]])
        path = write_fixture(self.tmp, "07d_char_limit.pdf", data)
        tight = PreflightLimits(max_chars_per_page=200)

        report = preflight_pdf(path, limits=tight)
        self.assertEqual(report.status, "REJECTED")
        self.assertEqual(report.classification, Classification.NEEDS_REVIEW)
        self.assertIn("PAGE_CHAR_LIMIT_EXCEEDED", report.reasons)

    # 8a. Unreliable text layer: PUA / replacement / CID glyphs
    def test_08a_unreliable_garbled_pua_and_replacement(self) -> None:
        garbled_lines = [
            (72.0, 760.0, "\ue001\ue002\ue003\ue004\ue005 \ufffd\ufffd\ufffd (cid:123) (cid:456)"),
            (72.0, 730.0, "\ue010\ue011\ue012\ufffd\ufffd\ue013\ue014\ue015\ue016"),
        ]
        data = build_unicode_pdf(garbled_lines)
        path = write_fixture(self.tmp, "08a_garbled_pua_cid.pdf", data)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "OK")
        self.assertEqual(report.classification, Classification.TEXT_GARBLED)
        page = report.pages[0]
        self.assertEqual(page.classification, Classification.TEXT_GARBLED)
        self.assertGreater(page.text_quality_metrics["pua_char_count"], 0)
        self.assertGreater(page.text_quality_metrics["replacement_char_count"], 0)
        self.assertGreater(page.text_quality_metrics["cid_pattern_count"], 0)

    # 8b. Unreliable text layer: corrupted Vietnamese UTF-8 mojibake
    def test_08b_unreliable_vietnamese_mojibake(self) -> None:
        # Authentic UTF-8 bytes of Vietnamese text mis-decoded as Latin-1
        clean_vn = "Báo cáo tài chính hợp nhất — Lợi nhuận sau thuế thu nhập doanh nghiệp"
        mojibake = clean_vn.encode("utf-8").decode("latin-1")
        data = build_unicode_pdf([(72.0, 760.0, mojibake)])
        path = write_fixture(self.tmp, "08b_vietnamese_mojibake.pdf", data)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "OK")
        self.assertIn(
            report.classification,
            (Classification.TEXT_GARBLED, Classification.NEEDS_REVIEW),
        )
        page = report.pages[0]
        self.assertGreaterEqual(page.text_quality_metrics["mojibake_signal_count"], 5)
        # Raw text must be preserved verbatim (never guessed/repaired)
        self.assertIn("BÃ¡o", page.raw_text)

    # 8c. Unreliable text layer: symbol soup (low alnum ratio) & empty page
    def test_08c_unreliable_symbol_soup_and_empty_page(self) -> None:
        soup = build_text_pdf([[(72.0, 720.0, "!@#$%^&*(){}[]<>?/~`!@#$%^&*(){}[]<>?/~`")]])
        soup_path = write_fixture(self.tmp, "08c_symbol_soup.pdf", soup)
        rep_soup = preflight_pdf(soup_path)
        self.assertEqual(rep_soup.classification, Classification.TEXT_GARBLED)
        self.assertIn("LOW_ALNUM_RATIO_UNRELIABLE_TEXT", rep_soup.pages[0].reasons)

        empty_pg = build_empty_page_pdf()
        empty_path = write_fixture(self.tmp, "08d_empty_page.pdf", empty_pg)
        rep_empty = preflight_pdf(empty_path)
        self.assertEqual(rep_empty.classification, Classification.NEEDS_REVIEW)
        self.assertIn("EMPTY_PAGE_NO_TEXT_NO_IMAGE", rep_empty.pages[0].reasons)

    # 9. Subprocess isolation & secret environment scrubbing
    def test_09_subprocess_isolation_and_json_contract(self) -> None:
        data = build_unicode_pdf(
            [(50.0, 750.0, "Kiểm thử tiến trình cô lập — Bảng cân đối kế toán giả lập")]
        )
        path = write_fixture(self.tmp, "09_subprocess_vn.pdf", data)

        # Ensure sensitive env vars are never leaked to output or required by child
        os.environ["OCR_SANDBOX_SECRET"] = "deadbeef" * 8
        try:
            res = run_preflight_isolated(path)
        finally:
            os.environ.pop("OCR_SANDBOX_SECRET", None)

        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["classification"], "TEXT_CLEAN")
        self.assertEqual(res["verification_status"], "NOT_PERFORMED")
        self.assertTrue(res["telemetry"]["executed_in_subprocess"])
        self.assertIn("Kiểm thử tiến trình cô lập", res["pages"][0]["raw_text"])
        # Verify strict JSON serializability
        serialized = json.dumps(res, ensure_ascii=False)
        self.assertNotIn("deadbeef", serialized)

    # 10. Borderline garbled ratio -> NEEDS_REVIEW (conservative, never TEXT_CLEAN)
    def test_10_borderline_unreliable_text_needs_review(self) -> None:
        # 2 replacement chars out of ~25 non-ws chars (~8% -> between 5% and 15%)
        text = "SyntheticLineAlphaBeta\ufffd\ufffdGammaDelta"
        data = build_unicode_pdf([(72.0, 720.0, text)])
        path = write_fixture(self.tmp, "10_borderline_garbled.pdf", data)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "OK")
        self.assertEqual(report.classification, Classification.NEEDS_REVIEW)
        self.assertIn("GARBLED_RATIO_BORDERLINE", report.pages[0].reasons)

    # 11. Multi-page clean + garbled -> conservatively NEEDS_REVIEW
    def test_11_clean_plus_garbled_multipage_needs_review(self) -> None:
        # Page 1 clean, Page 2 symbol soup (TEXT_GARBLED)
        data = build_text_pdf(
            [
                [(72.0, 720.0, "Clean page one synthetic statement header text")],
                [(72.0, 720.0, "!@#$%^&*(){}[]<>?/~`!@#$%^&*(){}[]<>?/~`")],
            ]
        )
        path = write_fixture(self.tmp, "11_clean_and_garbled.pdf", data)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "OK")
        self.assertEqual(report.pages[0].classification, Classification.TEXT_CLEAN)
        self.assertEqual(report.pages[1].classification, Classification.TEXT_GARBLED)
        self.assertEqual(report.classification, Classification.NEEDS_REVIEW)
        self.assertIn("MIXED_CLEAN_AND_GARBLED_PAGES_REQUIRES_REVIEW", report.reasons)

    # 12. Cyclic Form XObject graph -> bounded, zero infinite recursion
    def test_12_cyclic_form_xobject_safe(self) -> None:
        from fixture_builder import _assemble_pdf

        # Form XObject 5 references itself in its own /Resources -> /XObject
        form_stream = b"q Q\n"
        content = b"BT /F1 12 Tf 72 720 Td (Cyclic form XObject safe text layer check) Tj ET\n"
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> /XObject << /Fm1 5 0 R >> >> /Contents 6 0 R >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            (
                b"<< /Type /XObject /Subtype /Form /BBox [0 0 100 100] "
                b"/Resources << /XObject << /FmSelf 5 0 R >> >> "
                + f"/Length {len(form_stream)} >>\nstream\n".encode("ascii")
                + form_stream
                + b"\nendstream"
            ),
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"\nendstream",
        ]
        data = _assemble_pdf(objects)
        path = write_fixture(self.tmp, "12_cyclic_xobject.pdf", data)

        report = preflight_pdf(path)
        self.assertEqual(report.status, "OK")
        self.assertEqual(report.classification, Classification.TEXT_CLEAN)
        self.assertEqual(report.pages[0].image_xobject_count, 0)

    # 13. Subprocess isolation handles rejected decompression bomb safely
    def test_13_subprocess_isolation_decompression_bomb(self) -> None:
        data = build_flate_decompression_bomb_pdf(uncompressed_bytes=16_000_000)
        path = write_fixture(self.tmp, "13_subproc_bomb.pdf", data)
        tight = PreflightLimits(max_decompressed_stream_bytes=1_000_000)

        res = run_preflight_isolated(path, limits=tight)
        self.assertEqual(res["status"], "REJECTED")
        self.assertEqual(res["classification"], "NEEDS_REVIEW")
        self.assertIn("DECOMPRESSION_OR_PARSER_LIMIT_EXCEEDED", res["reasons"])
        self.assertTrue(res["telemetry"]["executed_in_subprocess"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
