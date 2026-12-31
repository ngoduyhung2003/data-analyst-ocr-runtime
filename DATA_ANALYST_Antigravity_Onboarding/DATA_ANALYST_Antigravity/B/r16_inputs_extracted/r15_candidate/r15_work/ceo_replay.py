from pathlib import Path
import json,hashlib,sys
r=Path('r12_work/r03')
sys.path.insert(0,str(r/'src'))
import unified_extract as u
from deploy import coordinate_binder as binder,cash_flow_source_conflict as cfo
import region_replay
sha='d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601'
assert u.digest(Path('CEO_Q3_2026_SEPARATE_SOURCE.pdf').read_bytes())==sha
records,ev=u.replay_records(r/'evidence/ceo_ocr/manifest.json',sha,30,'018c3b037ffe37e722466cdd0332f7dd8a9cc7ffb0d6bb572d47c6f0cae16495')
doc=binder.bind_document(records,document_sha256=sha)
doc,receipt=region_replay.replay(r/'evidence/region_ocr_input.zip','1cd170acb9779e8c1d734599b0768b92814ab6e6640341fb394af2c15e36be9a',sha,records,ev,doc)
doc['six_indicators']=cfo.attach_diagnostic(doc['six_indicators'],cfo.audit(doc,records,sha))
expected=json.loads((r/'evidence/CEO_R03_REGRESSION.json').read_text())['binder_document']['six_indicators']
fields=('status','normalized_value_vnd','raw_value','period_date','period_start','scope','row_code','page','reasons')
assert all({f:expected[k].get(f) for f in fields}=={f:v.get(f) for f in fields} for k,v in doc['six_indicators'].items())
p=Path('r15_work/ceo_replayed.json');p.write_text(json.dumps(doc,ensure_ascii=False,indent=2))
print('CEO source replay', {k:v['status'] for k,v in doc['six_indicators'].items()})
