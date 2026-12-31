'use strict';
// Read-only evidence gate. A pinned documentary receipt is not a trusted PKI verdict.
const {sha}=require('./proof_store');
const {restore}=require('./real_archive');
const hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
function inspect({db,pin,receiptBytes,receiptPin,refs,identity,now,ttlMs}){
 const fail=reason=>({ok:false,reason});
 try{
  if(!Buffer.isBuffer(receiptBytes)||!hex(receiptPin)||sha(receiptBytes)!==receiptPin)return fail('AUTHORITY_RECEIPT_PIN_MISMATCH');
  const r=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(receiptBytes));
  if(r.schema!=='IRX_SCOPED_REAL_AUTHORITY_RECEIPT_R01')return fail('AUTHORITY_SCHEMA');
  if(!Number.isSafeInteger(now)||!Number.isSafeInteger(ttlMs)||ttlMs<=0||ttlMs>7*86400000)return fail('AUTHORITY_CLOCK_POLICY');
  const i=r.identity;
  if(!i||!identity||!['HNX','HOSE','UPCOM'].includes(i.exchange)||!/^\d{10}$/.test(i.issuerId)||!i.name||!i.symbol||!i.isin||!i.domain||['symbol','exchange','issuerId','name','isin','domain'].some(k=>i[k]!==identity[k]))return fail('AUTHORITY_IDENTITY_MISMATCH');
  const c=r.certificate;
  if(c.http_status!==200||c.content_type!=='application/pdf'||c.registered_domain.replace(/^www\./,'')!==i.domain)return fail('AUTHORITY_CERTIFICATE_CONFLICT');
  const sources={certificate:{...c,url:c.source_url},...r.capture_sources};
  const hosts={certificate:'owa.hnx.vn',hnx:'hnx.vn',vsdc:'vsdc.vn',ir:i.domain};
  let oldest=now;
  for(const k of Object.keys(hosts)){
   const s=sources[k];if(!s||!hex(refs?.[k])||!hex(s.sha256))return fail('AUTHORITY_EVIDENCE_MISSING');
   const u=new URL(s.url);if(u.protocol!=='https:'||u.hostname!==hosts[k]||u.username||u.password||u.port)return fail('AUTHORITY_ORIGIN_MISMATCH');
   const t=Date.parse(s.captured_at);if(!Number.isFinite(t)||t>now||now-t>ttlMs)return fail('AUTHORITY_STALE_OR_FUTURE');oldest=Math.min(oldest,t);
   const a=restore(db,pin,refs[k]);
   if(a.receipt.url!==s.url||a.receipt.captured_at!==s.captured_at||a.body.length!==s.bytes||sha(a.body)!==s.sha256)return fail('AUTHORITY_EVIDENCE_CONFLICT');
  }
  // Never elevate a self-described chain_trusted flag. A separately trusted verifier is not installed.
  return {ok:false,reason:'TRUSTED_AUTHORITY_VERIFIER_REQUIRED',documentaryEvidence:'PINNED_BYTES_MATCH',observedAt:oldest,expiresAt:oldest+ttlMs};
 }catch(e){return fail('AUTHORITY_READBACK_FAILED');}
}
module.exports={inspect};
