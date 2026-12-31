#!/usr/bin/env python3
"""Comprehensive R07 test suite: positive, negative, adversarial, multi-signal header,
Notes separation, document scope inheritance, period continuation, independent cell
validation, scan-skew compensation, raw-token immutability, and sandbox adapter schema."""
from __future__ import annotations

import copy
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "deploy") not in sys.path:
    sys.path.insert(0, str(ROOT / "deploy"))

import coordinate_binder as b


def mk_words(specs: list[tuple[str, int, int, int, int, float]]) -> list[dict]:
    return [
        {"id": idx, "text": t, "x": x, "y": y, "w": w, "h": h, "conf": float(c)}
        for idx, (t, x, y, w, h, c) in enumerate(specs, 1)
    ]


def line_tokens(text: str, x0: int, y: int, h: int = 28, conf: float = 95.0, gap: int = 12) -> list[tuple[str, int, int, int, int, float]]:
    out = []
    x = x0
    for tok in text.split():
        w = max(20, len(tok) * 14)
        out.append((tok, x, y, w, h, conf))
        x += w + gap
    return out


def assert_no_verified(obj) -> None:
    if isinstance(obj, dict):
        for k in ("status", "verification", "verification_status"):
            if obj.get(k) == "VERIFIED":
                raise AssertionError(f"Forbidden VERIFIED value at key {k}")
        for v in obj.values():
            assert_no_verified(v)
    elif isinstance(obj, list):
        for item in obj:
            assert_no_verified(item)


def bs_page_two_col_header(
    *,
    form_text: str = "Mẫu số B 01a - DN",
    regime_text: str = "(Kèm theo Thông tư số 99/2025/TT-BTC",
    date_line: str = "Tại ngày 30 tháng 09 năm 2026",
    quarter_line: str = "Quý 3 Năm 2026",
    scope_line: str | None = None,
    merged_header: bool = False,
    include_body: bool = True,
    close_code: str = "280",
    close_conf: float = 92.0,
    open_conf: float = 92.0,
) -> list[dict]:
    specs: list[tuple[str, int, int, int, int, float]] = []
    # Two-column Vietnamese header: company left (x=100..620), form/regime right (x=1300..1850)
    specs += line_tokens("CÔNG TY CỔ PHẦN ABC", 100, 80, conf=95.0)
    specs += line_tokens(form_text, 1300, 80, conf=95.0)
    specs += line_tokens("Địa chỉ Hà Nội", 100, 130, conf=95.0)
    specs += line_tokens(regime_text, 1300, 130, conf=94.0)
    title = f"BÁO CÁO TÌNH HÌNH TÀI CHÍNH {scope_line}" if scope_line else "BÁO CÁO TÌNH HÌNH TÀI CHÍNH"
    specs += line_tokens(title, 500, 210, conf=95.0)
    if quarter_line:
        specs += line_tokens(quarter_line, 700, 260, conf=96.0)
    if date_line:
        specs += line_tokens(date_line, 620, 310, conf=96.0)
    specs += line_tokens("Đơn vị tính: VND", 1450, 360, conf=95.0)

    # Table header
    if merged_header:
        specs += [
            ("TÀI", 100, 420, 50, 30, 95), ("SẢN", 160, 420, 55, 30, 95),
            ("Mãsố", 880, 420, 80, 30, 75),
            ("TM", 1000, 420, 45, 30, 90),
            ("SÓCUÓIQUÝ", 1150, 420, 210, 30, 82),
            ("SÓ", 1440, 420, 45, 30, 85), ("ĐÀẦUNĂM", 1495, 420, 170, 30, 52),
        ]
    else:
        specs += [
            ("TÀI", 100, 420, 50, 30, 95), ("SẢN", 160, 420, 55, 30, 95),
            ("Mã", 870, 420, 40, 30, 95), ("số", 920, 420, 35, 30, 95),
            ("TM", 1000, 420, 45, 30, 90),
            ("Số", 1140, 420, 35, 30, 95), ("cuối", 1185, 420, 60, 30, 95), ("quý", 1255, 420, 55, 30, 95),
            ("Số", 1440, 420, 35, 30, 95), ("đầu", 1485, 420, 55, 30, 95), ("năm", 1550, 420, 60, 30, 95),
        ]

    if include_body:
        specs += [
            ("Tài", 100, 520, 45, 28, 95), ("sản", 155, 520, 50, 28, 95), ("ngắn", 215, 520, 65, 28, 95), ("hạn", 290, 520, 50, 28, 95),
            ("100", 895, 520, 50, 28, 96),
            ("2.000.000", 1180, 520, 140, 28, 95), ("1.500.000", 1480, 520, 140, 28, 95),
            ("Tài", 100, 590, 45, 28, 95), ("sản", 155, 590, 50, 28, 95), ("dài", 215, 590, 45, 28, 95), ("hạn", 270, 590, 50, 28, 95),
            ("200", 895, 590, 50, 28, 96),
            ("3.000.000", 1180, 590, 140, 28, 95), ("2.500.000", 1480, 590, 140, 28, 95),
            ("TỔNG", 100, 670, 75, 28, 95), ("CỘNG", 185, 670, 75, 28, 95), ("TÀI", 270, 670, 50, 28, 95), ("SẢN", 330, 670, 55, 28, 95),
            (close_code, 895, 670, 50, 28, 96),
            ("5.000.000", 1180, 670, 140, 28, close_conf), ("4.000.000", 1480, 670, 140, 28, open_conf),
        ]
    return mk_words(specs)


