import sys,json
from pathlib import Path
sys.path.insert(0,'r15_work/candidate')
import grid_table as g
import merge_grid
root=Path('r11_work/candidate/evidence/run');pdf_path=Path('r11_work/inputs/GMD_Q3_2026_SEPARATE.pdf')
sha='f8961bd4d8fcee2256af4c51e798ef389cee1dc033b408d53e4c552b4efae3ac'
assert g.sha(pdf_path)==sha
assert json.loads((root/'summary.json').read_text())['pdf_sha256']==sha
pages=[]
for p in sorted(root.glob('page_*_meta.json')):
 m=json.loads(p.read_text());t=root/p.name.replace('_meta.json','_raw.tsv')
 assert g.sha(t)==m['tsv_sha256'] and m['binder_coordinate_rotation_deg']==0
 pages.append(dict(page=m['page'],words=g.b.load(t),page_size=m['render_dimensions'],rotation=0,source_document_sha256=sha))
out=Path('r15_work/gmd_checked');out.mkdir(exist_ok=False)
o=g.OCR(out,Path('r11_work/tessdata'),0)
url='https://www.gemadept.com.vn/wp-content/uploads/2026/10/20261030-GMD-Bao-cao-tai-chinh-me-Q3.2026.pdf'
result=g.evaluate(pages,g.pdfium.PdfDocument(pdf_path),'2026-09-30','SEPARATE',o,'2026-01-01')
for f in result['six_indicators'].values():f.update(issuer='GMD',source_url=url,source_sha256=sha)
result.update(pdf_sha256=sha,verification='NOT_PERFORMED',new_ocr_calls=o.new_calls)
g.dump(out/'result.json',result)
doc=json.loads((root/'bound_document.json').read_text());doc['six_indicators']=json.loads((root/'final_six_indicators.json').read_text())
merged=merge_grid.merge(doc,result,sha=sha,issuer='GMD',url=url,period='2026-09-30',flow_start='2026-01-01',scope='SEPARATE')
assert merged['six_indicators']==doc['six_indicators']
g.dump(out/'merged.json',merged['six_indicators'])
print('GMD', {k:v['status'] for k,v in merged['six_indicators'].items()},'new OCR',o.new_calls)
