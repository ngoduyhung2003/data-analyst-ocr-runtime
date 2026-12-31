"""Read-only automated documentary cross-check. NEVER grants authority or admission."""
import argparse, csv, hashlib, io, json, re, subprocess, tempfile, unicodedata, zipfile
from collections import defaultdict
from pathlib import Path
from datetime import datetime
from urllib.parse import urlsplit
from authority_replay import Scan, discover, norm, sha, require
from certificate_fields import extract_website, website_field

MIN_CONF = 70.0
LANG_PINS = {
    'eng': '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2',
    'vie': '79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1',
}
SOURCES = ('hnx','vsdc','ir','certificate')
def fold(t):
    # Only case/diacritics/space normalization, never substitute digits or punctuation.
    return ' '.join(''.join(c for c in unicodedata.normalize('NFD', t.casefold().replace('đ','d'))
                            if not unicodedata.combining(c)).split())

def unique_json(data):
    def pairs(seq):
        d={}
        for k,v in seq:
            require(k not in d,'DUPLICATE_JSON_KEY')
            d[k]=v
        return d
    return json.loads(data, object_pairs_hook=pairs)

def read_pinned(path, digest, limit):
    require(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=limit,'INPUT_LIMIT')
    b=path.read_bytes()
    require(re.fullmatch('[0-9a-f]{64}',digest or '') is not None and sha(b)==digest,'INPUT_PIN_MISMATCH')
    return b

def timestamp(t):
    d=datetime.fromisoformat(t.replace('Z','+00:00'))
    require(d.tzinfo is not None,'TIMESTAMP_NO_ZONE')
    return d.timestamp()

def source_contract(r, now, ttl):
    require(0<ttl<=7*86400 and type(ttl)==int,'CLOCK_POLICY')
    require(r['schema']=='IRX_SCOPED_REAL_AUTHORITY_RECEIPT_R01','RECEIPT_SCHEMA')
    i=r['identity']
    require(i['exchange']=='HNX','ONLY_HNX_EVIDENCE_SCHEMA_SUPPORTED')
    require(re.fullmatch(r'[A-Z0-9]{3,12}',i['symbol']) and re.fullmatch(r'\d{10}',i['issuerId'])
            and re.fullmatch(r'[A-Z0-9]{12}',i['isin']) and 0<len(i['name'])<=300,'IDENTITY_SCHEMA')
    require(re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}',i['domain']) is not None,'DOMAIN_INVALID')
    c=r['certificate']
    require(c['http_status']==200 and c['content_type']=='application/pdf' and c['page']==1,'CERTIFICATE_META')
    require(set(r['capture_sources'])=={'hnx','vsdc','ir'},'SOURCE_SET')
    ss={**r['capture_sources'],'certificate':{**c,'url':c['source_url']}}
    require(set(ss)==set(SOURCES),'SOURCE_SET')
    hosts={'hnx':'hnx.vn','vsdc':'vsdc.vn','ir':i['domain'],'certificate':'owa.hnx.vn'}
    for k,s in ss.items():
        u=urlsplit(s['url'])
        require(u.scheme=='https' and u.netloc==hosts[k] and not u.fragment,'SOURCE_ORIGIN_MISMATCH')
        t=timestamp(s['captured_at'])
        require(0<=now-t<=ttl,'SOURCE_STALE_OR_FUTURE')
    require(len({s['sha256'] for s in ss.values()})==4,'SOURCE_ROLE_COLLISION')
    return ss

class PositionedScan(Scan):
    def __init__(self,body):
        super().__init__(body); self.segments=[]
    def handle_data(self,s):
        if not self.skip and s.strip():
            l,c=self.getpos()
            self.segments.append({'text':' '.join(s.split()),'line':l,'column':c})
        super().handle_data(s)