class R07RecoveryTests(unittest.TestCase):
    # --- 1. Multi-signal header recognition & negative single-signal rejections ---
    def test_01_multisignal_merged_header_with_body_corroboration_passes(self):
        words = bs_page_two_col_header(scope_line="RIÊNG", merged_header=True, include_body=True)
        doc = b.bind_document([{"page": 1, "words": words, "page_size": (2000, 2600)}])
        assert_no_verified(doc)
        self.assertEqual(doc["pages"][0]["status"], "PENDING")
        norms = doc["pages"][0]["header"]["header_normalizations"]
        self.assertTrue(any(n["rule"] == "VN_MERGED_LEAF_EXACT_CONCAT" for n in norms))
        self.assertTrue(any(n["rule"] == "VN_MERGED_LEAF_OCR_DOUBLE_VOWEL" for n in norms))
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "PENDING")
        self.assertEqual(ta["normalized_value_vnd"], 5_000_000)
        self.assertEqual(ta["row_code"], "280")
        self.assertEqual(ta["period_date"], "2026-09-30")

    def test_02_single_signal_merged_header_without_body_rejected_fail_closed(self):
        # Negative control: merged OCR header words WITHOUT aligned coded numeric body rows MUST be rejected!
        words = bs_page_two_col_header(scope_line="RIÊNG", merged_header=True, include_body=False)
        res = b.bind(words, page_size=(2000, 2600), page_number=1)
        assert_no_verified(res)
        self.assertEqual(res["status"], "NEEDS_REVIEW")
        self.assertEqual(res["reason"], "HEADER_UNRESOLVED")

    def test_03_multisignal_ocr_code_anchor_misi_corroborated_passes(self):
        specs = (
            line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH RIÊNG", 200, 80)
            + line_tokens("Kỳ kế toán từ ngày 01/01/2026 đến ngày 30/09/2026", 200, 140)
            + line_tokens("Đơn vị tính: VND", 1400, 190)
            + [
                ("CHỈ", 100, 260, 50, 28, 95), ("TIÊU", 160, 260, 60, 28, 95),
                ("Misi", 900, 260, 65, 28, 84),
                ("TM", 1020, 260, 45, 28, 93),
                ("Lay", 1220, 250, 55, 28, 89), ("kế", 1285, 250, 35, 28, 97),
                ("từ", 1330, 250, 30, 28, 97), ("đầu", 1370, 250, 50, 28, 97),
                ("năm", 1430, 250, 55, 28, 97), ("đến", 1495, 250, 45, 28, 97),
                ("cuối", 1550, 250, 50, 28, 97), ("quý", 1610, 250, 45, 28, 97),
                ("Năm", 1200, 310, 55, 28, 96), ("nay", 1265, 310, 45, 28, 97),
                ("Năm", 1500, 310, 55, 28, 96), ("trước", 1565, 310, 70, 28, 97),
                # 3 corroborated VAS coded rows
                ("Doanh", 100, 400, 70, 28, 96), ("thu", 180, 400, 40, 28, 96), ("thuần", 230, 400, 65, 28, 96),
                ("10", 915, 400, 35, 28, 96), ("100.000", 1200, 400, 110, 28, 92), ("80.000", 1500, 400, 100, 28, 92),
                ("Giá", 100, 460, 45, 28, 96), ("vốn", 155, 460, 45, 28, 96),
                ("11", 915, 460, 35, 28, 96), ("60.000", 1200, 460, 100, 28, 92), ("50.000", 1500, 460, 100, 28, 92),
                ("Lợi", 100, 520, 45, 28, 96), ("nhuận", 155, 520, 70, 28, 96), ("sau", 235, 520, 45, 28, 96), ("thuế", 290, 520, 55, 28, 96),
                ("60", 915, 520, 35, 28, 96), ("25.000", 1200, 520, 100, 28, 92), ("20.000", 1500, 520, 100, 28, 92),
            ]
        )
        doc = b.bind_document([{"page": 1, "words": mk_words(specs), "page_size": (2000, 2600)}])
        assert_no_verified(doc)
        self.assertEqual(doc["pages"][0]["status"], "PENDING")
        norms = [n["rule"] for n in doc["pages"][0]["header"]["header_normalizations"]]
        self.assertIn("MULTI_SIGNAL_SINGLE_MASO_OCR", norms)
        self.assertIn("VN_YTD_PARENT_EXACT_SUFFIX_OCR_PREFIX", norms)
        self.assertEqual(doc["six_indicators"]["NET_REVENUE"]["status"], "PENDING")
        self.assertEqual(doc["six_indicators"]["NET_REVENUE"]["normalized_value_vnd"], 100_000)
        self.assertEqual(doc["six_indicators"]["NET_PROFIT_AFTER_TAX"]["status"], "PENDING")
        self.assertEqual(doc["six_indicators"]["NET_PROFIT_AFTER_TAX"]["normalized_value_vnd"], 25_000)

    def test_04_single_signal_misi_without_aligned_codes_rejected(self):
        # Negative control: 'Misi' with < 3 vertically aligned VAS codes below MUST fail closed!
        specs = (
            line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH RIÊNG", 200, 80)
            + line_tokens("Đơn vị tính: VND", 1400, 190)
            + [
                ("CHỈ", 100, 260, 50, 28, 95), ("TIÊU", 160, 260, 60, 28, 95),
                ("Misi", 900, 260, 65, 28, 84),
                ("Năm", 1200, 260, 55, 28, 96), ("nay", 1265, 260, 45, 28, 97),
                ("Năm", 1500, 260, 55, 28, 96), ("trước", 1565, 260, 70, 28, 97),
                ("Doanh", 100, 400, 70, 28, 96), ("thu", 180, 400, 40, 28, 96),
                ("10", 915, 400, 35, 28, 96), ("100.000", 1200, 400, 110, 28, 92), ("80.000", 1500, 400, 100, 28, 92),
            ]
        )
        res = b.bind(mk_words(specs), page_size=(2000, 2600), page_number=1)
        self.assertEqual(res["status"], "NEEDS_REVIEW")
        self.assertEqual(res["reason"], "HEADER_CODE_ANCHOR_MISSING")

    def test_05_stacked_ma_dollar0_without_body_rejected_and_with_body_passes(self):
        base_hdr = (
            line_tokens("BÁO CÁO LƯU CHUYỂN TIỀN TỆ RIÊNG", 200, 80)
            + line_tokens("Kỳ kế toán từ ngày 01/01/2026 đến ngày 30/09/2026", 200, 140)
            + line_tokens("Đơn vị tính: VND", 1400, 190)
            + [
                ("Mã", 900, 250, 45, 36, 97),
                ("$0", 906, 294, 32, 20, 92),
                ("Năm", 1200, 300, 55, 28, 96), ("nay", 1265, 308, 45, 28, 96),
                ("Năm", 1500, 300, 55, 28, 96), ("trước", 1565, 300, 70, 28, 96),
            ]
        )
        # Without body -> REJECTED
        res_empty = b.bind(mk_words(base_hdr), page_size=(2000, 2600), page_number=1)
        self.assertEqual(res_empty["status"], "NEEDS_REVIEW")
        self.assertEqual(res_empty["reason"], "HEADER_CODE_ANCHOR_MISSING")

        # With >=3 corroborated coded rows -> PASSES
        body = [
            ("Lợi", 100, 400, 45, 28, 96), ("nhuận", 155, 400, 70, 28, 96),
            ("01", 906, 400, 35, 28, 96), ("50.000", 1200, 400, 100, 28, 94), ("40.000", 1500, 400, 100, 28, 94),
            ("Khấu", 100, 460, 60, 28, 96), ("hao", 170, 460, 45, 28, 96),
            ("02", 906, 460, 35, 28, 96), ("10.000", 1200, 460, 100, 28, 94), ("9.000", 1500, 460, 100, 28, 94),
            ("Lưu", 100, 520, 45, 28, 96), ("chuyển", 155, 520, 75, 28, 96), ("tiền", 240, 520, 45, 28, 96),
            ("thuần", 295, 520, 65, 28, 96), ("từ", 370, 520, 30, 28, 96), ("hoạt", 410, 520, 50, 28, 96),
            ("động", 470, 520, 55, 28, 96), ("kinh", 535, 520, 50, 28, 96), ("doanh", 595, 520, 65, 28, 96),
            ("20", 906, 520, 35, 28, 96), ("(15.000)", 1190, 520, 120, 28, 93), ("12.000", 1500, 520, 100, 28, 93),
        ]
        doc = b.bind_document([{"page": 1, "words": mk_words(base_hdr + body), "page_size": (2000, 2600)}])
        self.assertEqual(doc["pages"][0]["status"], "PENDING")
        ocf = doc["six_indicators"]["OPERATING_CASH_FLOW"]
        self.assertEqual(ocf["status"], "PENDING")
        self.assertEqual(ocf["normalized_value_vnd"], -15_000)

    def test_06_lay_ke_alone_without_tu_dau_nam_cannot_confirm_ytd(self):
        # Negative control preserving DA03-F04: 'Lay kế' alone (missing 'từ đầu năm') MUST NOT confirm YTD!
        specs = (
            line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH RIÊNG", 200, 80)
            + line_tokens("Kỳ kế toán từ ngày 01/01/2026 đến ngày 30/09/2026", 200, 140)
            + line_tokens("Đơn vị tính: VND", 1400, 190)
            + [
                ("Mã", 870, 310, 40, 28, 95), ("số", 920, 310, 35, 28, 95),
                ("Lay", 1300, 250, 55, 28, 95), ("kế", 1365, 250, 35, 28, 95),
                ("Năm", 1200, 310, 55, 28, 96), ("nay", 1265, 310, 45, 28, 97),
                ("Năm", 1500, 310, 55, 28, 96), ("trước", 1565, 310, 70, 28, 97),
                ("Doanh", 100, 400, 70, 28, 96), ("thu", 180, 400, 40, 28, 96), ("thuần", 230, 400, 65, 28, 96),
                ("10", 900, 400, 35, 28, 96), ("100.000", 1200, 400, 110, 28, 92), ("80.000", 1500, 400, 100, 28, 92),
            ]
        )
        doc = b.bind_document([{"page": 1, "words": mk_words(specs), "page_size": (2000, 2600)}])
        # Should bind as plain CURRENT/PRIOR (not YTD_CURRENT because 'Lay kế' lacks 'từ đầu năm')
        roles = [c["role"] for c in doc["pages"][0]["header"]["columns"]]
        self.assertEqual(roles, ["CURRENT", "PRIOR"])

    def test_07_low_conf_ytd_parent_livy_fails_da03_f02_period_header_check(self):
        # Preserves DA03-F02: even when 'Livy kế từ đầu năm...' binds the header, conf=21.2 < 70 MUST block PENDING!
        specs = (
            line_tokens("BÁO CÁO LƯU CHUYỂN TIỀN TỆ RIÊNG", 200, 80)
            + line_tokens("Kỳ kế toán từ ngày 01/01/2026 đến ngày 30/09/2026", 200, 140)
            + line_tokens("Đơn vị tính: VND", 1400, 190)
            + [
                ("Mã", 870, 310, 40, 28, 95), ("số", 920, 310, 35, 28, 95),
                ("Livy", 1220, 250, 55, 28, 21.2), ("kế", 1285, 250, 35, 28, 97),
                ("từ", 1330, 250, 30, 28, 97), ("đầu", 1370, 250, 50, 28, 97),
                ("năm", 1430, 250, 55, 28, 97),
                ("Năm", 1200, 310, 55, 28, 96), ("nay", 1265, 310, 45, 28, 97),
                ("Năm", 1500, 310, 55, 28, 96), ("trước", 1565, 310, 70, 28, 97),
                ("Lưu", 100, 400, 45, 28, 96), ("chuyển", 155, 400, 75, 28, 96), ("tiền", 240, 400, 45, 28, 96),
                ("thuần", 295, 400, 65, 28, 96), ("từ", 370, 400, 30, 28, 96), ("hoạt", 410, 400, 50, 28, 96),
                ("động", 470, 400, 55, 28, 96), ("kinh", 535, 400, 50, 28, 96), ("doanh", 595, 400, 65, 28, 96),
                ("20", 900, 400, 35, 28, 96), ("(15.000)", 1190, 400, 120, 28, 93), ("12.000", 1500, 400, 100, 28, 93),
            ]
        )
        doc = b.bind_document([{"page": 1, "words": mk_words(specs), "page_size": (2000, 2600)}])
        ocf = doc["six_indicators"]["OPERATING_CASH_FLOW"]
        self.assertEqual(ocf["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_HEADER_EVIDENCE_INSUFFICIENT", ocf["reasons"])
        self.assertIsNone(ocf["normalized_value_vnd"])

    # --- 2. Document-level reporting scope inheritance & conflict/low-conf guards ---
    def test_08_cover_page_scope_inherited_when_unambiguous_and_high_conf(self):
        cover = mk_words(
            line_tokens("CÔNG TY CỔ PHẦN XYZ", 200, 120)
            + line_tokens("BÁO CÁO TÀI CHÍNH RIÊNG", 400, 800, h=60, conf=94.0)
            + line_tokens("1. Báo cáo tình hình tài chính Mẫu số B01a - DN", 200, 1200)
            + line_tokens("4. Thuyết minh báo cáo tài chính Mẫu số B09a - DN", 200, 1320)
        )
        bs = bs_page_two_col_header(scope_line=None)
        doc = b.bind_document([
            {"page": 1, "words": cover, "page_size": (2000, 2600)},
            {"page": 2, "words": bs, "page_size": (2000, 2600)},
        ])
        assert_no_verified(doc)
        self.assertEqual(doc["document_scopes_observed"], ["SEPARATE"])
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "PENDING")
        self.assertEqual(ta["scope"], "SEPARATE")
        self.assertEqual(ta["scope_source"], "DOCUMENT_LEVEL_INHERITED")

    def test_09_cover_page_scope_low_conf_rejected(self):
        cover = mk_words(line_tokens("BÁO CÁO TÀI CHÍNH RIÊNG", 400, 800, h=60, conf=45.0))
        bs = bs_page_two_col_header(scope_line=None)
        doc = b.bind_document([
            {"page": 1, "words": cover, "page_size": (2000, 2600)},
            {"page": 2, "words": bs, "page_size": (2000, 2600)},
        ])
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "NEEDS_REVIEW")
        self.assertIn("SCOPE_MISSING_SCOPE", ta["reasons"])

    def test_10_cover_scope_conflict_with_statement_fails_closed(self):
        cover = mk_words(line_tokens("BÁO CÁO TÀI CHÍNH RIÊNG", 400, 800, h=60, conf=95.0))
        bs = bs_page_two_col_header(scope_line="HỢP NHẤT")
        doc = b.bind_document([
            {"page": 1, "words": cover, "page_size": (2000, 2600)},
            {"page": 2, "words": bs, "page_size": (2000, 2600)},
        ])
        self.assertEqual(doc["status"], "NEEDS_REVIEW")
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "NEEDS_REVIEW")
        self.assertIn("SCOPE_CONFLICTING_SCOPE", ta["reasons"])

    # --- 3. Period / date / repeated-header continuation linkage ---
    def test_11_contiguous_repeated_header_same_statement_inherits_point_date(self):
        p1 = bs_page_two_col_header(scope_line="RIÊNG", date_line="Tại ngày 30 tháng 09 năm 2026", quarter_line="Quý 3 Năm 2026")
        # Page 2 repeats header with '(tiếp theo)' and 'Quý 3 Năm 2026' without repeating 'Tại ngày...'
        p2_specs = (
            line_tokens("BÁO CÁO TÌNH HÌNH TÀI CHÍNH", 500, 200)
            + line_tokens("Quý 3 Năm 2026", 700, 250)
            + line_tokens("(tiếp theo)", 720, 300)
            + line_tokens("Đơn vị tính: VND", 1450, 350)
            + [
                ("Mã", 870, 420, 40, 30, 95), ("số", 920, 420, 35, 30, 95),
                ("SO", 1140, 420, 35, 30, 43.0), ("CUÓI", 1185, 420, 60, 30, 92.0), ("QUÝ", 1255, 420, 55, 30, 96.0),
                ("SÓ", 1440, 420, 35, 30, 92.0), ("ĐÀU", 1485, 420, 55, 30, 90.0), ("NĂM", 1550, 420, 60, 30, 96.0),
                ("A.", 100, 520, 30, 28, 94), ("NỢ", 140, 520, 45, 28, 94), ("PHẢI", 195, 520, 60, 28, 94), ("TRẢ", 265, 520, 50, 28, 94),
                ("300", 895, 520, 50, 28, 96),
                ("1.200.000", 1180, 520, 140, 28, 91.0), ("900.000", 1480, 520, 120, 28, 45.0),
            ]
        )
        doc = b.bind_document([
            {"page": 1, "words": p1, "page_size": (2000, 2600)},
            {"page": 2, "words": mk_words(p2_specs), "page_size": (2000, 2600)},
        ])
        assert_no_verified(doc)
        tl = doc["six_indicators"]["TOTAL_LIABILITIES"]
        self.assertEqual(tl["status"], "PENDING")
        self.assertEqual(tl["normalized_value_vnd"], 1_200_000)
        self.assertEqual(tl["period_date"], "2026-09-30")
        self.assertEqual(tl["row_status"], "NEEDS_REVIEW")
        self.assertEqual(tl["sibling_cells_status"]["OPEN"]["status"], "NEEDS_REVIEW")

    def test_12_repeated_header_conflicting_year_fails_closed(self):
        p1 = bs_page_two_col_header(scope_line="RIÊNG", date_line="Tại ngày 30 tháng 09 năm 2026", quarter_line="Quý 3 Năm 2026")
        p2 = bs_page_two_col_header(scope_line="RIÊNG", date_line="", quarter_line="Quý 3 Năm 2025", close_code="300")
        # Swap row 280 -> 300 label (ONLY on row y == 670, leaving title/header untouched)
        for w in p2:
            if w["y"] != 670:
                continue
            if w["text"] == "TỔNG":
                w["text"] = "NỢ"
            elif w["text"] == "CỘNG":
                w["text"] = "PHẢI"
            elif w["text"] == "TÀI":
                w["text"] = "TRẢ"
            elif w["text"] == "SẢN":
                w["text"] = ""
        p2 = [w for w in p2 if w["text"]]
        doc = b.bind_document([
            {"page": 1, "words": p1, "page_size": (2000, 2600)},
            {"page": 2, "words": p2, "page_size": (2000, 2600)},
        ])
        tl = doc["six_indicators"]["TOTAL_LIABILITIES"]
        self.assertEqual(tl["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_SOURCE_UNRESOLVED", tl["reasons"])

    def test_13_low_conf_core_header_token_still_blocked_da03_f02(self):
        # 'SO' is optional prefix, but 'CUÓI' or 'QUÝ' is core -> conf=55 on 'QUÝ' MUST still fail closed!
        specs = bs_page_two_col_header(scope_line="RIÊNG")
        for w in specs:
            if w["text"] == "quý":
                w["conf"] = 55.0
        doc = b.bind_document([{"page": 1, "words": specs, "page_size": (2000, 2600)}])
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_HEADER_EVIDENCE_INSUFFICIENT", ta["reasons"])

    # --- 4. Independent cell-level validation vs row-anchor / low-conf target cell ---
    def test_14_independent_cell_allows_clean_close_when_open_low_conf(self):
        words = bs_page_two_col_header(scope_line="RIÊNG", close_conf=91.0, open_conf=42.0)
        doc = b.bind_document([{"page": 1, "words": words, "page_size": (2000, 2600)}])
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "PENDING")
        self.assertEqual(ta["normalized_value_vnd"], 5_000_000)
        self.assertEqual(ta["row_status"], "NEEDS_REVIEW")
        self.assertEqual(ta["sibling_cells_status"]["OPEN"]["status"], "NEEDS_REVIEW")

    def test_15_low_conf_target_cell_never_passes_and_emits_diagnostic(self):
        words = bs_page_two_col_header(scope_line="RIÊNG", close_conf=33.4, open_conf=95.0)
        doc = b.bind_document([{"page": 1, "words": words, "page_size": (2000, 2600)}])
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "NEEDS_REVIEW")
        self.assertIn("CELL_STATUS_TOKEN_AMBIGUOUS_OR_LOW_CONF", ta["reasons"])
        self.assertIsNone(ta["raw_value"])
        self.assertIsNone(ta["normalized_value_vnd"])
        self.assertIsNotNone(ta["rejected_cell_diagnostic"])
        self.assertAlmostEqual(ta["rejected_cell_diagnostic"]["confidence"], 33.4)

    def test_16_low_conf_row_code_anchor_still_blocks_even_if_target_cell_clean(self):
        words = bs_page_two_col_header(scope_line="RIÊNG", close_conf=95.0, open_conf=95.0)
        for w in words:
            if w["text"] == "280":
                w["conf"] = 50.0
        doc = b.bind_document([{"page": 1, "words": words, "page_size": (2000, 2600)}])
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "NEEDS_REVIEW")
        self.assertIn("ROW_STATUS_ROW_ANCHOR_AMBIGUOUS_OR_LOW_CONF", ta["reasons"])

    # --- 5. Notes vs primary statement separation ---
    def test_17_notes_page_never_pollutes_statement_scope_unit_or_tables(self):
        bs = bs_page_two_col_header(scope_line="RIÊNG")
        notes = mk_words(
            line_tokens("CÔNG TY CỔ PHẦN ABC", 100, 80)
            + line_tokens("Mẫu số B 09a - DN", 1300, 80)
            + line_tokens("BẢN THUYẾT MINH BÁO CÁO TÀI CHÍNH", 400, 200)
            + line_tokens("Báo cáo kết quả hoạt động kinh doanh hợp nhất", 100, 500)
            + line_tokens("Đơn vị tính: USD", 100, 560)
            # Even if a Note contains a sub-table with Mã số / Số cuối quý / code 10, it must NOT bind as primary!
            + [
                ("Mã", 870, 700, 40, 28, 95), ("số", 920, 700, 35, 28, 95),
                ("Số", 1140, 700, 35, 28, 95), ("cuối", 1185, 700, 60, 28, 95), ("quý", 1255, 700, 55, 28, 95),
                ("Số", 1440, 700, 35, 28, 95), ("đầu", 1485, 700, 55, 28, 95), ("năm", 1550, 700, 60, 28, 95),
                ("Doanh", 100, 800, 70, 28, 95), ("thu", 180, 800, 40, 28, 95), ("thuần", 230, 800, 65, 28, 95),
                ("10", 895, 800, 40, 28, 95), ("999.999", 1180, 800, 120, 28, 95), ("888.888", 1480, 800, 120, 28, 95),
            ]
        )
        doc = b.bind_document([
            {"page": 1, "words": bs, "page_size": (2000, 2600)},
            {"page": 2, "words": notes, "page_size": (2000, 2600)},
        ])
        assert_no_verified(doc)
        self.assertEqual(doc["document_scopes_observed"], ["SEPARATE"])
        self.assertEqual(doc["document_units_observed"], ["VND"])
        self.assertEqual(doc["pages"][1]["metadata"]["statement_type"], "NOTES")
        self.assertEqual(doc["pages"][1]["reason"], "NOTES_PAGE_NON_PRIMARY_STATEMENT")
        self.assertEqual(doc["pages"][1]["rows"], [])
        self.assertEqual(doc["six_indicators"]["TOTAL_ASSETS"]["status"], "PENDING")
        self.assertEqual(doc["six_indicators"]["NET_REVENUE"]["status"], "NEEDS_REVIEW")
        self.assertEqual(doc["six_indicators"]["NET_REVENUE"]["reasons"], ["INDICATOR_NOT_FOUND"])

    # --- 6. Mild flatbed scan-skew compensation & extreme-skew rejection ---
    def test_18_mild_scan_skew_recovers_wide_row_without_mutating_bboxes(self):
        # Synthesize a +0.012 slope (~0.69 deg) skewed wide KQKD page
        slope = 0.012
        base = (
            line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH RIÊNG", 300, 100)
            + line_tokens("Kỳ kế toán từ ngày 01/01/2026 đến ngày 30/09/2026", 300, 160)
            + line_tokens("Đơn vị tính: VND", 2200, 210)
            + [
                ("CHỈ", 100, 300, 50, 28, 95), ("TIÊU", 160, 300, 60, 28, 95),
                ("Mã", 1100, 300, 40, 28, 95), ("số", 1150, 300, 35, 28, 95),
                ("Quý", 1550, 280, 50, 28, 95), ("3", 1610, 280, 20, 28, 95),
                ("Lũy", 2150, 280, 50, 28, 95), ("kế", 2210, 280, 35, 28, 95),
                ("từ", 2255, 280, 30, 28, 95), ("đầu", 2295, 280, 50, 28, 95), ("năm", 2355, 280, 55, 28, 95),
                ("Năm", 1420, 340, 55, 28, 96), ("nay", 1485, 340, 45, 28, 96),
                ("Năm", 1740, 340, 55, 28, 96), ("trước", 1805, 340, 70, 28, 96),
                ("Năm", 2100, 340, 55, 28, 96), ("nay", 2165, 340, 45, 28, 96),
                ("Năm", 2420, 340, 55, 28, 96), ("trước", 2485, 340, 70, 28, 96),
            ]
        )
        # Add 6 skewed body rows so slope estimator has ample chains
        for r_idx, (lbl, code, v1, v2, v3, v4) in enumerate([
            ("Doanh thu bán hàng và cung cấp dịch vụ", "01", "10.000", "9.000", "30.000", "25.000"),
            ("Các khoản giảm trừ doanh thu", "02", "1.000", "500", "2.000", "1.000"),
            ("Doanh thu thuần bán hàng và cung cấp dịch vụ", "10", "9.000", "8.500", "28.000", "24.000"),
            ("Giá vốn hàng bán", "11", "4.000", "4.000", "12.000", "11.000"),
            ("Lợi nhuận gộp về bán hàng và cung cấp dịch vụ", "20", "5.000", "4.500", "16.000", "13.000"),
            ("Lợi nhuận sau thuế thu nhập doanh nghiệp", "60", "2.000", "1.800", "7.500", "6.000"),
        ]):
            ry = 440 + r_idx * 70
            base += line_tokens(lbl, 100, ry, h=28, conf=95.0)
            base += [
                (code, 1120, ry, 36, 28, 96),
                (v1, 1440, ry, 95, 28, 93),
                (v2, 1760, ry, 95, 28, 93),
                (v3, 2120, ry, 95, 28, 93),
                (v4, 2440, ry, 95, 28, 93),
            ]
        skewed = [(t, x, int(round(y + slope * x)), w, h, c) for (t, x, y, w, h, c) in base]
        words = mk_words(skewed)
        orig_snapshot = copy.deepcopy(words)
        doc = b.bind_document([{"page": 1, "words": words, "page_size": (3000, 2200)}])
        assert_no_verified(doc)
        # Raw input list must remain 100% untouched!
        self.assertEqual(words, orig_snapshot)
        self.assertGreater(doc["pages"][0]["rotation"]["estimated_skew_slope"], 0.008)
        nr = doc["six_indicators"]["NET_REVENUE"]
        npat = doc["six_indicators"]["NET_PROFIT_AFTER_TAX"]
        self.assertEqual(nr["status"], "PENDING")
        self.assertEqual(nr["normalized_value_vnd"], 28_000)
        self.assertEqual(npat["status"], "PENDING")
        self.assertEqual(npat["normalized_value_vnd"], 7_500)
        # Raw bbox preserved identically to skewed input!
        tok_28k = next(w for w in orig_snapshot if w["text"] == "28.000")
        self.assertEqual(nr["bbox_raw"], [tok_28k["x"], tok_28k["y"], tok_28k["w"], tok_28k["h"]])
        self.assertEqual(nr["bbox_normalized"], nr["bbox_raw"])

    def test_19_code_only_never_matches_indicator_without_label(self):
        # Requirement #5: never identify indicator by code alone!
        words = bs_page_two_col_header(scope_line="RIÊNG")
        for w in words:
            if w["text"] in ("TỔNG", "CỘNG", "TÀI", "SẢN") and w["y"] == 670:
                w["text"] = "KHÁC"
        doc = b.bind_document([{"page": 1, "words": words, "page_size": (2000, 2600)}])
        ta = doc["six_indicators"]["TOTAL_ASSETS"]
        self.assertEqual(ta["status"], "NEEDS_REVIEW")
        self.assertEqual(ta["reasons"], ["INDICATOR_NOT_FOUND"])

    def test_20_raw_tokens_never_mutated_by_bind_document(self):
        words = bs_page_two_col_header(scope_line="RIÊNG", merged_header=True)
        snap = copy.deepcopy(words)
        doc = b.bind_document([{"page": 1, "words": words, "page_size": (2000, 2600)}])
        self.assertEqual(words, snap)
        # Header raw token text preserved verbatim inside bound header
        close_toks = doc["pages"][0]["header"]["CLOSE"]
        self.assertEqual([t["text"] for t in close_toks], ["SÓCUÓIQUÝ"])

    def test_21_sandbox_adapter_schema_compatibility(self):
        adapter_path = ROOT.parent / "b_real_doc_sandbox_r01_prep" / "real_doc_sandbox_adapter.py"
        if not adapter_path.is_file():
            self.skipTest("Standalone candidate run without sibling prep dir")
        spec = importlib.util.spec_from_file_location("real_doc_sandbox_adapter", str(adapter_path))
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        words = bs_page_two_col_header(scope_line="RIÊNG", merged_header=True)
        rec = {
            "page": 1,
            "words": words,
            "tsv": "",
            "pdf_rotate_deg": 0,
            "pdfium_applied_pdf_rotate": True,
            "pixel_orientation_correction_ccw_deg": 0,
            "binder_coordinate_rotation_deg": 0,
            "render_dimensions": [2000, 2600],
            "ocr_seconds": 0.1,
            "self_vmhwm_kib": 1024,
            "tesseract_vmhwm_kib": 2048,
        }
        out = adapter.run_adapter_pipeline(
            [rec],
            {"status": "SYNTHETIC_COMPAT", "size_bytes": 1, "sha256": "0" * 64, "page_count": 1, "ocr_cap_pages": 1},
            batches_run=1,
            total_wall_seconds=0.1,
        )
        assert_no_verified(out)
        self.assertTrue(out["metrics"]["6_EVIDENCE_COMPLETENESS"]["all_pending_indicators_have_complete_lineage"])
        self.assertTrue(out["metrics"]["6_EVIDENCE_COMPLETENESS"]["zero_verified_confirmed"])
        self.assertEqual(out["metrics"]["5_FINANCIAL_EXTRACTION"]["pending_indicators"], ["TOTAL_ASSETS"])

    def test_22_never_emits_verified_on_all_six_positive(self):
        p1 = bs_page_two_col_header(scope_line="RIÊNG")
        doc = b.bind_document([{"page": 1, "words": p1, "page_size": (2000, 2600)}])
        assert_no_verified(doc)
        for ind in doc["six_indicators"].values():
            self.assertNotEqual(ind["status"], "VERIFIED")
            self.assertEqual(ind["verification_status"], "NOT_PERFORMED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
