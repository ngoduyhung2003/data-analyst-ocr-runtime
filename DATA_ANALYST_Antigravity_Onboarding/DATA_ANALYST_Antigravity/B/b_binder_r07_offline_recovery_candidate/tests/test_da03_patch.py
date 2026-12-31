"""Synthetic token fixtures; actual labels/values transcribed from pinned CEO PDF,
not real OCR output. All assertions exercise bind_document, not forged flags."""
import copy
import unittest
import coordinate_binder as b
from regression_r06_port import mk_words,line_tokens,assert_no_verified

FORM = "Mẫu số B 01a - DN"
REGIME = "(Kèm theo Thông tư số 99/2025/TT-BTC)"
LEGACY_FORM = "Mẫu số B 01 - DN"
LEGACY_REGIME = "(Kèm theo Thông tư số 200/2014/TT-BTC)"
POINT = "Tại ngày 30 tháng 09 năm 2026"
RANGE = "Kỳ kế toán từ ngày 01/01/2026 đến ngày 30/09/2026"
CF = "Lưu chuyển tiền thuần từ hoạt động kinh doanh"
ASSET = "TỔNG CỘNG TÀI SẢN (280=100+200)"
QUALIFIED = CF + " trước thay đổi vốn lưu động"

def line(s,y,x=30,conf=95): return line_tokens(s,x,y,h=20,conf=conf,char_w=7,gap=4)
def page(n, title, declarations, rows, flow=False, dated=False, continuation=False, parent=None, wrap=None):
    words=[]
    if not continuation:
        words+=line(title,20)
        words+=line("Đơn vị tính: VND",49)
        for i,v in enumerate(declarations):
            words+=line(v,78+28*i,conf=95)
        words += [("Mã",585,290,38,24,95),("số",628,290,34,24,95),("TM",720,290,42,24,95)]
        if dated:
            words += [("30/09/2026",850,290,120,24,95),("31/12/2025",1100,290,120,24,95)]
        elif flow:
            words += [("Năm",860,290,48,24,95),("nay",914,290,42,24,95),
                      ("Năm",1110,290,48,24,95),("trước",1164,290,58,24,95)]
            if parent:
                words+=line(parent,250,x=940)
        else:
            words += [("Số",860,290,30,24,95),("cuối",898,290,48,24,95),("quý",954,290,48,24,95),
                      ("Số",1110,290,30,24,95),("đầu",1148,290,44,24,95),("năm",1200,290,48,24,95)]
    else:
        for i,v in enumerate(declarations): words+=line(v,20+28*i)
    for i,(code,label,value) in enumerate(rows):
        y=(160 if continuation else 400)+100*i
        words+=line(label,y,x=30)
        words.extend([(code,600,y,45,24,95),(value,850,y,150,24,95),("100",1130,y,70,24,95)])
        if wrap and i==0: words+=line(wrap,y+25,x=30)
    return {"page":n,"words":mk_words(words),"page_size":(1600,2200)}

def bs(decls=None,code="280",label=ASSET,dated=False, rows=None):
    return page(1,"BÁO CÁO TÌNH HÌNH TÀI CHÍNH RIÊNG",decls if decls is not None else [FORM,REGIME,POINT],
                rows or [(code,label,"7.088.010.821.550")],dated=dated)
def cf(decls=None,label=CF,parent=None,wrap=None):
    return page(1,"BÁO CÁO LƯU CHUYỂN TIỀN TỆ RIÊNG",decls if decls is not None else [RANGE],
                [("20",label,"(4.880.610.655)")],flow=True,parent=parent,wrap=wrap)
def result(pages,key):
    d=b.bind_document(pages); assert_no_verified(d)
    return d["six_indicators"][key]
