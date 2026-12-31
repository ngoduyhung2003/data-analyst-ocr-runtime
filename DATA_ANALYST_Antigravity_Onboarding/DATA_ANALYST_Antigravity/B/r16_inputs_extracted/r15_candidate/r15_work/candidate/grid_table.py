"""R15 bounded ruled-table fallback for R08. No company/page/answer constants.
Only explicit source headers, geometric cell assignment and exact target labels.
Output is provisional PENDING/NEEDS_REVIEW, never VERIFIED.
"""
from __future__ import annotations
import argparse, calendar, copy, datetime as dt, hashlib, json, os, re, subprocess, time
from pathlib import Path
from statistics import median
import numpy as np
import pypdfium2 as pdfium
from scipy.ndimage import binary_opening
import coordinate_binder as b

MIN_CONF=70
SPECS={s['indicator_key']:s for s in b.SIX_INDICATOR_SPECS}
# Complete labels, not substring matches. No qualifiers accepted.
LABELS={
 'TOTAL_ASSETS':r'tong (?:cong )?tai san',
 'TOTAL_LIABILITIES':r'no phai tra',
 'TOTAL_EQUITY':r'von chu so huu',
 'NET_REVENUE':r'doanh thu thuan(?: ve ban hang va cung cap dich vu)?',
 'NET_PROFIT_AFTER_TAX':r'loi nhuan sau thue(?: tndn| thu nhap doanh nghiep)?',
 'OPERATING_CASH_FLOW':r'luu chuyen tien thuan tu hoat dong kinh doanh',
}
DATE=r'ngay\s+(\d{1,2})\s+thang\s+(\d{1,2})\s+nam\s+(\d{4})'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def dump(p,v):Path(p).write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def fold(s):return re.sub(r'\s+',' ',b.fold(s)).strip()
def txt(ws):return ' '.join(t['text'] for t in ws)
def date_of(m):return dt.date(int(m[3]),int(m[2]),int(m[1]))
def confidence(ws):return min((t['conf'] for t in ws),default=-1)
def inside(t,l,r):return l<b.cx(t)<r
def grid(pg,width):
 a=np.asarray(pg.render(scale=2).to_pil().convert('L'))<100
 score=binary_opening(a,structure=np.ones((max(35,a.shape[0]//18),1),bool)).sum(axis=0)
 ids=np.flatnonzero(score>a.shape[0]*.25)
 groups=[g for g in np.split(ids,np.where(np.diff(ids)>5)[0]+1) if len(g)]
 xs=[float((g[0]+g[-1])/2)*width/a.shape[1] for g in groups]
 if len(xs) not in (6,8) or min(np.diff(xs),default=0)<width*.025:return None
 return xs
def clean_border(ws):
 # Only omit a standalone border token or a vertical bar touching a detected boundary.
 # No numeric character substitution. Attached bars need crop OCR for values.
 return [t for t in ws if t['text'].strip() not in ('|',)]
def header_text(ws):
 # Source header punctuation | represents ruled vertical lines; used only in semantic header parsing.
 return fold(' '.join(t['text'].strip('|') for t in ws if t['text'].strip('|')))
def parse_header(text,stmt):
 f=fold(text)
 if stmt=='BALANCE_SHEET':
  m=re.fullmatch(DATE,f)
  if not m:return None
  try:end=date_of(m)
  except ValueError:return None
  return dict(end=end.isoformat(),start=None,duration=None,role='POINT_IN_TIME')
 m=re.fullmatch(r'cho ky ke toan (quy\s+(?:[1-4]|i|ii|iii|iv)|(?:\d{1,2}|chin|sau|ba|muoi hai) thang) ket thuc '+DATE,f)
 if not m:return None
 duration=m[1]
 try:end=dt.date(int(m[4]),int(m[3]),int(m[2]))
 except ValueError:return None
 if end.day!=calendar.monthrange(end.year,end.month)[1]:return None
 if duration.startswith('quy '):
  q=duration.split()[1];q={'i':1,'ii':2,'iii':3,'iv':4}.get(q,int(q) if q.isdigit() else 0)
  if end.month!=3*q:return None
  months=3; role='QUARTER'
 else:
  word=duration.removesuffix(' thang');months={'chin':9,'sau':6,'ba':3,'muoi hai':12}.get(word,int(word) if word.isdigit() else 0);role='EXPLICIT_MONTH_DURATION'
  if not 1<=months<=12:return None
 i=end.year*12+end.month-1-months+1
 start=dt.date(i//12,i%12+1,1)
 return dict(end=end.isoformat(),start=start.isoformat(),duration=months,role=role)

def anchor_labels(lines,xs,spec):
 # Group into body rows via complete amount-aligned lines, attach preceding label-only lines
 # bounded by the previous nonempty row and vertical distance. Never invent a missing code.
 candidates=[]
 for i,ln in enumerate(lines):
  code=[t for t in ln if inside(t,xs[1],xs[2]) and t['text'].isdigit() and t['text'] in spec['codes']]
  if len(code)!=1:continue
  c=code[0]
  if not any(inside(t,xs[3],xs[-1]) and re.search(r'\d[.,]\d{3}[.,]\d{3}',t['text']) for t in ln):continue
  lab=[t for t in ln if inside(t,xs[0],xs[1])]
  for prev in reversed(lines[:i]):
   if b.cy(c)-max(b.cy(t) for t in prev)>4.2*c['h']:break
   if any(b.cx(t)>=xs[1] and re.search(r'\d',t['text']) for t in prev):break
   if not any(inside(t,xs[0],xs[1]) for t in prev):break
   lab=[t for t in prev if inside(t,xs[0],xs[1])]+lab
  # Candidate selection only; exact semantic gate uses clean crop if raw unreadable.
  f=fold(txt(lab));req=spec['label_required_all']
  if all(s in f for s in req) or (spec['indicator_key']=='TOTAL_EQUITY' and 'von chu' in f) or (spec['indicator_key']=='TOTAL_LIABILITIES' and 'phai tra' in f):
   candidates.append(dict(code=c,label=lab,line=ln,index=i))
 return candidates
def exact_label(key,raw,code):
 # Apostrophe is an OCR punctuation artifact in Vietnamese label text only.
 # Do not normalize any characters in numeric values or codes.
 f=fold(raw); f=re.sub(r"(?<=\w)[’'](?=\s|$)","",f)
 f=re.sub(r'^(?:[a-z]|[ivx]+|\d+)\s*[.)]\s*','',f)
 # Arithmetic suffix retained as evidence, validated if present; never determines value.
 m=re.search(r'\s*\(\s*(\d{2,3})\s*=\s*[0-9+\-–\s]+\)\s*$',f)
 if m:
  if int(m[1])!=int(code):return False
  f=f[:m.start()].strip()
 return bool(re.fullmatch(LABELS[key],f))

class OCR:
 def __init__(self,out,td,max_calls,prior=None):
  self.out=out;self.td=td;self.max_calls=max_calls;self.receipts=[];self.new_calls=0
  self.prior=prior
  self.cached=json.loads((prior/'ocr_receipts.json').read_text()) if prior else []

 def crop(self,im,box,page,kind,psm=6):
  if len(self.receipts)>=24:raise ValueError('REGION_BUDGET')
  x,y,x1,y1=map(round,box)
  if not(0<=x<x1<=im.width and 0<=y<y1<=im.height):raise ValueError('crop_bounds')
  ident=f'cell_{len(self.receipts):02}';impath=self.out/(ident+'.png');raw=self.out/(ident+'.tsv');im.crop((x,y,x1,y1)).save(impath)
  rec=dict(page=page,kind=kind,bbox=[x,y,x1,y1],crop_sha256=sha(impath),crop_file=impath.name,tsv_file=raw.name)
  self.receipts.append(rec)
  match=[r for r in self.cached if r['page']==page and r['kind']==kind and r['bbox']==[x,y,x1,y1] and r['crop_sha256']==rec['crop_sha256']]
  if len(match)>1:raise ValueError('ambiguous cached region')
  if match:
   prior=match[0];source=self.prior/prior['tsv_file']
   if Path(prior['tsv_file']).name!=prior['tsv_file'] or Path(prior['crop_file']).name!=prior['crop_file']:raise ValueError('cache path')
   if sha(source)!=prior['tsv_sha256'] or sha(self.prior/prior['crop_file'])!=rec['crop_sha256']:raise ValueError('cached region hash mismatch')
   raw.write_bytes(source.read_bytes());rec['execution_mode']='STORED_TSV_REPLAY'
  else:
   if self.new_calls>=self.max_calls:raise ValueError('OCR_BUDGET')
   self.new_calls+=1;rec['execution_mode']='NEW_LOCAL_OCR'
   r=subprocess.run(['tesseract',str(impath),'stdout','--tessdata-dir',str(self.td),'-l','vie+eng','--psm',str(psm),'tsv'],env={'PATH':os.environ['PATH'],'OMP_THREAD_LIMIT':'1','LANG':'C.UTF-8'},timeout=15,capture_output=True,check=True)
   raw.write_bytes(r.stdout)
  rec['tsv_sha256']=sha(raw);ws=b.load(raw)
  ordered=[t for ln in b._group_lines(ws) for t in ln]
  rec['tokens']=ws;rec['raw_text']=txt(ordered);rec['min_conf']=confidence(ws)
  return rec

def headers(words,xs,stmt,im,n,ocr):
 lines=b._group_lines(words)
 unit_lines=[ln for ln in lines if len(ln)==1 and fold(txt(ln))=='vnd' and confidence(ln)>=MIN_CONF]
 if len(unit_lines)!=1:return None,'UNIT_UNRESOLVED'
 unit=unit_lines[0][0]; top=unit['y']+unit['h']
 # First amount-bearing body row defines header lower bound.
 body=[ln for ln in lines if min(t['y'] for t in ln)>top and any(inside(t,xs[3],xs[-1]) and re.search(r'\d[.,]\d{3}[.,]\d{3}',t['text']) for t in ln)]
 if not body:return None,'BODY_UNRESOLVED'
 bottom=min(t['y'] for t in body[0])
 if not 20<bottom-top<im.height*.2:return None,'HEADER_GEOMETRY'
 cols=[]
 for c in range(3,len(xs)-1):
  ws=[t for ln in lines for t in ln if t['y']>=top and t['y']+t['h']<=bottom and inside(t,xs[c],xs[c+1])]
  ws=clean_border(ws);raw=header_text(ws);p=parse_header(raw,stmt);evidence=dict(tokens=ws,raw_text=raw,source='STORED_TSV')
  if p is None or confidence(ws)<MIN_CONF:
   evidence=ocr.crop(im,(xs[c]+7,top+6,xs[c+1]-7,bottom-9),n,'HEADER')
   p=parse_header(evidence['raw_text'],stmt) if evidence['min_conf']>=MIN_CONF else None
  if p is None:return None,'HEADER_COLUMN_UNRESOLVED'
  cols.append(dict(index=c,**p,evidence=evidence))
 if len({(c['end'],c['start']) for c in cols})!=len(cols):return None,'DUPLICATE_PERIOD'
 return dict(columns=cols,unit_token=unit,bounds=[top,bottom]),None

def possible_unbound_row(words,spec):
 # A plausible same-label/code row outside the supported table cannot be silently discarded.
 lines=b._group_lines(words)
 for i,ln in enumerate(lines):
  if not any(t['text'] in spec['codes'] for t in ln):continue
  nearby=[t for line in lines[max(0,i-1):i+2] for t in line]
  f=fold(txt(nearby))
  if all(k in f for k in spec['label_required_all']):return True
 return False

def evaluate(pages,pdf,period,scope,ocr,flow_start):
 results={k:[] for k in SPECS}; scans=[]; unresolved={k:[] for k in SPECS}
 if not 1<=len(pages)<=9 or any(not 1<=p['page']<=len(pdf) for p in pages):raise ValueError('PAGE_BUDGET')
 # A conflicting explicit source scope blocks the entire fallback.
 for pg in pages:
  m=b.extract_page_metadata(pg['words'],pg['page'])
  if m.get('scope') not in (None,scope) or m.get('scope_reason')=='CONFLICTING_SCOPE':return dict(six_indicators={k:dict(indicator_key=k,status='NEEDS_REVIEW',verification_status='NOT_PERFORMED',normalized_value_vnd=None,reasons=['DOCUMENT_SCOPE_CONFLICT']) for k in SPECS},scans=[])
 for pg in pages:
  n=pg['page'];w=pg['words'];m=b.extract_page_metadata(w,n);stmt=m.get('statement_type')
  eligible=[s for s in SPECS.values() if s['statement_type']==stmt]
  if not eligible or m.get('scope')!=scope or m['scope_status']!='DECLARED':continue
  page=pdf[n-1];wpt,hpt=page.get_size()
  if wpt*hpt*(300/72)**2>12000000:raise ValueError('RENDER_PIXEL_BUDGET')
  im=page.render(scale=300/72).to_pil()
  if list(im.size)!=pg['page_size']:raise ValueError('render dimension mismatch')
  xs=grid(page,im.width)
  if not xs:
   scans.append(dict(page=n,reason='GRID_UNSUPPORTED'))
   for s in eligible:
    if possible_unbound_row(w,s):unresolved[s['indicator_key']].append(n)
   continue
  lines=b._group_lines(w)
  found=[(s,r) for s in eligible for r in anchor_labels(lines,xs,s)]
  if not found:continue
  unit=m.get('unit',{})
  if unit.get('status')!='DECLARED' or unit.get('unit_code')!='VND' or unit.get('unit_multiplier')!=1:
   scans.append(dict(page=n,reason='UNIT_CONFLICT_OR_UNRESOLVED'))
   for s,r in found:unresolved[s['indicator_key']].append(n)
   continue
  h,err=headers(w,xs,stmt,im,n,ocr)
  scans.append(dict(page=n,grid=xs,header=h,reason=err,candidates=[s['indicator_key'] for s,_ in found]))
  if not h:
   for s,r in found:unresolved[s['indicator_key']].append(n)
   continue
  cur=[c for c in h['columns'] if c['end']==period]
  if stmt!='BALANCE_SHEET':
   # The explicit cumulative duration is preferred over quarter; do not match a previous year.
   cur=[c for c in cur if c['start']==flow_start]
   cur=sorted(cur,key=lambda c:c['duration'],reverse=True)
  if not cur:continue
  c=cur[0]
  if stmt=='BALANCE_SHEET' and len(cur)!=1:continue
  if stmt!='BALANCE_SHEET' and len(cur)>1 and cur[1]['duration']==c['duration']:continue
  for s,r in found:
   key=s['indicator_key'];code=r['code'];lab=r['label'];row=r['line'];reasons=[]
   # Require an explicit exact label. Re-read label only when needed, using auto-computed row extent.
   rawlab=txt(lab); le=dict(tokens=lab,raw_text=rawlab,source='STORED_TSV')
   if not exact_label(key,rawlab,code['text']) or confidence(lab)<MIN_CONF:
    if not lab:continue
    lo=min(t['y'] for t in lab);hi=max(t['y']+t['h'] for t in lab)
    le=ocr.crop(im,(xs[0]+8,max(0,lo-5),xs[1]-8,hi+5),n,'LABEL')
    rawlab=le['raw_text']
   if not exact_label(key,rawlab,code['text']):reasons.append('SEMANTIC_LABEL_REVIEW_REQUIRED')
   if le.get('min_conf',confidence(lab))<MIN_CONF:reasons.append('LABEL_LOW_CONFIDENCE')
   if code['conf']<MIN_CONF:reasons.append('ROW_ANCHOR_LOW_CONFIDENCE')
   # Do not omit qualifiers or attach amounts across an ambiguous later continuation.
   following=lines[r['index']+1:r['index']+2]
   if following:
    f=fold(txt(following[0]))
    if min(t['y'] for t in following[0])-max(t['y']+t['h'] for t in row)<2*code['h'] and re.search(r'\b(truoc thay doi|sau thay doi|khong bao gom|loai tru)\b',f):reasons.append('ADJACENT_QUALIFIER')
   cell=clean_border([t for t in row if inside(t,xs[c['index']],xs[c['index']+1])])
   # Reuse existing recovered value if valid, otherwise single cell OCR (same row, no correction).
   if len(cell)!=1 or b.parse(cell[0]['text']) is None or cell[0]['conf']<MIN_CONF:
    ve=ocr.crop(im,(xs[c['index']]+7,code['y']-10,xs[c['index']+1]-7,code['y']+code['h']+10),n,'VALUE',7)
    val=ve['raw_text'];vconf=ve['min_conf'];bbox=ve['bbox']
   else:
    t=cell[0];val=t['text'];vconf=t['conf'];bbox=[t['x'],t['y'],t['x']+t['w'],t['y']+t['h']];ve=dict(tokens=cell,source='STORED_TSV_OR_OVERLAY',raw_text=val)
   v=b.parse(val)
   if v is None or vconf<MIN_CONF:reasons.append('VALUE_OR_UNIT_INVALID')
   profile=None
   if key=='TOTAL_ASSETS':
    profile,_=b._context_evidence(w,n,h['bounds'][1],MIN_CONF)
    if profile['status']!='DECLARED' or profile['asset_code']!=code['text']:reasons.append('ASSET_FORM_CODE_UNRESOLVED')
   # Cross-check explicit source date in title; never infer the requested end from input.
   titlelines=[ln for ln in lines if max(t['y']+t['h'] for t in ln)<h['bounds'][0] and re.search(DATE,fold(txt(ln)))]
   try: ds={date_of(re.search(DATE,fold(txt(ln)))).isoformat() for ln in titlelines if confidence(ln)>=MIN_CONF}
   except ValueError:ds=set()
   if ds!={period}:reasons.append('TITLE_PERIOD_CONFLICT_OR_MISSING')
   results[key].append(dict(indicator_key=key,indicator_name_vi=s['indicator_name_vi'],statement_type=stmt,page=n,row_code=code['text'],row_label=rawlab,raw_value=val,parsed_value=v,unit_code='VND',unit_multiplier=1,scope=scope,period_date=c['end'],period_start=c['start'],period_basis=c['role'],column_role='CLOSE' if stmt=='BALANCE_SHEET' else 'CURRENT',column_header_text=c['evidence']['raw_text'],confidence=vconf,bbox_raw=bbox,label_evidence=le,code_evidence=code,value_evidence=ve,period_evidence=c['evidence'],title_period_evidence=titlelines,source_scope_evidence=m['scope_evidence'],unit_evidence=h['unit_token'],asset_profile=profile,reasons=reasons,status='PENDING' if not reasons else 'NEEDS_REVIEW',verification_status='NOT_PERFORMED',provenance_tier='REPORTED' if not reasons else 'UNVERIFIED',normalized_value_vnd=v if not reasons else None))
 out={}
 for k,rs in results.items():
  if unresolved[k]:out[k]=dict(indicator_key=k,status='NEEDS_REVIEW',verification_status='NOT_PERFORMED',provenance_tier='UNVERIFIED',normalized_value_vnd=None,reasons=['UNRESOLVED_ADDITIONAL_ROW'],unresolved_pages=unresolved[k],candidates=rs)
  elif len(rs)==1:out[k]=rs[0]
  else:out[k]=dict(indicator_key=k,status='NEEDS_REVIEW',verification_status='NOT_PERFORMED',provenance_tier='UNVERIFIED',normalized_value_vnd=None,reasons=['INDICATOR_NOT_FOUND' if not rs else 'AMBIGUOUS_MULTIPLE_ROW_MATCHES'],candidates=rs)
 return dict(six_indicators=out,scans=scans)

def load_pages(run,digest):
 pages=[]
 for d in sorted(run.glob('page_*')):
  m=json.loads((d/'metadata.json').read_text());t=d/'ocr.tsv'
  if m['pdf_sha256']!=digest or sha(t)!=m['tsv_sha256'] or m['binder_coordinate_rotation_deg']!=0:raise ValueError('stored evidence mismatch')
  pages.append(dict(page=m['page'],words=b.load(t),rotation=0,page_size=m['render_dimensions'],source_document_sha256=digest))
 if len({p['page'] for p in pages})!=len(pages):raise ValueError('duplicate pages')
 return pages
def main():
 p=argparse.ArgumentParser();p.add_argument('--pdf',type=Path,required=True);p.add_argument('--sha256',required=True);p.add_argument('--run',type=Path,required=True);p.add_argument('--td',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--period',required=True);p.add_argument('--scope',required=True);p.add_argument('--region',type=Path);p.add_argument('--cached',type=Path);p.add_argument('--flow-start',required=True);p.add_argument('--issuer',required=True);p.add_argument('--source-url',required=True);p.add_argument('--max-calls',type=int,default=16);a=p.parse_args()
 if sha(a.pdf)!=a.sha256 or not 0<=a.max_calls<=24 or a.pdf.stat().st_size>12000000:raise ValueError('INPUT_IDENTITY_OR_BUDGET')
 if dt.date.fromisoformat(a.flow_start)>dt.date.fromisoformat(a.period):raise ValueError('INVALID_PERIOD')
 if sha(a.td/'eng.traineddata')!='7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2':raise ValueError('TESSDATA_IDENTITY')
 if sha(a.td/'vie.traineddata')!='79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1':raise ValueError('TESSDATA_IDENTITY')
 a.out.mkdir(exist_ok=False);pdf=pdfium.PdfDocument(a.pdf);pages=load_pages(a.run,a.sha256)
 if a.region:
  from replay_grid import overlay
  from PIL import Image
  receipt=json.loads((a.region/'receipt.json').read_text())
  for i,r in enumerate(receipt['receipts']):
   im=pdf[r['page']-1].render(scale=300/72).to_pil().crop(r['bbox'])
   if not np.array_equal(np.asarray(im),np.asarray(Image.open(a.region/f"p{r['page']}_{i}.png"))):raise ValueError('region source pixels mismatch')
  pages=overlay(pages,receipt,a.region,a.sha256)
 o=OCR(a.out,a.td,a.max_calls,a.cached);started=time.monotonic()
 try:
  result=evaluate(pages,pdf,a.period,a.scope,o,a.flow_start);
  for f in result['six_indicators'].values():f.update(issuer=a.issuer,source_url=a.source_url,source_sha256=a.sha256)
  result.update(pdf_sha256=a.sha256,verification='NOT_PERFORMED',runtime_scope='LOCAL_DIAGNOSTIC_NOT_R05_ATTESTED',new_ocr_calls=o.new_calls,replayed_region_calls=len(o.receipts)-o.new_calls,requested_flow_start=a.flow_start,elapsed_seconds=round(time.monotonic()-started,3))
  dump(a.out/'result.json',result)
  print(json.dumps({k:[v['status'],v.get('raw_value'),v['reasons']] for k,v in result['six_indicators'].items()},ensure_ascii=False))
 finally:dump(a.out/'ocr_receipts.json',o.receipts)
if __name__=='__main__':main()