def labelled_fields(raw, digest, labels):
    require(sha(raw)==digest and 0<len(raw)<=3_000_000,'DIRECTORY_HASH_OR_SIZE')
    p=PositionedScan(raw.decode('utf-8','strict'));p.feed(p.body);p.close()
    out={}
    for key,label in labels.items():
        idx=[j for j,x in enumerate(p.segments) if norm(x['text'])==norm(label)]
        require(len(idx)==1 and idx[0]+1<len(p.segments),'DIRECTORY_LABEL_MISSING_OR_AMBIGUOUS:'+key)
        j=idx[0]; x=p.segments[j+1]
        require(len(x['text'])<=300,'DIRECTORY_FIELD_LIMIT')
        out[key]={'value':x['text'],'source_sha256':digest,'label_location':{k:p.segments[j][k] for k in ('line','column')},
                  'value_location':{k:x[k] for k in ('line','column')}}
    return out

def compare_directories(raw, ss, i):
    h=labelled_fields(raw['hnx'],ss['hnx']['sha256'],{'symbol':'Mã CK','name':'Tên TCPH','issuerId':'GPTL/ĐKKD'})
    v=labelled_fields(raw['vsdc'],ss['vsdc']['sha256'],{'name':'Tên tổ chức đăng ký chứng khoán:',
            'symbol':'Mã chứng khoán:','isin':'Mã ISIN:','exchange':'Nơi giao dịch:'})
    for kind,fields in [('hnx',h),('vsdc',v)]:
        for key,f in fields.items():
            require((norm(f['value'])==norm(i[key]) if key=='name' else f['value']==i[key]),'DIRECTORY_CONFLICT:'+kind+':'+key)
    return {'hnx':h,'vsdc':v}

def validate_capture(zip_path,r,raw):
    b=read_pinned(zip_path,r['capture_zip_sha256'],8_000_000)
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        require(z.testzip() is None and len(z.namelist())==len(set(z.namelist())),'CAPTURE_ZIP')
        ledger=unique_json(z.read('evidence/capture_ledger.json'))
        for k,s in r['capture_sources'].items():
            require(z.read(s['member'])==raw[k],'ARCHIVE_CAPTURE_CONFLICT:'+k)
            a=[a for a in ledger['requests'] if a.get('ok') is True and a.get('raw_file')==Path(s['member']).name]
            require(len(a)==1,'CAPTURE_LEDGER_MISSING_OR_AMBIGUOUS')
            a=a[0]
            require(a['http_status']==200 and a['content_type'].lower().startswith('text/html') and
                    a['sha256']==s['sha256'] and a['bytes']==s['bytes'] and
                    a['final_url']==s['url'] and a['timestamp']==s['captured_at'],'CAPTURE_LEDGER_CONFLICT:'+k)
    return 'PINNED_CAPTURE_LEDGER_MATCH_NOT_LIVE_TLS_REVALIDATION'

def cmd(argv, timeout=20, input=None):
    try:
        p=subprocess.run(argv,input=input,capture_output=True,timeout=timeout,check=True)
    except (subprocess.SubprocessError, OSError):
        raise ValueError('LOCAL_TOOL_FAILED:'+Path(argv[0]).name) from None
    require(len(p.stdout)<=2_000_000,'TOOL_OUTPUT_LIMIT')
    return p.stdout

def tsv_lines(data):
    groups=defaultdict(list)
    for r in csv.DictReader(io.StringIO(data.decode('utf-8','strict')),delimiter='\t',quoting=csv.QUOTE_NONE):
        if r['level']!='5' or not r['text'].strip(): continue
        x,y,w,h=(int(r[k]) for k in ('left','top','width','height'))
        c=float(r['conf'])
        require(x>=0 and y>=0 and w>0 and h>0 and 0<=c<=100,'OCR_TOKEN_INVALID')
        groups[tuple(r[k] for k in ('page_num','block_num','par_num','line_num'))].append(
            {'text':r['text'],'bbox':[x,y,w,h],'confidence':c})
    require(0<len(groups)<=300,'OCR_LINE_LIMIT')
    return list(groups.values())

