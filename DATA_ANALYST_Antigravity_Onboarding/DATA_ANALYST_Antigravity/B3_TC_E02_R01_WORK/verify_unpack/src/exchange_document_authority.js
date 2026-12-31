'use strict';
// Separate, one-document scope. No generic provider readiness, network, queue or finance writes.
const crypto=require('node:crypto'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),cp=require('node:child_process');
const {sha}=require('../legacy/gate/proof_store');
const {restore}=require('../legacy/gate/real_archive');
const {verifyRangeSequence,CHUNK}=require('./range_pdf_transport');
const {canonical}=require('../legacy/r02/src/registry');
const ROOT=path.resolve(__dirname,'../legacy/hnx');
const SCOPE='EXCHANGE_DOCUMENT_ONLY', SCHEMA='DA_EXCHANGE_DOCUMENT_AUTHORITY_R01';
const RANGE_SCHEMA='DA_EXCHANGE_DOCUMENT_AUTHORITY_R01_RANGE_206';
const MAX_AGE=24*3600000; // conservative sandbox policy; never caller-controlled
const MAX_DOC=8000000;
const hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
const exact=(o,keys)=>o&&typeof o==='object'&&!Array.isArray(o)&&Object.keys(o).length===keys.length&&keys.every(k=>Object.hasOwn(o,k));
function need(x,r){if(!x)throw Error(r);}
function denied(reason){return {ok:false,reason,scope:SCOPE,provider_ready:false,issuer_authority:'UNVERIFIED',queue_admission:'BLOCKED',financial_verification:'PENDING',valuationAllowed:false};}
const ctx=vm.createContext({}, {codeGeneration:{strings:false,wasm:false}});
for(const f of ['IRRegistryProvider','HnxProfileReader','HnxDisclosureChain','HnxChainR02'])
  vm.runInContext(fs.readFileSync(path.join(ROOT,f+'.gs'),'utf8'),ctx,{filename:f});
