"""Actual Linux ASGI handlers; fixture PDF only. Run as unprivileged user."""
import hashlib,hmac,os,secrets,sys,time,subprocess,importlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy"))
from fastapi.testclient import TestClient
import app as a
K=secrets.token_hex(32)
# Minimal synthetic one-page native-text PDF, no MuPDF needed in test env.
def fixture_pdf():
    stream=b'BT /F1 12 Tf 72 720 Td (native fixture) Tj ET'
    objs=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
    data=bytearray(b'%PDF-1.4\n'); offsets=[0]
    for i,obj in enumerate(objs,1):
        offsets.append(len(data));data.extend(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
    xref=len(data);data.extend(b'xref\n0 6\n0000000000 65535 f \n')
    for off in offsets[1:]:data.extend(f'{off:010d} 00000 n \n'.encode())
    data.extend(f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    return bytes(data)
body=fixture_pdf()
D=hashlib.sha256(body).hexdigest();J=secrets.token_hex(16);P='/v1/jobs/'+J
n=0
def ck(x,label):
    global n
    assert x,label
    n+=1;print('PASS',label,flush=True)
def setup():
    os.environ.update(OCR_SANDBOX_SECRET=K,OCR_SANDBOX_PDF_SHA256=D,OCR_SANDBOX_PAGES='1,2')
def h(m,p,j=J,pages='',sha='',size='0',boot=None,stamp=None,nonce=None,key=K):
    boot=boot or a.BOOT;stamp=str(int(time.time()) if stamp is None else stamp);nonce=nonce or secrets.token_hex(16)
    msg='\n'.join((a.VERSION,boot,m,p,j,pages,sha,size,stamp,nonce))
    return {'x-ocr-boot-id':boot,'x-ocr-timestamp':stamp,'x-ocr-nonce':nonce,'x-ocr-signature':hmac.new(key.encode(),msg.encode(),hashlib.sha256).hexdigest(),'x-ocr-pages':pages,'x-ocr-sha256':sha,'content-type':'application/pdf'}
def post(c,p=P,j=J,pages='1',data=body,sha=D):
    return c.post(p,content=data,headers=h('POST',p,j,pages,sha,str(len(data))))
def terminal(c,p=P,j=J):
    for _ in range(100):
        r=c.get(p,headers=h('GET',p,j));r.raise_for_status();s=r.json()
        if s['status']!='RUNNING': return s
        time.sleep(.05)
    raise AssertionError('poll timeout')
for field,bad in [('OCR_SANDBOX_SECRET','x'*64),('OCR_SANDBOX_PDF_SHA256',''),('OCR_SANDBOX_PAGES','2,1')]:
    setup();os.environ[field]=bad
    try:
        with TestClient(a.app): pass
    except RuntimeError: ck(True,'startup rejects invalid '+field)
    else: ck(False,'startup rejects invalid '+field)
setup()
with TestClient(a.app) as c:
    ck(c.get('/healthz').json()['status']=='ready','health ready')
    ck('OCR_SANDBOX_SECRET' not in os.environ,'secret removed from inherited environment')
    ck(os.getuid()!=0,'unprivileged test uid')
    code='import os,sys\ntry:\n open(f"/proc/{sys.argv[1]}/environ","rb").read()\nexcept PermissionError: sys.exit(0)\nexcept OSError: sys.exit(2)\nsys.exit(1)'
    q=subprocess.run([sys.executable,'-c',code,str(os.getpid())],env=a.CHILD_ENV)
    ck(q.returncode==0,'same-UID child denied reading parent /proc/environ')
    ck(c.get(P).status_code==401,'missing auth')
    ck(c.get(P,headers=h('GET',P,stamp=int(time.time())-301)).status_code==401,'stale')
    ck(c.get(P,headers=h('GET',P,key='0'*64)).status_code==401,'wrong key')
    old=h('GET',P);ck(c.get(P,headers=old).status_code==404,'unknown job');ck(c.get(P,headers=old).status_code==409,'same boot replay')
    ck(c.get(P+'?x=1',headers=h('GET',P)).status_code==401,'query rejected')
    dup=list(h('GET',P).items())+[('x-ocr-boot-id',a.BOOT)];ck(c.get(P,headers=dup).status_code==400,'duplicate signed header rejected')
    ck(c.request('GET',P,content=b'x',headers=h('GET',P)).status_code==400,'unexpected body rejected')
    x=h('POST',P,J,'1',D,str(len(body)));x['x-ocr-pages']='2';ck(c.post(P,content=body,headers=x).status_code==401,'signed pages tamper')
    ck(post(c,sha='0'*64).status_code==403,'unapproved digest rejected')
    ck(post(c,pages='3').status_code==403,'unapproved page rejected')
    ck(post(c,pages='1,1').status_code==400,'duplicate page rejected')
    ck(post(c,pages='1,2,3,4').status_code==400,'batch cap')
    tampered=bytearray(body);tampered[-1]^=1;ck(post(c,data=bytes(tampered)).status_code==400,'pinned digest but tampered body rejected')
    x=h('POST',P,J,'1',D,str(a.MAX_BYTES+1));x['content-length']=str(a.MAX_BYTES+1);ck(c.post(P,content=body,headers=x).status_code==413,'size cap')
    ck(post(c,pages='1,2').status_code==202,'fixture admitted')
    st=terminal(c);ck(st['status']=='PARTIAL' and st['completed']==[1],'partial result retained on invalid page')
    r=c.get(P+'/pages/1',headers=h('GET',P+'/pages/1'));ck(r.status_code==200 and r.json()['verification']=='NOT_PERFORMED','page evidence unverified')
    ck(c.get(P+'/pages/2',headers=h('GET',P+'/pages/2')).status_code==404,'missing page not invented')
    ck(post(c,pages='1,2').json()['completed']==[1],'idempotent same job')
    ck(post(c,pages='1').status_code==409,'job conflict')
    j2=secrets.token_hex(16);p2='/v1/jobs/'+j2;ck(post(c,p2,j2).status_code==409,'ACK_REQUIRED')
    ck(c.delete(P,headers=h('DELETE',P)).status_code==200,'acknowledged')
    ck(c.get(P,headers=h('GET',P)).status_code==404,'ack removes state')
    # Prior Claude fixes: failed upload budget separated and result TTL.
    for _ in range(3): ck(post(c,data=bytes(tampered)).status_code==400,'bad upload rejected')
    ck(len(a.submissions)==1 and len(a.failures)==4,'failed uploads do not consume job budget')
    ck(post(c,p2,j2).status_code==202,'valid job admitted after three bad uploads')
    ck(terminal(c,p2,j2)['status']=='COMPLETE','second fixture complete')
    a.current['ended']-=a.RETAIN_SECONDS+1
    ck(c.get(p2,headers=h('GET',p2,j2)).status_code==404,'expired result removed after simulated age')
    ck(a.current is None,'TTL releases slot')
    oldpost=h('POST',P,J,'1',D,str(len(body)));oldget=h('GET',P);olddelete=h('DELETE',P);boot=a.BOOT
# simulated state loss via reload. Actual restart exercised separately with HTTP test.
a=importlib.reload(a);setup()
with TestClient(a.app) as c:
    ck(a.BOOT!=boot,'new boot')
    ck(c.post(P,headers=oldpost,content=body).status_code==401,'old POST rejected after boot change')
    ck(c.get(P,headers=oldget).status_code==401,'old GET rejected after boot change')
    ck(c.delete(P,headers=olddelete).status_code==401,'old DELETE rejected after boot change')
    oldpost['x-ocr-boot-id']=a.BOOT;ck(c.post(P,headers=oldpost,content=body).status_code==401,'rewriting boot header cannot rescue old signature')
    ck(c.get(P,headers=h('GET',P)).status_code==404,'fresh signed poll confirms lost state')
    ck(a.current is None,'no replay job admitted')
print('SUMMARY',n,'PASS')
