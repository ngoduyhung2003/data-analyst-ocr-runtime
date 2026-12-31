"""R01 narrow synthetic pilot; no operational authority, no network."""
import hashlib, json, re
from pathlib import Path
from decimal import Decimal

VERDICTS={'SUPPORTED','CONTRADICTED','INSUFFICIENT','CONFLICT','ABSTAIN'}
MAX_BYTES=262144
class ContractError(ValueError): pass

def require(cond,msg):
    if not cond: raise ContractError(msg)
def fields(obj,keys):
    require(type(obj) is dict and set(obj)==set(keys),'exact object fields required')
def string(v,limit=4096):
    require(type(v) is str and 0<len(v)<=limit,'invalid string')
def unique_pairs(pairs):
    out={}
    for k,v in pairs:
        require(k not in out,'duplicate JSON key'); out[k]=v
    return out
def read_json(path):
    b=Path(path).read_bytes(); require(len(b)<=MAX_BYTES,'oversized JSON')
    def bad(x): raise ContractError('nonfinite JSON constant')
    return json.loads(b.decode('utf-8'),object_pairs_hook=unique_pairs,parse_constant=bad)
def dump(obj,path):
    Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def digest(s): return hashlib.sha256(s.encode('utf-8')).hexdigest()
def validate_input(obj,corpus=None):
    fields(obj,{'cases'}); cases=obj['cases']; require(type(cases) is list and 0<len(cases)<=8,'case count')
    ids=set(); refs=set()
    for c in cases:
        fields(c,{'case_id','claim','sources'}); cid=c['case_id']; string(cid,16); require(re.fullmatch(r'K\d{2}',cid) is not None and cid not in ids,'case id'); ids.add(cid)
        string(c['claim']); require(type(c['sources']) is list and 0<len(c['sources'])<=8,'sources required')
        for s in c['sources']:
            fields(s,{'ref','text','sha256'}); ref=s['ref']; string(ref,32); string(s['text']); string(s['sha256'],64)
            require(re.fullmatch(re.escape(cid)+r'-P\d+',ref) is not None and ref not in refs,'source ref'); refs.add(ref)
            require(re.fullmatch(r'[0-9a-f]{64}',s['sha256']) is not None and digest(s['text'])==s['sha256'],'source digest mismatch')
            if corpus is not None:
                require((Path(corpus)/(ref+'.txt')).read_bytes()==s['text'].encode('utf-8'),'source file bytes mismatch')
    if corpus is not None:
        require({p.name for p in Path(corpus).iterdir()}=={ref+'.txt' for ref in refs},'corpus inventory mismatch')
    return cases

ROW=re.compile(r'(?P<metric>Lợi nhuận sau thuế|Doanh thu thuần) \| phạm vi=(?P<scope>hợp nhất|riêng lẻ) \| kỳ=(?P<period>quý III/2026|lũy kế 9 tháng/2026) \| giá trị=(?P<value>-?\d{1,12}(?:\.\d{1,6})?) \| đơn vị=(?P<unit>triệu đồng|tỷ đồng)')
PREFIX='Theo số liệu được trình bày: '
def parse(s):
    m=ROW.fullmatch(s)
    if not m: return None
    d=m.groupdict(); d['value']=Decimal(d['value'])*(1000 if d.pop('unit')=='tỷ đồng' else 1)
    return d
def result(c,verdict,sources=()):
    return {'case_id':c['case_id'],'verdict':verdict,'citations':[{'ref':s['ref'],'quote':s['text']} for s in sources]}
def deterministic(c):
    # Closed grammar only: never infer semantic labels from keywords or case IDs.
    claim=c['claim']; q=parse(claim[len(PREFIX):]) if claim.startswith(PREFIX) else None
    if q is None: return result(c,'ABSTAIN')
    parsed=[(s,parse(s['text'])) for s in c['sources']]
    # Scope limited to one explicit matching-metric row; ambiguity or other rows go to review.
    matches=[(s,d) for s,d in parsed if d is not None and d['metric']==q['metric']]
    if len(matches)!=1: return result(c,'ABSTAIN')
    s,d=matches[0]
    return result(c,'SUPPORTED' if q==d else 'CONTRADICTED',[s])
def baseline(obj): return {'results':[deterministic(c) for c in validate_input(obj)]}
def residual(obj):
    return {'cases':[c for c in validate_input(obj) if deterministic(c)['verdict']=='ABSTAIN']}
def validate_output(obj,input_obj):
    cases={c['case_id']:c for c in validate_input(input_obj)}
    fields(obj,{'results'}); out=obj['results']; require(type(out) is list and len(out)==len(cases),'result count mismatch')
    seen=set()
    for r in out:
        fields(r,{'case_id','verdict','citations'}); cid=r['case_id']; string(cid,16); require(cid in cases and cid not in seen,'unknown/duplicate case'); seen.add(cid)
        v=r['verdict']; string(v,32); require(v in VERDICTS,'invalid verdict')
        citations=r['citations']; require(type(citations) is list and len(citations)<=8,'invalid citations')
        require((len(citations)==0)==(v=='ABSTAIN'),'citation presence mismatch')
        if v=='CONFLICT': require(len(citations)>=2,'conflict requires two sources')
        source={s['ref']:s['text'] for s in cases[cid]['sources']}; used=set()
        for cite in citations:
            fields(cite,{'ref','quote'}); ref=cite['ref']; string(ref,32); string(cite['quote'])
            require(ref in source and ref not in used,'unknown/cross-case/duplicate citation'); used.add(ref)
            require(cite['quote']==source[ref],'quote does not match source bytes')
    return out
