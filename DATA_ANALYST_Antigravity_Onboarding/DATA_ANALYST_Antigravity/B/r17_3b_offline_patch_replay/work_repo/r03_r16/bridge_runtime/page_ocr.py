"""One-page isolated execution. Output is evidence/candidates, never VERIFIED.
PATCH v0.1.1: (1) PDF closed before Tesseract runs, (2) kernel resource limits, (3) real peak-RSS measurement."""
import hashlib, json, os, resource, subprocess, sys, time
from pathlib import Path
import math
from contextlib import closing
import pypdfium2 as pdfium

DPI=300
MAX_PIXELS=12_000_000
MAX_PAGES=300
MAX_TSV=2_000_000
TESS_WALL_SECONDS=240   # must stay below PAGE_WALL_SECONDS in app.py; sized for 0.1 CPU

def limits():
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    resource.setrlimit(resource.RLIMIT_CPU,(110,110))            # CPU seconds, inherited by tesseract
    resource.setrlimit(resource.RLIMIT_FSIZE,(64<<20,64<<20))    # no file larger than 64 MiB
    mb=int(os.environ.get('OCR_AS_MB','0') or 0)                 # enable only after VmPeak is measured
    if mb: resource.setrlimit(resource.RLIMIT_AS,(mb<<20,mb<<20))

def hwm(path='/proc/self/status'):
    try:
        for l in open(path):
            if l.startswith('VmHWM:'): return int(l.split()[1])
    except OSError: pass
    return 0

def run_tess(args,env,timeout):
    """Run tesseract and return its own VmHWM (KiB, sampled at 20 Hz: a lower bound)."""
    pr=subprocess.Popen(args,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); peak=0; end=time.monotonic()+timeout
    while True:
        peak=max(peak,hwm(f'/proc/{pr.pid}/status'))
        try: pr.wait(timeout=0.05); break
        except subprocess.TimeoutExpired:
            if time.monotonic()>end: pr.kill(); pr.wait(); raise
    if pr.returncode: raise subprocess.CalledProcessError(pr.returncode,args)
    return peak

def sha(p):
    with open(p,'rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def main(pdf,number,out,*,raw_only=False):
    limits()
    start=time.monotonic(); p=Path(out); p.mkdir(exist_ok=True); image=None
    result={'page':number,'dpi':DPI,'status':'NEEDS_REVIEW','verification':'NOT_PERFORMED','pdf_sha256':sha(pdf),'renderer':'pdfium','pypdfium2':str(pdfium.PYPDFIUM_INFO),'pdfium':str(pdfium.PDFIUM_INFO)}
    with pdfium.PdfDocument(pdf) as d:
        if not 1<=number<=len(d)<=MAX_PAGES:
            raise ValueError('PDF_NOT_SUPPORTED')
        with closing(d[number-1]) as page:
            w,h=page.get_size()
            result.update(page_count=len(d),page_rect_pt=[0,0,w,h],rotation=page.get_rotation(),page_bbox_pdf_pt=list(page.get_bbox()))
            with closing(page.get_textpage()) as tp:
                # Conservative: any character is treated as text/mixed, not scan-only.
                has_text=tp.count_chars()>0
            if has_text:
                result['reason']='TEXT_OR_MIXED_PAGE_NOT_SUPPORTED_IN_THIS_SANDBOX'
            else:
                ww,hh=math.ceil(w*DPI/72),math.ceil(h*DPI/72)
                if ww*hh>MAX_PIXELS or min(ww,hh)<1: raise ValueError('PIXEL_LIMIT')
                if not any(True for _ in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])): raise ValueError('NO_IMAGE')
                with closing(page.render(scale=DPI/72,may_draw_forms=False)) as bitmap:
                    result['render_dimensions']=[bitmap.width,bitmap.height]
                    if bitmap.width*bitmap.height>MAX_PIXELS: raise ValueError('PIXEL_LIMIT')
                    image=p/'render.png'
                    with bitmap.to_pil() as pil:
                        pil.save(image,dpi=(DPI,DPI))
                result['render_sha256']=sha(image)
    result['self_vmhwm_kib_before_ocr']=hwm()                    # PDF document is closed here
    if image is not None:
        env={'PATH':os.environ.get('PATH',''),'OMP_THREAD_LIMIT':'1','LANG':'C.UTF-8','TESSDATA_PREFIX':os.environ.get('TESSDATA_PREFIX','')}
        tess=Path(os.environ.get('TESSDATA_PREFIX','/usr/share/tesseract-ocr/5/tessdata'))
        result['traineddata_sha256']={k:sha(tess/f'{k}.traineddata') for k in ('vie','eng')}
        result['tesseract']=subprocess.check_output(['tesseract','--version'],text=True,env=env).splitlines()[0]
        result['ocr_args']=['-l','vie+eng','--psm','6']
        t=time.monotonic()
        result['tesseract_vmhwm_kib']=run_tess(['tesseract',str(image),str(p/'ocr'),*result['ocr_args'],'tsv'],env,TESS_WALL_SECONDS)
        result['ocr_seconds']=round(time.monotonic()-t,3)
        tsv=p/'ocr.tsv'
        if tsv.stat().st_size>MAX_TSV: raise ValueError('TSV_LIMIT')
        result['tsv_sha256']=sha(tsv); result['tsv']=tsv.read_text(encoding='utf-8')
        if raw_only:
            result['status']='RAW_OCR_COMPLETE'
        else:
            from coordinate_binder import bind, load
            words=load(tsv); result['candidates']=bind(words); result['status']=result['candidates']['status']
            result['binder_sha256']=sha(Path(__file__).with_name('coordinate_binder.py'))
    result['elapsed_seconds']=round(time.monotonic()-start,3)
    result['self_vmhwm_kib']=hwm()
    (p/'result.json').write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf')
    parser.add_argument('page',type=int)
    parser.add_argument('out')
    parser.add_argument('--raw-only',action='store_true')
    args=parser.parse_args()
    main(args.pdf,args.page,args.out,raw_only=args.raw_only)
