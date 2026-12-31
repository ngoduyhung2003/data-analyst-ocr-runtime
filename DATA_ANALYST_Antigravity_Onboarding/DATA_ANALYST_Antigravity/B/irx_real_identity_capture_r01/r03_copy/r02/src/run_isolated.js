'use strict';
// This entry point is a Node test harness, not an Apps Script deployment or live provider.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {build}=require('./registry');
const root=path.resolve(__dirname,'..');
function run(config,deps,policy){
  const r=build(config);
  if(!r.ok||!r.provider.readiness().ready)return {code:'PROVIDER_NOT_READY',reason:r.reason||'NO_COVERAGE',cacheReads:0};
  if(!policy||policy.mode!=='SANDBOX')return {code:'CONFIG_REFUSED',reason:'IRX_OFFLINE_ONLY',cacheReads:0};
  const ctx=vm.createContext({});
  for(const n of ['baseline/test/pinned/BIntegrationSandbox.core.gs','src/G2B1Adapter.IRX_R02_ISOLATED.gs'])
    vm.runInContext(fs.readFileSync(path.join(root,n),'utf8'),ctx,{filename:n});
  let count=0;
  const http={readPage(u,opts){
    if(!opts||opts.followRedirects!==false||opts.htmlOnly!==true||opts.maxBytes!==500000)throw Error('CACHE_POLICY_REFUSED');
    count++;return r.readPage(u);
  },getAttemptCount:()=>count};
  const result=ctx.daG2B1Step_(Object.assign({},deps,{provider:r.provider,irxFence:r,http}),policy);
  return Object.assign(result,{cacheReads:count,networkRequests:0,scope:'SYNTHETIC_OFFLINE'});
}
module.exports={run};
