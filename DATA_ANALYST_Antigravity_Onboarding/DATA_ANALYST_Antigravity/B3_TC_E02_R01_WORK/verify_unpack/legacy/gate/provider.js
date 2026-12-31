'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {build,canonical}=require('../r02/src/registry_r03_reader');
const {readSnapshot,sha}=require('./proof_store');
const un=(reason)=>({type:'UNAVAILABLE',reason});
function openProvider({db,pin,mode,now,ttlMs,authority}={}){
 const blocked=reason=>({ok:false,reason,provider:{readiness:()=>({ready:false}),resolve:()=>un(reason)},checkRow:()=>reason,resolveRow:()=>un(reason),readPage:()=>{throw Error(reason)}});
 try{
  if(mode==='REAL_AUTHORITY_OFFLINE'){
   const a=require('./real_authority_gate').inspect({...authority,db,pin,now,ttlMs});
   return Object.assign(blocked(a.reason),{authorityEvidence:a});
  }
  const read=()=>readSnapshot(db,pin);
  const snap=read();
  if(snap.manifest.mode==='HISTORICAL_QUARANTINE')return blocked('INDEPENDENT_AUTHORITY_AND_LIVE_TRANSPORT_MISSING');
  if(mode!=='SYNTHETIC_OFFLINE'||snap.manifest.mode!==mode)return blocked('MODE_REFUSED');
  const refs=snap.manifest.records.map(r=>({directoryRef:r.directoryRef,sourceRef:r.sourceRef}));
  const pins=snap.manifest.objects.map(o=>({digest:o.digest,role:o.role==='SYNTH_DIRECTORY'?'DIRECTORY':'SOURCE'}));
  const proofReader=digest=>{
   const o=read().objects.get(digest);if(!o||sha(o.bytes)!==digest)throw Error('PROOF_UNAVAILABLE');
   const s=new TextDecoder('utf-8',{fatal:true}).decode(o.bytes),x=JSON.parse(s);
   if(canonical(x)!==s)throw Error('PROOF_NON_CANONICAL');
   return x;
  };
  const r=build({mode,now,ttlMs,pins,refs,proofReader});
  if(!r.ok)return blocked(r.reason);
  // Independently match persisted record to R02-parsed directory and source. Do not trust row metadata.
  for(const o of r.records){
   const x=snap.manifest.records.find(p=>p.symbol===o.identity.symbol);
   if(!x||x.exchange!==o.identity.exchange||x.issuerId!==o.identity.issuerId||x.name!==o.identity.name||x.captureAt!==o.observedAt||x.sourceRef!==o.sourceRef||x.directoryRef!==o.directoryRef)return blocked('PERSISTED_IDENTITY_MISMATCH');
  }
  const version='IRX-R03-'+sha(canonical({snapshot:pin,registry:r.version}));
  const provider=Object.freeze({
   readiness(){const a=r.provider.readiness();return a.ready?{...a,version}:{ready:false};},
   resolve(symbol){const out=r.provider.resolve(symbol);return out.type==='FOUND'?{...out,source:{...out.source,provenance:{...out.source.provenance,registryVersion:version}}}:out;}
  });
  function checkRow(row,ready){
   try{
    if(!ready||ready.version!==version||!provider.readiness().ready)return 'R03_SNAPSHOT_NOT_READY';
    const d=JSON.parse(row.details);if(d.irx?.registryVersion!==version)return 'R03_SNAPSHOT_BINDING_MISMATCH';
    const old={...row,details:JSON.stringify({...d,irx:{...d.irx,registryVersion:r.version}})};
    return r.checkRow(old,{...ready,version:r.version});
   }catch{return 'R03_BINDING_INVALID';}
  }
  function resolveRow(row,ready){const e=checkRow(row,ready);return e?un(e):provider.resolve(row.symbol);}
  return Object.freeze({...r,version,provider,checkRow,resolveRow,readPage:r.readPage});
 }catch(e){return blocked(String(e.message||e));}
}
function run(config,deps,policy){
 const p=openProvider(config);
 if(!p.ok||!p.provider.readiness().ready)return {code:'PROVIDER_NOT_READY',reason:p.reason||'NO_COVERAGE',cacheReads:0};
 if(!policy||policy.mode!=='SANDBOX')return {code:'CONFIG_REFUSED',reason:'IRX_OFFLINE_ONLY',cacheReads:0};
 const ctx=vm.createContext({});const root=path.join(__dirname,'..','r02');
 for(const n of ['baseline/test/pinned/BIntegrationSandbox.core.gs','src/G2B1Adapter.IRX_R02_ISOLATED.gs'])vm.runInContext(fs.readFileSync(path.join(root,n),'utf8'),ctx,{filename:n});
 let count=0;
 const http={readPage(u,opts){if(!opts||opts.followRedirects!==false||opts.htmlOnly!==true||opts.maxBytes!==500000)throw Error('CACHE_POLICY_REFUSED');count++;return p.readPage(u);},getAttemptCount:()=>count};
 const x=ctx.daG2B1Step_(Object.assign({},deps,{provider:p.provider,irxFence:p,http}),policy);
 return Object.assign(x,{cacheReads:count,networkRequests:0,scope:'SYNTHETIC_OFFLINE_DURABLE_READBACK'});
}
module.exports={openProvider,run};
