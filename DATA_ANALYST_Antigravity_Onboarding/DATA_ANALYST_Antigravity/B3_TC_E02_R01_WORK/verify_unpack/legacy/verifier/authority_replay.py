"""Read-only real IR evidence replay. No transport, no provider admission, no Sheets writes."""
import argparse, hashlib, json, re, unicodedata, zipfile
from certificate_fields import extract_website
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, urljoin, unquote

def sha(b): return hashlib.sha256(b).hexdigest()
def norm(s): return ' '.join(unicodedata.normalize('NFC',s).split()).casefold()
def words(s):
    s=unicodedata.normalize('NFD',s.casefold()).replace('đ','d')
    return re.sub(r'[^a-z0-9]+',' ',''.join(c for c in s if not unicodedata.combining(c))).strip()
def require(ok,reason):
    if not ok: raise ValueError(reason)

class Scan(HTMLParser):
    def __init__(self,body):
        super().__init__(convert_charrefs=True)
        self.body=body
        self.lines=body.splitlines(keepends=True)
        self.offsets=[0]
        for ln in self.lines:self.offsets.append(self.offsets[-1]+len(ln))
        self.skip=0; self.active=None; self.text=[]; self.anchors=[]; self.last_text=None
    def handle_starttag(self,t,attrs):
        if t in ('script','style','template'):self.skip+=1
        if t=='a' and not self.skip:
            hrefs=[v for k,v in attrs if k=='href']
            self.active=None
            if len(hrefs)==1 and isinstance(hrefs[0],str):
                line,col=self.getpos()
                raw=self.get_starttag_text()
                pos=self.offsets[line-1]+col
                preceding=None
                if self.last_text and 0<=pos-self.last_text['end_offset']<=1000:
                    preceding={k:v for k,v in self.last_text.items() if k!='end_offset'}
                self.active={'href':hrefs[0],'line':line,'column':col,'tag_sha256':sha(raw.encode()),'preceding_text':preceding,'label_parts':[]}
    def handle_data(self,s):
        if not self.skip:
            self.text.append(s)
            if self.active:self.active['label_parts'].append(s)
            elif s.strip():
                line,col=self.getpos()
                self.last_text={'text':' '.join(s.split()),'line':line,'column':col,'end_offset':self.offsets[line-1]+col+len(s)}
    def handle_endtag(self,t):
        if t in ('script','style','template') and self.skip:self.skip-=1
        if t=='a' and self.active:
            a=self.active
            a['label']=' '.join(' '.join(a.pop('label_parts')).split())
            self.anchors.append(a);self.active=None
    def visible(self):return norm(' '.join(self.text))

def source_scan(raw,expected_sha):
    require(sha(raw)==expected_sha,'SOURCE_HASH_MISMATCH')
    require(0<len(raw)<=3_000_000,'SOURCE_SIZE_LIMIT')
    p=Scan(raw.decode('utf-8','strict'));p.feed(p.body);p.close()
    return p

def direct_pdf(href,base,domain):
    if not href or re.search(r'[\\\s\x00-\x1f\x7f]',href):return None
    u=urljoin(base,href);x=urlsplit(u)
    if x.scheme!='https' or x.netloc.lower()!=domain or x.query or x.fragment or not x.path.lower().endswith('.pdf'):return None
    decoded=unquote(x.path)
    if re.search(r'[\\\x00-\x1f\x7f]',decoded) or any(part in ('.','..') for part in decoded.split('/')) or re.search(r'%2f|%5c|%25',x.path,re.I):return None
    return u if len(u)<=1500 else None

