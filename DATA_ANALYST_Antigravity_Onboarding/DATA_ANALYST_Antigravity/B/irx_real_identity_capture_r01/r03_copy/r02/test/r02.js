'use strict';
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),a=require('node:assert/strict');
const {build,canonical,sha,MAX_AGE,legacy}=require('../src/registry');
const {run}=require('../src/run_isolated');
const {makeEnv,mockRow}=require('./legacy_fakes/fakes');
const tests=[], t=Date.UTC(2026,0,2,12,15);
function test(name,fn){try{const detail=fn();tests.push({name,status:'PASS',detail});console.log('PASS',name,detail||'');}catch(e){tests.push({name,status:'FAIL',error:String(e.stack)});console.error('FAIL',name,e.stack);}}
const baseI={symbol:'XQZ',exchange:'HNX',issuerId:'SYN-01',name:'Synthetic issuer'};
function fixture(fn){
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'irx-fixture-'));
 const clock={t}; const config={mode:'SYNTHETIC_OFFLINE',dir,pins:[],refs:[],now:()=>clock.t,ttlMs:10000};
 function add(i=baseI,editD=()=>{},editS=()=>{}){
   const url='https://'+i.symbol.toLowerCase()+'.example.invalid/ir';
   const html='<a href="/reports/bctc-q3.pdf">Báo cáo tài chính hợp nhất</a>';
   const d={schema:'IRX_SYNTH_DIRECTORY_R02',identity:{...i},observedAt:t-1000,origin:'FIXTURE_DIRECTORY'};
   const s={schema:'IRX_SYNTH_SOURCE_R02',identity:{...i},observedAt:t-500,origin:'FIXTURE_SOURCE',url,finalUrl:url,status:200,contentType:'text/html; charset=utf-8',redirect:false,irState:'LINK_OBSERVED',irUrl:url,irRef:sha(Buffer.from(html)),html};
   editD(d);editS(s);
   function save(x,role){const b=canonical(x),digest=sha(b);fs.writeFileSync(path.join(dir,digest+'.json'),b);config.pins.push({digest,role});return digest;}
   const ref={directoryRef:save(d,'DIRECTORY'),sourceRef:save(s,'SOURCE')};config.refs.push(ref);return ref;
 }
 try{return fn({config,clock,add});}finally{fs.rmSync(dir,{recursive:true,force:true});}
}
const rejected=(r,reason)=>{a.equal(r.ok,false);if(reason)a.equal(r.reason,reason);a.equal(r.provider.readiness().ready,false);a.equal(r.provider.resolve('XQZ').type,'UNAVAILABLE');return r.reason;};
const bind=(r)=>({...r.records[0].identity,registryVersion:r.version,proofRef:r.records[0].ref});
function envFor(r,changes={},otherRows=[]){
 const b=bind(r), row=mockRow('XQZ',{exchange:'HNX',details:{board:'HNX',irx:b},...changes});
 return makeEnv({rows:[row,...otherRows],start:t});
}
function noClaim(f,env){const before=env.snapshotAll();const out=run(f.config,env.deps,env.policy);a.equal(out.cacheReads,0);a.equal(env.book.allWrites().length,0);a.equal(env.snapshotAll(),before);return JSON.stringify({code:out.code,refusals:out.refusals});}
test('G01 fake unpinned refs',()=>fixture(f=>{f.add();f.config.refs[0].sourceRef='0'.repeat(64);return rejected(build(f.config),'EVIDENCE_NOT_PINNED');}));
test('G01 tampered raw',()=>fixture(f=>{const r=f.add();fs.appendFileSync(path.join(f.config.dir,r.sourceRef+'.json'),' ');return rejected(build(f.config),'RAW_HASH_MISMATCH');}));
test('G01 missing file',()=>fixture(f=>{const r=f.add();fs.unlinkSync(path.join(f.config.dir,r.sourceRef+'.json'));return rejected(build(f.config));}));
test('G02 content address changes on real bytes',()=>fixture(f=>{f.add();const a1=build(f.config);a.ok(a1.ok);f.config.refs=[];f.config.pins=[];f.add(baseI,()=>{},s=>{s.html+='<!-- new -->';s.irRef=sha(s.html)});const b=build(f.config);a.ok(b.ok);a.notEqual(a1.version,b.version);return 'distinct versions';}));
test('G03 future source',()=>fixture(f=>{f.add(baseI,()=>{},s=>s.observedAt=t+1);return rejected(build(f.config),'EVIDENCE_TIME_INVALID');}));
test('G03 expired oldest capture',()=>fixture(f=>{f.add(baseI,d=>d.observedAt=t-10000);return rejected(build(f.config),'EVIDENCE_EXPIRED');}));
test('G03 arbitrary TTL',()=>fixture(f=>{f.add();f.config.ttlMs=MAX_AGE+1;return rejected(build(f.config),'CONFIG_REFUSED');}));
test('G03 expiry boundary after readiness',()=>fixture(f=>{f.add();const r=build(f.config);a.equal(r.provider.readiness().ready,true);f.clock.t=t+9000;a.equal(r.provider.readiness().ready,false);a.equal(r.provider.resolve('XQZ').type,'UNAVAILABLE');}));
test('G04 record proof and timestamps retained',()=>fixture(f=>{const ref=f.add();const r=build(f.config);a.ok(r.ok);const x=r.records[0];a.deepEqual(x.identity,baseI);a.equal(x.directoryRef,ref.directoryRef);a.equal(x.sourceRef,ref.sourceRef);a.equal(x.observedAt,t-1000);a.equal(x.lastVerifiedAt,t-500);a.equal(x.expiresAt,t+9000);}));
test('G05 contradictory unknown link',()=>fixture(f=>{f.add(baseI,()=>{},s=>s.irState='UNKNOWN');return rejected(build(f.config),'IR_SCHEMA_CONFLICT');}));
test('G05 no link in capture not authoritative absence',()=>fixture(f=>{f.add(baseI,()=>{},s=>{s.irState='NOT_LISTED_IN_CAPTURE';s.irUrl=null;s.irRef=null});const r=build(f.config);a.ok(r.ok);a.equal(r.records[0].irState,'NOT_LISTED_IN_CAPTURE');a.equal(r.provider.resolve('NOO').type,'UNAVAILABLE');return 'synthetic fallback capture only';}));
test('G06 unrelated duplicate symbol',()=>fixture(f=>{f.add();f.add({...baseI,symbol:'ABC',issuerId:'SYN-02'});f.add({...baseI,symbol:'ABC',issuerId:'SYN-03'},d=>d.observedAt--);return rejected(build(f.config),'DIRECTORY_GLOBAL_DUPLICATE');}));
test('G06 reused legal ID',()=>fixture(f=>{f.add();f.add({...baseI,symbol:'ABC'});return rejected(build(f.config),'DIRECTORY_GLOBAL_DUPLICATE');}));
test('G07 overlong URL',()=>fixture(f=>{f.add(baseI,()=>{},s=>{s.finalUrl=s.irUrl=s.url='https://x.invalid/'+'a'.repeat(1501)});return rejected(build(f.config),'CAPTURE_UNSUPPORTED');}));
test('G08 UPCOM route disabled',()=>fixture(f=>{f.add({...baseI,exchange:'UPCOM'});const r=build(f.config);a.ok(r.ok);a.equal(r.provider.readiness().ready,false);a.equal(r.quarantine[0].reason,'MARKET_GATE_PENDING');}));
test('HOSE route disabled',()=>fixture(f=>{f.add({...baseI,exchange:'HOSE'});const r=build(f.config);a.ok(r.ok);a.equal(r.provider.readiness().ready,false);}));
test('G09 G12 cross exchange actual adapter no claim',()=>fixture(f=>{f.add();const r=build(f.config),b=bind(r);return noClaim(f,envFor(r,{exchange:'UPCOM',details:{board:'UPCOM',irx:{...b,exchange:'UPCOM'}}}));}));
test('G10 wrong issuerId before claim',()=>fixture(f=>{f.add();const r=build(f.config);return noClaim(f,envFor(r,{details:{board:'HNX',irx:{...bind(r),issuerId:'BAD'}}}));}));
test('G10 wrong legal name before claim',()=>fixture(f=>{f.add();const r=build(f.config);return noClaim(f,envFor(r,{details:{board:'HNX',irx:{...bind(r),name:'Different'}}}));}));
test('G10 contradictory proof identities',()=>fixture(f=>{f.add(baseI,()=>{},s=>s.identity.name='Other');return rejected(build(f.config),'IDENTITY_PROOF_MISMATCH');}));
test('G11 stale registry version before claim',()=>fixture(f=>{f.add();const r=build(f.config);return noClaim(f,envFor(r,{details:{board:'HNX',irx:{...bind(r),registryVersion:'OLD'}}}));}));
test('G11 forged proofRef before claim',()=>fixture(f=>{f.add();const r=build(f.config);return noClaim(f,envFor(r,{details:{board:'HNX',irx:{...bind(r),proofRef:'IRX2:fake'}}}));}));
test('G12 missing binding before claim',()=>fixture(f=>{f.add();const r=build(f.config);return noClaim(f,envFor(r,{details:{board:'HNX'}}));}));
test('G12 duplicate scan IDs no claim',()=>fixture(f=>{f.add();const r=build(f.config);return noClaim(f,envFor(r,{},[mockRow('XQZ',{exchange:'HNX',details:{board:'HNX',irx:bind(r)}})]));}));
test('actual adapter provider contract and pending discovery',()=>fixture(f=>{f.add();const r=build(f.config);const ready=legacy.daG2B1Readiness_(r.provider);a.equal(ready.ready,true);a.equal(legacy.daG2B1ValidateOutcome_(r.provider.resolve('XQZ'),{symbol:'XQZ'},ready).type,'FOUND');const e=envFor(r);const out=run(f.config,e.deps,e.policy);a.equal(out.code,'FINISHED',JSON.stringify(out));a.equal(out.status,'NEEDS_REVIEW');a.equal(out.cacheReads,1);a.equal(out.networkRequests,0);a.equal(e.evidenceObjects().length,1);a.equal(e.evidenceObjects()[0].verification_status,'PENDING');a.equal(e.receipts().length,1);a.equal(JSON.parse(e.receipts()[0].details).provenance.registry,r.version);a.equal(e.details(2).irx.proofRef,r.records[0].ref);a.equal(e.lock.held,false);a.equal(e.http.calls.length,0);return JSON.stringify(out);}));
test('redirect refused',()=>fixture(f=>{f.add(baseI,()=>{},s=>s.redirect=true);return rejected(build(f.config),'CAPTURE_UNSUPPORTED');}));
test('final URL mismatch refused',()=>fixture(f=>{f.add(baseI,()=>{},s=>s.finalUrl='https://other.invalid/ir');return rejected(build(f.config),'CAPTURE_UNSUPPORTED');}));
test('503 refused not NOT_FOUND',()=>fixture(f=>{f.add(baseI,()=>{},s=>s.status=503);return rejected(build(f.config),'CAPTURE_UNSUPPORTED');}));
test('real external URL refused',()=>fixture(f=>{f.add(baseI,()=>{},s=>s.url=s.finalUrl=s.irUrl='https://example.com/ir');return rejected(build(f.config),'CAPTURE_UNSUPPORTED');}));
test('unbounded html refused',()=>fixture(f=>{f.add(baseI,()=>{},s=>{s.html='x'.repeat(500001);s.irRef=sha(s.html)});return rejected(build(f.config));}));
test('HTML without qualifying link refused',()=>fixture(f=>{f.add(baseI,()=>{},s=>{s.html='<p>no documents</p>';s.irRef=sha(s.html)});return rejected(build(f.config),'B4_COMPATIBILITY_UNPROVEN');}));
test('cache denies unknown URL',()=>fixture(f=>{f.add();const r=build(f.config);a.throws(()=>r.readPage('https://other.invalid/ir'),/CACHE_MISS/);}));
test('tamper after construction disables readiness',()=>fixture(f=>{const x=f.add();const r=build(f.config);fs.appendFileSync(path.join(f.config.dir,x.directoryRef+'.json'),' ');a.equal(r.provider.readiness().ready,false);}));
test('immutable public copy cannot change resolve',()=>fixture(f=>{f.add();const r=build(f.config);r.records[0].identity.symbol='EVL';a.equal(r.provider.resolve('EVL').type,'UNAVAILABLE');a.equal(r.provider.resolve('XQZ').type,'FOUND');}));
test('production forbidden no writes',()=>fixture(f=>{f.add();const r=build(f.config),e=envFor(r);e.policy.mode='PRODUCTION';return noClaim(f,e);}));
test('historical mode cannot build active provider',()=>fixture(f=>{f.add();f.config.mode='HISTORICAL';return rejected(build(f.config),'CONFIG_REFUSED');}));
test('preexisting journal remains untouched',()=>fixture(f=>{f.add();const r=build(f.config);return noClaim(f,envFor(r,{status:'COMMIT_PENDING'}));}));
test('market coverage unknown symbol',()=>fixture(f=>{f.add();const r=build(f.config);a.equal(r.provider.resolve('VHE').type,'UNAVAILABLE');}));
test('cache evidence expires immediately after claim',()=>fixture(f=>{f.add();const r=build(f.config),e=envFor(r);const orig=e.deps.uuid;e.deps.uuid=()=>{const id=orig();f.clock.t=t+9000;return id;};const out=run(f.config,e.deps,e.policy);a.equal(out.cacheReads,0);a.equal(e.book.allWrites().length,0);a.equal(e.scanStatus(2),'QUEUED');return out.code;}));
test('wrong board introduced after claim prevents evidence',()=>fixture(f=>{f.add();const r=build(f.config),e=envFor(r);const fl=e.deps.flush;e.deps.flush=()=>{fl();if(e.scanStatus(2)==='PROCESSING')e.scan.setRaw(2,6,'UPCOM');};const out=run(f.config,e.deps,e.policy);a.equal(out.cacheReads,0);a.equal(e.evidenceObjects().length,0);a.equal(e.receipts().length,0);return out.code;}));
test('source URL cannot be shared across issuers',()=>fixture(f=>{f.add();f.add({...baseI,symbol:'ABC',issuerId:'SYN-02'},()=>{},s=>s.url=s.finalUrl=s.irUrl='https://xqz.example.invalid/ir');return rejected(build(f.config),'SOURCE_URL_AMBIGUOUS');}));
test('wrong proof role',()=>fixture(f=>{f.add();f.config.pins[0].role='SOURCE';return rejected(build(f.config),'EVIDENCE_NOT_PINNED');}));
test('physical symlink refused',()=>fixture(f=>{const x=f.add(),p=path.join(f.config.dir,x.sourceRef+'.json');fs.renameSync(p,p+'.target');fs.symlinkSync(p+'.target',p);return rejected(build(f.config),'EVIDENCE_FILE_INVALID');}));
test('duplicate JSON key canonical refusal',()=>fixture(f=>{const x=f.add(),p=path.join(f.config.dir,x.sourceRef+'.json');const raw=fs.readFileSync(p,'utf8').replace('{','{"status":200,');const dig=sha(raw);fs.writeFileSync(path.join(f.config.dir,dig+'.json'),raw);f.config.refs[0].sourceRef=dig;f.config.pins[1].digest=dig;return rejected(build(f.config),'NON_CANONICAL_EVIDENCE');}));
test('external document link refused even on synthetic page',()=>fixture(f=>{f.add(baseI,()=>{},s=>{s.html='<a href="https://example.com/bctc.pdf">BCTC hợp nhất</a>';s.irRef=sha(s.html)});return rejected(build(f.config),'SYNTHETIC_DOCUMENT_URL_REQUIRED');}));
test('readiness never fabricates authority from historical registry',()=>{const x=JSON.parse(fs.readFileSync(path.join(__dirname,'../results/historical_registry.json'),'utf8'));a.equal(x.providerReady,false);a.equal(x.records.length,3);a.ok(x.records.every(r=>r.state==='QUARANTINE'&&r.issuerId===null));});
test('journal-time registry expiry stops financial evidence writes',()=>fixture(f=>{f.add();const r=build(f.config),e=envFor(r);const fl=e.deps.flush;e.deps.flush=()=>{fl();if(e.scanStatus(2)==='COMMIT_PENDING')f.clock.t=t+9000;};const out=run(f.config,e.deps,e.policy);a.equal(e.scanStatus(2),'COMMIT_PENDING');a.equal(e.evidenceObjects().length,0);a.equal(e.receipts().length,0);a.equal(out.code,'COMMIT_INTERRUPTED');return out.code;}));
test('runtime budget refuses before claim',()=>fixture(f=>{f.add();const r=build(f.config),e=envFor(r);let n=0;e.deps.now=()=>n++===0?t:t+e.policy.runtimeBudgetMs;return noClaim(f,e);}));
const pass=tests.filter(x=>x.status==='PASS').length;console.log(JSON.stringify({total:tests.length,pass,fail:tests.length-pass,tests},null,2));if(pass!==tests.length)process.exitCode=1;
