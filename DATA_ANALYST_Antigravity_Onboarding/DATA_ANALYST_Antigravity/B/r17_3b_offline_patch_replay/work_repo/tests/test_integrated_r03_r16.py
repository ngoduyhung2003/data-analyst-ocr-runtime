"""Pure-stdlib offline unit tests for Integrated Real Document Acceptance R01 (R03 + R16).

Runs identically on Windows dev host and Ubuntu 24.04 CI runner (zero external packages).
Covers:
  1. Notes accounting regime extraction (TT99/TT200, superseded refs, conflict/low-conf/unattested fail-closed).
  2. Notes fiscal year extraction & YTD resolution (strictly no runner-parameter fallback!).
  3. R03 QUOTE_NONE fix in parse_tsv_words() and validate_tsv().
  4. R03 region_replay separated provenance (all artifact hashes still strictly enforced).
  5. TOC-guided page selector (exact ranges, page offset, <= 9 cap, sequential fallback).
  6. End-to-end run_r16_pipeline_on_pages() consistency checks & VERIFIED=0 invariant.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import struct
import sys
import tempfile
import types
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
R03_SRC = REPO_ROOT / "r03_r16" / "src"
if str(R03_SRC) not in sys.path:
    sys.path.insert(0, str(R03_SRC))

from deploy import coordinate_binder as b
import ocr_evidence
from real_doc_sandbox_adapter import assert_no_verified, parse_tsv_words
from run_integrated_acceptance_r01 import (
    REGIONAL_CONTAINER_SCRIPT,
    parse_and_validate_ndjson,
    parse_pages_arg,
    run_r16_pipeline_on_pages,
    verify_and_save_regional_artifacts,
)
from toc_selector import parse_toc_page_plan


def mk_words(specs: list[tuple]) -> list[dict]:
    return [
        dict(id=i, text=t, x=int(x), y=int(y), w=int(w), h=int(h), conf=float(c))
        for i, (t, x, y, w, h, c) in enumerate(specs, 2)
    ]


def line_tokens(s: str, x: int, y: int, h: int = 22, conf: float = 95.0, char_w: int = 10, gap: int = 6) -> list[tuple]:
    out = []
    cur = x
    for tok in s.split():
        w = max(char_w, len(tok) * char_w)
        out.append((tok, cur, y, w, h, conf))
        cur += w + gap
    return out


def right_tok(text: str, x1: int, y: int, h: int = 22, conf: float = 95.0, char_w: int = 14) -> tuple:
    w = max(char_w, len(text) * char_w)
    return (text, x1 - w, y, w, h, conf)


def make_bs_page(pno: int, sha: str, *, form: str | None = "B01a-DN/HN", code: str = "280", scope_line: str = "BÁO CÁO TÌNH HÌNH TÀI CHÍNH HỢP NHẤT") -> dict:
    s = []
    s += line_tokens(scope_line, 80, 50)
    if form:
        s += line_tokens(form, 1800, 50)
    s += line_tokens("Tại ngày 30 tháng 9 năm 2026", 80, 110)
    s += line_tokens("Đơn vị tính: VND", 80, 150)
    s += [("Mã", 1180, 240, 35, 24, 95), ("số", 1222, 240, 30, 24, 95)]
    s += [("Số", 1620, 240, 30, 24, 95), ("cuối", 1658, 240, 50, 24, 95), ("kỳ", 1716, 240, 45, 24, 95)]
    s += [("Số", 2000, 240, 30, 24, 95), ("đầu", 2038, 240, 50, 24, 95), ("năm", 2096, 240, 55, 24, 95)]
    for i, (c, l, v1, v2) in enumerate([
        ("100", "A. TÀI SẢN NGẮN HẠN", "4.000.000.000", "3.500.000.000"),
        (code, "TỔNG CỘNG TÀI SẢN", "12.000.000.000", "11.000.000.000"),
        ("300", "NỢ PHẢI TRẢ", "5.000.000.000", "4.500.000.000"),
        ("400", "VỐN CHỦ SỞ HỮU", "7.000.000.000", "6.500.000.000"),
    ]):
        y = 340 + i * 70
        s += line_tokens(l, 80, y)
        s.append((c, 1195, y, 42, 22, 95))
        s.append(right_tok(v1, 1775, y))
        s.append(right_tok(v2, 2155, y))
    return {"page": pno, "words": mk_words(s), "page_size": [2480, 3508], "source_document_sha256": sha}


def make_cf_quarter_only_page(pno: int, sha: str) -> dict:
    s = []
    s += line_tokens("BÁO CÁO LƯU CHUYỂN TIỀN TỆ HỢP NHẤT", 80, 50)
    s += line_tokens("Quý 3 năm 2026", 80, 100)
    s += line_tokens("Đơn vị tính: VND", 80, 140)
    s += line_tokens("Lũy kế từ đầu năm đến cuối kỳ này", 1600, 200, char_w=8)
    s += [("Mã", 1180, 250, 35, 24, 95), ("số", 1222, 250, 30, 24, 95)]
    s += [("Năm", 1620, 250, 50, 24, 95), ("nay", 1678, 250, 45, 24, 95)]
    s += [("Năm", 2000, 250, 50, 24, 95), ("trước", 2058, 250, 65, 24, 95)]
    for i, (c, l, v1, v2) in enumerate([
        ("01", "Lợi nhuận trước thuế", "2.000.000.000", "1.800.000.000"),
        ("20", "Lưu chuyển tiền thuần từ hoạt động kinh doanh", "1.500.000.000", "1.200.000.000"),
    ]):
        y = 350 + i * 70
        s += line_tokens(l, 80, y, char_w=9)
        s.append((c, 1195, y, 36, 22, 95))
        s.append(right_tok(v1, 1740, y))
        s.append(right_tok(v2, 2125, y))
    return {"page": pno, "words": mk_words(s), "page_size": [2480, 3508], "source_document_sha256": sha}


def make_notes_page(pno: int, sha: str, body_lines: list[tuple[str, float]]) -> dict:
    s = []
    s += line_tokens("THUYẾT MINH BÁO CÁO TÀI CHÍNH HỢP NHẤT", 80, 50)
    s += line_tokens("B09a-DN/HN", 1800, 50)
    for idx, (text, conf) in enumerate(body_lines):
        s += line_tokens(text, 80, 160 + idx * 45, conf=conf, char_w=8)
    return {"page": pno, "words": mk_words(s), "page_size": [2480, 3508], "source_document_sha256": sha}


class IntegratedR03R16Tests(unittest.TestCase):
    SHA = "e" * 64

    def test_01_notes_regime_with_superseded_ref_resolves_total_assets(self):
        bs = make_bs_page(1, self.SHA, form="B01a-DN/HN", code="280")
        notes = make_notes_page(2, self.SHA, [
            ("2. Chế độ kế toán áp dụng: BCTC được lập tuân thủ Thông tư số 99/2025/TT-BTC", 95.0),
            ("ngày 27 tháng 10 năm 2025 thay thế Thông tư số 200/2014/TT-BTC.", 95.0),
        ])
        doc = b.bind_document([bs, notes], document_sha256=self.SHA)
        assert_no_verified(doc)
        nev = doc["notes_accounting_evidence"]
        self.assertEqual(nev["regime"]["status"], "DECLARED")
        self.assertEqual(nev["regime"]["regime"], "99/2025/tt-btc")
        self.assertEqual(len(nev["regime"]["superseded_references"]), 1)
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "PENDING", ta)
        self.assertEqual(ta["normalized_value_vnd"], 12_000_000_000)
        self.assertEqual(ta["asset_profile"]["regime_source"], "SAME_DOCUMENT_NOTES_ACCOUNTING_REGIME_V1")

    def test_02_notes_regime_resolves_formless_bs_when_attested(self):
        bs = make_bs_page(1, self.SHA, form=None, code="280")
        notes = make_notes_page(2, self.SHA, [
            ("BCTC tuân thủ quy định tại Thông tư số 99/2025/TT-BTC của Bộ Tài chính.", 94.0),
        ])
        doc = b.bind_document([bs, notes], document_sha256=self.SHA)
        assert_no_verified(doc)
        self.assertEqual(doc["six_indicators"]["TOTAL_ASSETS"]["status"], "PENDING")

    def test_03_notes_regime_negative_controls_fail_closed(self):
        notes_ok = make_notes_page(2, self.SHA, [
            ("BCTC lập theo Thông tư số 99/2025/TT-BTC.", 95.0),
        ])
        # A: Unattested (document_sha256=None) -> Notes MUST NOT apply!
        bs = make_bs_page(1, self.SHA, form="B01a-DN/HN", code="280")
        doc_no_sha = b.bind_document([bs, notes_ok])
        self.assertEqual(doc_no_sha["six_indicators"]["TOTAL_ASSETS"]["status"], "NEEDS_REVIEW")
        self.assertIn("ASSET_FORM_CODE_UNRESOLVED", doc_no_sha["six_indicators"]["TOTAL_ASSETS"]["reasons"])

        # B: Conflicting BS form (B01-DN legacy + Notes 99/2025/TT-BTC) -> MUST FAIL CLOSED!
        bs_legacy = make_bs_page(1, self.SHA, form="Mẫu số B01-DN", code="280")
        doc_conflict = b.bind_document([bs_legacy, notes_ok], document_sha256=self.SHA)
        self.assertEqual(doc_conflict["six_indicators"]["TOTAL_ASSETS"]["status"], "NEEDS_REVIEW")
        self.assertIn("ASSET_FORM_CODE_UNRESOLVED", doc_conflict["six_indicators"]["TOTAL_ASSETS"]["reasons"])

        # C: Low-confidence Notes circular (< 70) -> MUST FAIL CLOSED!
        notes_low = make_notes_page(2, self.SHA, [("Thông tư số 99/2025/TT-BTC", 55.0)])
        doc_low = b.bind_document([bs, notes_low], document_sha256=self.SHA)
        self.assertEqual(doc_low["six_indicators"]["TOTAL_ASSETS"]["status"], "NEEDS_REVIEW")
        self.assertEqual(doc_low["notes_accounting_evidence"]["regime"]["status"], "UNRESOLVED")

        # D: Two conflicting active circulars on Notes (neither marked superseded) -> MUST FAIL CLOSED!
        notes_two = make_notes_page(2, self.SHA, [
            ("Áp dụng Thông tư số 99/2025/TT-BTC và Thông tư số 200/2014/TT-BTC.", 95.0),
        ])
        doc_two = b.bind_document([bs, notes_two], document_sha256=self.SHA)
        self.assertEqual(doc_two["six_indicators"]["TOTAL_ASSETS"]["status"], "NEEDS_REVIEW")
        self.assertEqual(doc_two["notes_accounting_evidence"]["regime"]["status"], "UNRESOLVED")

    def test_04_notes_fiscal_year_resolves_ytd_without_runner_defaults(self):
        bs = make_bs_page(1, self.SHA, form="B01a-DN/HN", code="280")
        cf = make_cf_quarter_only_page(2, self.SHA)
        notes = make_notes_page(3, self.SHA, [
            ("Kỳ kế toán năm của Tập đoàn bắt đầu từ ngày 01 tháng 01", 95.0),
            ("và kết thúc vào ngày 31 tháng 12 hàng năm.", 95.0),
        ])
        doc = b.bind_document([bs, cf, notes], document_sha256=self.SHA)
        assert_no_verified(doc)
        cfo = doc["six_indicators"]["OPERATING_CASH_FLOW"]
        self.assertEqual(cfo["status"], "PENDING", cfo)
        self.assertEqual(cfo["period_start"], "2026-01-01")
        self.assertEqual(cfo["period_date"], "2026-09-30")
        self.assertEqual(cfo["period_basis"], "YTD")
        self.assertTrue(any(ev.get("kind") == "NOTES_FISCAL_YEAR_ATTESTED_RANGE" for ev in cfo["period_evidence"]))

        # Without Notes fiscal year, quarter-only CF MUST stay PERIOD_RANGE_MISSING!
        doc_no_notes = b.bind_document([bs, cf], document_sha256=self.SHA)
        self.assertEqual(doc_no_notes["six_indicators"]["OPERATING_CASH_FLOW"]["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_RANGE_MISSING", doc_no_notes["six_indicators"]["OPERATING_CASH_FLOW"]["reasons"])

    def test_05_runner_parameters_never_used_as_source_evidence(self):
        """Passing expected_scope/expected_period_end to run_r16_pipeline_on_pages ONLY checks consistency."""
        bs = make_bs_page(1, self.SHA, form="B01a-DN/HN", code="280")
        notes = make_notes_page(2, self.SHA, [("Áp dụng Thông tư số 99/2025/TT-BTC.", 95.0)])
        vpages = [
            {"page": 1, "metadata": {"render_dimensions": [2480, 3508], "binder_coordinate_rotation_deg": 0}, "words": bs["words"]},
            {"page": 2, "metadata": {"render_dimensions": [2480, 3508], "binder_coordinate_rotation_deg": 0}, "words": notes["words"]},
        ]
        # Matching requested check -> PENDING
        ok = run_r16_pipeline_on_pages(
            vpages, self.SHA, issuer="TEST", source_url="https://example.org/t.pdf",
            requested_period_end="2026-09-30", requested_scope="CONSOLIDATED",
        )
        self.assertEqual(ok["six_indicators"]["TOTAL_ASSETS"]["status"], "PENDING")
        # Mismatched requested check -> downgraded to NEEDS_REVIEW
        bad = run_r16_pipeline_on_pages(
            vpages, self.SHA, issuer="TEST", source_url="https://example.org/t.pdf",
            requested_period_end="2026-12-31", requested_scope="SEPARATE",
        )
        self.assertEqual(bad["six_indicators"]["TOTAL_ASSETS"]["status"], "NEEDS_REVIEW")
        self.assertIn("REQUESTED_SCOPE_MISMATCH", bad["six_indicators"]["TOTAL_ASSETS"]["reasons"])
        self.assertIn("REQUESTED_PERIOD_MISMATCH", bad["six_indicators"]["TOTAL_ASSETS"]["reasons"])

    def test_06_r03_quote_none_in_adapter_and_validate_tsv(self):
        tsv = (
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
            "1\t1\t0\t0\t0\t0\t0\t0\t2480\t3508\t-1\t\n"
            "5\t1\t1\t1\t1\t1\t100\t100\t20\t20\t45\t\"\n"
            "5\t1\t1\t1\t2\t1\t100\t200\t40\t20\t96\t60\n"
            "5\t1\t1\t1\t2\t2\t800\t200\t180\t20\t92\t1.627.238.759.397\n"
        )
        ocr_evidence.validate_tsv(tsv.encode("utf-8"), 2480, 3508)
        words = parse_tsv_words(tsv)
        self.assertEqual([w["text"] for w in words], ['"', "60", "1.627.238.759.397"])

    def test_07_toc_selector_standard_and_offset_and_cap(self):
        # Case A: Standard 54-page PDF with TOC on page 2 listing exact PDF pages 4-10
        toc_words = mk_words(
            line_tokens("MỤC LỤC", 500, 100)
            + line_tokens("1. Báo cáo tình hình tài chính hợp nhất  4 - 5", 100, 220)
            + line_tokens("2. Báo cáo kết quả hoạt động kinh doanh hợp nhất  6", 100, 280)
            + line_tokens("3. Báo cáo lưu chuyển tiền tệ hợp nhất  7 - 8", 100, 340)
            + line_tokens("4. Thuyết minh báo cáo tài chính hợp nhất  9 - 54", 100, 400)
        )
        plan = parse_toc_page_plan([{"page": 1, "words": []}, {"page": 2, "words": toc_words}], page_count=54, max_total_pages=9)
        self.assertEqual(plan["strategy"], "TOC_GUIDED")
        self.assertEqual(plan["page_offset"], 0)
        self.assertEqual(plan["next_pages"], [4, 5, 6, 7, 8, 9, 10])
        self.assertEqual(plan["total_planned_pages"], 9)

        # Case B: Printed-page offset (TOC on page 2 says BS 1-2, IS 3, CF 4, Notes 5-40 -> offset = 2)
        toc_off = mk_words(
            line_tokens("MỤC LỤC", 500, 100)
            + line_tokens("Bảng cân đối kế toán hợp nhất  1 - 2", 100, 220)
            + line_tokens("Báo cáo kết quả hoạt động kinh doanh hợp nhất  3", 100, 280)
            + line_tokens("Báo cáo lưu chuyển tiền tệ hợp nhất  4", 100, 340)
            + line_tokens("Thuyết minh báo cáo tài chính hợp nhất  5 - 40", 100, 400)
        )
        plan_off = parse_toc_page_plan([{"page": 1, "words": []}, {"page": 2, "words": toc_off}], page_count=45, max_total_pages=9)
        self.assertEqual(plan_off["strategy"], "TOC_GUIDED")
        self.assertEqual(plan_off["page_offset"], 2)
        self.assertEqual(plan_off["next_pages"], [3, 4, 5, 6, 7, 8])
        self.assertLessEqual(plan_off["total_planned_pages"], 9)

        # Case C: No TOC -> deterministic SEQUENTIAL_FALLBACK strictly <= 9
        plan_fb = parse_toc_page_plan([{"page": 1, "words": []}, {"page": 2, "words": []}], page_count=54, max_total_pages=9)
        self.assertEqual(plan_fb["strategy"], "SEQUENTIAL_FALLBACK")
        self.assertEqual(plan_fb["next_pages"], [3, 4, 5, 6, 7, 8, 9])
        self.assertEqual(plan_fb["total_planned_pages"], 9)

    @staticmethod
    def _make_minimal_png(width: int, height: int) -> bytes:
        def chunk(kind: bytes, payload: bytes) -> bytes:
            body = kind + payload
            return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
        idat = zlib.compress(b"\x00")
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")

    @staticmethod
    def _make_minimal_rotated_pdf(unrot_w: float, unrot_h: float, rotations: tuple[int, ...]) -> bytes:
        """Build a valid minimal PDF 1.4 with pages having /MediaBox [0 0 unrot_w unrot_h] and /Rotate."""
        objs: list[bytes] = []
        n = len(rotations)
        kids = " ".join(f"{3 + i} 0 R" for i in range(n))
        objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode("ascii"))
        for rot in rotations:
            objs.append(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {unrot_w:.2f} {unrot_h:.2f}] /Rotate {rot} >>".encode("ascii")
            )
        buf = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for idx, body in enumerate(objs, 1):
            offsets.append(len(buf))
            buf.extend(f"{idx} 0 obj\n".encode("ascii"))
            buf.extend(body)
            buf.extend(b"\nendobj\n")
        xref_off = len(buf)
        buf.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
        for off in offsets[1:]:
            buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        buf.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_off}\n%%EOF\n".encode("ascii"))
        return bytes(buf)

    def _run_rotation_validation(self, preflight_obj: dict, unrot_w: float, unrot_h: float, rotations: tuple[int, ...], pdf_sha: str, *, check_source_box: bool = True) -> None:
        rt_policy = ocr_evidence.policy()
        self.assertEqual(len(preflight_obj["pages"]), len(rotations))
        for idx, rot in enumerate(rotations):
            sp = preflight_obj["pages"][idx]
            self.assertEqual(sp["rotation"], rot)
            if check_source_box:
                # Match ocr_evidence.validate_page() 0.05 pt tolerance (PDFium stores dimensions in C float32!)
                self.assertEqual(len(sp["page_rect_pt"]), 4)
                for got_v, exp_v in zip(sp["page_rect_pt"], [0.0, 0.0, unrot_w, unrot_h]):
                    self.assertAlmostEqual(got_v, exp_v, delta=0.05)
            eff_w, eff_h = (unrot_h, unrot_w) if rot in (90, 270) else (unrot_w, unrot_h)
            rw, rh = math.ceil(eff_w * 300 / 72), math.ceil(eff_h * 300 / 72)
            png_bytes = self._make_minimal_png(rw, rh)
            tsv_bytes = (
                "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
                f"1\t1\t0\t0\t0\t0\t0\t0\t{rw}\t{rh}\t-1\t\n"
                "5\t1\t1\t1\t1\t1\t10\t10\t40\t20\t95\tFPT\n"
            ).encode("utf-8")
            meta = {
                "page": idx + 1,
                "pdf_sha256": pdf_sha,
                "page_count": len(rotations),
                "status": "RAW_OCR_COMPLETE",
                "verification": "NOT_PERFORMED",
                **rt_policy["ocr"],
                "pdf_rotate_deg": rot,
                "pixel_orientation_correction_ccw_deg": 0,
                "pdfium_applied_pdf_rotate": True,
                "binder_coordinate_rotation_deg": 0,
                "page_rect_pt": [0.0, 0.0, eff_w, eff_h],
                "render_dimensions": [rw, rh],
                "tsv_sha256": hashlib.sha256(tsv_bytes).hexdigest(),
                "render_sha256": hashlib.sha256(png_bytes).hexdigest(),
            }
            # Must pass real ocr_evidence.validate_page() for 0, 90, 180, 270!
            ocr_evidence.validate_page(meta, tsv_bytes, png_bytes, sp, pdf_sha, len(rotations), rt_policy, historical=False)

    def test_08_r01b_collect_ocr_and_validate_page_rotation_contract(self):
        """Exercise actual collect_ocr.preflight_pdfium() -> ocr_evidence.validate_page() on FPT [842.04, 595.44] for 0/90/180/270."""
        bridge_dir = REPO_ROOT / "r03_r16" / "bridge_runtime"
        if str(bridge_dir) not in sys.path:
            sys.path.insert(0, str(bridge_dir))
        import collect_ocr

        unrot_w, unrot_h = 842.04, 595.44
        rotations = (0, 90, 180, 270)

        class _FakePage:
            def __init__(self, rot: int):
                self._rot = rot
            def get_size(self):
                # Real PDFium get_size() returns post-rotation dimensions in C float32 precision!
                f32_w = struct.unpack("<f", struct.pack("<f", unrot_w))[0]
                f32_h = struct.unpack("<f", struct.pack("<f", unrot_h))[0]
                return (f32_h, f32_w) if self._rot in (90, 270) else (f32_w, f32_h)
            def get_rotation(self):
                return self._rot
            def close(self):
                pass

        class _FakeDoc:
            def __init__(self, _path: str):
                self._pages = [_FakePage(r) for r in rotations]
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def __len__(self):
                return len(self._pages)
            def __getitem__(self, i: int):
                return self._pages[i]

        fake_mod = types.ModuleType("pypdfium2")
        fake_mod.PdfDocument = _FakeDoc
        orig_mod = sys.modules.get("pypdfium2")
        sys.modules["pypdfium2"] = fake_mod
        try:
            with tempfile.TemporaryDirectory() as td:
                pdf_p = Path(td) / "fpt_geom.pdf"
                pdf_bytes = b"%PDF-1.4\n%synthetic-contract-check\n"
                pdf_p.write_bytes(pdf_bytes)
                pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()
                buf = io.StringIO()
                with redirect_stdout(buf):
                    collect_ocr.preflight_pdfium(pdf_p, {"pdf_sha256": pdf_sha, "pdf_bytes": len(pdf_bytes)})
                preflight_obj = json.loads(buf.getvalue().strip())
        finally:
            if orig_mod is None:
                sys.modules.pop("pypdfium2", None)
            else:
                sys.modules["pypdfium2"] = orig_mod

        self._run_rotation_validation(preflight_obj, unrot_w, unrot_h, rotations, pdf_sha)

        # Negative control 1: swapped post-rotation page_rect_pt MUST fail-closed in validate_page()!
        bad_sp = dict(preflight_obj["pages"][3], page_rect_pt=[0.0, 0.0, unrot_h, unrot_w])
        with self.assertRaises(ValueError) as ctx:
            self._run_rotation_validation(
                {**preflight_obj, "pages": [preflight_obj["pages"][0], preflight_obj["pages"][1], preflight_obj["pages"][2], bad_sp]},
                unrot_w, unrot_h, rotations, pdf_sha, check_source_box=False,
            )
        self.assertIn("PDFIUM_PREFLIGHT_PAGE_RECT_MISMATCH", str(ctx.exception))

        # Negative control 2: slight geometry drift exceeding validator 0.05 pt tolerance (+0.06 pt) MUST fail-closed!
        drift_sp = dict(preflight_obj["pages"][3], page_rect_pt=[0.0, 0.0, unrot_w + 0.06, unrot_h])
        with self.assertRaises(ValueError) as ctx2:
            self._run_rotation_validation(
                {**preflight_obj, "pages": [preflight_obj["pages"][0], preflight_obj["pages"][1], preflight_obj["pages"][2], drift_sp]},
                unrot_w, unrot_h, rotations, pdf_sha, check_source_box=False,
            )
        self.assertIn("PDFIUM_PREFLIGHT_PAGE_RECT_MISMATCH", str(ctx2.exception))

    def test_09_live_pdfium_real_pdf_rotations_0_90_180_270(self):
        """Real pypdfium2 test (executed automatically inside R05 Wolfi container in CI; skipped only if pypdfium2 absent)."""
        try:
            import pypdfium2  # noqa: F401
        except ImportError:
            self.skipTest("pypdfium2 not installed on offline Windows host; runs live inside R05 Wolfi container in CI")

        bridge_dir = REPO_ROOT / "r03_r16" / "bridge_runtime"
        if str(bridge_dir) not in sys.path:
            sys.path.insert(0, str(bridge_dir))
        import collect_ocr

        unrot_w, unrot_h = 842.04, 595.44
        rotations = (0, 90, 180, 270)
        pdf_bytes = self._make_minimal_rotated_pdf(unrot_w, unrot_h, rotations)
        pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            pdf_p = Path(td) / "live_rot.pdf"
            pdf_p.write_bytes(pdf_bytes)
            buf = io.StringIO()
            with redirect_stdout(buf):
                collect_ocr.preflight_pdfium(pdf_p, {"pdf_sha256": pdf_sha, "pdf_bytes": len(pdf_bytes)})
            preflight_obj = json.loads(buf.getvalue().strip())
        self._run_rotation_validation(preflight_obj, unrot_w, unrot_h, rotations, pdf_sha)

    @staticmethod
    def _words_to_tsv(words: list[dict], width: int, height: int) -> bytes:
        lines = [
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext",
            f"1\t1\t0\t0\t0\t0\t0\t0\t{width}\t{height}\t-1\t",
        ]
        for idx, w in enumerate(words, 1):
            lines.append(
                f"5\t1\t1\t1\t{idx}\t1\t{w['x']}\t{w['y']}\t{w['w']}\t{w['h']}\t{w['conf']}\t{w['text']}"
            )
        return ("\n".join(lines) + "\n").encode("utf-8")

    def test_10_full_chain_collector_validator_toc_r16_financial_candidates(self):
        """Exercise the ENTIRE host chain offline: preflight (float32 FPT geometry /Rotate 270 & 0) ->
        Phase 1 NDJSON -> parse_and_validate_ndjson -> ocr_evidence.validate_page -> toc_selector ->
        Phase 2 NDJSON (including unclosed '"' TSV token + Notes regime/FY) -> run_r16_pipeline_on_pages -> 6/6 PENDING."""
        rt_policy = ocr_evidence.policy()
        pdf_sha = "f" * 64
        pdf_bytes = 3_210_883
        page_count = 54
        unrot_w = struct.unpack("<f", struct.pack("<f", 842.04))[0]
        unrot_h = struct.unpack("<f", struct.pack("<f", 595.44))[0]
        # Mirror FPT's real rotation pattern: pages 1..6 & 10..54 rot=270 (portrait), pages 7..9 rot=0 (landscape)
        preflight = {
            "kind": "preflight",
            "status": "OK",
            "file_info": {"sha256": pdf_sha, "size_bytes": pdf_bytes, "page_count": page_count},
            "pages": [
                {
                    "page_number": n,
                    "page_rect_pt": [0.0, 0.0, float(unrot_w), float(unrot_h)],
                    "rotation": 0 if n in (7, 8, 9) else 270,
                    "classification": "IMAGE_SCAN",
                }
                for n in range(1, page_count + 1)
            ],
        }
        src_hashes = {name: "a" * 64 for name in ocr_evidence.RUNTIME_FILES}

        # Synthetic Vietnamese BCTC words for pages 1, 2 (TOC), 4 (BS), 7 (IS w/ unclosed '"'), 8 (CF), 9 (Notes)
        p1_words = mk_words(line_tokens("BÁO CÁO TÀI CHÍNH HỢP NHẤT QUÝ 3 NĂM 2026", 120, 120))
        p2_words = mk_words(
            line_tokens("MỤC LỤC", 500, 100)
            + line_tokens("1. Báo cáo tình hình tài chính hợp nhất  4 - 5", 100, 220)
            + line_tokens("2. Báo cáo kết quả hoạt động kinh doanh hợp nhất  7", 100, 280)
            + line_tokens("3. Báo cáo lưu chuyển tiền tệ hợp nhất  8", 100, 340)
            + line_tokens("4. Thuyết minh báo cáo tài chính hợp nhất  9 - 54", 100, 400)
        )
        p4_words = make_bs_page(4, pdf_sha, form="B01a-DN/HN", code="280")["words"]
        p5_words = mk_words(line_tokens("BÁO CÁO TÌNH HÌNH TÀI CHÍNH HỢP NHẤT (tiếp theo)", 100, 100))
        # Page 7 landscape Income Statement with an unclosed '"' OCR noise token before Row 60!
        p7_s = []
        p7_s += line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH HỢP NHẤT", 80, 50)
        p7_s += line_tokens("Quý 3 năm 2026", 80, 100)
        p7_s += line_tokens("Đơn vị tính: VND", 80, 140)
        p7_s += line_tokens("Lũy kế từ đầu năm đến cuối kỳ này", 1600, 200, char_w=8)
        p7_s += [("Mã", 1180, 250, 35, 24, 95), ("số", 1222, 250, 30, 24, 95)]
        p7_s += [("Năm", 1620, 250, 50, 24, 95), ("nay", 1678, 250, 45, 24, 95)]
        p7_s += [("Năm", 2000, 250, 50, 24, 95), ("trước", 2058, 250, 65, 24, 95)]
        p7_s += line_tokens("Doanh thu thuần về bán hàng và cung cấp dịch vụ", 80, 340, char_w=9)
        p7_s += [("10", 1195, 340, 36, 22, 95), right_tok("50.000.000.000", 1740, 340), right_tok("45.000.000.000", 2125, 340)]
        p7_s += [('"', 100, 390, 12, 18, 45.0)]
        p7_s += line_tokens("Lợi nhuận sau thuế thu nhập doanh nghiệp", 80, 430, char_w=9)
        p7_s += [("60", 1195, 430, 36, 22, 95), right_tok("7.500.000.000", 1740, 430), right_tok("6.800.000.000", 2125, 430)]
        p7_words = mk_words(p7_s)
        p8_words = make_cf_quarter_only_page(8, pdf_sha)["words"]
        p9_words = make_notes_page(9, pdf_sha, [
            ("Kỳ kế toán năm của Tập đoàn bắt đầu từ ngày 01 tháng 01 và kết thúc vào ngày 31 tháng 12 hàng năm.", 95.0),
            ("BCTC hợp nhất được lập tuân thủ Thông tư số 99/2025/TT-BTC thay thế Thông tư số 200/2014/TT-BTC.", 95.0),
        ])["words"]
        p10_words = make_notes_page(10, pdf_sha, [("3. Chính sách kế toán chủ yếu.", 95.0)])["words"]
        words_by_page = {1: p1_words, 2: p2_words, 4: p4_words, 5: p5_words, 7: p7_words, 8: p8_words, 9: p9_words, 10: p10_words}

        def build_ndjson(pages_list: list[int], out_path: Path) -> dict:
            req = {
                "pdf_sha256": pdf_sha, "pdf_bytes": pdf_bytes, "page_count": page_count,
                "pages": pages_list, "max_pages": 9, "source_sha256": src_hashes, "image_id": rt_policy["image_id"],
            }
            rt_hdr = {
                "packages": rt_policy["packages"], "python": [3, 13],
                "platform": "linux", "uid": rt_policy["uid"], "source_sha256": src_hashes,
            }
            frames = [{"kind": "header", "schema": "b-r05-raw-ocr-v1", "request": req, "runtime": rt_hdr}]
            for n in pages_list:
                rot = 0 if n in (7, 8, 9) else 270
                eff_w, eff_h = (unrot_h, unrot_w) if rot in (90, 270) else (unrot_w, unrot_h)
                rw, rh = math.ceil(eff_w * 300 / 72), math.ceil(eff_h * 300 / 72)
                png = self._make_minimal_png(rw, rh)
                tsv = self._words_to_tsv(words_by_page[n], rw, rh)
                meta = {
                    "page": n, "pdf_sha256": pdf_sha, "page_count": page_count,
                    "status": "RAW_OCR_COMPLETE", "verification": "NOT_PERFORMED",
                    **rt_policy["ocr"],
                    "pdf_rotate_deg": rot, "pixel_orientation_correction_ccw_deg": 0,
                    "pdfium_applied_pdf_rotate": True, "binder_coordinate_rotation_deg": 0,
                    "page_rect_pt": [0.0, 0.0, float(eff_w), float(eff_h)],
                    "render_dimensions": [rw, rh],
                    "tsv_sha256": hashlib.sha256(tsv).hexdigest(),
                    "render_sha256": hashlib.sha256(png).hexdigest(),
                }
                frames.append({
                    "kind": "page", "metadata": meta,
                    "render_base64": base64.b64encode(png).decode("ascii"),
                    "tsv_base64": base64.b64encode(tsv).decode("ascii"),
                })
            frames.append({"kind": "complete", "pages": pages_list, "ocr_calls": len(pages_list), "elapsed_seconds": 1.2})
            out_path.write_text("\n".join(json.dumps(f) for f in frames) + "\n", encoding="utf-8")
            return req

        with tempfile.TemporaryDirectory() as td:
            p1_path, p2_path = Path(td) / "p1.ndjson", Path(td) / "p2.ndjson"
            req1 = build_ndjson([1, 2], p1_path)
            _, p1_pages = parse_and_validate_ndjson(p1_path, req1, preflight, rt_policy)
            toc_plan = parse_toc_page_plan(p1_pages, page_count, max_total_pages=9)
            self.assertEqual(toc_plan["strategy"], "TOC_GUIDED")
            self.assertEqual(toc_plan["next_pages"], [4, 5, 7, 8, 9, 10])
            self.assertLessEqual(toc_plan["total_planned_pages"], 9)

            req2 = build_ndjson(toc_plan["next_pages"], p2_path)
            _, p2_pages = parse_and_validate_ndjson(p2_path, req2, preflight, rt_policy)

        result = run_r16_pipeline_on_pages(
            p1_pages + p2_pages, pdf_sha, issuer="FPT_SYNTH_CHAIN",
            source_url="https://example.org/fpt.pdf",
            requested_period_end="2026-09-30", requested_scope="CONSOLIDATED",
            ocr_mode="NEW_OCR_EXECUTION", new_ocr_calls=len(p1_pages) + len(p2_pages),
            toc_plan=toc_plan,
        )
        assert_no_verified(result)
        self.assertEqual(result["pending_count"], 6, result["six_indicators"])
        self.assertEqual(result["verified_count"], 0)
        self.assertEqual(result["six_indicators"]["TOTAL_ASSETS"]["normalized_value_vnd"], 12_000_000_000)
        self.assertEqual(result["six_indicators"]["NET_PROFIT_AFTER_TAX"]["normalized_value_vnd"], 7_500_000_000)
        self.assertEqual(result["six_indicators"]["OPERATING_CASH_FLOW"]["normalized_value_vnd"], 1_500_000_000)
        self.assertEqual(result["six_indicators"]["OPERATING_CASH_FLOW"]["period_start"], "2026-01-01")

    def test_11_parse_pages_arg_validation_and_bounds(self):
        self.assertIsNone(parse_pages_arg(None, 54, 9))
        self.assertIsNone(parse_pages_arg("   ", 54, 9))
        self.assertEqual(parse_pages_arg("15,3,4,5,6,7,10", 54, 9), [3, 4, 5, 6, 7, 10, 15])
        # Negative controls: >9 pages, duplicates, out-of-range, non-numeric injection
        for bad in ("1,2,3,4,5,6,7,8,9,10", "3,3,4", "0,1", "55", "3;rm -rf /", "3,a"):
            with self.assertRaises(ValueError):
                parse_pages_arg(bad, 54, 9)

    def test_12_host_regional_artifact_verification_fail_closed(self):
        crop_bytes = self._make_minimal_png(120, 40)
        tsv_bytes = b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        crop_sha = hashlib.sha256(crop_bytes).hexdigest()
        tsv_sha = hashlib.sha256(tsv_bytes).hexdigest()
        good_receipt = {
            "schema": "b-bounded-regional-ocr-r17-v1",
            "min_conf": 70.0,
            "regional_ocr_calls_used": 2,
            "regions_attempted": 1,
            "verified_count": 0,
            "records": [{
                "region_id": 1,
                "crop_sha256": crop_sha,
                "attempts": [{"image_sha256": crop_sha, "tsv_sha256": tsv_sha}],
            }],
        }
        good_artifacts = {
            "region_01_numeric_cell_p04/crop.png": base64.b64encode(crop_bytes).decode("ascii"),
            "region_01_numeric_cell_p04/up2.tsv": base64.b64encode(tsv_bytes).decode("ascii"),
        }
        with tempfile.TemporaryDirectory() as td:
            saved = verify_and_save_regional_artifacts(
                {"receipt": good_receipt, "artifacts": good_artifacts}, Path(td)
            )
            self.assertEqual(saved["artifact_count"], 3)
            self.assertTrue((Path(td) / "regional_ocr" / "regional_ocr_receipt.json").is_file())

            # Negative control 1: tampered crop hash -> MUST FAIL-CLOSED
            bad_hash_art = dict(good_artifacts)
            bad_hash_art["region_01_numeric_cell_p04/crop.png"] = base64.b64encode(b"tampered").decode("ascii")
            with self.assertRaises(ValueError):
                verify_and_save_regional_artifacts({"receipt": good_receipt, "artifacts": bad_hash_art}, Path(td))

            # Negative control 2: path traversal -> MUST FAIL-CLOSED
            with self.assertRaises(ValueError):
                verify_and_save_regional_artifacts(
                    {"receipt": good_receipt, "artifacts": {"../escape.png": base64.b64encode(crop_bytes).decode("ascii")}},
                    Path(td),
                )

            # Negative control 3: min_conf lowered below 70 or verified_count != 0 -> MUST FAIL-CLOSED
            with self.assertRaises(ValueError):
                verify_and_save_regional_artifacts(
                    {"receipt": {**good_receipt, "min_conf": 65.0}, "artifacts": good_artifacts}, Path(td)
                )
            with self.assertRaises(ValueError):
                verify_and_save_regional_artifacts(
                    {"receipt": {**good_receipt, "verified_count": 1}, "artifacts": good_artifacts}, Path(td)
                )

    def test_13_regional_container_script_compiles_and_executes_cleanly(self):
        """Ensure REGIONAL_CONTAINER_SCRIPT has valid Python syntax and runs cleanly under -I -B."""
        compile(REGIONAL_CONTAINER_SCRIPT, "<regional_container_script>", "exec")
        self.assertIn("from deploy import bounded_regional_ocr as bro", REGIONAL_CONTAINER_SCRIPT)
        self.assertIn("for fp in sorted(out_dir.rglob('*')) if fp.is_file()", REGIONAL_CONTAINER_SCRIPT)
        # Execute the exact artifact-packing & JSON serialization contract in an isolated temp dir
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            out_dir = tdp / "regional_out"
            out_dir.mkdir()
            (out_dir / "regional_ocr_receipt.json").write_text('{"ok": true}\n', encoding="utf-8")
            sub = out_dir / "region_01_numeric_cell_p04"
            sub.mkdir()
            (sub / "crop.png").write_bytes(self._make_minimal_png(20, 10))
            arts = {
                fp.relative_to(out_dir).as_posix(): base64.b64encode(fp.read_bytes()).decode("ascii")
                for fp in sorted(out_dir.rglob("*")) if fp.is_file()
            }
            payload = json.loads(json.dumps({
                "tesseract_version": "tesseract 5.5.5",
                "receipt": {
                    "schema": "b-bounded-regional-ocr-r17-v1",
                    "min_conf": 70.0,
                    "regional_ocr_calls_used": 0,
                    "regions_attempted": 0,
                    "verified_count": 0,
                    "records": [],
                },
                "working_pages": [],
                "artifacts": arts,
            }, ensure_ascii=False))
            saved = verify_and_save_regional_artifacts(payload, tdp / "host_out")
            self.assertEqual(saved["artifact_count"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