def discover(raw,expected_sha,base,domain,year,quarter):
    require(urlsplit(base).scheme=='https' and urlsplit(base).netloc.lower()==domain,'SOURCE_ORIGIN_MISMATCH')
    require(type(year)==int and 1900<=year<=2100 and type(quarter)==int and 1<=quarter<=4,'PERIOD_INVALID')
    parser=source_scan(raw,expected_sha)
    all_direct=set(); docs={}; excluded_context=[]
    exclude=re.compile(r'\b(?:giai trinh|gtcl|cong van|cbtt|cong bo thong tin|bao cao thuong nien|annual report|explanation|information disclosure)\b')
    report=re.compile(r'\b(?:bctc|bao cao tai chinh|financial (?:reports?|statements?))\b')
    for a in parser.anchors:
        u=direct_pdf(a['href'],base,domain)
        if not u:continue
        all_direct.add(u)
        name=words(unquote(urlsplit(u).path.rsplit('/',1)[-1]))
        label=words(a['label'])
        text=name+' '+label
        if not report.search(text) or exclude.search(text):continue
        # Period must be explicitly adjacent to a quarter marker in a file name/label.
        # Upload directory year alone is not sufficient, and conflicting pairs fail closed.
        periods={(int(y),int(q)) for q,y in re.findall(r'\b(?:q|quy|quarter)\s*([1-4])\s+((?:19|20|21)\d{2})\b',text)}
        if periods!={(year,quarter)}:continue
        prior=a.get('preceding_text')
        if label in ('xem truoc','preview','tai xuong','download','tai ve','tieng viet','english') and prior and exclude.search(words(prior['text'])):
            excluded_context.append({'url':u,'reason':'NEARBY_EXCLUSION_LABEL','evidence':a})
            continue
        con=bool(re.search(r'\b(?:hop nhat|consolidated)\b',text))
        sep=bool(re.search(r'\b(?:cong ty me|rieng|separate)\b',text))
        scope='UNRESOLVED' if con==sep else 'CONSOLIDATED' if con else 'SEPARATE'
        lang='VI' if re.search(r'\bvi pdf$',name) else 'EN' if re.search(r'\ben pdf$',name) else 'UNRESOLVED'
        if u not in docs:docs[u]={'url':u,'scope_hint':scope,'language_hint':lang,'period_hint':f'{year}-Q{quarter}','status':'PENDING_DOCUMENT_ACCESS','source_url':base,'source_sha256':expected_sha,'evidence':a}
    require(len(docs)<=20,'TOO_MANY_PERIOD_MATCHES')
    return {'unique_same_origin_direct_pdfs':len(all_direct),'target_candidate_count':len(docs),'excluded_by_label_context':excluded_context,'candidates':sorted(docs.values(),key=lambda x:x['url']),'document_access':'NOT_RUN','financial_extraction':'NOT_RUN','financial_verification':'NOT_RUN'}

def run(zip_path,receipt_path,pdf_path):
    r=json.loads(receipt_path.read_text())
    b=zip_path.read_bytes()
    require(sha(b)==r['capture_zip_sha256'],'CAPTURE_ZIP_MISMATCH')
    require(sha(pdf_path.read_bytes())==r['certificate']['sha256'],'CERTIFICATE_HASH_MISMATCH')
    i=r['identity']
    with zipfile.ZipFile(zip_path) as z:
        require(z.testzip() is None,'CAPTURE_CRC')
        raw={}
        for key,info in r['capture_sources'].items():
            raw[key]=z.read(info['member'])
            require(len(raw[key])==info['bytes'] and sha(raw[key])==info['sha256'],'CAPTURE_MEMBER_MISMATCH')
        h=source_scan(raw['hnx'],r['capture_sources']['hnx']['sha256']).visible()
        v=source_scan(raw['vsdc'],r['capture_sources']['vsdc']['sha256']).visible()
        require(norm('Mã CK '+i['symbol']+' Tên TCPH '+i['name']) in h,'HNX_SYMBOL_NAME_MISMATCH')
        require(norm('GPTL/ĐKKD '+i['issuerId']) in h,'HNX_LEGAL_ID_MISMATCH')
        require(norm('Tên tổ chức đăng ký chứng khoán: '+i['name']) in v,'VSDC_NAME_MISMATCH')
        require(norm('Mã chứng khoán: '+i['symbol']+' Mã ISIN: '+i['isin']) in v,'VSDC_SYMBOL_ISIN_MISMATCH')
        require(norm('Nơi giao dịch: '+i['exchange']) in v,'VSDC_EXCHANGE_MISMATCH')
        website=extract_website(pdf_path,r['certificate']['sha256'],i['domain'])
        d=discover(raw['ir'],r['capture_sources']['ir']['sha256'],r['capture_sources']['ir']['url'],i['domain'],r['target_period']['year'],r['target_period']['quarter'])
        return {'status':'PARTIAL_AUTOMATED_CERTIFICATE_EVIDENCE','certificate_website':website,'certificate_legal_id':'UNVERIFIED','certificate_authority':'UNVERIFIED','identity':i,'provider_ready':False,'queue_admission':'BLOCKED','discovery':d,'historical_capture_replay':'PASS_ISOLATED','new_document_gets':0}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('capture_zip',type=Path);p.add_argument('receipt',type=Path);p.add_argument('pdf',type=Path);p.add_argument('output',type=Path)
    a=p.parse_args(); out=run(a.capture_zip,a.receipt,a.pdf); a.output.write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'status':out['status'],'provider_ready':out['provider_ready'],'candidate_count':out['discovery']['target_candidate_count'],'direct_pdfs':out['discovery']['unique_same_origin_direct_pdfs']},ensure_ascii=False))