def line_text(rows): return ' '.join(x['text'] for x in rows)
def provenance(rows,psm,render_sha,value):
    require(rows and min(x['confidence'] for x in rows)>=MIN_CONF,'OCR_LOW_CONFIDENCE')
    return {'page':1,'psm':psm,'render_sha256':render_sha,'value':value,
            'min_confidence':min(x['confidence'] for x in rows),
            'tokens':rows}

def select_field(lines,label,psm,render_sha):
    # Field label must be at beginning of a line, except Website which may follow email.
    # Use token spans, not an unrelated number/domain anywhere on page.
    parts=label.split()
    matched=[]
    for rows in lines:
        n=[fold(x['text']) for x in rows]
        for j in range(len(n)-len(parts)+1):
            if label!='website:' and j!=0:continue
            got=n[j:j+len(parts)]
            if got[:-1]!=parts[:-1] or got[-1].rstrip(':')!=parts[-1].rstrip(':'):continue
            if label.endswith(':') and not got[-1].endswith(':'):continue
            vals=rows[j+len(parts):]
            require(bool(vals),'OCR_FIELD_EMPTY')
            text=line_text(vals)
            matched.append((rows[j:],text))
    require(len(matched)==1,'OCR_FIELD_MISSING_OR_AMBIGUOUS:'+label)
    row,val=matched[0]
    return provenance(row,psm,render_sha,val)

def match_ocr(lines,psm,render_sha,i):
    ident=select_field(lines,'ma so doanh nghiep:',psm,render_sha)
    name=select_field(lines,'ten cong ty viet bang tieng viet',psm,render_sha)
    website=select_field(lines,'website:',psm,render_sha)
    require(ident['value']==i['issuerId'],'OCR_LEGAL_ID_CONFLICT')
    require(fold(name['value'].lstrip(':').strip())==fold(i['name']),'OCR_NAME_CONFLICT')
    require(re.fullmatch(r'[^\s]+',website['value']) is not None,'OCR_WEBSITE_EXTRA_TOKENS')
    require(website_field('Website: '+website['value'],i['domain'])['normalized_domain']==i['domain'],'OCR_WEBSITE_CONFLICT')
    return {'issuerId':ident,'name':name,'website':website}

def issuing_header(lines,render_sha):
    # Bounded support for current Vietnamese registration certificate layout.
    # Header reading is NOT an issuing authority authentication.
    def one(pattern):
        hits=[r for r in lines if re.fullmatch(pattern,fold(line_text(r)))]
        require(len(hits)==1,'OCR_AUTHORITY_HEADER_MISSING_OR_AMBIGUOUS')
        return hits[0]
    title=one(r'giay chung nhan dang ky doanh nghiep')
    dept=one(r'so tai chinh (?:thanh pho|tinh) [a-z ]+')
    office=one(r'phong dang ky kinh doanh va')
    continuation=one(r'tai chinh doanh nghiep')
    ys=[min(x['bbox'][1] for x in row) for row in (dept,office,continuation,title)]
    require(ys==sorted(ys) and len(set(ys))==4,'OCR_AUTHORITY_GEOMETRY')
    return {'department':provenance(dept,11,render_sha,line_text(dept)),
            'office':provenance(office+continuation,11,render_sha,line_text(office)+' '+line_text(continuation)),
            'document_title':provenance(title,11,render_sha,line_text(title)),
            'authority_status':'PRINTED_HEADER_MATCH_ONLY'}

