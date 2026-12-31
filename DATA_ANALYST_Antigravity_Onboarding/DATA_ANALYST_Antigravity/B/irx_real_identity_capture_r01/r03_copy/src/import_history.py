"""Extract only exact accepted profile/article bytes from pinned R02 ZIP."""
from pathlib import Path
import hashlib,zipfile,io,json,sys
root=Path(__file__).resolve().parents[1]
sha=lambda b:hashlib.sha256(b).hexdigest()
def extract(dst):
 p=root/'evidence/R02_ACCEPTED.zip'
 if sha(p.read_bytes())!='48f0a3aaeabd22bb415ee702d06ba0a39dd6d23f72b04bce5291c8f747f65cc1':raise ValueError('R02_PIN_MISMATCH')
 dst.mkdir(exist_ok=False)
 with zipfile.ZipFile(p) as z:
  m=json.loads(z.read('results/historical_registry.json'))
  rawcap=z.read('evidence/historical/capture.zip');vhe=z.read('evidence/historical/vhe.bin')
  if sha(rawcap)!=m['archivePins']['capture.zip'] or sha(vhe)!=m['archivePins']['vhe.bin']:raise ValueError('ARCHIVE_PIN')
  objs=[];records=[]
  def save(b,role):
   h=sha(b);(dst/h).write_bytes(b);objs.append({'digest':h,'role':role});return h
  with zipfile.ZipFile(io.BytesIO(rawcap)) as cap:
   if cap.testzip():raise ValueError('CRC')
   report=json.loads(cap.read('report.json'))
   for r in m['records']:
    b=vhe if r['symbol']=='VHE' else cap.read(r['captureRef']+'.bin')
    if sha(b)!=r['captureRef'] or r['issuerId'] is not None or r['state']!='QUARANTINE':raise ValueError('PROFILE_BINDING')
    ref=save(b,'HISTORICAL_PROFILE')
    records.append({'symbol':r['symbol'],'exchange':r['exchange'],'name':r['name'],'issuerId':None,'state':'QUARANTINE','directoryRef':None,'sourceRef':ref,'profileRef':r['profileRef'],'captureAt':r['captureAt']})
   for c in report['captures']:
    if c['role'] not in ('article_initial','article'):continue
    b=cap.read(c['sha256']+'.bin')
    if sha(b)!=c['sha256']:raise ValueError('ARTICLE_HASH')
    if not any(o['digest']==c['sha256'] for o in objs):save(b,'HISTORICAL_ARTICLE')
  save(z.read('results/historical_registry.json'),'HISTORICAL_REGISTRY')
  # Attach archive exact bytes for verifiable provenance, not as independent authority.
  for n in ('capture.zip','run_evidence.zip','vhe_run.zip'):
   b=z.read('evidence/historical/'+n)
   if sha(b)!=m['archivePins'][n]:raise ValueError('ARCHIVE_PIN')
   save(b,'ARCHIVE_REFERENCE')
  (dst/'import.json').write_text(json.dumps({'objects':objs,'records':records,'mode':'HISTORICAL_QUARANTINE'},ensure_ascii=False))
if __name__=='__main__':extract(Path(sys.argv[1]))
