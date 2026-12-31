"""Offline candidate extraction only. TSV coordinates at native rendered DPI.
No accounting identity, expected value, symbol, page index or fixed column x in binder.
Not a verifier; all results remain PENDING or NEEDS_REVIEW.
"""
import csv, re, unicodedata, json, sys
from statistics import median
from pathlib import Path

def fold(s):
    return ''.join(c for c in unicodedata.normalize('NFD',s.lower().replace('đ','d')) if not unicodedata.combining(c))
def load(path):
    out=[]
    with open(path,encoding='utf-8') as f:
        for i,r in enumerate(csv.DictReader(f,delimiter='\t'),2):
            if r['level']!='5' or not r['text'].strip(): continue
            x,y,w,h=map(int,(r['left'],r['top'],r['width'],r['height']))
            out.append(dict(id=i,text=r['text'].strip(),x=x,y=y,w=w,h=h,conf=float(r['conf'])))
    return out

def cx(t): return t['x']+t['w']/2
def cy(t): return t['y']+t['h']/2
def overlap(a,b):
    return max(0,min(a['y']+a['h'],b['y']+b['h'])-max(a['y'],b['y']))/min(a['h'],b['h']) if min(a['h'],b['h'])>0 else 0

def header(words):
    # Identify complete three-token column headings by vertical overlap and order.
    hits={k:[] for k in ('CLOSE','OPEN')}
    for k,phrase in [('CLOSE',['so','cuoi','nam']),('OPEN',['so','dau','nam'])]:
        for a in words:
            if fold(a['text'])!=phrase[0]:continue
            row=sorted((t for t in words if overlap(a,t)>=.5),key=lambda t:t['x'])
            ix=next((i for i,t in enumerate(row) if t['id']==a['id']),-1)
            group=row[ix:ix+3] if ix>=0 else []
            if [fold(t['text']) for t in group]==phrase:
                hits[k].append(group)
    if any(len(v)!=1 for v in hits.values()):return None
    c,o=(hits[k][0] for k in ('CLOSE','OPEN'))
    if overlap(c[0],o[0])<.5 or cx(c[0])>=cx(o[0]):return None
    # Find code heading above 'số', to left of amount headings, same header region.
    h=median(t['h'] for t in c+o)
    code=[t for t in words if fold(t['text'])=='ma' and 0<cy(c[0])-cy(t)<2.5*h and cx(t)<cx(c[0])]
    if len(code)!=1:return None
    code=code[0]; sub=[t for t in words if fold(t['text']).strip('.')=='so' and overlap(c[0],t)>=.5 and abs(cx(t)-cx(code))<=h]
    if len(sub)!=1:return None
    # The note heading may be poorly OCRed; require its second line 'minh'.
    note=[t for t in words if fold(t['text'])=='minh' and overlap(c[0],t)>=.5 and cx(code)<cx(t)<cx(c[0])]
    if len(note)!=1:return None
    ccenter=(c[0]['x']+c[-1]['x']+c[-1]['w'])/2
    ocenter=(o[0]['x']+o[-1]['x']+o[-1]['w'])/2
    return dict(code=code,sub=sub[0],note=note[0],CLOSE=c,OPEN=o,code_tol=h*.9,split=(ccenter+ocenter)/2,amount_left=(note[0]['x']+note[0]['w']+c[0]['x'])/2,amount_right=o[-1]['x']+o[-1]['w']+1.5*h,header_bottom=max(t['y']+t['h'] for t in c+o))

def parse(s):
    # Strict integer VND-style tokens; no repair, guessed zero or separator substitution.
    if not re.fullmatch(r'(?:-?(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)|\((?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)\))',s):return None
    return -int(s[1:-1].replace('.','')) if s.startswith('(') else int(s.replace('.',''))

def bind(words, min_conf=70):
    h=header(words)
    if h is None:return dict(status='NEEDS_REVIEW',reason='HEADER_UNRESOLVED',rows=[])
    codes=[t for t in words if t['y']>=h['header_bottom'] and abs(cx(t)-cx(h['code']))<=h['code_tol'] and re.fullmatch(r'[0-9]{2,3}[a-z]?',t['text'])]
    out=[]
    for code in codes:
        row=[t for t in words if overlap(code,t)>=.6 and abs(cy(t)-cy(code))<=.55*code['h']]
        labels=sorted((t for t in row if t['x']+t['w']<=h['code']['x']-h['code_tol']),key=lambda t:t['x'])
        r=dict(code=code['text'],anchor=code,label=' '.join(t['text'] for t in labels),label_tokens=labels,cells={},status='NEEDS_REVIEW')
        peers=[t for t in codes if t['id']!=code['id'] and overlap(t,code)>=.5]
        if peers or not labels or code['conf']<min_conf:
            r['reason']='ROW_ANCHOR_AMBIGUOUS_OR_LOW_CONF';out.append(r);continue
        for role,left,right in [('CLOSE',h['amount_left'],h['split']),('OPEN',h['split'],h['amount_right'])]:
            # Include all tokens intersecting column region, including nonnumeric noise.
            ts=[t for t in row if t['x']<right and t['x']+t['w']>left]
            if len(ts)!=1: r['cells'][role]=dict(status='NEEDS_REVIEW',reason='TOKEN_COUNT',tokens=ts);continue
            t=ts[0];v=parse(t['text'])
            other=[a for a in codes if a['id']!=code['id'] and overlap(t,a)>=.5]
            if v is None or t['conf']<min_conf or other or t['x']<left or t['x']+t['w']>right:
                r['cells'][role]=dict(status='NEEDS_REVIEW',reason='TOKEN_AMBIGUOUS_OR_LOW_CONF',tokens=ts);continue
            r['cells'][role]=dict(status='PENDING',raw=t['text'],value=v,token=t,y_overlap=overlap(code,t))
        if all(r['cells'].get(k,{}).get('status')=='PENDING' for k in ('CLOSE','OPEN')):r['status']='PENDING'
        out.append(r)
    # No code may silently be accepted more than once on a page.
    for r in out:
        if sum(z['code']==r['code'] for z in out)>1:r['status']='NEEDS_REVIEW';r['reason']='DUPLICATE_CODE'
    return dict(status='PENDING',header=h,rows=out)

if __name__=='__main__':
    for path in sys.argv[1:]:
        result=bind(load(path));Path(path).with_suffix('.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(path,result['status'],len(result['rows']))
