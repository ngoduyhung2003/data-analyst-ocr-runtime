"""Verify R02_C01 original nested ZIP and rerun its unmodified offline suite."""
import pathlib, zipfile, hashlib, tempfile, subprocess, sys
root=pathlib.Path(__file__).resolve().parents[1]
p=root/'evidence/pinned/adapter_r02_c01.zip'
sha=lambda b:hashlib.sha256(b).hexdigest()
assert sha(p.read_bytes())=='9307a3536431a2beaaed5172b2519c1f9a5b9244a209da1ca1a645d67752a7d6'
with zipfile.ZipFile(p) as z, tempfile.TemporaryDirectory() as td:
 assert z.testzip() is None
 names={n.replace('\\','/'):n for n in z.namelist()}
 assert len(names)==len(z.namelist())
 listed={}
 for l in z.read(names['SHA256SUMS.txt']).decode().splitlines():
  h,n=l.split(None,1);n=n.strip().lstrip('*').replace('\\','/')
  assert n not in listed;listed[n]=h;assert sha(z.read(names[n]))==h,n
 assert set(listed)==set(names)-{'SHA256SUMS.txt'}
 assert len(listed)==27
 for n in names:
  r=pathlib.PurePosixPath(n);assert not r.is_absolute() and '..' not in r.parts
  o=pathlib.Path(td)/n;o.parent.mkdir(parents=True,exist_ok=True);o.write_bytes(z.read(names[n]))
 for n,other in [('baseline/BIntegrationSandbox.core.gs','baseline/test/pinned/BIntegrationSandbox.core.gs'),('src/G2B1Adapter.gs','baseline/test/pinned/G2B1Adapter.gs'),('test/fakes.js','test/legacy_fakes/fakes.js')]:
  assert (pathlib.Path(td)/n).read_bytes()==(root/other).read_bytes(),n
 print('MANIFEST 27/27, baseline core/adapter/fakes match',flush=True)
 p=subprocess.run(['node','test/run_tests.js'],cwd=td)
 sys.exit(p.returncode)
