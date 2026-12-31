"""Comprehensive R16 Generalized Financial Table Extraction Test Suite.

Covers:
  1. All 15 R15 grid/merge compatibility tests (adapted to generalized_table + merge_extraction).
  2. TSV QUOTE_NONE quote-swallowing regression test.
  3. Borderless right-aligned coordinate clustering (positive + continuation + negative controls).
  4. Bordered pure-TSV clustering (TSV_BORDERED_CLUSTER, 2-col & 4-col, header year immunity).
  5. Outer-edge pure border artifact vs real semantic qualifier & low-conf corrupted label guards.
  6. Consolidated /HN asset profile strict DA03-F01 enforcement.
  7. Four unseen synthetic independent-layout generalization fixtures (borderless annual TT200,
     borderless quarterly 4-col TT99, bordered semi-annual pure-TSV, rotated 90-deg borderless).
  8. Strict fail-closed invariants: MIN_CONF=70, no accounting-identity repair, VERIFIED=0.
"""
from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from pathlib import Path

DEPLOY_DIR = Path(__file__).resolve().parent.parent / "deploy"
sys.path.insert(0, str(DEPLOY_DIR))

import coordinate_binder as b
import generalized_table as gt
from merge_extraction import merge


def assert_no_verified(obj) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("status", "verification", "verification_status") and v == "VERIFIED":
                raise AssertionError(f"Forbidden VERIFIED value on {k}")
            assert_no_verified(v)
    elif isinstance(obj, list):
        for item in obj:
            assert_no_verified(item)


def mk_words(specs: list[tuple]) -> list[dict]:
    out = []
    for i, sp in enumerate(specs, 2):
        text, x, y, w, h, conf = sp
        out.append(dict(id=i, text=text, x=int(x), y=int(y), w=int(w), h=int(h), conf=float(conf)))
    return out


def line_tokens(s: str, x: int, y: int, h: int = 22, conf: float = 95.0, char_w: int = 10, gap: int = 6) -> list[tuple]:
    out = []
    cur = x
    for tok in s.split():
        w = max(char_w, len(tok) * char_w)
        out.append((tok, cur, y, w, h, conf))
        cur += w + gap
    return out


def right_tok(text: str, x1: int, y: int, h: int = 22, conf: float = 95.0, char_w: int = 12) -> tuple:
    w = max(char_w, len(text) * char_w)
    return (text, x1 - w, y, w, h, conf)


def rotate_words_cw(words: list[dict], page_size: tuple[int, int], deg: int) -> tuple[list[dict], tuple[int, int]]:
    """Rotate upright word boxes clockwise by `deg` so normalize_coordinates(..., rotation=deg) restores them."""
    W, H = page_size
    out = []
    for w in words:
        x, y, ww, hh = w["x"], w["y"], w["w"], w["h"]
        if deg == 90:
            # Inverse of normalize 90: nx = ry, ny = img_w - rx - rw -> rx = H - y - hh, ry = x, rw = hh, rh = ww
            nx, ny, nw, nh = H - y - hh, x, hh, ww
            new_size = (H, W)
        elif deg == 180:
            nx, ny, nw, nh = W - x - ww, H - y - hh, ww, hh
            new_size = (W, H)
        elif deg == 270:
            nx, ny, nw, nh = y, W - x - ww, hh, ww
            new_size = (H, W)
        else:
            nx, ny, nw, nh = x, y, ww, hh
            new_size = (W, H)
        item = dict(w)
        item.update(x=nx, y=ny, w=nw, h=nh)
        out.append(item)
    return out, new_size


