"""Bounded development diagnostic: geometry + row formula, never promotes facts."""
import csv, re, json, hashlib, subprocess, os, argparse, time
from pathlib import Path
import pypdfium2 as pdfium
import numpy as np
from scipy.ndimage import binary_opening

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def words(p): return [dict(text=r['text'],x=int(r['left']),y=int(r['top']),w=int(r['width']),h=int(r['height'])) for r in csv.DictReader(p.open(),delimiter='\t') if r['text'].strip() and r['level']=='5']
def select(w,xs):
    # Require formula in label column, and an amount in a numeric column on same baseline.
    targets=[]
    for a in w:
        m=re.fullmatch(r'\((\d{2,3})',a['text'])
        if not m or not xs[0]<a['x']<xs[1]: continue
        y=a['y']+a['h']/2
        row=[b for b in w if abs(b['y']+b['h']/2-y)<max(12,a['h']*.6)]
        label=' '.join(b['text'] for b in sorted(row,key=lambda b:b['x']) if b['x']<xs[1])
        if '=' not in label: continue
        if not any(b['x']>=xs[3] and re.search(r'\d[.,]\d{3}',b['text']) for b in row): continue
        code=[b for b in row if xs[1]<=b['x']<xs[2] and re.fullmatch(r'\d{2,3}',b['text'])]
        if len(code)==1 and code[0]['text']==m[1]: continue
        targets.append((1,y,a['h'],'FORMULA_CODE_DISAGREEMENT',m[1]))
    for a in w:
        if not re.search(r'[^\d.,()|\s-]',a['text']) or not re.search(r'\d{3}\.\d{3}\.\d{3}',a['text']): continue
        for c in range(3,len(xs)-1):
            if xs[c]<=a['x']+a['w']/2<xs[c+1]: targets.append((c,a['y']+a['h']/2,a['h'],'INVALID_NUMERIC_TOKEN',None));break
    return targets

def run(pdf_path,run_dir,td,out):
    out.mkdir(exist_ok=False); pdf=pdfium.PdfDocument(pdf_path); digest=sha(pdf_path); receipts=[]; start=time.monotonic()
    for folder in sorted(run_dir.glob('page_*')):
        meta=json.loads((folder/'metadata.json').read_text()); raw=folder/'ocr.tsv'; n=meta['page']
        if meta['pdf_sha256']!=digest or sha(raw)!=meta['tsv_sha256']: raise ValueError('identity mismatch')
        pg=pdf[n-1]; im=pg.render(scale=300/72).to_pil();
        if list(im.size)!=meta['render_dimensions']: raise ValueError('dimension mismatch')
        a=np.asarray(pg.render(scale=2).to_pil().convert('L'))<100
        score=binary_opening(a,structure=np.ones((max(35,a.shape[0]//18),1),bool)).sum(axis=0); ids=np.flatnonzero(score>a.shape[0]*.25)
        groups=[g for g in np.split(ids,np.where(np.diff(ids)>5)[0]+1) if len(g)]; xs=[(g[0]+g[-1])/2*im.width/a.shape[1] for g in groups]
        if len(xs) not in (6,8): continue
        for c,y,h,reason,formula in select(words(raw),xs):
            if len(receipts)>=16: break
            box=(round(xs[c])+7,max(0,round(y-h/2)-10),round(xs[c+1])-7,min(im.height,round(y+h/2)+10)); stem=f'p{n}_{len(receipts)}'; crop=out/(stem+'.png'); im.crop(box).save(crop)
            res=subprocess.run(['tesseract',str(crop),'stdout','--tessdata-dir',str(td),'-l','vie+eng','--psm','7','tsv'],env={**os.environ,'OMP_THREAD_LIMIT':'1'},capture_output=True,timeout=10,check=True); t=out/(stem+'.tsv');t.write_bytes(res.stdout)
            tokens=[r for r in csv.DictReader(res.stdout.decode().splitlines(),delimiter='\t') if r['text'].strip()]; receipts.append(dict(page=n,bbox=box,reason=reason,formula_code=formula,tokens=[(r['text'],r['conf']) for r in tokens],crop_sha256=sha(crop),tsv_sha256=sha(t),status='NEEDS_REVIEW'))
    result=dict(pdf_sha256=digest,ocr_calls=len(receipts),elapsed=time.monotonic()-start,verification='NOT_PERFORMED',receipts=receipts); (out/'receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('pdf',type=Path);p.add_argument('run',type=Path);p.add_argument('tessdata',type=Path);p.add_argument('out',type=Path);a=p.parse_args();run(a.pdf,a.run,a.tessdata,a.out)
