// Offline planning only. No network, no financial verification, no provider promotion.
// Existing R01A proof verifier/provider stays untouched.
function daIRXPlan_(snapshot, job, asOf) {
  const hold = reason => ({status:'UNAVAILABLE', reason, routes:[]});
  const symbolOK = s => typeof s === 'string' && /^[A-Z0-9]{3,12}$/.test(s);
  const boardOK = b => ['HOSE','HNX','UPCOM'].includes(b);
  const textOK = s => typeof s === 'string' && !!s.trim() && s===s.trim();
  if (!snapshot || snapshot.mode !== 'ISOLATED' || snapshot.schema !== 'IR_ROUTE_R01' ||
      !textOK(snapshot.version) || !Array.isArray(snapshot.issuers) ||
      !Number.isSafeInteger(asOf) || !Number.isSafeInteger(snapshot.observedAt) ||
      !Number.isSafeInteger(snapshot.expiresAt) || snapshot.observedAt<0 ||
      asOf<snapshot.observedAt || asOf>=snapshot.expiresAt) return hold('SNAPSHOT_INVALID_OR_STALE');
  if (!job || !symbolOK(job.symbol) || !boardOK(job.exchange)) return hold('JOB_IDENTITY_INVALID');
  const isRow = i => i && symbolOK(i.symbol) && boardOK(i.exchange) && textOK(i.name) &&
     textOK(i.issuerId) && textOK(i.identityRef) && ['CONFIRMED','UNKNOWN'].includes(i.identityState) &&
     ['LINK_OBSERVED','NOT_LISTED_IN_CAPTURE','UNKNOWN'].includes(i.irState);
  if (!snapshot.issuers.every(isRow)) return hold('DIRECTORY_INVALID');
  const matches = snapshot.issuers.filter(i=>i.symbol===job.symbol);
  if (matches.length !== 1) return hold(matches.length?'IDENTITY_AMBIGUOUS':'NO_DIRECTORY_COVERAGE');
  const i=matches[0];
  if (i.exchange!==job.exchange || i.identityState!=='CONFIRMED' ||
      snapshot.issuers.filter(x=>x.issuerId===i.issuerId).length!==1) return hold('IDENTITY_UNRESOLVED');
  const routes=[];
  if (i.irState==='LINK_OBSERVED') {
    if (!textOK(i.irRef) || typeof i.irUrl!=='string' ||
       !/^https:\/\/[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?)+\/[A-Za-z0-9._~!$&'()*+,;=:@%/?-]*$/.test(i.irUrl) ||
       i.irUrl.includes('%') || i.irUrl.includes('..') ||
       /(?:^|\/)(?:localhost|127\.0\.0\.1)(?:\/|$)/.test(i.irUrl) ||
       /^https:\/\/[0-9.]+\//.test(i.irUrl)) return hold('IR_LINK_INVALID');
    routes.push({kind:'ISSUER_IR',url:i.irUrl,ref:i.irRef,action:'CAPTURE_AND_VERIFY_REQUIRED'});
  }
  if (i.exchange==='HOSE') routes.push({kind:'HOSE_DISCLOSURE',url:'https://www.hsx.vn/',action:'MANUAL_ROUTE_DISCOVERY_REQUIRED'});
  else routes.push({kind:'HNX_AUTHORITY_PROFILE',url:'https://www.hnx.vn/vi-vn/m-tim-kiem-'+i.symbol+'.html',action:'REUSE_EXISTING_HNX_PROVIDER_REQUIRED'});
  return {status:'PLAN_ONLY',issuer:{symbol:i.symbol,exchange:i.exchange,issuerId:i.issuerId},version:snapshot.version,routes,irState:i.irState};
}
// Adapter facade: no HOSE dispatch and no synthetic route plan accepted as VERIFIED.
// Caller must independently establish snapshot evidence and run admission fence.
// The legacy provider remains responsible for source proof; this helper cannot create it.
function daIRXResolveIsolated_(snapshot,job,asOf,legacy) {
  const hold=reason=>({type:'UNAVAILABLE',reason});
  const plan=daIRXPlan_(snapshot,job,asOf);
  if(plan.status!=='PLAN_ONLY') return hold(plan.reason);
  if(job.exchange==='HOSE') return hold('HOSE_CAPTURE_GATE_PENDING');
  if(!legacy || typeof legacy.readiness!=='function' || typeof legacy.resolve!=='function') return hold('LEGACY_PROVIDER_MISSING');
  try {
    const ready=daG2B1Readiness_(legacy);
    if(!ready.ready || ready.coverage.type!=='SYMBOL_SET' || !ready.coverage.symbols.has(job.symbol)) return hold('LEGACY_NO_COVERAGE');
    const out=daG2B1ValidateOutcome_(legacy.resolve(job.symbol),job,ready);
    if(out.type!=='FOUND') return hold('LEGACY_SOURCE_NOT_FOUND_OR_UNAVAILABLE');
    // Return as isolated diagnostic, not an adapter-compatible FOUND.
    return {type:'UNAVAILABLE',reason:'ISOLATED_ONLY',diagnostic:{legacyOutcome:'FOUND',provenance:out.source.provenance}};
  } catch(_) {return hold('LEGACY_PROVIDER_ERROR');}
}