def signature_summary(raw, identity=None):
    text=raw.decode('utf-8','replace')
    if len(re.findall(r'^Signature #\d+:',text,re.M))!=1:
        return {'integrity':'UNVERIFIED','certificate_chain':'UNVERIFIED','issuing_authority':'UNVERIFIED'}
    validation=re.findall(r'^\s*- Signature Validation: (.+)$',text,re.M)
    chain_lines=re.findall(r'^\s*- Certificate Validation: (.+)$',text,re.M)
    valid=(validation==['Signature is Valid.'] and len(re.findall(r'^\s*- Total document signed$',text,re.M))==1)
    # Never equate signer certificate validity with government issuer authority.
    chain=('UNTRUSTED' if chain_lines==["Certificate issuer isn't Trusted."] else
           'REPORTED_TRUSTED_BY_LOCAL_STORE' if chain_lines==['Certificate is Trusted.'] else 'UNVERIFIED')
    cn=re.findall(r'^\s*- Signer Certificate Common Name: (.+)$',text,re.M)
    dn=re.findall(r'^\s*- Signer full Distinguished Name: (.+)$',text,re.M)
    signer_name_match=bool(identity and len(cn)==1 and fold(cn[0].strip())==fold(identity['name']))
    signer_id_match=bool(identity and len(dn)==1 and re.search(
        r'(?:^|,)\s*UID=MST:'+re.escape(identity['issuerId'])+r'(?:,|$)',dn[0]))
    return {'integrity':'VALID_TOTAL_DOCUMENT_SIGNED' if valid else 'UNVERIFIED',
            'certificate_chain':chain,'issuing_authority':'UNVERIFIED',
            'signer_scope':'ISSUER_COMPANY_SIGNER_MATCH' if signer_name_match and signer_id_match else 'SIGNER_IDENTITY_UNRESOLVED',
            'signer_company_name_match':signer_name_match,'signer_company_tax_id_match':signer_id_match,
            'trust_scope':'LOCAL_PDFSIG_ONLY_NO_GOVERNMENT_SIGNER_ROLE_OR_REVOCATION_ATTESTATION'}

def verify_pdf(pdf, s, i, tessdata):
    raw=read_pinned(pdf,s['sha256'],5_000_000)
    require(len(raw)==s['bytes'] and raw.startswith(b'%PDF-'),'CERTIFICATE_SIZE_OR_ENVELOPE')
    textfield=extract_website(pdf,s['sha256'],i['domain'])
    for lang,pin in LANG_PINS.items():read_pinned(tessdata/(lang+'.traineddata'),pin,10_000_000)
    info=cmd(['pdfinfo',str(pdf)]).decode('utf-8','replace')
    size=re.search(r'^Page size:\s+([\d.]+) x ([\d.]+) pts',info,re.M)
    rot=re.search(r'^Page rot:\s+(\d+)',info,re.M)
    require(size is not None and rot and rot[1]=='0','CERTIFICATE_PAGE_GEOMETRY')
    w,h=map(float,size.groups()); require(400<=w<=850 and 550<=h<=1200 and w<h,'CERTIFICATE_PAGE_GEOMETRY')
    dpi=300; width=round(w*dpi/72); height=round(h*dpi/72*0.545454545)
    with tempfile.TemporaryDirectory(prefix='irx-ocr-') as d:
        base=Path(d)/'top'
        cmd(['pdftoppm','-f','1','-l','1','-r',str(dpi),'-x','0','-y','0','-W',str(width),'-H',str(height),'-png','-singlefile',str(pdf),str(base)])
        png=base.with_suffix('.png'); render_sha=sha(png.read_bytes())
        out={}
        for psm in (6,11):
            tsv=cmd(['tesseract',str(png),'stdout','--tessdata-dir',str(tessdata),'-l','vie+eng','--psm',str(psm),'tsv'],timeout=35)
            lines=tsv_lines(tsv); out[str(psm)]=match_ocr(lines,psm,render_sha,i)
            if psm==11: header=issuing_header(lines,render_sha)
        for key in ('issuerId','name','website'):
            require(fold(out['6'][key]['value'])==fold(out['11'][key]['value']),'OCR_SEGMENTATION_CONFLICT')
        sig=signature_summary(cmd(['pdfsig',str(pdf)],timeout=20),i)
    require(sig['integrity']=='VALID_TOTAL_DOCUMENT_SIGNED','CERTIFICATE_SIGNATURE_INTEGRITY_UNVERIFIED')
    require(sig['signer_scope']=='ISSUER_COMPANY_SIGNER_MATCH','CERTIFICATE_SIGNER_SCOPE_UNRESOLVED')
    return {'source_sha256':s['sha256'],'page':1,'render':{'dpi':dpi,'crop_px':[0,0,width,height],'sha256':render_sha},
            'ocr':out,'printed_authority':header,'text_layer_website':textfield,'signature':sig,
            'automated_identity_fields':'MATCH_SCOPED','issuer_authority':'UNVERIFIED',
            'privacy':'ONLY_CORPORATE_FIELD_TOKENS; NO_FULL_PAGE_OR_RAW_TSV_RETAINED'}

