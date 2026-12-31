"""Loopback HTTP with real Uvicorn process, real PDF, actual process restart. No external network."""
import hashlib,hmac,os,secrets,socket,subprocess,sys,time,json,threading
from pathlib import Path
import httpx,psutil
root=Path(__file__).resolve().parents[1]/"deploy"; pdf=Path(sys.argv[1]); output=Path(sys.argv[2]); output.mkdir(exist_ok=True)
D=hashlib.file_digest(pdf.open('rb'),'sha256').hexdigest();size=pdf.stat().st_size
assert D=='e808ff98f64b27c80e402b3102b608ec2b2ce2262bb9c8340423cd0476c1a769'
K=secrets.token_hex(32);J=secrets.token_hex(16);P='/v1/jobs/'+J;VERSION='ocr-sandbox-v0.1.2'; pages='12,13,14';n=0
with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
url=f'http://127.0.0.1:{port}'
def ck(b,label):
 global n
 assert b,label
 n+=1;print('PASS',label,flush=True)
def hdr(m,p,boot,pages='',sha='',size='0'):
 t=str(int(time.time()));nonce=secrets.token_hex(16);msg='\n'.join((VERSION,boot,m,p,J,pages,sha,size,t,nonce));return {'x-ocr-boot-id':boot,'x-ocr-timestamp':t,'x-ocr-nonce':nonce,'x-ocr-signature':hmac.new(K.encode(),msg.encode(),hashlib.sha256).hexdigest(),'x-ocr-pages':pages,'x-ocr-sha256':sha,'content-type':'application/pdf'}
def launch():
 kwargs=dict(user=65534,group=65534,extra_groups=[]) if os.getuid()==0 else {}
 return subprocess.Popen([sys.executable,'-m','uvicorn','app:app','--host','127.0.0.1','--port',str(port),'--workers','1','--no-access-log','--limit-concurrency','8'],cwd=root,env={**os.environ,'OCR_SANDBOX_SECRET':K,'OCR_SANDBOX_PDF_SHA256':D,'OCR_SANDBOX_PAGES':pages,'PYTHONDONTWRITEBYTECODE':'1'},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**kwargs)
def ready(c,proc):
 for _ in range(100):
  if proc.poll() is not None:raise RuntimeError('server stopped')
  try:
   r=c.get('/healthz');r.raise_for_status();assert r.json()['status']=='ready';return r.json()['boot_id']
  except httpx.HTTPError:time.sleep(.05)
 raise RuntimeError('startup timeout')
def stop(proc):
 proc.terminate();proc.wait(timeout=10)
proc=launch();samples=[];done=threading.Event()
def sampler():
 p=psutil.Process(proc.pid)
 while not done.is_set():
  try:
   vals=[]
   for q in [p]+p.children(recursive=True):
    try:vals.append((q.name(),q.memory_info().rss//1024))
    except psutil.Error:pass
   samples.append((sum(x[1] for x in vals),vals))
  except psutil.Error:pass
  done.wait(.02)
th=threading.Thread(target=sampler);th.start()
try:
 with httpx.Client(base_url=url,timeout=30,trust_env=False) as c:
  boot=ready(c,proc);ck(True,'actual nonroot uvicorn ready')
  hp=hdr('POST',P,boot,pages,D,str(size));hp['content-length']=str(size);start=time.monotonic()
  with pdf.open('rb') as f:r=c.post(P,headers=hp,content=f)
  ck(r.status_code==202,'real PDF upload admitted');print('UPLOAD_SECONDS',round(time.monotonic()-start,3),flush=True)
  for _ in range(1200):
   r=c.get(P,headers=hdr('GET',P,boot));r.raise_for_status();state=r.json()
   if state['status']!='RUNNING':break
   time.sleep(.1)
  print('STATE',state,flush=True);ck(state['status']=='COMPLETE' and state['completed']==[12,13,14],'real three pages complete')
  oracle={12:{'270':(1609038237131,1285561916398)},13:{'300':(675449420831,846532329102)},14:{'400':(933588816300,439029587296),'440':(1609038237131,1285561916398)}}
  for page,expected in oracle.items():
   pp=P+'/pages/'+str(page);r=c.get(pp,headers=hdr('GET',pp,boot));r.raise_for_status();d=r.json()
   ck(d['pdf_sha256']==D and d['page']==page and d['verification']=='NOT_PERFORMED','source and unverified page '+str(page))
   ck(d['pypdfium2']=='5.15.2' and d['pdfium'].startswith('159.0.8149.0@sourcebuild-toolchained'),'exact native PDFium '+str(page))
   ck(hashlib.sha256(d['tsv'].encode()).hexdigest()==d['tsv_sha256'],'TSV hash '+str(page))
   for code,v in expected.items():
    rows=[z for z in d['candidates']['rows'] if z['code']==code];ck(len(rows)==1 and rows[0]['status']=='PENDING' and tuple(rows[0]['cells'][k]['value'] for k in ('CLOSE','OPEN'))==v,'oracle '+code+' two PENDING cells')
   print('PAGE_METRICS',page,{k:d[k] for k in ('elapsed_seconds','ocr_seconds','self_vmhwm_kib','tesseract_vmhwm_kib','tesseract','traineddata_sha256')},flush=True)
   target=output/f'page{page}_result.json';target.write_text(json.dumps(d,ensure_ascii=False),encoding='utf-8');ck(json.loads(target.read_text())==d,'local evidence readback '+str(page))
  print('TOTAL_SECONDS',round(time.monotonic()-start,3),flush=True)
  hg=hdr('GET',P,boot);hd=hdr('DELETE',P,boot);ck(c.delete(P,headers=hdr('DELETE',P,boot)).status_code==200,'ACK after local evidence readback')
finally:
 done.set();th.join();stop(proc)
 print('SAMPLES',len(samples),'PEAK_SIMULTANEOUS_RSS_KIB',max(samples,key=lambda x:x[0]) if samples else None,flush=True)
proc=launch()
try:
 with httpx.Client(base_url=url,timeout=30,trust_env=False) as c:
  boot2=ready(c,proc);ck(boot2!=boot,'actual process restart changed boot')
  ck(c.get(P,headers=hg).status_code==401,'old GET rejected after restart');ck(c.delete(P,headers=hd).status_code==401,'old DELETE rejected after restart')
  with pdf.open('rb') as f:r=c.post(P,headers=hp,content=f)
  ck(r.status_code==401,'old POST rejected after restart')
  hp['x-ocr-boot-id']=boot2
  with pdf.open('rb') as f:r=c.post(P,headers=hp,content=f)
  ck(r.status_code==401,'old signature with new boot header rejected')
  ck(c.get(P,headers=hdr('GET',P,boot2)).status_code==404,'fresh poll UNKNOWN_JOB; no replay admitted')
finally:stop(proc)
print('SUMMARY',n,'PASS',flush=True)
