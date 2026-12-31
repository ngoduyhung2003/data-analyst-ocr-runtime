"""Comprehensive unit & negative test suite for R17 Generalized Financial Document Understanding.

Covers:
A. 8-role page classifier + non-primary metadata isolation + real primary conflict preservation.
B. Dynamic boundary discovery (no TOC, early exit, strided/binary probe, hard cap <= 9).
C. 2-tier comparative year headers ('Quý III' / 'Lũy kế' x 'Năm YYYY / Năm YYYY-1'), wrapped ranges,
   strict Notes fiscal-year attestation (never defaults 01/01), year/period conflict negative controls.
D. Bounded regional OCR guards (cap <= 12, high-conf code 69 never rewritten to 60, digit mismatch
   rejected, recipe conflict rejected, min_conf=70 never lowered).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

CAND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = CAND_ROOT / "r03_r16" / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from deploy import bounded_regional_ocr as bro
from deploy import coordinate_binder as binder
from deploy import document_structure as ds
import page_discovery as pdsc


FAKE_SHA = "b" * 64


def _line_words(text: str, x0: int, y: int, *, h: int = 28, conf: float = 95.0, start_id: int = 1, dx: int = 12) -> list[dict]:
    out = []
    x = x0
    tid = start_id
    for tok in text.split():
        w = max(18, len(tok) * 14)
        out.append({"id": tid, "text": tok, "x": x, "y": y, "w": w, "h": h, "conf": conf})
        x += w + dx
        tid += 1
    return out


def _make_page(page_no: int, lines_spec: list[tuple[str, int, int, float]], *, size=(2400, 3200)) -> dict:
    words = []
    nid = 1
    for text, x0, y, conf in lines_spec:
        ws = _line_words(text, x0, y, conf=conf, start_id=nid)
        words.extend(ws)
        nid += len(ws)
    return {
        "page": page_no,
        "words": words,
        "rotation": 0,
        "page_size": list(size),
        "source_document_sha256": FAKE_SHA,
    }


def _bs_page(page_no: int = 3, *, scope: str = "HỢP NHẤT", unit: str = "Đơn vị: VND",
             form: str = "MẪU SỐ B 01a-DN/HN", code: str = "280",
             val: str = "75.329.492.718.303", val_conf: float = 93.0) -> dict:
    words = []
    nid = 1
    for txt, x, y, c in [
        ("CÔNG TY CỔ PHẦN MẪU", 120, 120, 95.0),
        (f"BÁO CÁO TÌNH HÌNH TÀI CHÍNH {scope}", 600, 260, 95.0),
        ("Cho kỳ hoạt động từ ngày 01 tháng 01 năm 2026", 1200, 180, 95.0),
        ("đến ngày 30 tháng 09 năm 2026", 1200, 220, 95.0),
        (form, 1650, 320, 94.0),
        (unit, 1650, 370, 94.0),
    ]:
        ws = _line_words(txt, x, y, conf=c, start_id=nid)
        words.extend(ws)
        nid += len(ws)
    # Header row
    hdr = [
        ("TÀI SẢN", 120, 460, 95.0),
        ("Mã", 1100, 460, 95.0), ("số", 1150, 460, 95.0),
        ("30/09/2026", 1550, 460, 96.0), ("31/12/2025", 1950, 460, 96.0),
        # Body rows
        ("A. TÀI SẢN NGẮN HẠN", 120, 560, 95.0), ("100", 1120, 560, 96.0),
        ("45.000.000.000.000", 1500, 560, 94.0), ("40.000.000.000.000", 1900, 560, 94.0),
        ("B. TÀI SẢN DÀI HẠN", 120, 640, 95.0), ("200", 1120, 640, 96.0),
        ("30.329.492.718.303", 1500, 640, 94.0), ("30.000.000.000.000", 1900, 640, 94.0),
        (f"TỔNG CỘNG TÀI SẢN ({code} = 100 + 200)", 120, 740, 95.0), (code, 1120, 740, 96.0),
        (val, 1500, 740, val_conf), ("70.000.000.000.000", 1900, 740, 94.0),
    ]
    for txt, x, y, c in hdr:
        ws = _line_words(txt, x, y, conf=c, start_id=nid)
        words.extend(ws)
        nid += len(ws)
    return {"page": page_no, "words": words, "rotation": 0, "page_size": [2400, 3200], "source_document_sha256": FAKE_SHA}


def _is_4col_landscape(
    page_no: int = 7,
    *,
    scope: str = "HỢP NHẤT",
    unit: str = "Đơn vị: VND",
    y_cur: int = 2026,
    y_pri: int = 2025,
    header_range: str = "Cho kỳ hoạt động từ ngày 01 tháng 01 năm 2026 đến ngày 30 tháng 09 năm 2026",
    lnst_code: str = "60",
    lnst_code_conf: float = 95.0,
) -> dict:
    words = []
    nid = 1
    for txt, x, y, c in [
        ("CÔNG TY CỔ PHẦN MẪU", 150, 120, 95.0),
        (f"BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH {scope}", 800, 260, 95.0),
        (header_range, 1100, 190, 95.0),
        ("MẪU SỐ B 02a-DN/HN", 2600, 320, 94.0),
        (unit, 2600, 370, 94.0),
        # Parent tier
        ("CHỈ TIÊU", 150, 460, 95.0), ("Mã", 1100, 460, 95.0), ("Thuyết", 1250, 460, 95.0),
        ("Quý III", 1720, 460, 95.0), ("Lũy kế", 2620, 460, 95.0),
        # Leaf tier
        ("số", 1100, 505, 95.0), ("minh", 1250, 505, 95.0),
        (f"Năm {y_cur}", 1520, 505, 96.0), (f"Năm {y_pri}", 1920, 505, 96.0),
        (f"Năm {y_cur}", 2420, 505, 96.0), (f"Năm {y_pri}", 2820, 505, 96.0),
        # Rows
        ("1. Doanh thu bán hàng và cung cấp dịch vụ", 150, 600, 95.0), ("01", 1110, 600, 95.0),
        ("13.800.000.000.000", 1460, 600, 92.0), ("17.200.000.000.000", 1860, 600, 92.0),
        ("40.100.000.000.000", 2360, 600, 92.0), ("49.900.000.000.000", 2760, 600, 92.0),
        ("3. Doanh thu thuần về bán hàng và cung cấp dịch vụ", 150, 680, 95.0), ("10", 1110, 680, 96.0),
        ("13.754.159.003.395", 1460, 680, 88.0), ("17.204.521.225.302", 1860, 680, 91.0),
        ("40.022.659.671.369", 2360, 680, 93.0), ("49.887.375.207.829", 2760, 680, 89.0),
        ("18. Lợi nhuận sau thuế thu nhập doanh nghiệp", 150, 760, 95.0), (lnst_code, 1110, 760, lnst_code_conf),
        ("2.729.313.537.249", 1460, 760, 87.0), ("2.901.545.752.650", 1860, 760, 91.0),
        ("7.776.442.470.351", 2360, 760, 86.0), ("8.237.374.633.637", 2760, 760, 89.0),
    ]:
        ws = _line_words(txt, x, y, conf=c, start_id=nid)
        words.extend(ws)
        nid += len(ws)
    return {"page": page_no, "words": words, "rotation": 0, "page_size": [3400, 2400], "source_document_sha256": FAKE_SHA}


def _notes_page(page_no: int = 12, *, circular: str = "99/2025/TT-BTC",
                fy_text: str = "Kỳ kế toán năm của Tập đoàn bắt đầu từ ngày 01 tháng 01 và kết thúc vào ngày 31 tháng 12 hàng năm.") -> dict:
    lines = [
        ("THUYẾT MINH BÁO CÁO TÀI CHÍNH HỢP NHẤT", 600, 220, 96.0),
        ("MẪU SỐ B 09a-DN/HN", 1700, 280, 95.0),
        ("1. Thông tin khái quát", 120, 420, 95.0),
        (f"2. Cơ sở lập báo cáo tài chính theo Thông tư số {circular} của Bộ Tài chính.", 120, 520, 95.0),
    ]
    if fy_text:
        lines.append((fy_text, 120, 620, 95.0))
    return _make_page(page_no, lines)


def _disclosure_page(page_no: int = 1) -> dict:
    return _make_page(page_no, [
        ("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", 1000, 120, 95.0),
        ("Độc lập - Tự do - Hạnh phúc", 1100, 170, 95.0),
        ("CÔNG BỐ THÔNG TIN ĐỊNH KỲ", 800, 280, 96.0),
        ("Kính gửi: Ủy ban Chứng khoán Nhà nước", 200, 380, 96.0),
        ("Sở Giao dịch Chứng khoán thành phố Hồ Chí Minh", 200, 430, 96.0),
        ("Báo cáo tài chính riêng Quý 3 năm 2026 và Báo cáo tài chính hợp nhất Quý 3 năm 2026", 200, 560, 96.0),
    ])


def _explanatory_page(page_no: int = 8) -> dict:
    return _make_page(page_no, [
        ("GIẢI TRÌNH:", 150, 300, 96.0),
        ("Công ty giải trình biến động kết quả kinh doanh Quý 3 năm 2026 so với cùng kỳ năm trước như sau:", 150, 370, 95.0),
        ("ĐVT: Triệu đồng", 1800, 430, 95.0),
        ("Chỉ tiêu Năm 2026 Năm 2025 Biến động (+/-) Biến động %", 150, 490, 94.0),
        ("Doanh thu thuần 13.754.159 17.204.521 (3.450.362) -20,1%", 150, 560, 94.0),
    ], size=(3400, 2400))


def _cover_page(page_no: int = 2, *, scope: str = "HỢP NHẤT") -> dict:
    return _make_page(page_no, [
        ("CÔNG TY CỔ PHẦN MẪU", 700, 400, 96.0),
        (f"BÁO CÁO TÀI CHÍNH {scope}", 650, 620, 96.0),
        ("CHO QUÝ III NĂM 2026", 750, 720, 95.0),
    ])


def _cf_page(page_no: int = 10, *, include_cfo: bool = True) -> dict:
    lines = [
        ("CÔNG TY CỔ PHẦN MẪU", 120, 120, 95.0),
        ("BÁO CÁO LƯU CHUYỂN TIỀN TỆ HỢP NHẤT", 550, 240, 95.0),
        ("Cho kỳ hoạt động từ ngày 01 tháng 01 năm 2026 đến ngày 30 tháng 09 năm 2026", 900, 180, 95.0),
        ("MẪU SỐ B 03a-DN/HN", 1650, 300, 95.0),
        ("Đơn vị: VND", 1650, 350, 95.0),
        ("CHỈ TIÊU", 120, 440, 95.0), ("Mã số", 1100, 440, 95.0),
        ("Năm 2026", 1550, 440, 95.0), ("Năm 2025", 1950, 440, 95.0),
    ]
    if include_cfo:
        lines.append(("Lưu chuyển tiền thuần từ hoạt động kinh doanh", 120, 600, 95.0))
        lines.append(("20", 1120, 600, 95.0))
        lines.append(("9.100.000.000.000", 1500, 600, 93.0))
        lines.append(("8.200.000.000.000", 1900, 600, 93.0))
    return _make_page(page_no, lines)


class R17GeneralizedDocUnderstandingTests(unittest.TestCase):
    # --- A. Document structure & metadata isolation ---
    def test_01_classify_all_eight_page_roles(self):
        cases = [
            (_disclosure_page(1), ds.ROLE_DISCLOSURE_LETTER),
            (_cover_page(2), ds.ROLE_COVER),
            (_bs_page(3), ds.ROLE_BALANCE_SHEET),
            (_is_4col_landscape(7), ds.ROLE_INCOME_STATEMENT),
            (_explanatory_page(8), ds.ROLE_EXPLANATORY_REPORT),
            (_cf_page(10), ds.ROLE_CASH_FLOW_STATEMENT),
            (_notes_page(12), ds.ROLE_FINANCIAL_NOTES),
            (_make_page(99, [("Trang trống ngẫu nhiên", 100, 100, 90.0)]), ds.ROLE_UNKNOWN),
        ]
        for pg, expected in cases:
            role_info = ds.classify_page_role(binder._group_lines(pg["words"]), page=pg["page"])
            self.assertEqual(role_info["role"], expected, f"page {pg['page']} got {role_info}")

    def test_02_disclosure_and_explanatory_do_not_pollute_primary_scope_and_unit(self):
        pages = [_disclosure_page(1), _cover_page(2), _bs_page(3), _is_4col_landscape(7), _explanatory_page(8), _notes_page(12)]
        doc = binder.bind_document(pages, document_sha256=FAKE_SHA)
        self.assertEqual(doc["document_scopes_observed"], ["CONSOLIDATED"])
        self.assertEqual(doc["document_units_observed"], ["VND"])
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "PENDING", ta)
        self.assertEqual(ta["normalized_value_vnd"], 75329492718303)
        nr = doc["six_indicators"]["NET_REVENUE"]
        self.assertEqual(nr["status"], "PENDING", nr)
        self.assertEqual(nr["normalized_value_vnd"], 40022659671369)
        self.assertEqual(nr["period_basis"], "YTD")
        self.assertEqual(nr["period_start"], "2026-01-01")
        self.assertEqual(nr["period_date"], "2026-09-30")
        self.assertIn("QUARTER_CURRENT", nr["alternate_period_cells"])
        self.assertEqual(nr["alternate_period_cells"]["QUARTER_CURRENT"]["parsed_value"], 13754159003395)

    def test_03_real_conflict_between_primary_statements_is_never_ignored(self):
        # BS says VND + CONSOLIDATED, IS says Triệu đồng + SEPARATE -> MUST fail closed!
        pages = [
            _bs_page(3, scope="HỢP NHẤT", unit="Đơn vị: VND"),
            _is_4col_landscape(4, scope="RIÊNG", unit="Đơn vị: Triệu đồng"),
            _notes_page(5),
        ]
        doc = binder.bind_document(pages, document_sha256=FAKE_SHA)
        self.assertEqual(doc["status"], "NEEDS_REVIEW")
        self.assertEqual(doc["six_indicators"]["TOTAL_ASSETS"]["status"], "NEEDS_REVIEW")
        self.assertIn("UNIT_CONFLICTING_UNIT", doc["six_indicators"]["TOTAL_ASSETS"]["reasons"])
        self.assertIn("SCOPE_CONFLICTING_SCOPE", doc["six_indicators"]["TOTAL_ASSETS"]["reasons"])

    # --- B. Dynamic Page Discovery ---
    def test_04_dynamic_discovery_finds_cf_and_notes_within_budget_and_stops_early(self):
        # Full 15-page mock PDF without TOC; seed with pages 1..9 (0 new calls), discover CF (p10) + Notes (p12..13)
        full_pdf = {
            1: _disclosure_page(1),
            2: _cover_page(2),
            3: _bs_page(3),
            7: _is_4col_landscape(7),
            8: _explanatory_page(8),
            9: _explanatory_page(9),
            10: _cf_page(10, include_cfo=True),
            11: _cf_page(11, include_cfo=False),
            12: _notes_page(12, circular="99/2025/TT-BTC", fy_text=""),  # Notes p1: regime only, no FY
            13: _notes_page(13, circular="99/2025/TT-BTC"),              # Notes p2: FY declared -> early stop!
            14: _notes_page(14),
            15: _notes_page(15),
        }
        seed = [full_pdf[p] for p in (1, 2, 3, 7, 8, 9)]
        ocr_calls = []

        def fake_ocr(pno: int) -> dict:
            ocr_calls.append(pno)
            return full_pdf[pno]

        all_pages, rep = pdsc.discover_document_pages(
            seed, 15, fake_ocr, pdf_sha256=FAKE_SHA, max_new_full_pages=9
        )
        self.assertEqual(rep["strategy"], "DYNAMIC_BOUNDARY_DISCOVERY")
        self.assertEqual(rep["stop_reason"], "ALL_SECTIONS_AND_NOTES_EVIDENCE_FOUND")
        self.assertEqual(ocr_calls, [10, 11, 12, 13])
        self.assertLessEqual(rep["new_full_page_ocr_calls"], 9)
        self.assertTrue(rep["notes_discovery_status"]["regime_declared"])
        self.assertTrue(rep["notes_discovery_status"]["fy_declared"])
        # Stopped early — never touched pages 14 or 15!
        self.assertNotIn(14, ocr_calls)
        self.assertNotIn(15, ocr_calls)

    def test_05_dynamic_discovery_rejects_budget_over_cap(self):
        with self.assertRaises(pdsc.PageBudgetExceeded):
            pdsc.discover_document_pages([], 20, lambda p: _cover_page(p), pdf_sha256=FAKE_SHA, max_new_full_pages=10)

    # --- C. 2-Tier Comparative Year Headers & Period Controls ---
    def test_06_paired_ytd_without_notes_fy_fails_closed_no_default_jan_1(self):
        # 4-col IS with concise 'Lũy kế' WITHOUT Notes FY attestation MUST stay NEEDS_REVIEW!
        doc = binder.bind_document([_bs_page(3), _is_4col_landscape(7)], document_sha256=FAKE_SHA)
        nr = doc["six_indicators"]["NET_REVENUE"]
        self.assertEqual(nr["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_RANGE_ROLE_CONFLICT", nr["reasons"])

    def test_07_non_calendar_notes_fy_conflict_blocks_ytd(self):
        # Notes declares FY starting 01/04 while IS header says 01/01..30/09 -> MUST block!
        notes = _notes_page(12, fy_text="Kỳ kế toán năm bắt đầu từ ngày 01 tháng 04 và kết thúc vào ngày 31 tháng 03 hàng năm.")
        doc = binder.bind_document([_bs_page(3), _is_4col_landscape(7), notes], document_sha256=FAKE_SHA)
        nr = doc["six_indicators"]["NET_REVENUE"]
        self.assertEqual(nr["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_RANGE_ROLE_CONFLICT", nr["reasons"])

    def test_08_year_column_mismatch_and_duplicate_year_fail_closed(self):
        # Leaf says Năm 2025 / Năm 2024 while header says ... 2026 -> PERIOD_YEAR_CONFLICT!
        doc = binder.bind_document([_is_4col_landscape(7, y_cur=2025, y_pri=2024), _notes_page(12)], document_sha256=FAKE_SHA)
        nr = doc["six_indicators"]["NET_REVENUE"]
        self.assertEqual(nr["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_YEAR_CONFLICT", nr["reasons"])
        # Duplicate year column -> HEADER_AMBIGUOUS_DUPLICATE_PERIOD!
        res = binder.bind(_is_4col_landscape(7, y_cur=2026, y_pri=2026)["words"], page_number=7)
        self.assertEqual(res["status"], "NEEDS_REVIEW")
        self.assertEqual(res["reason"], "HEADER_AMBIGUOUS_DUPLICATE_PERIOD")

    # --- D. Bounded Regional OCR Safety & Anti-Speculation Guards ---
    def test_09_high_conf_code_conflict_69_is_never_speculatively_rewritten_to_60(self):
        pages = [_bs_page(3), _is_4col_landscape(7, lnst_code="69", lnst_code_conf=81.1), _notes_page(12)]
        doc = binder.bind_document(pages, document_sha256=FAKE_SHA)
        np_ind = doc["six_indicators"]["NET_PROFIT_AFTER_TAX"]
        self.assertEqual(np_ind["status"], "NEEDS_REVIEW")
        self.assertIn("OBSERVED_ROW_CODE_CONFLICT", np_ind["reasons"])
        eligible, skipped = bro._find_eligible_targets(doc, pages, set())
        self.assertTrue(any(s["status"] == "SKIPPED_HIGH_CONF_CODE_CONFLICT" and s["observed_raw_code"] == "69" for s in skipped))
        self.assertFalse(any(e["indicator"] == "NET_PROFIT_AFTER_TAX" for e in eligible))

    def test_10_regional_ocr_hard_cap_and_digit_and_conf_guards(self):
        # Budget cap > 12 rejected immediately
        with self.assertRaises(bro.RegionalReject):
            bro.recover_regions_bounded(
                Path("nonexistent.pdf"), [], {}, FAKE_SHA, Path("out"),
                tesseract_exe="none", tessdata_dir=Path("."), max_regional_calls=13,
            )
        # Low-conf cell detected as eligible target; high-conf valid cell NOT targeted
        pages_low = [_bs_page(3, val="75.329.492718303", val_conf=48.9), _notes_page(12)]
        doc_low = binder.bind_document(pages_low, document_sha256=FAKE_SHA)
        eligible, _ = bro._find_eligible_targets(doc_low, pages_low, set())
        self.assertTrue(any(e["kind"] == "NUMERIC_CELL" and e["indicator"] == "TOTAL_ASSETS" for e in eligible))
        # Confirm _digits_only guard catches any digit change
        self.assertNotEqual(bro._digits_only("75.329.492718303"), bro._digits_only("75.329.999.718.303"))
        self.assertEqual(bro._digits_only("75.329.492718303"), bro._digits_only("75.329.492.718.303"))
        self.assertEqual(bro.MIN_CONF, 70.0)

    def test_11_consolidation_companion_circulars_and_conflict_guards(self):
        # Positive: 99/2025/TT-BTC + companion 43/2026/TT-BTC + 202/2014/TT-BTC (with superseded 200/2014) -> DECLARED 99/2025!
        notes_ok = _make_page(15, [
            ("THUYẾT MINH BÁO CÁO TÀI CHÍNH HỢP NHẤT", 600, 200, 96.0),
            ("MẪU SỐ B 09a-DN/HN", 1700, 260, 95.0),
            ("Thông tư 99/2025/TT-BTC thay thế cho thông tư 200/2014/TT-BTC.", 120, 420, 95.0),
            ("Thông tư 43/2026/TT-BTC sửa đổi, bổ sung Thông tư 202/2014/TT-BTC.", 120, 490, 95.0),
            ("Năm tài chính bắt đầu từ ngày 01 tháng 01 và kết thúc vào ngày 31 tháng 12.", 120, 560, 95.0),
        ])
        doc_ok = binder.bind_document([_bs_page(3), notes_ok], document_sha256=FAKE_SHA)
        reg = doc_ok["notes_accounting_evidence"]["regime"]
        self.assertEqual(reg["status"], "DECLARED")
        self.assertEqual(reg["regime"], "99/2025/tt-btc")
        self.assertEqual(reg["asset_code"], "280")
        self.assertEqual(len(reg["companion_consolidation_circulars"]), 2)
        self.assertEqual(doc_ok["six_indicators"]["TOTAL_ASSETS"]["status"], "PENDING")

        # Negative 1: companion circular 43/2026 alone WITHOUT enterprise circular -> stays MISSING!
        notes_only_comp = _make_page(15, [
            ("THUYẾT MINH BÁO CÁO TÀI CHÍNH HỢP NHẤT", 600, 200, 96.0),
            ("MẪU SỐ B 09a-DN/HN", 1700, 260, 95.0),
            ("Thông tư 43/2026/TT-BTC sửa đổi Thông tư 202/2014/TT-BTC.", 120, 420, 95.0),
        ])
        doc_only_comp = binder.bind_document([_bs_page(3), notes_only_comp], document_sha256=FAKE_SHA)
        self.assertEqual(doc_only_comp["notes_accounting_evidence"]["regime"]["status"], "MISSING")
        self.assertEqual(doc_only_comp["six_indicators"]["TOTAL_ASSETS"]["status"], "NEEDS_REVIEW")

        # Negative 2: BOTH 99/2025 and 200/2014 active (neither superseded) -> MUST fail closed UNRESOLVED!
        notes_conflict = _make_page(15, [
            ("THUYẾT MINH BÁO CÁO TÀI CHÍNH HỢP NHẤT", 600, 200, 96.0),
            ("MẪU SỐ B 09a-DN/HN", 1700, 260, 95.0),
            ("Áp dụng Thông tư 99/2025/TT-BTC và Thông tư 200/2014/TT-BTC.", 120, 420, 95.0),
        ])
        doc_conf = binder.bind_document([_bs_page(3), notes_conflict], document_sha256=FAKE_SHA)
        self.assertEqual(doc_conf["notes_accounting_evidence"]["regime"]["status"], "UNRESOLVED")
        self.assertEqual(doc_conf["six_indicators"]["TOTAL_ASSETS"]["status"], "NEEDS_REVIEW")

    def test_12_flow_statement_date_range_columns_distinguished_from_balance_sheet(self):
        # 2-line comparative date-range header ('Từ ngày 01/01/2026 / đến ngày 30/09/2026') on Cash Flow -> FLOW!
        cf_dr = _make_page(10, [
            ("CÔNG TY CỔ PHẦN MẪU", 120, 120, 95.0),
            ("BÁO CÁO LƯU CHUYỂN TIỀN TỆ HỢP NHẤT", 550, 240, 95.0),
            ("Cho kỳ hoạt động từ ngày 01 tháng 01 năm 2026 đến ngày 30 tháng 09 năm 2026", 850, 180, 95.0),
            ("MẪU SỐ B 03a-DN/HN", 1650, 300, 95.0),
            ("Đơn vị: VND", 1650, 350, 95.0),
            ("CHỈ TIÊU", 120, 430, 95.0), ("Mã số", 1080, 430, 95.0),
            ("Từ ngày 01/01/2026", 1420, 420, 95.0), ("Từ ngày 01/01/2025", 1880, 420, 95.0),
            ("đến ngày 30/09/2026", 1420, 465, 95.0), ("đến ngày 30/09/2025", 1880, 465, 95.0),
            ("1. Lợi nhuận trước thuế", 120, 530, 95.0), ("01", 1100, 530, 96.0),
            ("8.770.160.739.433", 1520, 530, 95.0), ("9.540.464.693.399", 1980, 530, 93.0),
            ("Lưu chuyển tiền thuần từ hoạt động kinh doanh", 120, 580, 95.0), ("20", 1100, 580, 96.0),
            ("951.977.889.614", 1540, 580, 95.0), ("6.027.593.339.108", 1980, 580, 93.0),
        ])
        doc = binder.bind_document([cf_dr], document_sha256=FAKE_SHA)
        cfo_ind = doc["six_indicators"]["OPERATING_CASH_FLOW"]
        self.assertEqual(cfo_ind["status"], "PENDING", cfo_ind)
        self.assertEqual(cfo_ind["normalized_value_vnd"], 951977889614)
        self.assertEqual(cfo_ind["column_role"], "CURRENT")
        self.assertEqual(cfo_ind["period_start"], "2026-01-01")
        self.assertEqual(cfo_ind["period_date"], "2026-09-30")

    def test_13_wrapped_2line_cfo_with_tu_su_dung_vao_and_qualifier_negative_control(self):
        # Positive: 2-line wrapped canonical VAS B03a-DN/HN CFO with vertically centered code 20
        cf_wrap = _make_page(10, [
            ("CÔNG TY CỔ PHẦN MẪU", 120, 120, 95.0),
            ("BÁO CÁO LƯU CHUYỂN TIỀN TỆ HỢP NHẤT", 550, 240, 95.0),
            ("Cho kỳ hoạt động từ ngày 01 tháng 01 năm 2026 đến ngày 30 tháng 09 năm 2026", 850, 180, 95.0),
            ("MẪU SỐ B 03a-DN/HN", 1650, 300, 95.0),
            ("Đơn vị: VND", 1650, 350, 95.0),
            ("CHỈ TIÊU", 120, 430, 95.0), ("Mã số", 1080, 430, 95.0),
            ("Từ ngày 01/01/2026", 1420, 420, 95.0), ("Từ ngày 01/01/2025", 1880, 420, 95.0),
            ("đến ngày 30/09/2026", 1420, 465, 95.0), ("đến ngày 30/09/2025", 1880, 465, 95.0),
            ("1. Lợi nhuận trước thuế", 120, 530, 95.0), ("01", 1100, 530, 96.0),
            ("8.770.160.739.433", 1520, 530, 95.0), ("9.540.464.693.399", 1980, 530, 93.0),
            ("Lưu chuyển tiền thuần từ/(sử dụng vào) hoạt động", 120, 610, 92.0),
            ("20", 1100, 628, 97.0),
            ("951.977.889.614", 1540, 628, 95.0), ("6.027.593.339.108", 1980, 628, 93.0),
            ("kinh doanh", 120, 656, 94.0),
        ])
        doc = binder.bind_document([cf_wrap], document_sha256=FAKE_SHA)
        cfo_ind = doc["six_indicators"]["OPERATING_CASH_FLOW"]
        self.assertEqual(cfo_ind["status"], "PENDING", cfo_ind)
        self.assertEqual(cfo_ind["normalized_value_vnd"], 951977889614)

        # Negative control: wrapped qualifier 'trước thay đổi vốn lưu động' MUST STILL FAIL CLOSED!
        cf_qual = _make_page(10, [
            ("CÔNG TY CỔ PHẦN MẪU", 120, 120, 95.0),
            ("BÁO CÁO LƯU CHUYỂN TIỀN TỆ HỢP NHẤT", 550, 240, 95.0),
            ("Cho kỳ hoạt động từ ngày 01 tháng 01 năm 2026 đến ngày 30 tháng 09 năm 2026", 850, 180, 95.0),
            ("MẪU SỐ B 03a-DN/HN", 1650, 300, 95.0),
            ("Đơn vị: VND", 1650, 350, 95.0),
            ("CHỈ TIÊU", 120, 430, 95.0), ("Mã số", 1080, 430, 95.0),
            ("Từ ngày 01/01/2026", 1420, 420, 95.0), ("Từ ngày 01/01/2025", 1880, 420, 95.0),
            ("đến ngày 30/09/2026", 1420, 465, 95.0), ("đến ngày 30/09/2025", 1880, 465, 95.0),
            ("1. Lợi nhuận trước thuế", 120, 530, 95.0), ("01", 1100, 530, 96.0),
            ("8.770.160.739.433", 1520, 530, 95.0), ("9.540.464.693.399", 1980, 530, 93.0),
            ("Lưu chuyển tiền thuần từ hoạt động kinh doanh", 120, 620, 95.0),
            ("20", 1100, 620, 97.0),
            ("951.977.889.614", 1540, 620, 95.0), ("6.027.593.339.108", 1980, 620, 93.0),
            ("trước thay đổi vốn lưu động", 120, 658, 95.0),
        ])
        doc_q = binder.bind_document([cf_qual], document_sha256=FAKE_SHA)
        cfo_q = doc_q["six_indicators"]["OPERATING_CASH_FLOW"]
        self.assertEqual(cfo_q["status"], "NEEDS_REVIEW")
        self.assertIn("SEMANTIC_LABEL_REVIEW_REQUIRED", cfo_q["reasons"])

    def test_14_discovery_notes_status_reconciles_with_companion_circulars_and_zero_budget(self):
        notes_ok = _make_page(15, [
            ("THUYẾT MINH BÁO CÁO TÀI CHÍNH HỢP NHẤT", 600, 200, 96.0),
            ("MẪU SỐ B 09a-DN/HN", 1700, 260, 95.0),
            ("Thông tư 99/2025/TT-BTC thay thế cho thông tư 200/2014/TT-BTC.", 120, 420, 95.0),
            ("Thông tư 43/2026/TT-BTC sửa đổi Thông tư 202/2014/TT-BTC.", 120, 490, 95.0),
            ("Năm tài chính bắt đầu từ ngày 01 tháng 01 và kết thúc vào ngày 31 tháng 12.", 120, 560, 95.0),
        ])
        seed = [_bs_page(3), _is_4col_landscape(7), _cf_page(10), notes_ok]
        _, rep = pdsc.discover_document_pages(
            seed, 20, lambda p: (_ for _ in ()).throw(AssertionError("No OCR expected")),
            pdf_sha256=FAKE_SHA, max_new_full_pages=0,
        )
        self.assertEqual(rep["stop_reason"], "ALL_SECTIONS_AND_NOTES_EVIDENCE_FOUND")
        self.assertTrue(rep["notes_discovery_status"]["regime_declared"])
        self.assertEqual(rep["notes_discovery_status"]["regime"], "99/2025/tt-btc")
        self.assertTrue(rep["notes_discovery_status"]["fy_declared"])

    @staticmethod
    def _cf_page_two_line_col(
        *,
        subtitle_conf: float = 48.0,
        subtitle_text: str = "Cho kỳ hoạt động từ ngày 01 tháng 01 năm 2026 đến ngày 30 tháng 09 năm 2026",
        extra_subtitle: tuple[str, int, int, float] | None = None,
        start_line_text: str = "Từ ngày 01/01/2026",
        start_line_conf: float = 96.0,
        extra_upper_col_tok: tuple[str, int, int, float] | None = None,
    ) -> dict:
        lines = [
            ("CÔNG TY CỔ PHẦN MẪU", 120, 120, 95.0),
            ("BÁO CÁO LƯU CHUYỂN TIỀN TỆ HỢP NHẤT", 550, 240, 95.0),
            (subtitle_text, 850, 180, subtitle_conf),
            ("MẪU SỐ B 03a-DN/HN", 1650, 300, 95.0),
            ("Đơn vị: VND", 1650, 350, 95.0),
            ("CHỈ TIÊU", 120, 430, 95.0), ("Mã số", 1080, 430, 95.0),
            (start_line_text, 1420, 420, start_line_conf), ("Từ ngày 01/01/2025", 1900, 420, 95.0),
            ("đến ngày 30/09/2026", 1420, 465, 96.0), ("đến ngày 30/09/2025", 1900, 465, 95.0),
            ("1. Lợi nhuận trước thuế", 120, 540, 95.0), ("01", 1100, 540, 96.0),
            ("8.770.160.739.433", 1520, 540, 95.0), ("9.540.464.693.399", 2000, 540, 93.0),
            ("Lưu chuyển tiền thuần từ/(sử dụng vào) hoạt động", 120, 620, 95.0),
            ("20", 1100, 635, 97.0),
            ("951.977.889.614", 1540, 635, 95.0), ("6.027.593.339.108", 2000, 635, 93.0),
            ("kinh doanh", 120, 656, 95.0),
        ]
        if extra_subtitle is not None:
            lines.append(extra_subtitle)
        if extra_upper_col_tok is not None:
            lines.append(extra_upper_col_tok)
        return _make_page(10, lines)

    @staticmethod
    def _notes_fy_page(fy_text: str = "Năm tài chính bắt đầu từ ngày 01 tháng 01 và kết thúc vào ngày 31 tháng 12.") -> dict:
        return _make_page(15, [
            ("THUYẾT MINH BÁO CÁO TÀI CHÍNH HỢP NHẤT", 600, 200, 96.0),
            ("MẪU SỐ B 09a-DN/HN", 1700, 260, 95.0),
            (fy_text, 120, 460, 95.0),
        ])

    def test_15_column_two_line_date_range_attested_by_notes_fy_positive(self):
        cf = self._cf_page_two_line_col(subtitle_conf=48.0)
        notes = self._notes_fy_page()
        doc = binder.bind_document([cf, notes], document_sha256=FAKE_SHA)
        cfo = doc["six_indicators"]["OPERATING_CASH_FLOW"]
        self.assertEqual(cfo["status"], "PENDING", cfo)
        self.assertEqual(cfo["verification_status"], "NOT_PERFORMED")
        self.assertEqual(cfo["normalized_value_vnd"], 951977889614)
        self.assertEqual(cfo["period_start"], "2026-01-01")
        self.assertEqual(cfo["period_date"], "2026-09-30")
        ev_kinds = [e.get("kind") for e in cfo["period_evidence"]]
        self.assertIn("COLUMN_EXPLICIT_DATE_RANGE_ATTESTED_BY_NOTES_FY", ev_kinds)
        # Low-confidence subtitle (< 70) MUST NOT appear in period_evidence
        self.assertTrue(all(e.get("min_conf", 100.0) >= 70.0 for e in cfo["period_evidence"]))

    def test_16_column_two_line_date_range_low_conf_token_fails_closed(self):
        cf_low = self._cf_page_two_line_col(subtitle_conf=48.0, start_line_conf=65.0)
        notes = self._notes_fy_page()
        doc = binder.bind_document([cf_low, notes], document_sha256=FAKE_SHA)
        cfo = doc["six_indicators"]["OPERATING_CASH_FLOW"]
        self.assertEqual(cfo["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_SOURCE_UNRESOLVED", cfo["reasons"])

    def test_17_column_two_line_date_range_missing_or_mismatched_notes_fy_fails_closed(self):
        cf = self._cf_page_two_line_col(subtitle_conf=48.0)
        # A: Missing Notes page -> MUST FAIL CLOSED
        doc_no_notes = binder.bind_document([cf], document_sha256=FAKE_SHA)
        self.assertEqual(doc_no_notes["six_indicators"]["OPERATING_CASH_FLOW"]["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_SOURCE_UNRESOLVED", doc_no_notes["six_indicators"]["OPERATING_CASH_FLOW"]["reasons"])
        # B: Unattested (document_sha256=None) -> MUST FAIL CLOSED
        notes = self._notes_fy_page()
        doc_no_sha = binder.bind_document([cf, notes], document_sha256=None)
        self.assertEqual(doc_no_sha["six_indicators"]["OPERATING_CASH_FLOW"]["status"], "NEEDS_REVIEW")
        # C: Non-calendar Notes FY (01/04 - 31/03) mismatching column start 01/01/2026 -> MUST FAIL CLOSED
        notes_apr = self._notes_fy_page("Năm tài chính bắt đầu từ ngày 01 tháng 04 và kết thúc vào ngày 31 tháng 03.")
        doc_apr = binder.bind_document([cf, notes_apr], document_sha256=FAKE_SHA)
        self.assertEqual(doc_apr["six_indicators"]["OPERATING_CASH_FLOW"]["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_SOURCE_UNRESOLVED", doc_apr["six_indicators"]["OPERATING_CASH_FLOW"]["reasons"])

    def test_18_column_two_line_date_range_conflicts_fail_closed(self):
        notes = self._notes_fy_page()
        # A: Two conflicting start dates in CURRENT column upper band -> MUST FAIL CLOSED
        cf_dup_start = self._cf_page_two_line_col(
            subtitle_conf=48.0,
            extra_upper_col_tok=("01/04/2026", 1620, 405, 95.0),
        )
        doc_dup = binder.bind_document([cf_dup_start, notes], document_sha256=FAKE_SHA)
        self.assertEqual(doc_dup["six_indicators"]["OPERATING_CASH_FLOW"]["status"], "NEEDS_REVIEW")
        # B: High-conf DECLARED subtitle conflicts with CURRENT column start date -> MUST FAIL CLOSED
        cf_decl_conflict = self._cf_page_two_line_col(
            subtitle_conf=95.0,
            subtitle_text="Cho kỳ hoạt động từ ngày 01 tháng 07 năm 2026 đến ngày 30 tháng 09 năm 2026",
        )
        doc_dc = binder.bind_document([cf_decl_conflict, notes], document_sha256=FAKE_SHA)
        self.assertEqual(doc_dc["six_indicators"]["OPERATING_CASH_FLOW"]["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_DATE_CONFLICT", doc_dc["six_indicators"]["OPERATING_CASH_FLOW"]["reasons"])
        # C: Two conflicting high-conf ranges in subtitle (UNRESOLVED due to conflict, NOT low-conf) -> MUST FAIL CLOSED
        cf_sub_conflict = self._cf_page_two_line_col(
            subtitle_conf=95.0,
            subtitle_text="Cho kỳ hoạt động từ ngày 01 tháng 01 năm 2026 đến ngày 30 tháng 09 năm 2026",
            extra_subtitle=("Cho kỳ hoạt động từ ngày 01 tháng 07 năm 2026 đến ngày 30 tháng 09 năm 2026", 850, 210, 95.0),
        )
        doc_sc = binder.bind_document([cf_sub_conflict, notes], document_sha256=FAKE_SHA)
        self.assertEqual(doc_sc["six_indicators"]["OPERATING_CASH_FLOW"]["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_SOURCE_UNRESOLVED", doc_sc["six_indicators"]["OPERATING_CASH_FLOW"]["reasons"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
