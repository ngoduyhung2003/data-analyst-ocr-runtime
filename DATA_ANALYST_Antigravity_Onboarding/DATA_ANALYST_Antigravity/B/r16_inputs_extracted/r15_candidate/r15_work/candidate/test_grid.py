import unittest,copy
import grid_table as g
from merge_grid import merge
class GridTests(unittest.TestCase):
 def test_date(self):
  self.assertEqual(g.parse_header('Ngày 30 tháng 9 năm 2026','BALANCE_SHEET')['end'],'2026-09-30')
  self.assertIsNone(g.parse_header('Ngày 31 tháng 9 năm 2026','BALANCE_SHEET'))
 def test_duration(self):
  x=g.parse_header('Cho kỳ kế toán chín tháng kết thúc ngày 30 tháng 9 năm 2026','INCOME_STATEMENT')
  self.assertEqual(x['start'],'2026-01-01')
  self.assertEqual(x['duration'],9)
 def test_quarter(self):
  self.assertEqual(g.parse_header('Cho kỳ kế toán quý 3 kết thúc ngày 30 tháng 9 năm 2026','INCOME_STATEMENT')['start'],'2026-07-01')
  self.assertIsNone(g.parse_header('Cho kỳ kế toán quý 2 kết thúc ngày 30 tháng 9 năm 2026','INCOME_STATEMENT'))
 def test_missing_period(self):
  self.assertIsNone(g.parse_header('Cho kỳ kế toán chín tháng kết thúc ngày 30 tháng 9','INCOME_STATEMENT'))
 def test_no_partial_month(self):
  self.assertIsNone(g.parse_header('Cho kỳ kế toán chín tháng kết thúc ngày 29 tháng 9 năm 2026','INCOME_STATEMENT'))
 def test_qualifier(self):
  self.assertTrue(g.exact_label('OPERATING_CASH_FLOW','Lưu chuyển tiền thuần từ hoạt động kinh doanh','20'))
  self.assertFalse(g.exact_label('OPERATING_CASH_FLOW','Lưu chuyển tiền thuần từ hoạt động kinh doanh trước thay đổi vốn lưu động','20'))
 def test_formula(self):
  self.assertTrue(g.exact_label('TOTAL_ASSETS','Tổng cộng tài sản (280=100+200)','280'))
  self.assertFalse(g.exact_label('TOTAL_ASSETS','Tổng cộng tài sản (270=100+200)','280'))
 def test_punctuation(self):
  self.assertTrue(g.exact_label('TOTAL_LIABILITIES',"C. Nợ’ phải trả",'300'))
  self.assertFalse(g.exact_label('TOTAL_LIABILITIES','Nợ phải trả ngắn hạn','300'))
 def set_doc(self):
  sha='a'*64;self.kw=dict(sha=sha,issuer='X',url='https://example.org/source.pdf',scope='SEPARATE',period='2026-09-30',flow_start='2026-01-01')
  old={k:dict(status='NEEDS_REVIEW',reasons=['INDICATOR_NOT_FOUND']) for k in g.SPECS}
  self.doc=dict(six_indicators=old,document_scopes_observed=['SEPARATE'],pages=[dict(page=1,reason='HEADER_UNRESOLVED')])
  self.fb=dict(pdf_sha256=sha,verification='NOT_PERFORMED',six_indicators=copy.deepcopy(old))
  self.fact=dict(status='PENDING',source_sha256=sha,issuer='X',source_url=self.kw['url'],scope='SEPARATE',period_date='2026-09-30',period_start='2026-01-01',statement_type='CASH_FLOW',row_code='20',row_label='Lưu chuyển tiền thuần từ hoạt động kinh doanh',verification_status='NOT_PERFORMED',provenance_tier='REPORTED',reasons=[],confidence=90,unit_code='VND',unit_multiplier=1,raw_value='(123.456.789)',normalized_value_vnd=-123456789,page=1)
  self.fb['six_indicators']['OPERATING_CASH_FLOW']=self.fact
 def result(self):return merge(self.doc,self.fb,**self.kw)['six_indicators']['OPERATING_CASH_FLOW']
 def test_merge(self):
  self.set_doc();self.assertEqual(self.result()['status'],'PENDING')
 def test_conflict(self):
  self.set_doc();self.doc['six_indicators']['OPERATING_CASH_FLOW']['reasons']=['SEMANTIC_LABEL_REVIEW_REQUIRED'];self.assertEqual(self.result()['status'],'NEEDS_REVIEW')
 def test_existing(self):
  self.set_doc();self.doc['six_indicators']['OPERATING_CASH_FLOW']={'status':'PENDING','normalized_value_vnd':7};self.assertEqual(self.result()['normalized_value_vnd'],7)
 def test_reject_corruption(self):
  for field,bad in [('source_sha256','b'*64),('period_start','2026-07-01'),('scope','CONSOLIDATED'),('confidence',69),('normalized_value_vnd',1),('verification_status','VERIFIED'),('row_label','Lưu chuyển tiền thuần từ hoạt động kinh doanh trước thay đổi vốn lưu động')]:
   with self.subTest(field=field):
    self.set_doc();self.fact[field]=bad;self.assertEqual(self.result()['status'],'NEEDS_REVIEW')
 def test_scope_conflict(self):
  self.set_doc();self.doc['document_scopes_observed'].append('CONSOLIDATED');self.assertEqual(self.result()['status'],'NEEDS_REVIEW')
 def test_existing_page_gate(self):
  self.set_doc();self.doc['pages'][0]['reason']='OTHER';self.assertEqual(self.result()['status'],'NEEDS_REVIEW')
 def test_hash_mismatch(self):
  self.set_doc();self.fb['pdf_sha256']='b'*64
  with self.assertRaises(ValueError):self.result()
if __name__=='__main__':unittest.main()
