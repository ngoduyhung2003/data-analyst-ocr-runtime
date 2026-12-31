// R01A: isolated registry/provider core. No network, persistence, trigger or queue mutation.
// External proof verifier is NOT implemented in this candidate. Never wire to live jobs.
function daIRR01Name_(s) {
  return typeof s === 'string' ? s.normalize('NFC').trim().replace(/\s+/g,' ').toLowerCase() : '';
}
function daIRR01Symbol_(s) { return typeof s === 'string' && /^[A-Z0-9]{3,12}$/.test(s); }
function daIRR01Board_(s) { return ['HOSE','HNX','UPCOM'].indexOf(s) >= 0; }
function daIRR01PlanHnx_(issuer) {
  if (!issuer || !daIRR01Symbol_(issuer.symbol) || !['HNX','UPCOM'].includes(issuer.exchange)) return null;
  return 'https://www.hnx.vn/vi-vn/m-tim-kiem-' + encodeURIComponent(issuer.symbol) + '.html';
}
function daIRR01Host_(url) {
  if (typeof url !== 'string' || daG2B1CanonUrl_(url) !== url || !/^https:\/\/[a-z0-9-]+(?:\.[a-z0-9-]+)+\//.test(url)) return null;
  const host = url.split('/')[2];
  if (!host.split('.').every(x => /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(x))) return null;
  return host;
}
function daIRR01Digest_(x) { return typeof x === 'string' && /^[a-f0-9]{64}$/.test(x); }
function daIRR01SameIssuer_(a,b) {
  return !!a && !!b && a.symbol === b.symbol && a.exchange === b.exchange &&
    !!daIRR01Name_(a.name) && daIRR01Name_(a.name) === daIRR01Name_(b.name);
}
// Content-addressed proof reference: hash the canonical metadata and source HTML digest.
// The raw-body digest must still be independently verified by the future capture reader.
function daIRR01ProofPayload_(p) {
  const a=p.authority, h=p.page, i=a.issuer;
  return JSON.stringify({schema:'IR1',authority:{url:a.url,finalUrl:a.finalUrl,status:a.status,
    issuer:{symbol:i.symbol,exchange:i.exchange,name:i.name},websiteHost:a.websiteHost || '',rawSha256:a.rawSha256,observedAt:a.observedAt},
    page:{url:h.url,finalUrl:h.finalUrl,status:h.status,rawSha256:h.rawSha256,htmlSha256:h.htmlSha256,observedAt:h.observedAt}});
}
function daIRR01Build_(cfg) {
  const refusal = reason => ({ok:false, reason, diagnostics:[], provider:{readiness:()=>({ready:false}),resolve:()=>({type:'UNAVAILABLE',reason})}});
  // Explicit containment: real-source mode cannot be activated by a caller of this package.
  if (!cfg || cfg.mode !== 'ISOLATED' || typeof cfg.now !== 'function' || typeof cfg.sha256 !== 'function' ||
      typeof cfg.readVerifiedProof !== 'function' || !Array.isArray(cfg.directory) || !Array.isArray(cfg.proofRefs) ||
      !Array.isArray(cfg.queueIdentities) || !Number.isSafeInteger(cfg.ttlMs) || cfg.ttlMs <= 0 ||
      !daIRR01Digest_(cfg.directoryRef)) return refusal('CONFIG_REFUSED');
  let builtAt;
  try { builtAt = cfg.now(); } catch (_) { return refusal('CLOCK_INVALID'); }
  if (!Number.isSafeInteger(builtAt) || builtAt < 0) return refusal('CLOCK_INVALID');
  const directory = new Map();
  for (const row of cfg.directory) {
    if (!row || !daIRR01Symbol_(row.symbol) || !daIRR01Board_(row.exchange) || !daIRR01Name_(row.name) || directory.has(row.symbol)) return refusal('DIRECTORY_INVALID_OR_AMBIGUOUS');
    directory.set(row.symbol, {symbol:row.symbol, exchange:row.exchange, name:row.name});
  }
  // resolve(symbol) cannot see the queue's exchange; insist on a pre-claim identity audit.
  const conflicts = new Set();
  for (const q of cfg.queueIdentities) {
    if (!q || !daIRR01Symbol_(q.symbol) || !daIRR01Board_(q.exchange)) return refusal('QUEUE_IDENTITY_INVALID');
    const issuer = directory.get(q.symbol);
    if (!issuer || issuer.exchange !== q.exchange) conflicts.add(q.symbol);
  }
  const records = new Map(), seen = new Set(), diagnostics = [];
  const diag = (symbol,reason) => diagnostics.push({symbol,reason});
  for (const item of cfg.proofRefs) {
    if (!item || !daIRR01Symbol_(item.symbol)) return refusal('PROOF_INPUT_INVALID');
    const symbol = item.symbol;
    if (seen.has(symbol)) { records.delete(symbol); diag(symbol,'AMBIGUOUS_PROOF'); continue; }
    seen.add(symbol);
    const issuer = directory.get(symbol), authorityUrl = daIRR01PlanHnx_(issuer);
    if (!issuer || conflicts.has(symbol) || !authorityUrl) { diag(symbol,'IDENTITY_OR_ROUTE_UNAVAILABLE'); continue; }
    const ref = item.ref;
    if (typeof ref !== 'string' || !/^IR1:[a-f0-9]{64}$/.test(ref)) { diag(symbol,'PROOF_REF_INVALID'); continue; }
    let proof;
    // Trust boundary: caller must verify raw authority bytes, issuer identity, source linkage,
    // permitted use, fetch metadata, exact redirect chain, and evidence readback independently.
    // Synthetic verifier supplied only by isolated tests. A boolean or status flag is not sufficient.
    try { proof = cfg.readVerifiedProof(ref); } catch (_) { diag(symbol,'PROOF_UNAVAILABLE'); continue; }
    if (!proof || proof.ref !== ref || !proof.authority || !proof.page || !daIRR01SameIssuer_(issuer,proof.authority.issuer) ||
        proof.authority.url !== authorityUrl || proof.authority.status !== 200 || !daIRR01Digest_(proof.authority.rawSha256) ||
        proof.authority.finalUrl !== authorityUrl || proof.page.status !== 200 || proof.page.finalUrl !== proof.page.url ||
        !daIRR01Digest_(proof.page.rawSha256) || !daIRR01Digest_(proof.page.htmlSha256) ||
        !Number.isSafeInteger(proof.authority.observedAt) || !Number.isSafeInteger(proof.page.observedAt) ||
        proof.authority.observedAt < 0 || proof.page.observedAt < 0 || proof.authority.observedAt > builtAt || proof.page.observedAt > builtAt ||
        typeof proof.page.html !== 'string' || proof.page.html.length > 500000) { diag(symbol,'PROOF_BINDING_INVALID'); continue; }
    const expiresAt = Math.min(proof.authority.observedAt,proof.page.observedAt) + cfg.ttlMs;
    if (!Number.isSafeInteger(expiresAt) || expiresAt <= builtAt) { diag(symbol,'PROOF_EXPIRED'); continue; }
    const url = proof.page.url, host = daIRR01Host_(url);
    if (!host || !daB2Allowed_(url,host) || !(url === authorityUrl || host === proof.authority.websiteHost)) { diag(symbol,'SOURCE_NOT_BOUND'); continue; }
    try {
      if (cfg.sha256(proof.page.html) !== proof.page.htmlSha256) { diag(symbol,'HTML_HASH_MISMATCH'); continue; }
      if ('IR1:'+cfg.sha256(daIRR01ProofPayload_(proof)) !== ref) { diag(symbol,'PROOF_CONTENT_REF_MISMATCH'); continue; }
      // Exact existing B.4 parser, no network. R01A only supports a single captured page.
      // A source needing navigation/JS is not considered ready here.
      const parsed = daB4Documents_({symbol,url,domain:host,status:'VERIFIED'}, {readPage:u => u === url ? {status:200,url:u,html:proof.page.html} : {status:503,url:u,html:''}});
      if (parsed.error || !Array.isArray(parsed.docs) || parsed.docs.length === 0) { diag(symbol,'B4_COMPATIBILITY_UNPROVEN'); continue; }
    } catch (_) { diag(symbol,'B4_COMPATIBILITY_UNPROVEN'); continue; }
    // Store only source proof metadata, not financial data or extracted document claims.
    records.set(symbol,{symbol,exchange:issuer.exchange,name:issuer.name,url,domain:host,ref,
      authorityUrl,authorityHash:proof.authority.rawSha256,pageHash:proof.page.rawSha256,htmlHash:proof.page.htmlSha256,
      authorityObservedAt:proof.authority.observedAt,pageObservedAt:proof.page.observedAt,expiresAt});
  }
  const rows = Array.from(records.values()).sort((a,b)=>a.symbol < b.symbol ? -1 : a.symbol > b.symbol ? 1 : 0);
  if (!rows.length) return {ok:false,reason:'NO_VERIFIED_COVERAGE',diagnostics,provider:{readiness:()=>({ready:false}),resolve:()=>({type:'UNAVAILABLE',reason:'NO_VERIFIED_COVERAGE'})}};
  const directoryRows=Array.from(directory.values()).sort((a,b)=>a.symbol < b.symbol ? -1 : a.symbol > b.symbol ? 1 : 0);
  const payload = JSON.stringify({schema:'IR_R01A_ISOLATED',directoryRef:cfg.directoryRef,directoryRows,ttlMs:cfg.ttlMs,rows});
  let hash;
  try { hash = cfg.sha256(payload); } catch (_) { return refusal('HASH_UNAVAILABLE'); }
  if (!daIRR01Digest_(hash)) return refusal('HASH_INVALID');
  const version = 'IR-R01A-' + hash, symbols = rows.map(r=>r.symbol);
  const expiresAt = Math.min(...rows.map(r=>r.expiresAt));
  const fresh = () => { try { const t=cfg.now(); return Number.isSafeInteger(t) && t>=builtAt && t<expiresAt; } catch (_) { return false; } };
  return {ok:true, version, diagnostics, snapshotJson:payload, provider:{
    readiness:()=>fresh()?{ready:true,version,coverage:{type:'SYMBOL_SET',symbols:symbols.slice()}}:{ready:false},
    resolve:symbol=>{
      if (!fresh()) return {type:'UNAVAILABLE',reason:'SNAPSHOT_EXPIRED_OR_CLOCK_INVALID'};
      const row = records.get(symbol);
      if (!row) return {type:'UNAVAILABLE',reason:'NO_COVERAGE'};
      return {type:'FOUND',source:{symbol:row.symbol,url:row.url,domain:row.domain,status:'VERIFIED',provenance:{registryVersion:version,ref:row.ref}}};
    }
  }};
}
