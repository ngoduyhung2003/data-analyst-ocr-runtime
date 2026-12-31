'use strict';
// Isolated admission preview only. No sheet access, lease claim, writes or live mode.
function previewAdmission(cells, opened, {mode}={}) {
  const no=reason=>({status:'BLOCKED',reason,boundRow:null});
  try {
    if(mode!=='SYNTHETIC_OFFLINE')return no('LIVE_ADMISSION_NOT_IMPLEMENTED');
    if(!Array.isArray(cells)||cells.length!==9||!cells.every(x=>typeof x==='string'))return no('ROW_SHAPE');
    const [id,tradeDate,retrievedAt,kind,symbol,exchange,status,urlValue,details]=cells;
    if(kind!=='FINANCE_RESEARCH'||status!=='QUEUED')return no('NOT_NEW_QUEUED_RESEARCH');
    if(!/^[A-Z0-9]{3,12}$/.test(symbol)||!['HNX','HOSE','UPCOM'].includes(exchange)||
       !/^\d{4}-\d{2}-\d{2}$/.test(tradeDate)||id!==`SCAN:${tradeDate}:FINANCE_RESEARCH:${symbol}`||!retrievedAt)
      return no('ROW_IDENTITY_INVALID');
    const d=JSON.parse(details);
    if(!d||typeof d!=='object'||Array.isArray(d)||d.symbol!==symbol||d.board!==exchange||
       d.stage!=='RESEARCH_QUEUE'||d.verification!=='PENDING'||!Number.isSafeInteger(d.attempts)||d.attempts<0||
       typeof d.asOf!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(d.asOf)||
       typeof d.url!=='string'||!/^https:\/\//.test(d.url)||d.url!==urlValue)
      return no('PRODUCER_CONTRACT_MISMATCH');
    if(d.commit!==undefined||(d.leaseId!==undefined&&d.leaseId!==null)||(d.leaseUntil!==undefined&&d.leaseUntil!==0))
      return no('ACTIVE_OR_UNCERTAIN_LEASE');
    if(!opened?.ok)return no(opened?.reason||'PROVIDER_NOT_READY');
    const ready=opened.provider.readiness();
    if(!ready?.ready||ready.version!==opened.version)return no('PROVIDER_NOT_READY');
    const records=opened.records.filter(r=>r.identity.symbol===symbol);
    if(records.length!==1)return no('NO_COVERAGE_OR_AMBIGUITY');
    const record=records[0],i=record.identity;
    if(i.exchange!==exchange)return no('IDENTITY_EXCHANGE_MISMATCH');
    const resolved=opened.provider.resolve(symbol),source=resolved?.source;
    if(resolved?.type!=='FOUND'||source?.symbol!==symbol||source.status!=='VERIFIED'||
      source.provenance?.registryVersion!==ready.version||source.provenance?.ref!==record.ref)
      return no('PROVIDER_PROOF_MISMATCH');
    const binding={symbol,exchange,issuerId:i.issuerId,name:i.name,registryVersion:ready.version,proofRef:record.ref};
    // Never repair a pre-existing conflicting or partial binding.
    if(Object.hasOwn(d,'irx')){
      const old=d.irx;
      if(!old||typeof old!=='object'||Array.isArray(old)||Object.keys(old).length!==6||
        !Object.entries(binding).every(([k,v])=>Object.hasOwn(old,k)&&old[k]===v))
        return no('EXISTING_BINDING_CONFLICT');
    }
    const bound=JSON.stringify({...d,irx:binding});
    const row={id,tradeDate,retrievedAt,kind,symbol,exchange,status,urlValue,details:bound};
    const reason=opened.checkRow(row,ready);
    if(reason)return no(reason);
    const again=opened.provider.readiness();
    if(!again?.ready||again.version!==ready.version)return no('PROVIDER_CHANGED');
    // Keep producer URL, all other cells and status unchanged. R02/R03's existing fence still runs at actual claim.
    const out=cells.slice();out[8]=bound;
    return {status:'ISOLATED_BINDING_PREVIEW',reason:null,boundRow:out,scope:'SYNTHETIC_OFFLINE'};
  }catch{return no('ADMISSION_INVALID_OR_UNAVAILABLE');}
}
module.exports={previewAdmission};
