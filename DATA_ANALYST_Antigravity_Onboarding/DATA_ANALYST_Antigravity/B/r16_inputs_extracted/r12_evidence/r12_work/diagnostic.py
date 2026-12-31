"""Bounded local diagnostic, NOT the R05 attested container or full R03 bridge."""
import argparse, hashlib, json, os, sys, subprocess, time
from pathlib import Path
import pypdfium2 as pdfium
from PIL import __version__ as pil_version
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'r03/src'))
from deploy import coordinate_binder as b
from deploy import region_ocr_recovery as region
from deploy import cash_flow_source_conflict as cfo
from real_doc_sandbox_adapter import parse_tsv_words
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def write(p,x): p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def main():
 a=argparse.ArgumentParser(); a.add_argument('--pdf',type=Path,required=True); a.add_argument('--sha256',required=True); a.add_argument('--bytes',type=int,required=True); a.add_argument('--pages',nargs='+',type=int,required=True); a.add_argument('--tessdata',type=Path,required=True); a.add_argument('--out',type=Path,required=True); a.add_argument('--scope',required=True); a.add_argument('--period',required=True); args=a.parse_args()
 pdf=args.pdf.resolve(); td=args.tessdata.resolve(); out=args.out.resolve(); assert sha(pdf)==args.sha256 and pdf.stat().st_size==args.bytes<=12000000
 assert 1<=len(args.pages)<=9 and args.pages==sorted(set(args.pages))
 policy=json.loads((ROOT/'r03/bridge_runtime/r05_policy.json').read_text())
 assert all(sha(td/(k+'.traineddata'))==v for k,v in policy['ocr']['traineddata_sha256'].items())
 worker=ROOT/'r03/bridge_runtime/page_ocr.py'
 out.mkdir(exist_ok=False); start=time.monotonic(); rec=[]; meta={}; files=[]
 env={'PATH':os.environ['PATH'],'LANG':'C.UTF-8','OMP_THREAD_LIMIT':'1','TESSDATA_PREFIX':str(td)}
 for n in args.pages:
  p=out/f'page_{n:02d}'; p.mkdir(); subprocess.run([sys.executable,'-I','-B',str(worker),str(pdf),str(n),str(p),'--raw-only'],env=env,timeout=45,check=True)
  m=json.loads((p/'result.json').read_text()); assert m['status']=='RAW_OCR_COMPLETE' and m['page']==n and m['pdf_sha256']==args.sha256
  assert sha(p/'ocr.tsv')==m['tsv_sha256'] and sha(p/'render.png')==m['render_sha256']
  assert m['traineddata_sha256']==policy['ocr']['traineddata_sha256']
  raw=(p/'ocr.tsv').read_bytes(); assert m.pop('tsv').encode()==raw
  m.update(pdf_rotate_deg=m.pop('rotation'),pdfium_applied_pdf_rotate=True,pixel_orientation_correction_ccw_deg=0,binder_coordinate_rotation_deg=0)
  meta[n]=m; rec.append(dict(page=n,words=parse_tsv_words(raw.decode()),rotation=0,page_size=m['render_dimensions'],source_document_sha256=args.sha256))
  write(p/'metadata.json',m); (p/'result.json').unlink(); print('OCR',n,'seconds',m['elapsed_seconds'],flush=True)
  # Retain hashes and raw TSV; original PDF allows independent render verification.
  (p/'render.png').unlink()
 assert sha(pdf)==args.sha256
 bound=b.bind_document(rec,document_sha256=args.sha256); write(out/'bound.json',bound)
 write(out/'before_region.json',bound['six_indicators'])
 receipt,facts=region.recover_document(pdf,rec,meta,args.sha256,out/'region',tessdata_dir=str(td))
 diag=cfo.audit(bound,rec,args.sha256); facts=cfo.attach_diagnostic(facts,diag)
 for f in facts.values():
  if f['status']=='PENDING' and (f.get('scope')!=args.scope or f.get('period_date')!=args.period):
   f['status']='NEEDS_REVIEW';f['normalized_value_vnd']=None;f['reasons'].append('REQUEST_SCOPE_OR_PERIOD_MISMATCH')
 assert not any(f['status']=='VERIFIED' for f in facts.values())
 write(out/'cash_flow_diagnostic.json',diag); write(out/'final_six_indicators.json',facts)
 summary=dict(status='PARTIAL',runtime_scope='LOCAL_DIAGNOSTIC_NOT_R05_ATTESTED',ocr_mode='NEW_LOCAL_OCR_EXECUTION',pdf_sha256=args.sha256,pdf_bytes=args.bytes,pages=args.pages,new_ocr_calls=len(rec),region_ocr_calls=sum(len(t['attempts']) for t in receipt['targets']),runtime_seconds=round(time.monotonic()-start,3),worker_sha256=sha(worker),binder_sha256=sha(b.__file__),pypdfium2=str(pdfium.PYPDFIUM_INFO),pdfium=str(pdfium.PDFIUM_INFO),pillow=pil_version,tesseract=meta[args.pages[0]]['tesseract'],traineddata_sha256=policy['ocr']['traineddata_sha256'],peak_worker_hwm_kib=max(m['self_vmhwm_kib'] for m in meta.values()),peak_tess_hwm_kib=max(m['tesseract_vmhwm_kib'] for m in meta.values()),pending=sum(f['status']=='PENDING' for f in facts.values()),verified=0,indicators={k:{x:f.get(x) for x in ['status','raw_value','normalized_value_vnd','page','row_code','period_date','period_start','scope','reasons','confidence']} for k,f in facts.items()},page_results=[dict(page=p['page'],status=p['status'],statement=(p.get('effective_context') or {}).get('statement_type'),rows=len(p.get('rows',[])),reason=p.get('reason')) for p in bound['pages']])
 write(out/'summary.json',summary); print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
if __name__=='__main__':main()
