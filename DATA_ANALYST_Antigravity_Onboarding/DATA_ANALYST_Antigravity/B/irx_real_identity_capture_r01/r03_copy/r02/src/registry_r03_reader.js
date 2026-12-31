'use strict';
// Node-only, isolated. No network client or platform permissions. Synthetic positives only.
const fs=require('node:fs'), path=require('node:path'), crypto=require('node:crypto'), vm=require('node:vm');
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
const canonical=x=>{
  if(x===null||typeof x==='boolean'||typeof x==='string')return JSON.stringify(x);
  if(typeof x==='number'&&Number.isSafeInteger(x))return JSON.stringify(x);
  if(Array.isArray(x))return '['+x.map(canonical).join(',')+']';
  if(x&&typeof x==='object')return '{'+Object.keys(x).sort().map(k=>JSON.stringify(k)+':'+canonical(x[k])).join(',')+'}';
  throw Error('NON_CANONICAL_VALUE');
};
const equal=(a,b)=>canonical(a)===canonical(b);
const exact=(o,ks)=>!!o&&typeof o==='object'&&!Array.isArray(o)&&Object.keys(o).sort().join(',')===ks.slice().sort().join(',');
const hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
const str=(x,n=300)=>typeof x==='string'&&x.length>0&&x.length<=n&&x===x.trim()&&x===x.normalize('NFC')&&!/[<>\x00-\x1f\x7f]/.test(x);
const symbol=x=>typeof x==='string'&&/^[A-Z0-9]{3,12}$/.test(x);
const board=x=>['HNX','HOSE','UPCOM'].includes(x);
const ts=x=>Number.isSafeInteger(x)&&x>=0;
const un=reason=>({type:'UNAVAILABLE',reason});
const root=path.resolve(__dirname,'..');
const legacy=vm.createContext({});
for(const n of ['BIntegrationSandbox.core.gs','G2B1Adapter.gs','IRRegistryProvider.gs'])vm.runInContext(fs.readFileSync(path.join(root,'baseline/test/pinned',n),'utf8'),legacy);
const MAX_AGE=7*86400000; // proposed offline ceiling, not a production refresh policy
const MAX_BODY=500000;
function readObject(dir,digest){
  if(!hex(digest))throw Error('REF_INVALID');
  const f=path.join(dir,digest+'.json');
  const st=fs.lstatSync(f);if(!st.isFile()||st.isSymbolicLink()||st.size>MAX_BODY)throw Error('EVIDENCE_FILE_INVALID');
  const b=fs.readFileSync(f);
  if(b.length!==st.size||sha(b)!==digest)throw Error('RAW_HASH_MISMATCH');
  const s=new TextDecoder('utf-8',{fatal:true}).decode(b);
  const x=JSON.parse(s);if(s!==canonical(x))throw Error('NON_CANONICAL_EVIDENCE');
  return x;
}
const ik=['symbol','exchange','issuerId','name'];
const identity=i=>exact(i,ik)&&symbol(i.symbol)&&board(i.exchange)&&str(i.issuerId,80)&&str(i.name);
function safeUrl(u){
  if(typeof u!=='string'||u.length>1500||legacy.daG2B1CanonUrl_(u)!==u||/[\s\\%#?]/.test(u)||u.includes('..'))return false;
  try{const x=new URL(u);return x.href===u&&x.protocol==='https:'&&!x.username&&!x.password&&!x.port&&
      x.hostname.split('.').every(s=>/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(s))&&x.hostname.endsWith('.invalid');}catch{return false;}
}
// There is deliberately no live configuration switch. Trusted fixture pins are separate from registry rows.
// A trusted directory assertion and source assertion must be separately pinned by test authority.
function build({mode,dir,pins,refs,now,ttlMs,proofReader}={}){
  const no=reason=>({ok:false,reason,version:null,records:[],provider:{readiness:()=>({ready:false}),resolve:()=>un(reason)}});
  try{
    if(mode!=='SYNTHETIC_OFFLINE'||typeof now!=='function'||!Array.isArray(pins)||!Array.isArray(refs)||
       !Number.isSafeInteger(ttlMs)||ttlMs<1||ttlMs>MAX_AGE||refs.length>1000||pins.length>2000)throw Error('CONFIG_REFUSED');
    const start=now();if(!ts(start))throw Error('CLOCK_INVALID');
    const trust=new Map();
    for(const p of pins){
      if(!exact(p,['digest','role'])||!hex(p.digest)||!['DIRECTORY','SOURCE'].includes(p.role)||trust.has(p.digest))throw Error('PIN_INVALID_OR_DUPLICATE');
      trust.set(p.digest,p.role);
    }
    const read=(digest)=>proofReader?proofReader(digest):readObject(dir,digest);
    const rows=[],seen=new Set(),ids=new Set(),urls=new Set(),quarantine=[];
    for(const ref of refs){
      if(!exact(ref,['directoryRef','sourceRef'])||trust.get(ref.directoryRef)!=='DIRECTORY'||trust.get(ref.sourceRef)!=='SOURCE'||ref.directoryRef===ref.sourceRef)throw Error('EVIDENCE_NOT_PINNED');
      const d=read(ref.directoryRef),s=read(ref.sourceRef);
      if(!exact(d,['schema','identity','observedAt','origin'])||d.schema!=='IRX_SYNTH_DIRECTORY_R02'||d.origin!=='FIXTURE_DIRECTORY'||!identity(d.identity)||
        !exact(s,['schema','identity','observedAt','origin','url','finalUrl','status','contentType','redirect','irState','irUrl','irRef','html'])||
        s.schema!=='IRX_SYNTH_SOURCE_R02'||s.origin!=='FIXTURE_SOURCE'||!identity(s.identity)||!equal(d.identity,s.identity))throw Error('IDENTITY_PROOF_MISMATCH');
      const i=d.identity;
      if(seen.has(i.symbol)||ids.has(i.issuerId))throw Error('DIRECTORY_GLOBAL_DUPLICATE');
      seen.add(i.symbol);ids.add(i.issuerId);
      if(!ts(d.observedAt)||!ts(s.observedAt)||d.observedAt>start||s.observedAt>start)throw Error('EVIDENCE_TIME_INVALID');
      const observedAt=Math.min(d.observedAt,s.observedAt),expiresAt=observedAt+ttlMs;
      if(!ts(expiresAt)||expiresAt<=start)throw Error('EVIDENCE_EXPIRED');
      if(!['LINK_OBSERVED','NOT_LISTED_IN_CAPTURE','UNKNOWN'].includes(s.irState)||
        (s.irState==='LINK_OBSERVED'?(s.irUrl!==s.url||s.irRef!==sha(Buffer.from(s.html||''))):(s.irUrl!==null||s.irRef!==null)))throw Error('IR_SCHEMA_CONFLICT');
      if(i.exchange!=='HNX'){quarantine.push({identity:i,reason:'MARKET_GATE_PENDING'});continue;}
      if(s.status!==200||s.finalUrl!==s.url||s.redirect!==false||s.contentType!=='text/html; charset=utf-8'||!safeUrl(s.url)||
        typeof s.html!=='string'||Buffer.byteLength(s.html)>MAX_BODY||!s.html.length)throw Error('CAPTURE_UNSUPPORTED');
      // Exercise actual B4 parser with bounded existing bytes. No follow-up network.
      const b4=legacy.daB4Documents_({symbol:i.symbol,url:s.url,domain:new URL(s.url).hostname,status:'VERIFIED'},{
        readPage:u=>u===s.url?{status:200,url:u,html:s.html}:{status:503,url:u,html:''}});
      if(b4.error||!b4.docs?.length)throw Error('B4_COMPATIBILITY_UNPROVEN');
      if(b4.docs.some(doc=>!safeUrl(doc.url)))throw Error('SYNTHETIC_DOCUMENT_URL_REQUIRED');
      if(urls.has(s.url))throw Error('SOURCE_URL_AMBIGUOUS');
      urls.add(s.url);
      const row={identity:i,...ref,sourceUrl:s.url,domain:new URL(s.url).hostname,irState:s.irState,directoryObservedAt:d.observedAt,sourceObservedAt:s.observedAt,observedAt,lastVerifiedAt:Math.max(d.observedAt,s.observedAt),expiresAt,htmlSha256:sha(Buffer.from(s.html))};
      row.ref='IRX2:'+sha(canonical(row));rows.push(row);
    }
    rows.sort((a,b)=>a.identity.symbol.localeCompare(b.identity.symbol));
    quarantine.sort((a,b)=>a.identity.symbol.localeCompare(b.identity.symbol));
    const body={schema:'IRX_REGISTRY_R02',mode,ttlMs,rows,quarantine};
    const version='IRX-R02-'+sha(canonical(body));
    // Immutable copy in closure; callers cannot mutate internal proof rows.
    const records=JSON.parse(canonical(rows));
    const fresh=()=>{
      try{const t=now();return ts(t)&&t>=start&&records.length>0&&records.every(r=>t<r.expiresAt&&
        // read and hash exact bytes again; a changed/missing file invalidates the snapshot
        !!read(r.directoryRef)&&!!read(r.sourceRef));}catch{return false;}
    };
    const lookup=s=>records.find(r=>r.identity.symbol===s);
    const provider=Object.freeze({
      readiness:()=>fresh()?{ready:true,version,coverage:{type:'SYMBOL_SET',symbols:records.map(r=>r.identity.symbol)}}:{ready:false},
      resolve:s=>{
        if(!fresh())return un('REGISTRY_UNREADY');
        const r=lookup(s);if(!r)return un('NO_COVERAGE');
        return {type:'FOUND',source:{symbol:s,url:r.sourceUrl,domain:r.domain,status:'VERIFIED',provenance:{registryVersion:version,ref:r.ref}}};
      }
    });
    function checkRow(row,ready){
      try{
        if(!fresh()||!ready||ready.version!==version||!row||!symbol(row.symbol)||!board(row.exchange))return 'REGISTRY_OR_ROW_UNREADY';
        const r=lookup(row.symbol),d=JSON.parse(row.details),binding=d.irx;
        if(!r||!exact(binding,[...ik,'registryVersion','proofRef'])||!equal(Object.fromEntries(ik.map(k=>[k,binding[k]])),r.identity)||
            row.exchange!==r.identity.exchange||d.symbol!==r.identity.symbol||d.board!==r.identity.exchange||
            binding.registryVersion!==version||binding.proofRef!==r.ref)return 'IDENTITY_BINDING_MISMATCH';
        return null;
      }catch{return 'IDENTITY_BINDING_INVALID';}
    }
    function resolveRow(row,ready){
      const error=checkRow(row,ready);return error?un(error):provider.resolve(row.symbol);
    }
    function readPage(u){
      if(!fresh())throw Error('REGISTRY_UNREADY');
      const found=records.filter(r=>r.sourceUrl===u);if(found.length!==1)throw Error('CACHE_MISS_OR_AMBIGUITY');
      const r=found[0], s=read(r.sourceRef);
      if(sha(Buffer.from(s.html))!==r.htmlSha256)throw Error('HTML_READBACK_MISMATCH');
      return {status:200,url:u,html:s.html};
    }
    return Object.freeze({ok:true,version,records:JSON.parse(canonical(records)),snapshot:canonical(body),quarantine,provider,checkRow,resolveRow,readPage});
  }catch(e){return no(String(e.message||e));}
}
module.exports={build,canonical,sha,readObject,safeUrl,legacy,MAX_AGE};
