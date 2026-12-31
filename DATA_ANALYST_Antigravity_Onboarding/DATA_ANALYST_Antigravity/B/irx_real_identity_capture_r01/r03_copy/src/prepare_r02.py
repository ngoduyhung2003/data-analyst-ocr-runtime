"""Materialize exact R02 archival input into new local scratch, add reader-only clone."""
from pathlib import Path
import zipfile,hashlib,difflib
root=Path(__file__).resolve().parents[1]
p=root/'evidence/R02_ACCEPTED.zip';sha=lambda b:hashlib.sha256(b).hexdigest()
if sha(p.read_bytes())!='48f0a3aaeabd22bb415ee702d06ba0a39dd6d23f72b04bce5291c8f747f65cc1':raise ValueError('R02_PIN_MISMATCH')
with zipfile.ZipFile(p) as z:
 n=z.namelist()
 if z.testzip() is not None or len(n)!=len(set(n)) or len(n)!=62:raise ValueError('R02_ZIP')
 m=dict((f,h) for h,f in (l.split('  ',1) for l in z.read('SHA256SUMS.txt').decode().splitlines()))
 if len(m)!=61 or set(m)!=set(n)-{'SHA256SUMS.txt'}:raise ValueError('R02_MANIFEST')
 for f,h in m.items():
  if sha(z.read(f))!=h:raise ValueError('R02_HASH '+f)
 dest=root/'r02'
 if dest.exists():
  for f in n:
   if (dest/f).read_bytes()!=z.read(f):raise ValueError('R02_LOCAL_CHANGED')
 else:
  dest.mkdir()
  for f in n:
   q=Path(f)
   if q.is_absolute() or '..' in q.parts:raise ValueError('R02_PATH')
  z.extractall(dest)
src=dest/'src/registry.js'
base=src.read_text();s=base
def rep(a,b):
 global s
 if s.count(a)!=1:raise ValueError('PATCH_CONTEXT '+a)
 s=s.replace(a,b)
rep('function build({mode,dir,pins,refs,now,ttlMs}={})','function build({mode,dir,pins,refs,now,ttlMs,proofReader}={})')
rep('const rows=[],seen=new Set()', 'const read=(digest)=>proofReader?proofReader(digest):readObject(dir,digest);\n    const rows=[],seen=new Set()')
rep('readObject(dir,ref.directoryRef),s=readObject(dir,ref.sourceRef)','read(ref.directoryRef),s=read(ref.sourceRef)')
rep('!!readObject(dir,r.directoryRef)&&!!readObject(dir,r.sourceRef)','!!read(r.directoryRef)&&!!read(r.sourceRef)')
rep('s=readObject(dir,r.sourceRef);','s=read(r.sourceRef);')
clone=dest/'src/registry_r03_reader.js'
if clone.exists() and clone.read_text()!=s:raise ValueError('CLONE_CHANGED')
clone.write_text(s)
diff=''.join(difflib.unified_diff(base.splitlines(True),s.splitlines(True),fromfile='R02/src/registry.js',tofile='R03/registry_r03_reader.js'))
out=root/'docs/reader.patch'
if out.exists() and out.read_text()!=diff:raise ValueError('DIFF_CHANGED')
out.write_text(diff)
print('R02 pinned integrity 61/61, reader diff replay PASS')
