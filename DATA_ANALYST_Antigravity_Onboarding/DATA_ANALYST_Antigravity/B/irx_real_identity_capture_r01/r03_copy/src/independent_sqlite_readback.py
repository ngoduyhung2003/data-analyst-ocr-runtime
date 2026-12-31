"""Independently cross-check SQLite content against exact R02 archive and manifest pin."""
import sqlite3,zipfile,io,json,hashlib,pathlib
root=pathlib.Path(__file__).resolve().parents[1]
sha=lambda b:hashlib.sha256(b).hexdigest()
db=root/'evidence/HISTORICAL_PROOF_STORE.sqlite'
r=json.loads((root/'results/history_create.json').read_text())
assert sha(db.read_bytes())==r['fileSha256']
with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True) as c:
 c.execute('PRAGMA query_only=ON')
 assert c.execute('PRAGMA integrity_check').fetchall()==[('ok',)]
 x=c.execute('SELECT bytes FROM manifest').fetchall();assert len(x)==1
 m=json.loads(x[0][0]);assert sha(x[0][0])==r['snapshotSha256']
 blobs={h:(role,b) for h,role,b in c.execute('SELECT digest,role,bytes FROM objects')}
 assert len(blobs)==len(m['objects'])==9
 for o in m['objects']:
  role,b=blobs[o['digest']];assert role==o['role'] and len(b)==o['size'] and sha(b)==o['digest']
 with zipfile.ZipFile(root/'evidence/R02_ACCEPTED.zip') as z:
  src={sha(z.read(n)):z.read(n) for n in ['results/historical_registry.json','evidence/historical/vhe.bin','evidence/historical/capture.zip','evidence/historical/run_evidence.zip','evidence/historical/vhe_run.zip']}
  with zipfile.ZipFile(io.BytesIO(z.read('evidence/historical/capture.zip'))) as cap:
   for n in cap.namelist():
    if n.endswith('.bin'):src[sha(cap.read(n))]=cap.read(n)
  for h,(role,b) in blobs.items():assert src[h]==b
  prior={x['symbol']:x for x in json.loads(z.read('results/historical_registry.json'))['records']}
  for row in m['records']:
   old=prior[row['symbol']]
   assert row['state']=='QUARANTINE' and row['issuerId'] is None and row['directoryRef'] is None
   assert (row['sourceRef'],row['captureAt'],row['profileRef'],row['name'],row['exchange'])==(old['captureRef'],old['captureAt'],old['profileRef'],old['name'],old['exchange'])
print(json.dumps({'sqlite_integrity':'PASS','objects_exact_raw_match':len(blobs),'profile_bindings':len(m['records']),'snapshot_pin_match':True,'provider_ready':False,'live_coverage':[],'db_file_sha256':sha(db.read_bytes())},indent=2))
