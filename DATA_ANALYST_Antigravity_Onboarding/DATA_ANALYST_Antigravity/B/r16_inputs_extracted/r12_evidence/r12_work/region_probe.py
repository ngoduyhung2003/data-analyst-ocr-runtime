"""Two explicitly selected source-row diagnostics; no extraction promotion."""
import csv,hashlib,json,os,subprocess,time
from pathlib import Path
import pypdfium2 as pdfium
root=Path(__file__).resolve().parent
pdf_path=root/'inputs/KDC_Q3_2026.pdf'; grid=json.loads((root/'grid_probe.json').read_text()); pdf=pdfium.PdfDocument(pdf_path)
assert hashlib.sha256(pdf_path.read_bytes()).hexdigest()==grid['pdf_sha256']
out=root/'region_probe';out.mkdir(exist_ok=False)
# Selected only after freezing the original run: missing code and invalid numeric token.
# Column bounds come from detected grid. Vertical range comes from observed raw token row.
targets=[('missing_asset_code',7,1,2681,2713),('invalid_equity_amount',8,3,1845,1885)]
receipts=[];td=root.parent/'r11_work/tessdata'
for name,n,c,y0,y1 in targets:
  pg=pdf[n-1]; im=pg.render(scale=300/72).to_pil(); g=grid['pages'][str(n)]; xs=g['vertical_separators_px']; ratio=im.width/g['raster_width']; box=(round(xs[c]*ratio)+7,y0-10,round(xs[c+1]*ratio)-7,y1+10); crop=im.crop(box); fn=out/(name+'.png');crop.save(fn)
  ts=time.monotonic();res=subprocess.run(['tesseract',str(fn),'stdout','--tessdata-dir',str(td),'-l','vie+eng','--psm','7','tsv'],env={**os.environ,'OMP_THREAD_LIMIT':'1'},capture_output=True,timeout=20,check=True); raw=out/(name+'.tsv');raw.write_bytes(res.stdout)
  tokens=[{'text':r['text'],'confidence':float(r['conf'])} for r in csv.DictReader(res.stdout.decode().splitlines(),delimiter='\t') if r['text'].strip()]
  receipts.append(dict(target=name,page=n,bbox=box,tokens=tokens,elapsed_seconds=round(time.monotonic()-ts,3),crop_sha256=hashlib.sha256(fn.read_bytes()).hexdigest(),tsv_sha256=hashlib.sha256(res.stdout).hexdigest(),verification='NOT_PERFORMED'))
(out/'receipt.json').write_text(json.dumps(receipts,ensure_ascii=False,indent=2)+'\n');print(json.dumps(receipts,ensure_ascii=False,indent=2))
