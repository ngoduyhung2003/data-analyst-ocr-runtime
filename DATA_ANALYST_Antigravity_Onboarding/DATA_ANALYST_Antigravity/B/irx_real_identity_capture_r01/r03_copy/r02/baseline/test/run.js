const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const ctx=vm.createContext({});
for(const p of ['test/pinned/BIntegrationSandbox.core.gs','test/pinned/G2B1Adapter.gs','test/pinned/IRRegistryProvider.gs','src/IRSourceRouting.gs'])vm.runInContext(fs.readFileSync(p,'utf8'),ctx);
const plan=ctx.daIRXPlan_, resolve=ctx.daIRXResolveIsolated_;
const base={mode:'ISOLATED',schema:'IR_ROUTE_R01',version:'synthetic-v1',observedAt:10,expiresAt:100,issuers:[
{symbol:'AAA',exchange:'HOSE',issuerId:'SYN-1',name:'Synthetic A',identityRef:'fixture-a',identityState:'CONFIRMED',irState:'LINK_OBSERVED',irUrl:'https://issuer-a.example/ir',irRef:'fixture-ir-a'},
{symbol:'BBB',exchange:'HNX',issuerId:'SYN-2',name:'Synthetic B',identityRef:'fixture-b',identityState:'CONFIRMED',irState:'NOT_LISTED_IN_CAPTURE'},
{symbol:'CCC',exchange:'UPCOM',issuerId:'SYN-3',name:'Synthetic C',identityRef:'fixture-c',identityState:'CONFIRMED',irState:'UNKNOWN'}]};
let n=0;const test=(name,f)=>{try{f();console.log('PASS '+name);n++}catch(e){console.log('FAIL '+name+' '+e.stack);process.exitCode=1}};
const job=(symbol,exchange)=>({symbol,exchange});const A=job('AAA','HOSE'),B=job('BBB','HNX'),C=job('CCC','UPCOM');
const p=(j,s=base,t=20)=>plan(s,j,t);const mutate=(f)=>{let s=structuredClone(base);f(s);return s};
test('HOSE observed IR plus official portal',()=>{let x=p(A);assert.equal(x.status,'PLAN_ONLY');assert.equal(x.routes.length,2);assert.equal(x.routes[1].action,'MANUAL_ROUTE_DISCOVERY_REQUIRED')});
test('HNX no IR link in capture fallback',()=>{let x=p(B);assert.equal(x.routes.length,1);assert.equal(x.routes[0].kind,'HNX_AUTHORITY_PROFILE')});
test('UPCOM unknown IR still planned',()=>{assert.equal(p(C).routes[0].kind,'HNX_AUTHORITY_PROFILE')});
test('unknown ticker not NOT_FOUND',()=>assert.equal(p(job('DDD','HNX')).reason,'NO_DIRECTORY_COVERAGE'));
test('wrong board blocked',()=>assert.equal(p(job('AAA','HNX')).reason,'IDENTITY_UNRESOLVED'));
test('ambiguous symbol blocked',()=>assert.equal(p(A,mutate(s=>s.issuers.push({...s.issuers[0],exchange:'HNX'}))).reason,'IDENTITY_AMBIGUOUS'));
test('duplicate stable identity blocked',()=>assert.equal(p(A,mutate(s=>s.issuers[1].issuerId='SYN-1')).reason,'IDENTITY_UNRESOLVED'));
test('unknown identity blocked',()=>assert.equal(p(A,mutate(s=>s.issuers[0].identityState='UNKNOWN')).reason,'IDENTITY_UNRESOLVED'));
test('no identity reference blocked',()=>assert.equal(p(A,mutate(s=>s.issuers[0].identityRef='')).reason,'DIRECTORY_INVALID'));
test('expired snapshot blocked',()=>assert.equal(p(A,base,100).status,'UNAVAILABLE'));
test('future snapshot blocked',()=>assert.equal(p(A,base,9).status,'UNAVAILABLE'));
test('live mode blocked',()=>assert.equal(p(A,{...base,mode:'PRODUCTION'}).status,'UNAVAILABLE'));
test('invalid schema blocked',()=>assert.equal(p(A,{...base,schema:'OTHER'}).status,'UNAVAILABLE'));
for(const url of ['http://issuer.example/ir','https://issuer.example@evil.example/ir','https://issuer.example/ir#fragment','https://127.0.0.1/ir','https://issuer.example/%2e%2e/ir','https://issuer.example/a/../ir','https://issuer.example:443/ir','https://issuer.example/ir\\a'])
 test('invalid url '+url,()=>assert.equal(p(A,mutate(s=>s.issuers[0].irUrl=url)).reason,'IR_LINK_INVALID'));
test('missing link reference blocked',()=>assert.equal(p(A,mutate(s=>s.issuers[0].irRef='')).reason,'IR_LINK_INVALID'));
test('HOSE cannot call legacy',()=>assert.equal(resolve(base,A,20,{resolve(){throw Error('not called')}}).reason,'HOSE_CAPTURE_GATE_PENDING'));
test('legacy missing fails closed',()=>assert.equal(resolve(base,B,20,null).reason,'LEGACY_PROVIDER_MISSING'));
const legacy={readiness:()=>({ready:true,version:'v1',coverage:{type:'SYMBOL_SET',symbols:['BBB']}}),resolve:()=>({type:'FOUND',source:{symbol:'BBB',url:'https://www.hnx.vn/vi-vn/m-tim-kiem-BBB.html',domain:'www.hnx.vn',status:'VERIFIED',provenance:{registryVersion:'v1',ref:'synthetic'}}})};
test('actual adapter helpers accept valid legacy shape but extension refuses promotion',()=>{let x=resolve(base,B,20,legacy);assert.equal(x.type,'UNAVAILABLE');assert.equal(x.reason,'ISOLATED_ONLY');assert.equal(x.diagnostic.legacyOutcome,'FOUND')});
test('legacy symbol mismatch refused',()=>assert.equal(resolve(base,B,20,{...legacy,resolve:()=>({type:'FOUND',source:{symbol:'CCC'}})}).reason,'LEGACY_SOURCE_NOT_FOUND_OR_UNAVAILABLE'));
test('legacy NOT_FOUND not promoted',()=>assert.equal(resolve(base,B,20,{...legacy,resolve:()=>({type:'NOT_FOUND',authoritative:true,registryVersion:'v1',policy:'fixture'})}).type,'UNAVAILABLE'));
test('legacy unlisted symbol blocked',()=>assert.equal(resolve(base,C,20,legacy).reason,'LEGACY_NO_COVERAGE'));
test('legacy throws blocked',()=>assert.equal(resolve(base,B,20,{...legacy,resolve:()=>{throw Error('fixture')}}).reason,'LEGACY_PROVIDER_ERROR'));
test('malformed job blocked',()=>assert.equal(p(null).status,'UNAVAILABLE'));
test('no source route yields VERIFIED',()=>{for(const j of [A,B,C]) assert.ok(!JSON.stringify(p(j)).includes('VERIFIED'))});
console.log('TOTAL_PASS='+n); 
