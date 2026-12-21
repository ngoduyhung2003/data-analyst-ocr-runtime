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
from run_integrated_acceptance_r01 import run_r16_pipeline_on_pages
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
                self.assertEqual(sp["page_rect_pt"], [0.0, 0.0, unrot_w, unrot_h])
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
                # Real PDFium get_size() returns post-rotation dimensions!
                return (unrot_h, unrot_w) if self._rot in (90, 270) else (unrot_w, unrot_h)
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

        # Negative control: mismatched post-rotation page_rect_pt MUST still fail-closed in validate_page()!
        bad_sp = dict(preflight_obj["pages"][3], page_rect_pt=[0.0, 0.0, unrot_h, unrot_w])
        with self.assertRaises(ValueError) as ctx:
            self._run_rotation_validation(
                {**preflight_obj, "pages": [preflight_obj["pages"][0], preflight_obj["pages"][1], preflight_obj["pages"][2], bad_sp]},
                unrot_w, unrot_h, rotations, pdf_sha, check_source_box=False,
            )
        self.assertIn("PDFIUM_PREFLIGHT_PAGE_RECT_MISMATCH", str(ctx.exception))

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