class PatchTests(unittest.TestCase):
    def ok(self,r,val,basis=None):
        self.assertEqual(r["status"],"PENDING",r)
        self.assertEqual(r["normalized_value_vnd"],val)
        self.assertEqual(r["verification_status"],"NOT_PERFORMED")
        self.assertTrue(r["period_evidence"])
        if basis: self.assertEqual(r["period_basis"],basis)
    def blocked(self,r,reason):
        self.assertEqual(r["status"],"NEEDS_REVIEW",r)
        self.assertIn(reason,r["reasons"],r)
        self.assertIsNone(r["normalized_value_vnd"])
        self.assertEqual(r["verification_status"],"NOT_PERFORMED")
    def test_01_observed_modern_assets(self):
        r=result([bs(rows=[("270","VII. Tài sản dài hạn khác","4.023.378.657"),("280",ASSET,"7.088.010.821.550")])],"TOTAL_ASSETS")
        self.ok(r,7088010821550,"POINT_IN_TIME")
        self.assertEqual(r["period_date"],"2026-09-30")
        self.assertEqual(r["row_code"],"280")
        self.assertEqual(r["asset_profile"]["form"],"b01a-dn")
        self.assertTrue(all(e["token_ids"] for e in r["asset_profile"]["evidence"]))
    def test_02_legacy_profile(self):
        self.ok(result([bs([LEGACY_FORM,LEGACY_REGIME,POINT],"270","TỔNG CỘNG TÀI SẢN (270=100+200)")],"TOTAL_ASSETS"),7088010821550)
    def test_03_missing_profile(self):
        self.blocked(result([bs([POINT])],"TOTAL_ASSETS"),"ASSET_FORM_CODE_UNRESOLVED")
    def test_04_wrong_form_code(self):
        self.blocked(result([bs([LEGACY_FORM,LEGACY_REGIME,POINT])],"TOTAL_ASSETS"),"ASSET_FORM_CODE_UNRESOLVED")
    def test_05_conflicting_form(self):
        self.blocked(result([bs([FORM,LEGACY_FORM,REGIME,POINT])],"TOTAL_ASSETS"),"ASSET_FORM_CODE_UNRESOLVED")
    def test_06_wrong_label(self):
        self.blocked(result([bs(label="TỔNG CỘNG TÀI SẢN DÀI HẠN")],"TOTAL_ASSETS"),"SEMANTIC_LABEL_REVIEW_REQUIRED")
    def test_07_missing_point(self):
        self.blocked(result([bs([FORM,REGIME])],"TOTAL_ASSETS"),"PERIOD_DATE_MISSING")
    def test_08_impossible_date(self):
        self.blocked(result([bs([FORM,REGIME,"Tại ngày 31 tháng 09 năm 2026"])],"TOTAL_ASSETS"),"PERIOD_SOURCE_UNRESOLVED")
    def test_09_conflicting_point(self):
        self.blocked(result([bs([FORM,REGIME,POINT,"Tại ngày 31 tháng 12 năm 2026"])],"TOTAL_ASSETS"),"PERIOD_SOURCE_UNRESOLVED")
    def test_10_explicit_column_date(self):
        r=result([bs([FORM,REGIME],dated=True)],"TOTAL_ASSETS")
        self.ok(r,7088010821550,"POINT_IN_TIME")
        self.assertEqual(r["period_date"],"2026-09-30")
    def test_11_conflicting_column_date(self):
        self.blocked(result([bs([FORM,REGIME,"Tại ngày 31 tháng 12 năm 2026"],dated=True)],"TOTAL_ASSETS"),"PERIOD_DATE_CONFLICT")
    def test_12_positive_cf(self):
        r=result([cf()],"OPERATING_CASH_FLOW")
        self.ok(r,-4880610655,"SOURCE_RANGE")
        self.assertEqual(r["period_start"],"2026-01-01")
    def test_13_qualified_cf(self):
        r=result([cf(label=QUALIFIED)],"OPERATING_CASH_FLOW")
        self.blocked(r,"SEMANTIC_LABEL_REVIEW_REQUIRED")
        self.assertEqual(r["raw_value"],"(4.880.610.655)")
    def test_14_wrapped_cf_qualifier(self):
        r=result([cf(wrap="trước thay đổi vốn lưu động")],"OPERATING_CASH_FLOW")
        self.blocked(r,"SEMANTIC_LABEL_REVIEW_REQUIRED")
        self.assertTrue(r["adjacent_label_tokens"])
    def test_15_quarter_title_only(self):
        self.blocked(result([cf(["Quý 3 Năm 2026"])],"OPERATING_CASH_FLOW"),"PERIOD_RANGE_MISSING")
    def test_16_bad_range(self):
        self.blocked(result([cf(["Kỳ kế toán từ ngày 30/09/2026 đến ngày 01/01/2026"])],"OPERATING_CASH_FLOW"),"PERIOD_SOURCE_UNRESOLVED")
    def test_17_continuation_retains_point(self):
        pg=page(2,"",[],[("300","NỢ PHẢI TRẢ","588.578.129.084"),("400","VỐN CHỦ SỞ HỮU","6.499.432.692.466")],continuation=True)
        r=result([bs(),pg],"TOTAL_LIABILITIES")
        self.ok(r,588578129084,"POINT_IN_TIME")
        self.assertEqual(r["period_evidence"][0]["page"],1)
    def test_18_continuation_conflicting_point(self):
        pg=page(2,"",["Tại ngày 31 tháng 12 năm 2026"],[("300","NỢ PHẢI TRẢ","588.578.129.084")],continuation=True)
        self.blocked(result([bs(),pg],"TOTAL_LIABILITIES"),"PERIOD_SOURCE_UNRESOLVED")
    def test_19_no_cross_statement_period_inheritance(self):
        other=cf([]); other["page"]=2
        self.blocked(result([bs(),other],"OPERATING_CASH_FLOW"),"PERIOD_RANGE_MISSING")
    def test_20_low_conf_period(self):
        pg=bs()
        for t in pg["words"]:
            if t["text"]=="2026": t["conf"]=20
        self.blocked(result([pg],"TOTAL_ASSETS"),"PERIOD_SOURCE_UNRESOLVED")
    def test_21_low_conf_profile(self):
        pg=bs()
        for t in pg["words"]:
            if t["text"]=="B": t["conf"]=20
        self.blocked(result([pg],"TOTAL_ASSETS"),"ASSET_FORM_CODE_UNRESOLVED")
    def test_22_ytd_explicit_range(self):
        r=result([cf(parent="Lũy kế từ đầu năm đến cuối quý này")],"OPERATING_CASH_FLOW")
        self.ok(r,-4880610655,"YTD")
    def test_23_quarter_range_mismatch(self):
        r=result([cf(parent="Quý III")],"OPERATING_CASH_FLOW")
        self.blocked(r,"PERIOD_RANGE_ROLE_CONFLICT")
    def test_24_quarter_explicit_range(self):
        r=result([cf(["Kỳ kế toán từ ngày 01/07/2026 đến ngày 30/09/2026"],parent="Quý III")],"OPERATING_CASH_FLOW")
        self.ok(r,-4880610655,"QUARTER")
    def test_25_all_six_positive(self):
        bs1=bs(rows=[("280",ASSET,"7.088.010.821.550"),("300","NỢ PHẢI TRẢ","588.578.129.084"),("400","VỐN CHỦ SỞ HỮU","6.499.432.692.466")])
        inc=page(2,"BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH RIÊNG",[RANGE],
                 [("10","Doanh thu thuần","130.391.979.624"),("60","Lợi nhuận sau thuế","96.693.692.989")],flow=True,parent="Lũy kế từ đầu năm đến cuối quý này")
        c=cf(parent="Lũy kế từ đầu năm đến cuối quý này"); c["page"]=3
        out=b.bind_document([bs1,inc,c]); assert_no_verified(out)
        for k,r in out["six_indicators"].items():
            self.assertEqual(r["status"],"PENDING",(k,r))
            self.assertIsNotNone(r["period_date"])
            self.assertTrue(r["period_evidence"])
    def test_26_cumulative_parent_not_balance_leaf(self):
        d=b.bind_document([cf(parent="Lũy kế từ đầu năm đến cuối quý này")])
        self.assertEqual([c["role"] for c in d["pages"][0]["header"]["columns"]],["YTD_CURRENT","YTD_PRIOR"])
        self.assertEqual(d["six_indicators"]["OPERATING_CASH_FLOW"]["period_basis"],"YTD")
    def test_27_conflicting_statement_family(self):
        p=bs()
        for t in p["words"]:
            if t["y"]==20 and t["text"]=="TÌNH": t["text"]="LƯU"
            if t["y"]==20 and t["text"]=="HÌNH": t["text"]="CHUYỂN"
            if t["y"]==20 and t["text"]=="TÀI": t["text"]="TIỀN"
            if t["y"]==20 and t["text"]=="CHÍNH": t["text"]="TỆ"
        d=b.bind_document([p])
        self.assertEqual(d["pages"][0]["reason"],"HEADER_STATEMENT_FAMILY_CONFLICT")
    def test_28_ambiguous_cumulative_parent(self):
        self.blocked(result([cf(parent="Lũy kế")],"OPERATING_CASH_FLOW"),"PERIOD_RANGE_ROLE_CONFLICT")
    def test_29_low_conf_column_header(self):
        p=bs()
        for t in p["words"]:
            if t["y"]==290 and t["text"]=="cuối": t["conf"]=20
        self.blocked(result([p],"TOTAL_ASSETS"),"PERIOD_HEADER_EVIDENCE_INSUFFICIENT")
    def test_30_unknown_observed_profile(self):
        self.blocked(result([bs([FORM,"(Kèm theo Thông tư số 123/2026/TT-BTC)",POINT])],"TOTAL_ASSETS"),"ASSET_FORM_CODE_UNRESOLVED")
if __name__=="__main__": unittest.main(verbosity=2)
