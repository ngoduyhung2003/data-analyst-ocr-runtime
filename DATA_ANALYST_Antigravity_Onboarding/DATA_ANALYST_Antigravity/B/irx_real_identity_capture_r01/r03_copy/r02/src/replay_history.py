"""Offline archive verification. No extraction of PDFs, no network."""
import pathlib,zipfile,hashlib,json,re,subprocess,tempfile,sys
ROOT=pathlib.Path(__file__).resolve().parents[1]
D=ROOT/'evidence/historical'
pins=json.loads((ROOT/'docs/INPUT_PINS.json').read_text())
sha=lambda b:hashlib.sha256(b).hexdigest()
def verify_zip(n):
 p=D/n
 assert sha(p.read_bytes())==pins[n]['sha256'],n
 z=zipfile.ZipFile(p);assert z.testzip() is None
 names=z.namelist(); assert len(names)==len(set(names))
 lines=z.read('SHA256SUMS.txt').decode().splitlines()
 listed={}
 for line in lines:
  h,f=line.split(None,1);f=f.strip().lstrip('*');assert f not in listed;listed[f]=h
  assert sha(z.read(f))==h,(n,f)
 assert set(listed)==set(names)-{'SHA256SUMS.txt'}
 return z
def main():
 cap=verify_zip('capture.zip');run=verify_zip('run_evidence.zip');vhe=verify_zip('vhe_run.zip')
 report=json.loads(cap.read('report.json'));events=json.loads(run.read('capture_events.json'))
 summary=next(e for e in events if e['event']=='capture_summary')
 assert summary['archiveSha256']==pins['capture.zip']['sha256']
 assert summary['captures']==report['captures']
 assert report['providerReady'] is False and report['registryPublication']=='BLOCKED_INDEPENDENT_IDENTITY_REQUIRED'
 # VHE metadata bound to old runtime output, not new source request.
 log=vhe.read('run.log').decode()
 events2=[json.loads(s) for s in re.findall(r'\{.*\}(?=\.)',log)]
 start=next(e for e in events2 if e['event']=='request_start');resp=next(e for e in events2 if e['event']=='response')
 raw=(D/'vhe.bin').read_bytes();assert sha(raw)==resp['sha']==pins['vhe.bin']['sha256'] and len(raw)==resp['bytes']
 c={'url':start['url'],'finalUrl':start['url'],'status':resp['status'],'contentType':resp['headers']['content-type'],'sha256':resp['sha'],'size':resp['bytes'],'observedAt':start['start']+resp['elapsedMs'],'permission':'OWNER_ATTESTED','redirect':False,'followRedirects':False}
 with tempfile.TemporaryDirectory() as td:
  td=pathlib.Path(td)
  for m in report['captures']:
   if m['role']=='pdf':continue
   b=cap.read(m['sha256']+'.bin');assert sha(b)==m['sha256'] and len(b)==m['size'];(td/(m['sha256']+'.bin')).write_bytes(b)
  (td/(c['sha256']+'.bin')).write_bytes(raw)
  input={'report':report,'vhe':c,'vheExpected':{'symbol':'VHE','exchange':'HNX','name':'CTCP Dược liệu và Thực phẩm Việt Nam'},'archivePins':{n:pins[n]['sha256'] for n in ['capture.zip','run_evidence.zip','vhe_run.zip','vhe.bin']}}
  (td/'input.json').write_text(json.dumps(input,ensure_ascii=False))
  p=subprocess.run(['node',str(ROOT/'src/replay_history.js'),str(td)],capture_output=True,text=True)
  print(p.stdout,end='');print(p.stderr,end='',file=sys.stderr);sys.exit(p.returncode)
if __name__=='__main__': main()
