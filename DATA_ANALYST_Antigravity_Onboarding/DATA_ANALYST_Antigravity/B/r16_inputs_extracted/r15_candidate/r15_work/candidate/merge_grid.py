"""Offline integration seam after Unified R02/R08, never a financial verifier.
Caller supplies independently pinned source/evidence and requested scope/period.
Existing accepted facts and semantic conflicts are immutable.
"""
from copy import deepcopy
from grid_table import SPECS, MIN_CONF, exact_label, b

def merge(document, fallback, *, sha, issuer, url, period, flow_start, scope):
    old=document['six_indicators']
    if set(old)!=set(SPECS) or set(fallback['six_indicators'])!=set(SPECS):
        raise ValueError('INDICATOR_SCHEMA')
    if fallback['pdf_sha256']!=sha or fallback['verification']!='NOT_PERFORMED':
        raise ValueError('FALLBACK_SOURCE_OR_VERIFICATION')
    if any(v.get('source_sha256',sha)!=sha or v.get('status')=='VERIFIED' for v in old.values()):
        raise ValueError('BASELINE_SOURCE_OR_VERIFICATION')
    out=deepcopy(document);decisions={}
    scopes=document.get('document_scopes_observed',[])
    for k,v in fallback['six_indicators'].items():
        orig=old[k]
        if orig['status']!='NEEDS_REVIEW' or orig.get('reasons')!=['INDICATOR_NOT_FOUND']:
            decisions[k]='PRESERVED_BASELINE';continue
        if v['status']!='PENDING':
            decisions[k]='FALLBACK_UNRESOLVED';continue
        if (v['source_sha256']!=sha or v['issuer']!=issuer or v['source_url']!=url or
            scopes!=[scope] or v['scope']!=scope or v['period_date']!=period or
            (SPECS[k]['statement_type']!='BALANCE_SHEET' and v['period_start']!=flow_start) or
            v['statement_type']!=SPECS[k]['statement_type'] or
            v['row_code'] not in SPECS[k]['codes'] or not exact_label(k,v['row_label'],v['row_code']) or
            v['verification_status']!='NOT_PERFORMED' or v['provenance_tier']!='REPORTED' or
            v['reasons'] or v['confidence']<MIN_CONF or v['unit_code']!='VND' or
            v['unit_multiplier']!=1 or b.parse(v['raw_value'])!=v['normalized_value_vnd'] or
            v['normalized_value_vnd'] is None):
            decisions[k]='FALLBACK_GATE_REJECTED';continue
        if k=='TOTAL_ASSETS' and (not v.get('asset_profile') or
            v['asset_profile'].get('status')!='DECLARED' or
            v['asset_profile'].get('asset_code')!=v['row_code']):
            decisions[k]='ASSET_PROFILE_REJECTED';continue
        pg=[p for p in document['pages'] if p['page']==v['page']]
        if len(pg)!=1 or pg[0].get('reason')!='HEADER_UNRESOLVED':
            decisions[k]='BASELINE_PAGE_GATE_REJECTED';continue
        out['six_indicators'][k]=deepcopy(v)
        decisions[k]='GRID_FALLBACK_PENDING'
    out['grid_fallback_decisions']=decisions
    return out
