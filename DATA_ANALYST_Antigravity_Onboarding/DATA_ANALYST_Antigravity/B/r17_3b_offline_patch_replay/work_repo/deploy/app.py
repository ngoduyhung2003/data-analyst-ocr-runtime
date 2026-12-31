"""SANDBOX only. Single process, ephemeral job; caller owns durable checkpoint."""
import asyncio, ctypes, hashlib, hmac, json, os, re, secrets, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request

MAX_BYTES=45_000_000
MAX_RESULT=8_000_000
MAX_PAGES_PER_JOB=3
MAX_JOBS_PER_HOUR=3
WINDOW=300
VERSION='ocr-sandbox-v0.1.2'
RETAIN_SECONDS=1200
# Wall-clock limits are sized for Render Free (0.1 CPU): CPU-bound work can take ~10x longer in wall time.
# RLIMIT_CPU in page_ocr.py (110 CPU-s) remains the real runaway guard.
PAGE_WALL_SECONDS=300
UPLOAD_SECONDS=180
MAX_FAILED_UPLOADS_PER_HOUR=12
# Child must not inherit OCR_SANDBOX_SECRET or any platform variable.
CHILD_ENV={'PATH':os.environ.get('PATH','/usr/local/bin:/usr/bin:/bin'),
 'TESSDATA_PREFIX':os.environ.get('TESSDATA_PREFIX','/usr/share/tesseract-ocr/5/tessdata'),
 'OMP_THREAD_LIMIT':'1','LANG':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1','OCR_AS_MB':os.environ.get('OCR_AS_MB','0')}
# Linux protection is deliberately limited to proc/ptrace exposure, not a full sandbox.
BOOT=secrets.token_hex(16)
config=None

def protect_parent():
    if sys.platform != 'linux': raise RuntimeError('LINUX_REQUIRED')
    libc=ctypes.CDLL(None,use_errno=True)
    libc.prctl.argtypes=[ctypes.c_int,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_ulong]
    libc.prctl.restype=ctypes.c_int
    if libc.prctl(4,0,0,0,0)!=0 or libc.prctl(3,0,0,0,0)!=0:
        raise RuntimeError('DUMP_PROTECTION_FAILED')
    if libc.prctl(38,1,0,0,0)!=0 or libc.prctl(39,0,0,0,0)!=1:
        raise RuntimeError('NO_NEW_PRIVS_FAILED')

def load_config():
    key=os.environ.get('OCR_SANDBOX_SECRET','')
    sha=os.environ.get('OCR_SANDBOX_PDF_SHA256','')
    pages=os.environ.get('OCR_SANDBOX_PAGES','')
    if not re.fullmatch(r'[a-f0-9]{64}',key): raise RuntimeError('SECRET_CONFIG_INVALID')
    if not re.fullmatch(r'[a-f0-9]{64}',sha): raise RuntimeError('PDF_PIN_INVALID')
    if not re.fullmatch(r'[1-9][0-9]{0,2}(,[1-9][0-9]{0,2}){0,2}',pages): raise RuntimeError('PAGE_PIN_INVALID')
    nums=list(map(int,pages.split(',')))
    if nums!=sorted(set(nums)) or max(nums)>300: raise RuntimeError('PAGE_PIN_INVALID')
    return key,sha,frozenset(nums)

@asynccontextmanager
async def lifespan(app):
    global config
    protect_parent()
    config=load_config()
    # No inherited secret for children; /proc original env protected by prctl above.
    os.environ.pop('OCR_SANDBOX_SECRET',None)
    try: yield
    finally:
        config=None

app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
lock=asyncio.Lock(); nonces={}; submissions=[]; failures=[]; current=None; tasks=set()
root=Path(__file__).resolve().parent

def verify(r,job,pages='',digest='',size='0'):
    if config is None: raise HTTPException(503,'NOT_READY')
    key=config[0]
    if r.headers.get('x-ocr-boot-id','')!=BOOT: raise HTTPException(401,'BOOT_MISMATCH')
    signed=('x-ocr-boot-id','x-ocr-timestamp','x-ocr-nonce','x-ocr-signature','x-ocr-pages','x-ocr-sha256','content-length','content-type','content-encoding','transfer-encoding')
    if any(len(r.headers.getlist(k))>1 for k in signed): raise HTTPException(400,'DUPLICATE_HEADER')
    if r.method!='POST' and (r.headers.get('content-length','0')!='0' or r.headers.get('transfer-encoding') or r.headers.get('content-encoding')): raise HTTPException(400,'UNEXPECTED_BODY')
    stamp=r.headers.get('x-ocr-timestamp',''); nonce=r.headers.get('x-ocr-nonce',''); sig=r.headers.get('x-ocr-signature','')
    if r.url.query or not re.fullmatch(r'[a-f0-9]{32,64}',job) or not re.fullmatch(r'[a-f0-9]{32,64}',nonce) or not re.fullmatch(r'[0-9]{10}',stamp) or not re.fullmatch(r'[a-f0-9]{64}',sig): raise HTTPException(401,'INVALID_AUTH')
    now=int(time.time())
    msg='\n'.join((VERSION,BOOT,r.method,r.url.path,job,pages,digest,size,stamp,nonce)).encode()
    if abs(now-int(stamp))>WINDOW or not hmac.compare_digest(hmac.new(key.encode(),msg,hashlib.sha256).hexdigest(),sig): raise HTTPException(401,'INVALID_AUTH')
    for n,exp in list(nonces.items()):
        if exp<now: del nonces[n]
    if nonce in nonces: raise HTTPException(409,'REPLAY')
    if len(nonces)>=2048: raise HTTPException(429,'NONCE_LIMIT')
    nonces[nonce]=int(stamp)+WINDOW

def hwm():
    try:
        for l in open('/proc/self/status'):
            if l.startswith('VmHWM:'): return int(l.split()[1])
    except OSError: pass
def cgroup_mem():
    # cgroup v2 first, then v1; None when not exposed. Telemetry only, never used for decisions.
    for peak,cur,lim in (('/sys/fs/cgroup/memory.peak','/sys/fs/cgroup/memory.current','/sys/fs/cgroup/memory.max'),
                         ('/sys/fs/cgroup/memory/memory.max_usage_in_bytes','/sys/fs/cgroup/memory/memory.usage_in_bytes','/sys/fs/cgroup/memory/memory.limit_in_bytes')):
        try:
            v=[open(f).read().strip() for f in (peak,cur,lim)]
            return {'peak_bytes':int(v[0]),'current_bytes':int(v[1]),'limit_bytes':int(v[2]) if v[2].isdigit() else None}
        except (OSError,ValueError): continue
    return None
def expire():
    global current
    if current and current['status']!='RUNNING' and current.get('ended') is not None and time.monotonic()-current['ended']>RETAIN_SECONDS: current=None
def state(j):
    d={k:j[k] for k in ('job_id','sha256','pages','status','completed','error','boot_id')}; d['app_vmhwm_kib']=hwm(); d['cgroup']=cgroup_mem(); return d

@app.get('/healthz')
async def health(): return {'status':'ready' if config is not None else 'not_configured','version':VERSION,'boot_id':BOOT}

async def run_job(j):
    try:
        for n in j['pages']:
            out=Path(j['dir'])/str(n)
            proc=await asyncio.create_subprocess_exec(sys.executable,str(root/'page_ocr.py'),str(Path(j['dir'])/'source.pdf'),str(n),str(out),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True,env=CHILD_ENV,cwd=j['dir'])
            try: await asyncio.wait_for(proc.wait(),timeout=PAGE_WALL_SECONDS)
            except asyncio.TimeoutError:
                try: os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError: pass
                await proc.wait(); raise RuntimeError('PAGE_TIMEOUT')
            finally:
                try: os.killpg(proc.pid,signal.SIGKILL)   # reap stragglers (e.g. orphaned tesseract)
                except (ProcessLookupError,PermissionError): pass
            if proc.returncode: raise RuntimeError('PAGE_PROCESS_FAILED')
            result=out/'result.json'
            if result.stat().st_size>MAX_RESULT: raise RuntimeError('RESULT_LIMIT')
            data=json.loads(result.read_text(encoding='utf-8'))
            if data['pdf_sha256']!=j['sha256'] or data['page']!=n: raise RuntimeError('EVIDENCE_MISMATCH')
            j['results'][n]=data; j['completed'].append(n)
            shutil.rmtree(out)
        j['status']='COMPLETE'
    except Exception as exc:
        j['status']='PARTIAL' if j['completed'] else 'FAILED'
        j['error']=str(exc) if isinstance(exc,RuntimeError) else 'PROCESS_ERROR'
    finally:
        j['ended']=time.monotonic(); shutil.rmtree(j['dir'],ignore_errors=True)

@app.post('/v1/jobs/{job}',status_code=202)
async def submit(job:str,r:Request):
    global current
    pages=r.headers.get('x-ocr-pages',''); digest=r.headers.get('x-ocr-sha256',''); size=r.headers.get('content-length','')
    verify(r,job,pages,digest,size)
    expire()
    if not re.fullmatch(r'[1-9][0-9]{0,7}',size) or not 1<=int(size)<=MAX_BYTES: raise HTTPException(413,'SIZE_LIMIT')
    if r.headers.get('content-type')!='application/pdf' or r.headers.get('content-encoding'): raise HTTPException(415,'PDF_REQUIRED')
    if not re.fullmatch(r'[a-f0-9]{64}',digest) or not re.fullmatch(r'[1-9][0-9]{0,2}(,[1-9][0-9]{0,2}){0,2}',pages): raise HTTPException(400,'INVALID_METADATA')
    nums=list(map(int,pages.split(',')))
    if nums!=sorted(set(nums)) or max(nums)>300: raise HTTPException(400,'INVALID_PAGES')
    if not hmac.compare_digest(digest,config[1]) or not set(nums)<=config[2]: raise HTTPException(403,'SANDBOX_SCOPE')
    if lock.locked(): raise HTTPException(409,'BUSY')
    async with lock:
        if current and current['job_id']==job:
            if (current['sha256'],current['pages'],current['size'])!=(digest,nums,int(size)): raise HTTPException(409,'JOB_CONFLICT')
            return state(current)
        if current and current['status']=='RUNNING': raise HTTPException(409,'BUSY')
        # No silent replacement of unacknowledged results.
        if current: raise HTTPException(409,'ACK_REQUIRED')
        now=time.monotonic(); submissions[:]=[t for t in submissions if now-t<3600]; failures[:]=[t for t in failures if now-t<3600]
        if len(submissions)>=MAX_JOBS_PER_HOUR: raise HTTPException(429,'LOCAL_JOB_BUDGET')
        if len(failures)>=MAX_FAILED_UPLOADS_PER_HOUR: raise HTTPException(429,'UPLOAD_FAILURE_BUDGET')
        directory=tempfile.mkdtemp(prefix='da-ocr-'); total=0; h=hashlib.sha256()
        try:
            async with asyncio.timeout(UPLOAD_SECONDS):
                with open(Path(directory)/'source.pdf','wb') as f:
                    async for chunk in r.stream():
                        total+=len(chunk)
                        if total>int(size): raise HTTPException(413,'BODY_TOO_LARGE')
                        h.update(chunk); f.write(chunk)
            if total!=int(size) or not hmac.compare_digest(h.hexdigest(),digest): raise HTTPException(400,'HASH_OR_SIZE_MISMATCH')
            with open(Path(directory)/'source.pdf','rb') as f:
                if f.read(5)!=b'%PDF-': raise HTTPException(415,'PDF_MAGIC_REQUIRED')
        except BaseException:
            failures.append(now); shutil.rmtree(directory,ignore_errors=True); raise
        submissions.append(now)
        current=dict(job_id=job,sha256=digest,pages=nums,size=total,status='RUNNING',completed=[],error=None,boot_id=BOOT,dir=directory,results={},ended=None)
        task=asyncio.create_task(run_job(current)); tasks.add(task); task.add_done_callback(tasks.discard)
        return state(current)

@app.get('/v1/jobs/{job}')
async def poll(job:str,r:Request):
    verify(r,job); expire()
    if not current or current['job_id']!=job: raise HTTPException(404,'UNKNOWN_JOB')
    return state(current)

@app.get('/v1/jobs/{job}/pages/{page}')
async def get_page(job:str,page:int,r:Request):
    verify(r,job); expire()
    if not current or current['job_id']!=job or page not in current['results']: raise HTTPException(404,'PAGE_NOT_AVAILABLE')
    return current['results'][page]

@app.delete('/v1/jobs/{job}')
async def ack(job:str,r:Request):
    global current
    verify(r,job); expire()
    if not current or current['job_id']!=job: raise HTTPException(404,'UNKNOWN_JOB')
    if current['status']=='RUNNING': raise HTTPException(409,'BUSY')
    current=None; return {'status':'ACKNOWLEDGED'}
