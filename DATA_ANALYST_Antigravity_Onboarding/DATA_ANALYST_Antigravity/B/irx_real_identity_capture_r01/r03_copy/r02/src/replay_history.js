'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const {sha,canonical}=require('./registry');
const dir=process.argv[2],input=JSON.parse(fs.readFileSync(path.join(dir,'input.json'),'utf8'));
const root=path.join(__dirname,'..'),ctx=vm.createContext({});
for(const n of ['BIntegrationSandbox.core.gs','G2B1Adapter.gs','IRRegistryProvider.gs'])vm.runInContext(fs.readFileSync(path.join(root,'baseline/test/pinned',n),'utf8'),ctx);
for(const n of ['HnxProfileReader.gs','HnxDisclosureChain.gs','HnxChainR02.gs','HnxIntegratedR02.gs'])vm.runInContext(fs.readFileSync(path.join(root,'evidence/pinned',n),'utf8'),ctx);
const readBytes=h=>{assert.match(h,/^[a-f0-9]{64}$/);return fs.readFileSync(path.join(dir,h+'.bin'));};
const io={readBytes,shaBytes:sha,shaText:sha,decodeUtf8:b=>new TextDecoder('utf-8',{fatal:true}).decode(b)};
const rows=[];
function retain(i,c,archive){
 const p=ctx.daIRBProfile_(i,c,io);assert.equal(p.type,'PROFILE_VERIFIED',p.reason);
 // prior report identity is the same-source expectation, not independent authority membership.
 const r={symbol:i.symbol,exchange:i.exchange,name:p.proof.issuer.name,issuerId:null,
  captureRef:c.sha256,sourceUrl:c.url,captureAt:c.observedAt,profileRef:p.ref,
  websiteObserved:p.proof.websiteObserved,articleCount:p.proof.articles.length,archive,
  scope:'HISTORICAL_PROFILE_OBSERVED',state:'QUARANTINE',reason:'INDEPENDENT_LEGAL_ID_AND_CURRENT_DIRECTORY_MISSING',providerReady:false};
 rows.push(r);return p;
}
retain(input.vheExpected,input.vhe,input.archivePins['vhe_run.zip']);
const report=input.report;
for(const e of report.enrichment){
 const c=report.captures.find(c=>c.role==='profile'&&c.sha256===e.proof.rawSha256);
 // Re-derive sector and identity from exact profile bytes, not a new fetch.
 const derived=ctx.daHIR2Enrich_({symbol:e.issuer.symbol,exchange:e.issuer.exchange,id:e.proof.queueId},c,io);
 assert.equal(derived.ref,e.ref);
 retain(derived.issuer,c,input.archivePins['capture.zip']);
}
const chain=ctx.daHIR2Chain_(report.selection.issuer, report.captures.find(c=>c.role==='profile'&&c.url.includes('-CEO.html')),report.captures.find(c=>c.role==='article_initial'),report.captures.find(c=>c.role==='article'),io);
assert.equal(chain.type,'DISCLOSURE_LINKS_OBSERVED');assert.equal(chain.ref,report.chain.ref);
const result={schema:'IRX_HISTORICAL_REGISTRY_R02',records:rows,chain:{ref:chain.ref,documents:chain.documents,financialVerification:'NOT_TESTED'},providerReady:false,liveCoverage:[],archivePins:input.archivePins};
console.log(JSON.stringify({...result,registryVersion:'IRX-HISTORY-'+sha(canonical(result))},null,2));
