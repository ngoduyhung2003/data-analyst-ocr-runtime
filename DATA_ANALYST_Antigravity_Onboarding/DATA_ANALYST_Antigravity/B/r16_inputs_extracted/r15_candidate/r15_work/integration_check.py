import sys,json
from pathlib import Path
sys.path.insert(0,'r15_work/candidate')
import merge_grid as m
import grid_table as g
w=Path('r15_work');k=json.loads((w/'kdc_checked/result.json').read_text());doc=json.loads((w/'r14/kdc_after.json').read_text());sha=k['pdf_sha256'];url=k['six_indicators']['TOTAL_EQUITY']['source_url']
merged=m.merge(doc,k,sha=sha,issuer='KDC',url=url,scope='CONSOLIDATED',period='2026-09-30',flow_start='2026-01-01')
g.dump(w/'kdc_merged.json',merged['six_indicators']);g.dump(w/'kdc_merge_decisions.json',merged['grid_fallback_decisions'])
assert sum(f['status']=='PENDING' for f in merged['six_indicators'].values())==5
d=json.loads((w/'ceo_replayed.json').read_text());sha='d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601'
# No fallback allowed if none of the baseline indicators has INDICATOR_NOT_FOUND.
assert not any(f['reasons']==['INDICATOR_NOT_FOUND'] for f in d['six_indicators'].values())
placeholder=dict(pdf_sha256=sha,verification='NOT_PERFORMED',six_indicators={key:dict(status='NEEDS_REVIEW') for key in m.SPECS})
ceo=m.merge(d,placeholder,sha=sha,issuer='CEO',url=None,scope='SEPARATE',period='2026-09-30',flow_start='2026-01-01')
assert ceo['six_indicators']==d['six_indicators']
g.dump(w/'ceo_merged.json',ceo['six_indicators'])
print('Actual KDC merged=5/6, actual CEO replay preserved=5/6, CFO still blocked')