def verify(work,receipt_pin,capture,tessdata,now,ttl):
    r=unique_json(read_pinned(work/'receipt.json',receipt_pin,50_000)); ss=source_contract(r,now,ttl)
    raw={}
    for k,s in ss.items():
        raw[k]=read_pinned(work/k,s['sha256'],5_000_000 if k=='certificate' else 3_000_000)
        require(len(raw[k])==s['bytes'],'SOURCE_LENGTH_CONFLICT')
    ledger=validate_capture(capture,r,raw)
    i=r['identity']; dirs=compare_directories(raw,ss,i)
    cert=verify_pdf(work/'certificate',ss['certificate'],i,tessdata)
    d=discover(raw['ir'],ss['ir']['sha256'],ss['ir']['url'],i['domain'],r['target_period']['year'],r['target_period']['quarter'])
    return {'status':'VERIFIED_SCOPED_DOCUMENTARY_IDENTITY','authority_status':'UNVERIFIED',
            'provider_ready':False,'queue_admission':'BLOCKED','identity':i,'directories':dirs,
            'certificate':cert,'capture_provenance':ledger,
            'source_pins':{k:s['sha256'] for k,s in ss.items()},'receipt_sha256':receipt_pin,
            'observed_at_epoch':now,'ttl_seconds':ttl,'expires_at_epoch':min(timestamp(s['captured_at'])+ttl for s in ss.values()),
            'discovery':{'direct_pdf_count':d['unique_same_origin_direct_pdfs'],'candidate_count':d['target_candidate_count'],
                         'candidates':[{'url':x['url'],'scope_hint':x['scope_hint'],'language_hint':x['language_hint'],
                                        'source_sha256':x['source_sha256'],'evidence_location':{k:x['evidence'][k] for k in ('line','column','tag_sha256')},
                                        'status':'PENDING_DOCUMENT_ACCESS'} for x in d['candidates']],
                         'document_access':'NOT_RUN'},'manual_confirmation_used':False,'new_http_requests':0,
            'remaining_blocker':'INDEPENDENT_GOVERNMENT_ISSUANCE_OR_TRUSTED_AUTHORITY_BINDING_MISSING'}
def main():
    a=argparse.ArgumentParser()
    for k in ('work','capture','tessdata'):a.add_argument(k,type=Path)
    a.add_argument('receipt_pin');a.add_argument('now',type=float);a.add_argument('ttl',type=int)
    x=a.parse_args()
    try: print(json.dumps(verify(x.work,x.receipt_pin,x.capture,x.tessdata,x.now,x.ttl),ensure_ascii=False))
    except Exception as e:
        # Do not print full subprocess stderr, raw rows, names or personal data on error.
        reason=str(e) if isinstance(e,ValueError) and re.fullmatch(r'[A-Z0-9_:a-z ]{1,120}',str(e)) else type(e).__name__
        print(json.dumps({'status':'BLOCKED','reason':reason,'provider_ready':False,'queue_admission':'BLOCKED'}))
        raise SystemExit(1)
if __name__=='__main__':main()
