import hashlib,pathlib,zipfile,json
r=pathlib.Path(__file__).resolve().parents[1]
sha=lambda b:hashlib.sha256(b).hexdigest()
records=[]
for n,expected,folder,count in [
 ('irx_r01.zip','fa2e5a599c17ca8d874ac968560919a18b099752bca317db3c5792732c63ef06','baseline',12),
 ('irx_r01_audit.zip','188ccfbbe18df7a9b477d339aae9f66af7e23bfa1008f4d71f92d35564ba7d45','audit',4)]:
 p=r/'evidence/pinned'/n
 assert sha(p.read_bytes())==expected
 with zipfile.ZipFile(p) as z:
  assert z.testzip() is None
  names=z.namelist(); assert len(names)==len(set(names))
  listed={}
  for l in z.read('SHA256SUMS.txt').decode().splitlines():
   h,f=l.split(None,1);f=f.strip().lstrip('*');assert f not in listed;listed[f]=h
   assert sha(z.read(f))==h
  assert set(listed)==set(names)-{'SHA256SUMS.txt'} and len(listed)==count
  local=r/folder
  assert {str(p.relative_to(local)) for p in local.rglob('*') if p.is_file()}==set(names)
  for f in names:
   assert (local/f).read_bytes()==z.read(f),f
 records.append({'archive':n,'sha256':expected,'manifest':count,'byte_match':True})
pins=json.loads((r/'docs/INPUT_PINS.json').read_text())['integrated_source']['files']
for n,h in pins.items():
 p=r/('evidence/pinned/'+n.split('/')[-1] if n.split('/')[-1].startswith('Hnx') else 'baseline/test/pinned/'+n.split('/')[-1])
 assert sha(p.read_bytes())==h,n
 records.append({'file':str(p.relative_to(r)),'sha256':h,'match':True})
print(json.dumps(records,indent=2))