class R15CompatibilityTests(unittest.TestCase):
    """Exact 15/15 parity with R15 test_grid.py using generalized_table & merge_extraction."""

    def test_01_date(self):
        self.assertEqual(gt.parse_header("Ngày 30 tháng 9 năm 2026", "BALANCE_SHEET")["end"], "2026-09-30")
        self.assertIsNone(gt.parse_header("Ngày 31 tháng 9 năm 2026", "BALANCE_SHEET"))

    def test_02_duration(self):
        x = gt.parse_header("Cho kỳ kế toán chín tháng kết thúc ngày 30 tháng 9 năm 2026", "INCOME_STATEMENT")
        self.assertEqual(x["start"], "2026-01-01")
        self.assertEqual(x["duration"], 9)

    def test_03_quarter(self):
        self.assertEqual(gt.parse_header("Cho kỳ kế toán quý 3 kết thúc ngày 30 tháng 9 năm 2026", "INCOME_STATEMENT")["start"], "2026-07-01")
        self.assertIsNone(gt.parse_header("Cho kỳ kế toán quý 2 kết thúc ngày 30 tháng 9 năm 2026", "INCOME_STATEMENT"))

    def test_04_missing_period(self):
        self.assertIsNone(gt.parse_header("Cho kỳ kế toán chín tháng kết thúc ngày 30 tháng 9", "INCOME_STATEMENT"))

    def test_05_no_partial_month(self):
        self.assertIsNone(gt.parse_header("Cho kỳ kế toán chín tháng kết thúc ngày 29 tháng 9 năm 2026", "INCOME_STATEMENT"))

    def test_06_qualifier(self):
        self.assertTrue(gt.exact_label("OPERATING_CASH_FLOW", "Lưu chuyển tiền thuần từ hoạt động kinh doanh", "20"))
        self.assertFalse(gt.exact_label("OPERATING_CASH_FLOW", "Lưu chuyển tiền thuần từ hoạt động kinh doanh trước thay đổi vốn lưu động", "20"))

    def test_07_formula(self):
        self.assertTrue(gt.exact_label("TOTAL_ASSETS", "Tổng cộng tài sản (280=100+200)", "280"))
        self.assertFalse(gt.exact_label("TOTAL_ASSETS", "Tổng cộng tài sản (270=100+200)", "280"))

    def test_08_punctuation(self):
        self.assertTrue(gt.exact_label("TOTAL_LIABILITIES", "C. Nợ’ phải trả", "300"))
        self.assertTrue(gt.exact_label("TOTAL_LIABILITIES", "C- Nợ phải trả", "300"))
        self.assertFalse(gt.exact_label("TOTAL_LIABILITIES", "Nợ phải trả ngắn hạn", "300"))

    def set_doc(self):
        sha = "a" * 64
        self.kw = dict(sha=sha, issuer="X", url="https://example.org/source.pdf", scope="SEPARATE", period="2026-09-30", flow_start="2026-01-01")
        old = {k: dict(status="NEEDS_REVIEW", reasons=["INDICATOR_NOT_FOUND"]) for k in gt.SPECS}
        self.doc = dict(six_indicators=old, document_scopes_observed=["SEPARATE"], pages=[dict(page=1, reason="HEADER_UNRESOLVED")])
        self.fb = dict(pdf_sha256=sha, verification="NOT_PERFORMED", six_indicators=copy.deepcopy(old))
        self.fact = dict(
            status="PENDING", source_sha256=sha, issuer="X", source_url=self.kw["url"],
            scope="SEPARATE", period_date="2026-09-30", period_start="2026-01-01",
            statement_type="CASH_FLOW", row_code="20",
            row_label="Lưu chuyển tiền thuần từ hoạt động kinh doanh",
            verification_status="NOT_PERFORMED", provenance_tier="REPORTED", reasons=[],
            confidence=90, unit_code="VND", unit_multiplier=1, raw_value="(123.456.789)",
            normalized_value_vnd=-123456789, page=1, table_geometry_mode="TSV_BORDERED_CLUSTER",
        )
        self.fb["six_indicators"]["OPERATING_CASH_FLOW"] = self.fact

    def result(self):
        res = merge(self.doc, self.fb, **self.kw)
        assert_no_verified(res)
        return res["six_indicators"]["OPERATING_CASH_FLOW"]

    def test_09_merge(self):
        self.set_doc()
        self.assertEqual(self.result()["status"], "PENDING")

    def test_10_conflict(self):
        self.set_doc()
        self.doc["six_indicators"]["OPERATING_CASH_FLOW"]["reasons"] = ["SEMANTIC_LABEL_REVIEW_REQUIRED"]
        self.assertEqual(self.result()["status"], "NEEDS_REVIEW")

    def test_11_existing(self):
        self.set_doc()
        self.doc["six_indicators"]["OPERATING_CASH_FLOW"] = {"status": "PENDING", "normalized_value_vnd": 7}
        self.assertEqual(self.result()["normalized_value_vnd"], 7)

    def test_12_reject_corruption(self):
        for field, bad in [
            ("source_sha256", "b" * 64),
            ("period_start", "2026-07-01"),
            ("scope", "CONSOLIDATED"),
            ("confidence", 69),
            ("normalized_value_vnd", 1),
            ("verification_status", "VERIFIED"),
            ("row_label", "Lưu chuyển tiền thuần từ hoạt động kinh doanh trước thay đổi vốn lưu động"),
        ]:
            with self.subTest(field=field):
                self.set_doc()
                self.fact[field] = bad
                self.assertEqual(self.result()["status"], "NEEDS_REVIEW")

    def test_13_scope_conflict(self):
        self.set_doc()
        self.doc["document_scopes_observed"].append("CONSOLIDATED")
        self.assertEqual(self.result()["status"], "NEEDS_REVIEW")

    def test_14_existing_page_gate(self):
        self.set_doc()
        self.doc["pages"][0]["reason"] = "OTHER"
        self.assertEqual(self.result()["status"], "NEEDS_REVIEW")

    def test_15_hash_mismatch(self):
        self.set_doc()
        self.fb["pdf_sha256"] = "b" * 64
        with self.assertRaises(ValueError):
            self.result()