function origin(u,host){
  try {const x=new URL(u);return x.protocol==='https:'&&x.host===host&&!x.username&&!x.password&&!x.hash&&x.href===u;}
  catch{return false;}
}
function parseRow(c){
  need(Array.isArray(c)&&c.length===9&&c.every(x=>typeof x==='string')&&c[8].length<=50000,'ROW_SHAPE');
  const [id,date,retrieved,kind,symbol,exchange,status,url,details]=c;
  need(/^[A-Z0-9]{3,12}$/.test(symbol)&&exchange==='HNX'&&kind==='FINANCE_RESEARCH'&&status==='QUEUED'&&
    /^\d{4}-\d{2}-\d{2}$/.test(date)&&id===`SCAN:${date}:FINANCE_RESEARCH:${symbol}`&&
    Number.isFinite(Date.parse(retrieved))&&/^https:\/\//.test(url),'ROW_IDENTITY');
  const d=JSON.parse(details);
  need(d&&typeof d==='object'&&!Array.isArray(d)&&d.symbol===symbol&&d.board===exchange&&d.stage==='RESEARCH_QUEUE'&&d.verification==='PENDING'&&d.url===url&&
    d.attempts===0&&typeof d.asOf==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(d.asOf)&&!Object.hasOwn(d,'retryAt')&&!Object.hasOwn(d,'commit')&&(!Object.hasOwn(d,'leaseId')||d.leaseId===null)&&(!Object.hasOwn(d,'leaseUntil')||d.leaseUntil===0)&&!Object.hasOwn(d,'irx'), 'ROW_NOT_FRESH_UNBOUND');
  return {id,symbol,exchange,retrievedAt:Date.parse(retrieved),marketUrl:url};
}
function compareDirectories(read,i){
  const data=JSON.stringify({identity:i,raw:{hnx:read.hnx.body.toString('base64'),vsdc:read.vsdc.body.toString('base64')}});
  const x=cp.spawnSync('python3',['-I','-B',path.join(__dirname,'compare_exchange_directories.py')],{
    input:data,encoding:'utf8',timeout:5000,maxBuffer:16384,env:{...process.env,PYTHONNOUSERSITE:'1'}});
  need(!x.error&&!x.signal&&x.status===0,'DIRECTORY_IDENTITY_CONFLICT');
  const got=JSON.parse(x.stdout);
  need(got.matched===true&&got.source_pins.hnx===sha(read.hnx.body)&&got.source_pins.vsdc===sha(read.vsdc.body),'DIRECTORY_BINDING');
}
// Trusted key is bootstrap state, not a field in a queue row, snapshot or receipt.
// No real key installed. Only an independently provisioned and reviewed root can change this.
const REAL_ROOT = null;
function verify(input,root,clock,lane){
  try{
    need(root&&root.type==='public'&&root.asymmetricKeyType==='ed25519','TRUST_ROOT_NOT_CONFIGURED');
    need(exact(input,['db','pin','receiptBytes','signature','cells','documentUrl']),'INPUT_SHAPE');
    const {db,pin,receiptBytes,signature,cells,documentUrl}=input,now=clock();
    need(Number.isSafeInteger(now)&&now>0,'CLOCK_INVALID');
    need(Buffer.isBuffer(receiptBytes)&&receiptBytes.length>0&&receiptBytes.length<=50000&&Buffer.isBuffer(signature)&&signature.length===64,'ATTESTATION_FORMAT');
    // Authenticate exact bytes before parsing. Canonical encoding rejects duplicate keys.
    need(crypto.verify(null,receiptBytes,root,signature),'ATTESTATION_SIGNATURE_INVALID');
    const text=new TextDecoder('utf-8',{fatal:true}).decode(receiptBytes),r=JSON.parse(text);
    need(canonical(r)===text,'ATTESTATION_NON_CANONICAL');
    need(exact(r,['schema','scope','lane','snapshotPin','rowHash','identity','sources','documentUrl','chainRef'])&&
      (r.schema===SCHEMA||r.schema===RANGE_SCHEMA)&&r.scope===SCOPE&&r.lane===lane&&r.snapshotPin===pin&&hex(pin),'ATTESTATION_SCOPE_OR_PIN');
    const q=parseRow(cells),i=r.identity;
    need(q.retrievedAt<=now&&r.rowHash===sha(JSON.stringify(cells))&&exact(i,['symbol','exchange','name','issuerId','isin'])&&
      i.symbol===q.symbol&&i.exchange===q.exchange&&/^\d{10}$/.test(i.issuerId)&&/^[A-Z0-9]{12}$/.test(i.isin)&&
      typeof i.name==='string'&&i.name.trim()===i.name&&i.name.length>0&&i.name.length<=300&&i.name===i.name.normalize('NFC')&&!/[<>\x00-\x1f\x7f]/.test(i.name),'JOB_IDENTITY_CONFLICT');
    const names=['hnx','vsdc','profile','article','pdf'],redirect=Object.hasOwn(r.sources||{},'redirect');
    if(redirect)names.push('redirect');
    const ranged=r.schema===RANGE_SCHEMA;
    need(exact(r.sources,names),'SOURCE_SET_OR_COLLISION');
    const refs=names.filter(k=>!ranged||k!=='pdf').map(k=>r.sources[k]?.ref);
    need(new Set(refs).size===refs.length,'SOURCE_SET_OR_COLLISION');
    const read={},captures={},bodyByHash=new Map();
    let oldest=now,rangeResult=null;
    for(const k of names){
      const s=r.sources[k];
      if(k==='pdf'&&ranged){
        need(exact(s,['transport','url','size','sha256','etag','chunkSize','parts'])&&s.transport==='HTTP_206_RANGE'&&
          origin(s.url,'owa.hnx.vn')&&Array.isArray(s.parts)&&s.parts.length>0&&s.parts.length<=Math.ceil(MAX_DOC/CHUNK),'RANGE_SOURCE_SHAPE');
        const parts=s.parts,seen=new Set(refs);
        for(const part of parts){
          need(exact(part,['ref','capture','transport'])&&hex(part.ref)&&!seen.has(part.ref)&&
            exact(part.transport,['tlsVerified','followRedirects','location','requestAcceptEncoding'])&&
            part.transport.tlsVerified===true&&part.transport.followRedirects===false&&part.transport.location===null&&
            part.transport.requestAcceptEncoding==='identity','RANGE_PART_ATTESTATION');
          seen.add(part.ref);
          const c=part.capture;
          need(c&&Number.isSafeInteger(c.observedAt)&&Number.isSafeInteger(c.elapsedMs)&&c.observedAt<=now&&
            c.observedAt-c.elapsedMs>0&&now-(c.observedAt-c.elapsedMs)<MAX_AGE,'SOURCE_STALE_OR_INVALID');
        }
        rangeResult=verifyRangeSequence({url:s.url,size:s.size,sha256:s.sha256,etag:s.etag,chunkSize:s.chunkSize,records:parts.map(p=>p.capture)},(capture,index)=>{
          const part=parts[index],a=restore(db,pin,part.ref);
          // Match the complete signed per-response capture and attestation to its immutable archive record.
          // Assembly is not a 200 response; no aggregate HTTP status is invented.
          const expected={...capture,...part.transport,bytes:capture.size,captured_at:new Date(capture.observedAt).toISOString()};
          need(a.status==='QUARANTINE'&&canonical(a.receipt)===canonical(expected),'RANGE_SOURCE_READBACK_CONFLICT');
          return a.body;
        });
        oldest=Math.min(oldest,rangeResult.firstAt);
        read.pdf={body:rangeResult.bytes};
        bodyByHash.set(rangeResult.sha256,rangeResult.bytes);
        continue;
      }
      need(exact(s,['ref','url','sha256','size','observedAt','status','contentType','location','tlsVerified','followRedirects'])&&
        hex(s.ref)&&hex(s.sha256)&&Number.isSafeInteger(s.observedAt)&&s.observedAt>0&&s.observedAt<=now&&now-s.observedAt<MAX_AGE&&
        Number.isSafeInteger(s.size)&&s.size>0&&s.size<=(k==='pdf'?MAX_DOC:500000),'SOURCE_STALE_OR_INVALID');
      const host={hnx:'hnx.vn',vsdc:'vsdc.vn',profile:'www.hnx.vn',article:'www.hnx.vn',redirect:'www.hnx.vn',pdf:'owa.hnx.vn'}[k];
      const u=new URL(s.url);
      // Reuse the observed official detail routes, not arbitrary pages on the same host.
      need((k!=='hnx'||(u.pathname===('/vi-vn/cophieu-etfs/chi-tiet-chung-khoan-ny-'+i.symbol.toLowerCase()+'.html')&&!u.search))&&
        (k!=='vsdc'||(/^\/vi\/ad1\/\d+$/.test(u.pathname)&&!u.search)),'DIRECTORY_ROUTE_UNSUPPORTED');
      need(origin(s.url,host)&&!u.hash&&s.tlsVerified===true&&s.followRedirects===false&&s.status===(k==='redirect'?302:200)&&
        (k==='pdf'?s.contentType==='application/pdf':/^text\/html\s*;\s*charset=utf-8$/i.test(s.contentType))&&
        (k==='redirect'?typeof s.location==='string'&&!!s.location:s.location===null),'SOURCE_ORIGIN_OR_TRANSPORT');
      // Restore original independently hashed bytes from the existing immutable proof store.
      const a=restore(db,pin,s.ref),m=a.receipt;
      need(a.status==='QUARANTINE'&&a.body.length===s.size&&sha(a.body)===s.sha256&&m.url===s.url&&m.sha256===s.sha256&&
        m.bytes===s.size&&Date.parse(m.captured_at)===s.observedAt&&m.status===s.status&&m.contentType===s.contentType&&
        m.location===s.location&&m.tlsVerified===s.tlsVerified&&m.followRedirects===s.followRedirects,'SOURCE_READBACK_CONFLICT');
      oldest=Math.min(oldest,s.observedAt);read[k]=a;bodyByHash.set(s.sha256,a.body);
      captures[k]={url:s.url,finalUrl:s.url,status:s.status,contentType:s.contentType,sha256:s.sha256,size:s.size,
        observedAt:s.observedAt,permission:'OWNER_ATTESTED',redirect:false,followRedirects:false,location:s.location};
    }
    need(bodyByHash.size===names.length,'RAW_ROLE_COLLISION');
    compareDirectories(read,i);
    const io={readBytes:h=>bodyByHash.get(h),shaBytes:sha,shaText:sha,decodeUtf8:b=>new TextDecoder('utf8',{fatal:true,ignoreBOM:true}).decode(b)};
    const c=ctx.daHIR2Chain_(i,captures.profile,redirect?captures.redirect:null,captures.article,io);
    need(c.type==='DISCLOSURE_LINKS_OBSERVED'&&c.ref===r.chainRef,'DISCLOSURE_CHAIN_CONFLICT');
    // HNX display dates are local ICT; reject future publication, not just future transport.
    need(ctx.daIRCDate_(c.proof.publication)-7*3600000<=r.sources.profile.observedAt,'PUBLICATION_IN_FUTURE');
    need(r.documentUrl===documentUrl&&documentUrl===r.sources.pdf.url&&documentUrl!==q.marketUrl&&
      c.documents.filter(x=>x.url===documentUrl&&x.kind==='BCTC_CANDIDATE').length===1&&
      (ranged?rangeResult.firstAt:r.sources.pdf.observedAt)>=r.sources.article.observedAt,'DOCUMENT_LINK_CONFLICT');
    const bytes=read.pdf.body;
    need(/^%PDF-\d\.\d/.test(bytes.subarray(0,8).toString('ascii'))&&/%%EOF\s*$/.test(bytes.subarray(-1024).toString('ascii')),'PDF_ENVELOPE');
    // Recheck runtime clock at completion; no reusable token or generic ready bit.
    const end=clock();need(Number.isSafeInteger(end)&&end>=now&&end-oldest<MAX_AGE,'AUTHORITY_EXPIRED_DURING_VERIFY');
    const result={...denied(null),ok:true,document_scope:'EXCHANGE_DOCUMENT_READBACK_ONLY',lane,
      documentId:'SHA256:'+sha(bytes),jobId:q.id,identity:{...i},documentUrl,chainRef:c.ref,
      snapshotPin:pin,receiptSha256:sha(receiptBytes),expiresAt:oldest+MAX_AGE};
    // No worker claim or financial promotion. Bytes and provenance bound in one result for the isolated caller.
    return { ...result, ...(ranged?{transport:{mode:'HTTP_206_RANGE',partStatus:206,etag:rangeResult.etag,parts:rangeResult.partCount,firstAt:rangeResult.firstAt,lastAt:rangeResult.lastAt,assemblySha256:rangeResult.sha256,assemblySize:rangeResult.size}}:{}), pdf:Buffer.from(bytes) };
  }catch(e){const r=String(e.message||e);return denied(/^[A-Z_]{1,100}$/.test(r)?r:'VERIFICATION_FAILED');}
}
function openExchangeDocumentAuthority(input){return verify(input,REAL_ROOT,Date.now,'SANDBOX_EXCHANGE_CAPTURE');}
// Explicit synthetic harness; a caller-supplied test key never confers REAL authority.
function verifySyntheticExchangeDocument(input, key, clock){
  return verify(input,key,clock,'SYNTHETIC_TEST');
}
module.exports={openExchangeDocumentAuthority,verifySyntheticExchangeDocument};
