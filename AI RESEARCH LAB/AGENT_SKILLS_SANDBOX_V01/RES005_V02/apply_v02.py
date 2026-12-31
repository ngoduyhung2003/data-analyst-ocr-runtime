"""Run locally from the extracted RES005_V02 directory. No network or dependency install."""
import argparse, hashlib, json, os, pathlib, sys, tempfile
HERE=pathlib.Path(__file__).resolve().parent
ROOT=HERE.parent

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def safe(rel):
    p=ROOT/rel
    if p.resolve()!=p.absolute(): raise ValueError('linked path: '+rel)
    return p

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--apply',action='store_true');args=ap.parse_args()
    if ROOT.name!='AGENT_SKILLS_SANDBOX_V01': raise ValueError('extract RES005_V02 into AGENT_SKILLS_SANDBOX_V01')
    pins=json.loads((HERE/'pins.json').read_text())
    for rel,h in {**pins['old'],**pins['outputs']}.items():
        if sha(safe(rel))!=h: raise ValueError('baseline hash mismatch: '+rel)
    for rel,rec in pins['patch'].items():
        for folder,key in [('original','old'),('candidate','new')]:
            if sha(HERE/folder/rec['file'])!=rec[key]: raise ValueError('candidate or backup mismatch: '+rel)
    for rel in ['pilot/results/v02-normal.json','pilot/results/v02-edge.json']:
        if safe(rel).exists(): raise ValueError('result already exists: '+rel)
    print('PREFLIGHT_PASS; source and previous result hashes match')
    if not args.apply: return 0
    staged=[]; changed=[]
    def replace(p,content):
        fd,name=tempfile.mkstemp(prefix='.res005-',dir=p.parent)
        try:
            with os.fdopen(fd,'wb') as f: f.write(content);f.flush();os.fsync(f.fileno())
            os.replace(name,p)
        finally:
            if os.path.exists(name): os.unlink(name)
    try:
        for rel,rec in pins['patch'].items():
            p=safe(rel)
            if sha(p)!=rec['old']: raise ValueError('changed since preflight: '+rel)
            replace(p,(HERE/'candidate'/rec['file']).read_bytes());changed.append(rel)
        for rel,h in {**pins['old'],**pins['outputs']}.items():
            expected=pins['patch'].get(rel,{}).get('new',h)
            if sha(safe(rel))!=expected: raise ValueError('readback mismatch: '+rel)
    except Exception:
        for rel in reversed(changed):
            rec=pins['patch'][rel];replace(safe(rel),(HERE/'original'/rec['file']).read_bytes())
        raise
    print('PATCH_READBACK_PASS; 2 files updated, 13 original manifest entries and 3 prior results preserved')
    print('v0.1 originals retained in RES005_V02/original; original manifest is historical, not v0.2 manifest')
    return 0
if __name__=='__main__':
    try: sys.exit(main())
    except (OSError,ValueError) as exc: print('BLOCKED: '+str(exc),file=sys.stderr);sys.exit(1)
