"""Bounded independent PDF evaluation; unchanged R08 and auxiliary modules.
Caller locks issuer PDF source after acquisition and selects cover through statements.
Not a production adapter. No network inside replay. No reference answer input."""
import argparse,json,subprocess,hashlib,sys,os,time,math
from pathlib import Path
from contextlib import closing
import pypdfium2 as pdfium
import fitz
sys.path.insert(0,str(Path(__file__).parent/'deploy'))
import coordinate_binder as b
from region_ocr_recovery import recover_document,sha
from cash_flow_source_conflict import audit,attach_diagnostic
def main():
 p=argparse.ArgumentParser();p.add_argument('--pdf',required=True);p.add_argument('--expected-sha',required=True);p.add_argument('--tessdata',required=True);p.add_argument('--out',required=True);p.add_argument('--pages',type=int,required=True);a=p.parse_args()
 assert 1<=a.pages<=9 and sha(a.pdf)==a.expected_sha
 td=Path(a.tessdata).resolve()
 assert sha(td/'eng.traineddata')=='7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2'
 assert sha(td/'vie.traineddata')=='79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1'
 out=Path(a.out);out.mkdir(parents=True,exist_ok=False)
 env={'PATH':os.environ['PATH'],'OMP_THREAD_LIMIT':'1','LANG':'C.UTF-8'}
 start=time.monotonic()
 with fitz.open(a.pdf) as doc:
  inventory=[{'page':i+1,'text_chars':len(doc[i].get_text()),'image_count':len(doc[i].get_images())} for i in range(len(doc))]
 (out/'preflight_inventory.json').write_text(json.dumps(inventory,indent=2))
 pages=[];meta={}
 with closing(pdfium.PdfDocument(a.pdf)) as doc:
  assert a.pages<=len(doc)<=300
  for n in range(1,a.pages+1):
   t=time.monotonic()
   with closing(doc[n-1]) as pg:
    w,h=pg.get_size();rot=pg.get_rotation()
    assert 0<math.ceil(w*300/72)*math.ceil(h*300/72)<=12_000_000
    with closing(pg.render(scale=300/72,may_draw_forms=False)) as bm:
     im=bm.to_pil().convert('RGB')
   # No orientation guessing: the selected source pages have upright PDFium renders, as reviewed in contact sheet.
   img=out/f'page_{n:02d}.png'; im.save(img,dpi=(300,300))
   r=subprocess.run(['tesseract',str(img),'stdout','--tessdata-dir',str(td),'-l','vie+eng','--psm','6','tsv'],env=env,capture_output=True,timeout=25,check=True)
   assert len(r.stdout)<=2_000_000
   tsv=out/f'page_{n:02d}_raw.tsv';tsv.write_bytes(r.stdout)
   m={'page':n,'pdf_rotate_deg':rot,'pdfium_applied_pdf_rotate':True,'pixel_orientation_correction_ccw_deg':0,'binder_coordinate_rotation_deg':0,'page_rect_pt':[0,0,w,h],'render_dimensions':list(im.size),'render_sha256':sha(img),'tsv_sha256':sha(tsv),'elapsed_seconds':round(time.monotonic()-t,3)}
   meta[n]=m;pages.append({'page':n,'words':b.load(tsv),'page_size':list(im.size),'rotation':0,'source_document_sha256':a.expected_sha})
   (out/f'page_{n:02d}_meta.json').write_text(json.dumps(m,indent=2));img.unlink();im.close()
   print('OCR page',n,'words',len(pages[-1]['words']),'seconds',m['elapsed_seconds'],flush=True)
 assert sha(a.pdf)==a.expected_sha
 bound=b.bind_document(pages,document_sha256=a.expected_sha)
 (out/'bound_document.json').write_text(json.dumps(bound,ensure_ascii=False,indent=2))
 (out/'before_six_indicators.json').write_text(json.dumps(bound['six_indicators'],ensure_ascii=False,indent=2))
 # Region recovery receives already-bound original tokens; max 2 cells, unchanged fail-closed gate.
 receipt,facts=recover_document(a.pdf,pages,meta,a.expected_sha,out/'region_recovery',tessdata_dir=str(td))
 # CFO diagnostic only applies when source match + semantic blocker present; no promotion.
 diagnostic=audit(bound,pages,a.expected_sha)
 # This diagnostic is only based on original bound source; if CFO itself had recovered, do not attach.
 facts=attach_diagnostic(facts,diagnostic)
 (out/'cash_flow_diagnostic.json').write_text(json.dumps(diagnostic,ensure_ascii=False,indent=2))
 (out/'final_six_indicators.json').write_text(json.dumps(facts,ensure_ascii=False,indent=2))
 summary={'pdf_sha256':a.expected_sha,'pages':a.pages,'tesseract':subprocess.check_output(['tesseract','--version'],text=True).splitlines()[0],'pdfium':str(pdfium.PDFIUM_INFO),'pypdfium':str(pdfium.PYPDFIUM_INFO),'language_hashes':{n:sha(td/f'{n}.traineddata') for n in ('eng','vie')},'elapsed_seconds':round(time.monotonic()-start,3),'pending':sum(f['status']=='PENDING' for f in facts.values()),'verified':0,'region_targets':receipt['targets'],'cash_flow_diagnostic_status':diagnostic['status'],'indicators':{k:{f:v.get(f) for f in ('status','raw_value','normalized_value_vnd','period_start','period_date','scope','reasons','page','row_code','confidence')} for k,v in facts.items()},'page_results':[{ 'page':x['page'],'status':x['status'],'reason':x.get('reason'),'statement':(x.get('effective_context') or {}).get('statement_type'),'header_reason':x.get('header_reason'),'rows':len(x.get('rows',[]))} for x in bound['pages']]}
 (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
 print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
if __name__=='__main__':main()