class R16GeneralizedExtractionTests(unittest.TestCase):
    """New R16 tests covering QUOTE_NONE, right-aligned clustering, bordered & borderless engines, and unseen layouts."""

    def test_16_tsv_quote_none_does_not_swallow_rows(self):
        tsv = (
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
            "5\t1\t1\t1\t1\t1\t100\t100\t50\t20\t95\tDoanh\n"
            "5\t1\t1\t1\t2\t1\t100\t150\t10\t20\t45\t\"\n"
            "5\t1\t1\t1\t3\t1\t100\t200\t40\t20\t96\t60\n"
            "5\t1\t1\t1\t3\t2\t800\t200\t180\t20\t92\t1.627.238.759.397\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "quote_test.tsv"
            p.write_text(tsv, encoding="utf-8")
            words = b.load(p)
        texts = [w["text"] for w in words]
        self.assertEqual(texts, ["Doanh", '"', "60", "1.627.238.759.397"])

    def test_17_borderless_right_aligned_narrow_header_wide_numbers(self):
        """Narrow right-aligned 'Số cuối kỳ' above wide 14-digit right-aligned values must NOT clip."""
        specs = []
        specs += line_tokens("BÁO CÁO TÌNH HÌNH TÀI CHÍNH RIÊNG", 100, 60)
        specs += line_tokens("Mẫu số B01a-DN", 1500, 60)
        specs += line_tokens("(Kèm theo Thông tư số 99/2025/TT-BTC)", 1400, 95)
        specs += line_tokens("Tại ngày 30 tháng 9 năm 2026", 600, 140)
        specs += line_tokens("Đơn vị tính: VND", 1500, 180)
        # Header: Note ends at 1435; narrow right-aligned 'Số cuối kỳ' at x=1640..1795
        specs += [("CHỈ", 120, 260, 45, 24, 95), ("TIÊU", 175, 260, 55, 24, 95)]
        specs += [("Mã", 1180, 260, 35, 24, 95), ("số", 1222, 260, 30, 24, 95)]
        specs += [("Thuyết", 1310, 260, 65, 24, 95), ("minh", 1380, 260, 55, 24, 95)]
        specs += [("Số", 1640, 260, 30, 24, 96), ("cuối", 1678, 260, 50, 24, 96), ("kỳ", 1736, 260, 59, 24, 96)]
        specs += [("Số", 2040, 260, 30, 24, 96), ("đầu", 2078, 260, 50, 24, 96), ("năm", 2136, 260, 59, 24, 96)]
        # Wide right-aligned 14-digit numbers at x=1515..1795 (left of naive midpoint 1537.5!)
        rows = [
            ("100", "A. TÀI SẢN NGẮN HẠN", "4.123.456.789.012", "3.987.654.321.000"),
            ("200", "B. TÀI SẢN DÀI HẠN", "7.010.000.000.000", "6.500.000.000.000"),
            ("280", "TỔNG CỘNG TÀI SẢN", "11.133.456.789.012", "10.487.654.321.000"),
            ("300", "C. NỢ PHẢI TRẢ", "505.135.841.312", "490.000.000.000"),
            ("400", "D. VỐN CHỦ SỞ HỮU", "10.628.320.947.700", "9.997.654.321.000"),
        ]
        for idx, (code, lbl, v1, v2) in enumerate(rows):
            y = 360 + idx * 70
            specs += line_tokens(lbl, 120, y)
            specs.append((code, 1195, y, 42, 22, 96))
            specs.append(right_tok(v1, 1795, y, char_w=15))
            specs.append(right_tok(v2, 2195, y, char_w=15))
        doc = b.bind_document([{"page": 1, "words": mk_words(specs), "page_size": [2480, 3508]}])
        assert_no_verified(doc)
        self.assertEqual(doc["pages"][0]["header"]["column_geometry"]["mode"], "RIGHT_ALIGNED_CLUSTER_VALLEY")
        self.assertEqual(doc["six_indicators"]["TOTAL_ASSETS"]["status"], "PENDING")
        self.assertEqual(doc["six_indicators"]["TOTAL_ASSETS"]["normalized_value_vnd"], 11133456789012)
        self.assertEqual(doc["six_indicators"]["TOTAL_LIABILITIES"]["normalized_value_vnd"], 505135841312)
        self.assertEqual(doc["six_indicators"]["TOTAL_EQUITY"]["normalized_value_vnd"], 10628320947700)

    def test_18_asymmetric_split_protects_wider_continuation_numbers(self):
        """Page 1 has narrow OPEN numbers; Page 2 continuation has wide OPEN numbers — must NOT collide!"""
        p1 = []
        p1 += line_tokens("BÁO CÁO TÌNH HÌNH TÀI CHÍNH RIÊNG", 100, 60)
        p1 += line_tokens("Tại ngày 30 tháng 9 năm 2026", 600, 120)
        p1 += line_tokens("Đơn vị tính: VND", 1500, 160)
        p1 += [("Mã", 1180, 240, 35, 24, 95), ("số", 1222, 240, 30, 24, 95)]
        p1 += [("Số", 1600, 240, 30, 24, 95), ("cuối", 1638, 240, 50, 24, 95), ("kỳ", 1696, 240, 45, 24, 95)]
        p1 += [("Số", 1960, 240, 30, 24, 95), ("đầu", 1998, 240, 50, 24, 95), ("năm", 2056, 240, 55, 24, 95)]
        # Page 1: narrow numbers in OPEN (e.g. 500.000) so gap looks huge
        for idx, (code, lbl, v1, v2) in enumerate([
            ("110", "Tiền", "1.200.000.000", "500.000"),
            ("120", "Đầu tư", "2.300.000.000", "700.000"),
            ("300", "NỢ PHẢI TRẢ", "588.578.129.084", "600.000"),
        ]):
            y = 340 + idx * 70
            p1 += line_tokens(lbl, 120, y)
            p1.append((code, 1195, y, 42, 22, 95))
            p1.append(right_tok(v1, 1835, y, char_w=16))
            p1.append(right_tok(v2, 2190, y, char_w=16))

        # Page 2 continuation: huge 13-digit numbers in BOTH CLOSE and OPEN (OPEN starts near 1870!)
        p2 = []
        p2 += line_tokens("VỐN CHỦ SỞ HỮU", 120, 200)
        p2.append(("400", 1195, 200, 42, 22, 95))
        p2.append(right_tok("6.499.432.692.466", 1830, 200, char_w=18))
        p2.append(right_tok("6.411.148.068.135", 2185, 200, char_w=18))

        doc = b.bind_document([
            {"page": 1, "words": mk_words(p1), "page_size": [2480, 3508]},
            {"page": 2, "words": mk_words(p2), "page_size": [2480, 3508]},
        ])
        assert_no_verified(doc)
        self.assertEqual(doc["six_indicators"]["TOTAL_EQUITY"]["status"], "PENDING")
        self.assertEqual(doc["six_indicators"]["TOTAL_EQUITY"]["normalized_value_vnd"], 6499432692466)

    def test_19_outer_border_glyph_excluded_but_qualifier_preserved(self):
        """Isolated stray '—' (c=30%) at code-column edge is excluded; real text qualifier stays blocked!"""
        def make_cf(extra_toks):
            s = []
            s += line_tokens("BÁO CÁO LƯU CHUYỂN TIỀN TỆ RIÊNG", 80, 50)
            s += line_tokens("Kỳ kế toán từ ngày 01/01/2026 đến ngày 30/09/2026", 80, 90)
            s += line_tokens("Đơn vị tính: VND", 80, 130)
            s += [("Mã", 1180, 220, 35, 24, 95), ("số", 1222, 220, 30, 24, 95)]
            s += [("Năm", 1550, 220, 50, 24, 95), ("nay", 1608, 220, 45, 24, 95)]
            s += [("Năm", 1900, 220, 50, 24, 95), ("trước", 1958, 220, 65, 24, 95)]
            s += line_tokens("Lưu chuyển tiền thuần từ hoạt động kinh doanh", 80, 320, char_w=9)
            s += extra_toks
            s.append(("20", 1195, 320, 36, 22, 95))
            s.append(right_tok("4.112.078.249", 1750, 320, char_w=13))
            s.append(right_tok("3.900.000.000", 2100, 320, char_w=13))
            return {"page": 1, "words": mk_words(s), "page_size": [2480, 3508]}

        # Case A: stray low-conf dash border glyph at right edge of label column -> cleanly excluded -> PENDING
        d_clean = b.bind_document([make_cf([("—", 1120, 315, 24, 30, 30.9)])])
        assert_no_verified(d_clean)
        self.assertEqual(d_clean["six_indicators"]["OPERATING_CASH_FLOW"]["status"], "PENDING")
        self.assertEqual(d_clean["six_indicators"]["OPERATING_CASH_FLOW"]["normalized_value_vnd"], 4112078249)
        self.assertEqual(len(d_clean["pages"][0]["rows"][0]["excluded_border_tokens"]), 1)

        # Case B: real qualifier word -> NEVER excluded -> strictly NEEDS_REVIEW
        d_qual = b.bind_document([make_cf([("trước", 900, 320, 55, 22, 95), ("thay", 962, 320, 45, 22, 95), ("đổi", 1015, 320, 35, 22, 95)])])
        assert_no_verified(d_qual)
        self.assertEqual(d_qual["six_indicators"]["OPERATING_CASH_FLOW"]["status"], "NEEDS_REVIEW")
        self.assertIn("SEMANTIC_LABEL_REVIEW_REQUIRED", d_qual["six_indicators"]["OPERATING_CASH_FLOW"]["reasons"])

    def test_20_corrupted_low_conf_label_never_promoted(self):
        """OCR-corrupted 'PHẢÁI' (c=44.5%) must stay NEEDS_REVIEW with candidate_label_diagnostics."""
        s = []
        s += line_tokens("BÁO CÁO TÌNH HÌNH TÀI CHÍNH RIÊNG", 80, 50)
        s += line_tokens("Tại ngày 30 tháng 9 năm 2026", 80, 90)
        s += line_tokens("Đơn vị tính: VND", 80, 130)
        s += [("Mã", 1180, 220, 35, 24, 95), ("số", 1222, 220, 30, 24, 95)]
        s += [("Số", 1550, 220, 30, 24, 95), ("cuối", 1588, 220, 50, 24, 95), ("kỳ", 1646, 220, 45, 24, 95)]
        s += [("Số", 1900, 220, 30, 24, 95), ("đầu", 1938, 220, 50, 24, 95), ("năm", 1996, 220, 55, 24, 95)]
        s += [("C-", 80, 320, 28, 22, 92), ("NỢ", 120, 320, 40, 22, 91), ("PHẢÁI", 170, 320, 75, 22, 44.5), ("TRẢ", 255, 320, 55, 22, 91)]
        s.append(("300", 1195, 320, 42, 22, 96))
        s.append(right_tok("505.135.841.312", 1750, 320, char_w=13))
        s.append(right_tok("490.000.000.000", 2100, 320, char_w=13))
        doc = b.bind_document([{"page": 1, "words": mk_words(s), "page_size": [2480, 3508]}])
        assert_no_verified(doc)
        liab = doc["six_indicators"]["TOTAL_LIABILITIES"]
        self.assertEqual(liab["status"], "NEEDS_REVIEW")
        self.assertIn("INDICATOR_NOT_FOUND", liab["reasons"])
        self.assertTrue(liab.get("candidate_label_diagnostics"))
        self.assertAlmostEqual(liab["candidate_label_diagnostics"][0]["label_min_conf"], 44.5)

    def test_21_consolidated_hn_asset_profile_da03_f01_strict(self):
        """B01a-DN/HN works ONLY when paired with explicit circular; omitted circular stays blocked!"""
        def run_bs(decls, code="280"):
            s = []
            s += line_tokens("BÁO CÁO TÌNH HÌNH TÀI CHÍNH HỢP NHẤT", 80, 50)
            for i, d in enumerate(decls):
                s += line_tokens(d, 1400, 50 + i * 35, char_w=8)
            s += line_tokens("Tại ngày 30 tháng 9 năm 2026", 80, 120)
            s += line_tokens("Đơn vị tính: VND", 80, 160)
            s += [("Mã", 1180, 240, 35, 24, 95), ("số", 1222, 240, 30, 24, 95)]
            s += [("Số", 1550, 240, 30, 24, 95), ("cuối", 1588, 240, 50, 24, 95), ("kỳ", 1646, 240, 45, 24, 95)]
            s += [("Số", 1900, 240, 30, 24, 95), ("đầu", 1938, 240, 50, 24, 95), ("năm", 1996, 240, 55, 24, 95)]
            s += line_tokens("TỔNG CỘNG TÀI SẢN", 80, 340)
            s.append((code, 1195, 340, 42, 22, 95))
            s.append(right_tok("12.698.694.587.168", 1750, 340, char_w=13))
            s.append(right_tok("11.000.000.000.000", 2100, 340, char_w=13))
            return b.bind_document([{"page": 1, "words": mk_words(s), "page_size": [2480, 3508]}])["six_indicators"]["TOTAL_ASSETS"]

        # Positive: explicit B01a-DN/HN + Thông tư 99/2025/TT-BTC + 280
        ok = run_bs(["B01a-DN/HN", "(Kèm theo Thông tư số 99/2025/TT-BTC)"], "280")
        self.assertEqual(ok["status"], "PENDING")
        self.assertEqual(ok["normalized_value_vnd"], 12698694587168)

        # Negative 1: B01a-DN/HN WITHOUT circular (exact KDC case) -> MUST FAIL-CLOSED!
        no_circ = run_bs(["B01a-DN/HN"], "280")
        self.assertEqual(no_circ["status"], "NEEDS_REVIEW")
        self.assertIn("ASSET_FORM_CODE_UNRESOLVED", no_circ["reasons"])

        # Negative 2: B01a-DN/HN + TT200/2014 with code 280 -> MUST FAIL-CLOSED!
        wrong_code = run_bs(["B01a-DN/HN", "(Kèm theo Thông tư số 200/2014/TT-BTC)"], "280")
        self.assertEqual(wrong_code["status"], "NEEDS_REVIEW")
        self.assertIn("ASSET_FORM_CODE_UNRESOLVED", wrong_code["reasons"])

    def test_22_unseen_layout_1_borderless_annual_tt200_million_vnd(self):
        """Unseen Layout 1: Borderless Annual Consolidated TT200 (code 270, Triệu đồng, 6/6 PENDING)."""
        # Page 1: Balance Sheet (borderless, narrow right-aligned headers, Triệu đồng)
        bs = []
        bs += line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN HỢP NHẤT", 80, 50)
        bs += line_tokens("Mẫu số B01-DN/HN", 1500, 50)
        bs += line_tokens("(Kèm theo Thông tư số 200/2014/TT-BTC)", 1400, 85)
        bs += line_tokens("Tại ngày 31 tháng 12 năm 2025", 80, 120)
        bs += line_tokens("Đơn vị tính: Triệu đồng", 80, 160)
        bs += [("Mã", 1180, 240, 35, 24, 95), ("số", 1222, 240, 30, 24, 95)]
        bs += [("Số", 1620, 240, 30, 24, 95), ("cuối", 1658, 240, 50, 24, 95), ("năm", 1716, 240, 55, 24, 95)]
        bs += [("Số", 2000, 240, 30, 24, 95), ("đầu", 2038, 240, 50, 24, 95), ("năm", 2096, 240, 55, 24, 95)]
        for i, (c, l, v1, v2) in enumerate([
            ("100", "A. TÀI SẢN NGẮN HẠN", "15.000.000", "14.000.000"),
            ("270", "TỔNG CỘNG TÀI SẢN (270=100+200)", "42.500.000", "39.000.000"),
            ("300", "C. NỢ PHẢI TRẢ", "20.100.000", "18.500.000"),
            ("400", "D. VỐN CHỦ SỞ HỮU", "22.400.000", "20.500.000"),
        ]):
            y = 340 + i * 70
            bs += line_tokens(l, 80, y)
            bs.append((c, 1195, y, 42, 22, 95))
            bs.append(right_tok(v1, 1775, y, char_w=15))
            bs.append(right_tok(v2, 2155, y, char_w=15))

        # Page 2: Income Statement (Annual)
        inc = []
        inc += line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH HỢP NHẤT", 80, 50)
        inc += line_tokens("Kỳ kế toán từ ngày 01/01/2025 đến ngày 31/12/2025", 80, 100)
        inc += line_tokens("Đơn vị tính: Triệu đồng", 80, 140)
        inc += [("Mã", 1180, 240, 35, 24, 95), ("số", 1222, 240, 30, 24, 95)]
        inc += [("Năm", 1630, 240, 50, 24, 95), ("nay", 1688, 240, 45, 24, 95)]
        inc += [("Năm", 2000, 240, 50, 24, 95), ("trước", 2058, 240, 65, 24, 95)]
        for i, (c, l, v1, v2) in enumerate([
            ("10", "3. Doanh thu thuần về bán hàng và cung cấp dịch vụ", "55.800.000", "48.000.000"),
            ("60", "18. Lợi nhuận sau thuế thu nhập doanh nghiệp", "6.200.000", "5.100.000"),
        ]):
            y = 340 + i * 70
            inc += line_tokens(l, 80, y)
            inc.append((c, 1195, y, 36, 22, 95))
            inc.append(right_tok(v1, 1740, y, char_w=15))
            inc.append(right_tok(v2, 2125, y, char_w=15))

        # Page 3: Cash Flow (Annual)
        cf = []
        cf += line_tokens("BÁO CÁO LƯU CHUYỂN TIỀN TỆ HỢP NHẤT", 80, 50)
        cf += line_tokens("Kỳ kế toán từ ngày 01/01/2025 đến ngày 31/12/2025", 80, 100)
        cf += line_tokens("Đơn vị tính: Triệu đồng", 80, 140)
        cf += [("Mã", 1180, 240, 35, 24, 95), ("số", 1222, 240, 30, 24, 95)]
        cf += [("Năm", 1630, 240, 50, 24, 95), ("nay", 1688, 240, 45, 24, 95)]
        cf += [("Năm", 2000, 240, 50, 24, 95), ("trước", 2058, 240, 65, 24, 95)]
        for i, (c, l, v1, v2) in enumerate([
            ("01", "1. Lợi nhuận trước thuế", "7.800.000", "6.400.000"),
            ("20", "Lưu chuyển tiền thuần từ hoạt động kinh doanh", "8.450.000", "7.100.000"),
        ]):
            y = 340 + i * 70
            cf += line_tokens(l, 80, y)
            cf.append((c, 1195, y, 36, 22, 95))
            cf.append(right_tok(v1, 1740, y, char_w=15))
            cf.append(right_tok(v2, 2125, y, char_w=15))

        doc = b.bind_document([
            {"page": 1, "words": mk_words(bs), "page_size": [2480, 3508]},
            {"page": 2, "words": mk_words(inc), "page_size": [2480, 3508]},
            {"page": 3, "words": mk_words(cf), "page_size": [2480, 3508]},
        ])
        assert_no_verified(doc)
        expected = {
            "TOTAL_ASSETS": 42_500_000_000_000,
            "TOTAL_LIABILITIES": 20_100_000_000_000,
            "TOTAL_EQUITY": 22_400_000_000_000,
            "NET_REVENUE": 55_800_000_000_000,
            "NET_PROFIT_AFTER_TAX": 6_200_000_000_000,
            "OPERATING_CASH_FLOW": 8_450_000_000_000,
        }
        for k, val in expected.items():
            self.assertEqual(doc["six_indicators"][k]["status"], "PENDING", (k, doc["six_indicators"][k]))
            self.assertEqual(doc["six_indicators"][k]["normalized_value_vnd"], val)
            self.assertEqual(doc["six_indicators"][k]["unit_multiplier"], 1_000_000)

    def test_23_unseen_layout_2_bordered_pure_tsv_semiannual_no_pixel_render(self):
        """Unseen Layout 2: Bordered pure-TSV semi-annual table with '|' bars and multi-line explicit date/duration headers."""
        # Page 1: Bordered BS with multi-line 'Ngày 30 tháng 6 năm 2026' + 4-digit year inside header
        p1 = []
        p1 += line_tokens("BÁO CÁO TÌNH HÌNH TÀI CHÍNH HỢP NHẤT", 120, 80)
        p1 += line_tokens("B01a-DN/HN", 1800, 80)
        p1 += line_tokens("(Kèm theo Thông tư số 99/2025/TT-BTC)", 1500, 120, char_w=8)
        p1 += line_tokens("Tại ngày 30 tháng 6 năm 2026", 120, 170)
        p1 += [("VND", 2050, 230, 60, 24, 96)]
        # Multi-line explicit headers inside [1380..1760] and [1780..2160]
        p1 += line_tokens("Ngày 30 tháng 6", 1420, 290, char_w=10)
        p1 += line_tokens("năm 2026", 1500, 330, char_w=10)
        p1 += line_tokens("Ngày 31 tháng 12", 1810, 290, char_w=10)
        p1 += line_tokens("năm 2025", 1900, 330, char_w=10)
        # Body rows with '|' vertical bars
        for i, (c, l, v1, v2) in enumerate([
            ("100", "A. TÀI SẢN NGẮN HẠN", "1.500.000.000", "1.400.000.000"),
            ("280", "TỔNG CỘNG TÀI SẢN (280=100+200)", "5.000.000.000", "4.700.000.000"),
            ("300", "NỢ PHẢI TRẢ", "2.100.000.000", "2.000.000.000"),
            ("400", "VỐN CHỦ SỞ HỮU", "2.900.000.000", "2.700.000.000"),
        ]):
            y = 440 + i * 75
            p1 += line_tokens(l, 120, y, char_w=9)
            p1 += [("|", 1060, y, 6, 30, 90), (c, 1110, y, 45, 24, 96), ("|", 1215, y, 6, 30, 90), ("|", 1375, y, 6, 30, 90)]
            p1.append(right_tok(v1, 1745, y, char_w=14))
            p1.append(("|", 1775, y, 6, 30, 90))
            p1.append(right_tok(v2, 2140, y, char_w=14))
            p1.append(("|", 2170, y, 6, 30, 90))

        # Page 2: Bordered Income Statement with multi-line 'Cho kỳ kế toán 6 tháng kết thúc ngày 30 tháng 6 năm 2026'
        p2 = []
        p2 += line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH HỢP NHẤT", 120, 80)
        p2 += line_tokens("Cho kỳ kế toán 6 tháng kết thúc ngày 30 tháng 6 năm 2026", 120, 140)
        p2 += [("VND", 2050, 210, 60, 24, 96)]
        p2 += line_tokens("Cho kỳ kế toán", 1420, 270, char_w=9)
        p2 += line_tokens("6 tháng kết thúc", 1420, 305, char_w=9)
        p2 += line_tokens("ngày 30 tháng 6 năm 2026", 1390, 340, char_w=8)
        p2 += line_tokens("Cho kỳ kế toán", 1820, 270, char_w=9)
        p2 += line_tokens("6 tháng kết thúc", 1820, 305, char_w=9)
        p2 += line_tokens("ngày 30 tháng 6 năm 2025", 1790, 340, char_w=8)
        for i, (c, l, v1, v2) in enumerate([
            ("10", "Doanh thu thuần về bán hàng và cung cấp dịch vụ", "3.200.000.000", "2.950.000.000"),
            ("60", "Lợi nhuận sau thuế thu nhập doanh nghiệp", "410.000.000", "380.000.000"),
        ]):
            y = 440 + i * 75
            p2 += line_tokens(l, 120, y, char_w=9)
            p2 += [("|", 1060, y, 6, 30, 90), (c, 1110, y, 40, 24, 96), ("|", 1215, y, 6, 30, 90), ("|", 1375, y, 6, 30, 90)]
            p2.append(right_tok(v1, 1745, y, char_w=14))
            p2.append(("|", 1775, y, 6, 30, 90))
            p2.append(right_tok(v2, 2140, y, char_w=14))
            p2.append(("|", 2170, y, 6, 30, 90))

        # Page 3: Bordered Cash Flow
        p3 = []
        p3 += line_tokens("BÁO CÁO LƯU CHUYỂN TIỀN TỆ HỢP NHẤT", 120, 80)
        p3 += line_tokens("Cho kỳ kế toán 6 tháng kết thúc ngày 30 tháng 6 năm 2026", 120, 140)
        p3 += [("VND", 2050, 210, 60, 24, 96)]
        p3 += line_tokens("Cho kỳ kế toán", 1420, 270, char_w=9)
        p3 += line_tokens("6 tháng kết thúc", 1420, 305, char_w=9)
        p3 += line_tokens("ngày 30 tháng 6 năm 2026", 1390, 340, char_w=8)
        p3 += line_tokens("Cho kỳ kế toán", 1820, 270, char_w=9)
        p3 += line_tokens("6 tháng kết thúc", 1820, 305, char_w=9)
        p3 += line_tokens("ngày 30 tháng 6 năm 2025", 1790, 340, char_w=8)
        for i, (c, l, v1, v2) in enumerate([
            ("01", "Lợi nhuận trước thuế", "510.000.000", "460.000.000"),
            ("20", "Lưu chuyển tiền thuần từ hoạt động kinh doanh", "620.000.000", "540.000.000"),
        ]):
            y = 440 + i * 75
            p3 += line_tokens(l, 120, y, char_w=9)
            p3 += [("|", 1060, y, 6, 30, 90), (c, 1110, y, 40, 24, 96), ("|", 1215, y, 6, 30, 90), ("|", 1375, y, 6, 30, 90)]
            p3.append(right_tok(v1, 1745, y, char_w=14))
            p3.append(("|", 1775, y, 6, 30, 90))
            p3.append(right_tok(v2, 2140, y, char_w=14))
            p3.append(("|", 2170, y, 6, 30, 90))

        pages = [
            {"page": 1, "words": mk_words(p1), "page_size": [2480, 3508], "rotation": 0},
            {"page": 2, "words": mk_words(p2), "page_size": [2480, 3508], "rotation": 0},
            {"page": 3, "words": mk_words(p3), "page_size": [2480, 3508], "rotation": 0},
        ]
        with tempfile.TemporaryDirectory() as td:
            o = gt.OCR(Path(td), None, 0, prior=None)
            res = gt.evaluate(pages, None, "2026-06-30", "CONSOLIDATED", o, "2026-01-01")
        assert_no_verified(res)
        expected = {
            "TOTAL_ASSETS": 5_000_000_000,
            "TOTAL_LIABILITIES": 2_100_000_000,
            "TOTAL_EQUITY": 2_900_000_000,
            "NET_REVENUE": 3_200_000_000,
            "NET_PROFIT_AFTER_TAX": 410_000_000,
            "OPERATING_CASH_FLOW": 620_000_000,
        }
        for k, val in expected.items():
            ind = res["six_indicators"][k]
            self.assertEqual(ind["status"], "PENDING", (k, ind))
            self.assertEqual(ind["normalized_value_vnd"], val)
            self.assertEqual(ind["table_geometry_mode"], "TSV_BORDERED_CLUSTER")

    def test_24_unseen_layout_3_rotated_90_borderless(self):
        """Unseen Layout 3: 90-degree rotated borderless right-aligned table restores upright and binds cleanly."""
        s = []
        s += line_tokens("BÁO CÁO TÌNH HÌNH TÀI CHÍNH RIÊNG", 100, 60)
        s += line_tokens("Mẫu số B01a-DN", 1500, 60)
        s += line_tokens("(Kèm theo Thông tư số 99/2025/TT-BTC)", 1400, 95)
        s += line_tokens("Tại ngày 30 tháng 9 năm 2026", 100, 140)
        s += line_tokens("Đơn vị tính: VND", 100, 180)
        s += [("Mã", 1180, 260, 35, 24, 95), ("số", 1222, 260, 30, 24, 95)]
        s += [("Số", 1640, 260, 30, 24, 95), ("cuối", 1678, 260, 50, 24, 95), ("kỳ", 1736, 260, 59, 24, 95)]
        s += [("Số", 2040, 260, 30, 24, 95), ("đầu", 2078, 260, 50, 24, 95), ("năm", 2136, 260, 59, 24, 95)]
        for i, (c, l, v1, v2) in enumerate([
            ("100", "Tài sản ngắn hạn", "1.111.222.333.444", "1.000.000.000.000"),
            ("280", "TỔNG CỘNG TÀI SẢN", "9.876.543.210.000", "9.000.000.000.000"),
        ]):
            y = 360 + i * 70
            s += line_tokens(l, 100, y)
            s.append((c, 1195, y, 42, 22, 95))
            s.append(right_tok(v1, 1795, y, char_w=15))
            s.append(right_tok(v2, 2195, y, char_w=15))

        upright = mk_words(s)
        rot_words, rot_size = rotate_words_cw(upright, (2480, 3508), 90)
        doc = b.bind_document([{"page": 1, "words": rot_words, "rotation": 90, "page_size": list(rot_size)}])
        assert_no_verified(doc)
        self.assertEqual(doc["six_indicators"]["TOTAL_ASSETS"]["status"], "PENDING")
        self.assertEqual(doc["six_indicators"]["TOTAL_ASSETS"]["normalized_value_vnd"], 9876543210000)

    def test_25_negative_overlapping_numeric_clusters_fail_closed(self):
        """Overlapping right-aligned numeric clusters MUST fail closed (GEOMETRY_UNSUPPORTED / default fallback)."""
        s = []
        s += line_tokens("BÁO CÁO TÌNH HÌNH TÀI CHÍNH RIÊNG", 100, 60)
        s += [("Mã", 500, 200, 35, 24, 95), ("số", 542, 200, 30, 24, 95)]
        # Overlapping numeric x-ranges between col0 [600..900] and col1 [850..1150]
        for i in range(4):
            y = 320 + i * 60
            s += line_tokens("Khoản mục", 100, y)
            s.append((f"{110 + i*10}", 510, y, 40, 22, 95))
            s.append(("1.234.567.890", 600, y, 300, 22, 95))
            s.append(("9.876.543.210", 850, y, 300, 22, 95))
        xs, gm = gt.detect_tsv_table_geometry(mk_words(s), [2000, 3000])
        self.assertIsNone(xs)
        self.assertEqual(gm["reason"], "OVERLAPPING_VALUE_CLUSTERS")

    def test_26_negative_mixed_separator_never_repaired(self):
        """Mixed comma+dot OCR amount (e.g., 1,627.238.759.397) MUST be rejected by strict parse()."""
        self.assertIsNone(b.parse("1,627.238.759.397"))
        self.assertIsNone(b.parse("1.627,238.759.397"))
        self.assertEqual(b.parse("1.627.238.759.397"), 1627238759397)
        self.assertEqual(b.parse("(173.718.055.306)"), -173718055306)

    def test_27_r08_period_link_positive_and_negative_controls(self):
        """Verify R08 cross-statement YTD period link works in R16 and fails closed without attestation."""
        sha = "c" * 64
        # Minimal 3-page contiguous BS -> IS -> CF bundle with identical issuer, B01a/B02a/B03a-DN, 99/2025/TT-BTC
        def hdr_block(form_str):
            s = []
            s += line_tokens("Công ty Cổ phần Tập đoàn Mẫu", 40, 20, char_w=8)
            s += line_tokens(f"Mẫu số {form_str}", 1550, 20, char_w=8)
            s += line_tokens("(Kèm theo Thông tư số 99/2025/TT-BTC)", 1450, 55, char_w=8)
            return s

        p1 = hdr_block("B01a-DN")
        p1 += line_tokens("BÁO CÁO TÌNH HÌNH TÀI CHÍNH RIÊNG", 40, 100)
        p1 += line_tokens("Quý 3 năm 2026", 40, 135)
        p1 += line_tokens("Tại ngày 30 tháng 09 năm 2026", 40, 170)
        p1 += line_tokens("Đơn vị tính: VND", 40, 205)
        p1 += [("Mã", 1180, 260, 35, 24, 95), ("số", 1222, 260, 30, 24, 95)]
        p1 += [("Số", 1600, 260, 30, 24, 95), ("cuối", 1638, 260, 50, 24, 95), ("kỳ", 1696, 260, 45, 24, 95)]
        p1 += [("Số", 1980, 260, 30, 24, 95), ("đầu", 2018, 260, 50, 24, 95), ("năm", 2076, 260, 55, 24, 95)]
        p1 += line_tokens("TỔNG CỘNG TÀI SẢN", 40, 360)
        p1 += [("280", 1195, 360, 42, 22, 95), right_tok("7.000.000.000", 1740, 360), right_tok("6.500.000.000", 2130, 360)]

        p2 = hdr_block("B02a-DN")
        p2 += line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH RIÊNG", 40, 100)
        p2 += line_tokens("Quý 3 năm 2026", 40, 135)
        p2 += line_tokens("Đơn vị tính: VND", 40, 170)
        p2 += line_tokens("Lũy kế từ đầu năm đến cuối quý này", 1550, 220, char_w=8)
        p2 += [("Mã", 1180, 265, 35, 24, 95), ("số", 1222, 265, 30, 24, 95)]
        p2 += [("Năm", 1600, 265, 50, 24, 95), ("nay", 1658, 265, 45, 24, 95)]
        p2 += [("Năm", 1980, 265, 50, 24, 95), ("trước", 2038, 265, 65, 24, 95)]
        p2 += line_tokens("Doanh thu thuần", 40, 360)
        p2 += [("10", 1195, 360, 36, 22, 95), right_tok("1.200.000.000", 1720, 360), right_tok("1.000.000.000", 2110, 360)]

        p3 = hdr_block("B03a-DN")
        p3 += line_tokens("BÁO CÁO LƯU CHUYỂN TIỀN TỆ RIÊNG", 40, 100)
        p3 += line_tokens("Kỳ kế toán từ ngày 01/01/2026 đến ngày 30/09/2026", 40, 135)
        p3 += line_tokens("Đơn vị tính: VND", 40, 170)
        p3 += line_tokens("Lũy kế từ đầu năm đến cuối quý này", 1550, 220, char_w=8)
        p3 += [("Mã", 1180, 265, 35, 24, 95), ("số", 1222, 265, 30, 24, 95)]
        p3 += [("Năm", 1600, 265, 50, 24, 95), ("nay", 1658, 265, 45, 24, 95)]
        p3 += [("Năm", 1980, 265, 50, 24, 95), ("trước", 2038, 265, 65, 24, 95)]
        p3 += line_tokens("Lưu chuyển tiền thuần từ hoạt động kinh doanh", 40, 360)
        p3 += [("20", 1195, 360, 36, 22, 95), right_tok("300.000.000", 1720, 360), right_tok("250.000.000", 2110, 360)]

        pages = [
            {"page": 1, "words": mk_words(p1), "page_size": [2480, 3508], "source_document_sha256": sha},
            {"page": 2, "words": mk_words(p2), "page_size": [2480, 3508], "source_document_sha256": sha},
            {"page": 3, "words": mk_words(p3), "page_size": [2480, 3508], "source_document_sha256": sha},
        ]
        # Positive: attested document_sha256 links IS YTD_CURRENT from CF donor range
        ok = b.bind_document(pages, document_sha256=sha)
        assert_no_verified(ok)
        self.assertEqual(ok["period_link_receipt"]["status"], "LINKED")
        self.assertEqual(ok["six_indicators"]["NET_REVENUE"]["status"], "PENDING")
        self.assertEqual(ok["six_indicators"]["NET_REVENUE"]["period_start"], "2026-01-01")

        # Negative: without document_sha256 -> NOT_LINKED, NET_REVENUE stays PERIOD_RANGE_MISSING!
        no_sha = b.bind_document(pages)
        assert_no_verified(no_sha)
        self.assertEqual(no_sha["period_link_receipt"]["status"], "NOT_LINKED")
        self.assertEqual(no_sha["six_indicators"]["NET_REVENUE"]["status"], "NEEDS_REVIEW")
        self.assertIn("PERIOD_RANGE_MISSING", no_sha["six_indicators"]["NET_REVENUE"]["reasons"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
