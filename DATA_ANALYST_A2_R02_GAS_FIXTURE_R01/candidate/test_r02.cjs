const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const [main,scan]=process.argv.slice(2);
if(!main||!scan) throw Error('usage: node test_r02.cjs Ma.gs SangLocThiTruong.gs');
const ctx=vm.createContext({
 Logger:{log(){}},
 Utilities:{getUuid:()=> 'fixture-run',DigestAlgorithm:{SHA_256:'SHA_256'},Charset:{UTF_8:'UTF_8'},
   computeDigest:(algo,text,charset)=>[...crypto.createHash('sha256').update(text,'utf8').digest()].map(x=>x>127?x-256:x)},
 SpreadsheetApp:{flush(){}}
});
vm.runInContext(fs.readFileSync(main,'utf8')+'\n'+fs.readFileSync(scan,'utf8'),ctx);
vm.runInContext(`
const FIX_DAY='2026-12-24';
let fixture;
function makeProps(){
 const values=new Map(), writes=[];
 return {values,writes,getProperty:k=>values.has(k)?values.get(k):null,
  setProperty(k,v){if(typeof v!=='string'||v.length>9000)throw Error('FIXTURE_PROPERTY_LIMIT');values.set(k,v);writes.push(k);},
  setProperties(obj){for(const [k,v] of Object.entries(obj))this.setProperty(k,v);}};
}
function makeSheet(columns){
 const rows=[columns.slice()];
 return {rows,getLastRow:()=>rows.length,getMaxRows:()=>5000,insertRowsAfter(){},
   appendRow:r=>rows.push(r.slice()),
   getRange(i,j,n=1,m=1){return {
      getValues:()=>Array.from({length:n},(_,a)=>Array.from({length:m},(_,b)=>rows[i+a-1]?.[j+b-1]??'')),
      getDisplayValues:()=>Array.from({length:n},(_,a)=>Array.from({length:m},(_,b)=>String(rows[i+a-1]?.[j+b-1]??''))),
      setValues(input){for(let a=0;a<n;a++){if(!rows[i+a-1])rows[i+a-1]=[];for(let b=0;b<m;b++)rows[i+a-1][j+b-1]=input[a][b];}}
   };}};
}
function makeDir(n=2269){
 const inventory=new Map();
 for(let i=0;i<n;i++){
   const symbol='X'+i.toString(36).toUpperCase().padStart(3,'0');
   inventory.set(symbol,{symbol,board:DA5.boards[i%3],equityEligible:false});
 }
 // Replace 8 non-equity fixtures with equity-eligible three-character symbols.
 for(let i=0;i<Math.min(8,n);i++){
  inventory.delete('X'+i.toString(36).toUpperCase().padStart(3,'0'));
  const symbol='Z'+i.toString(36).toUpperCase().padStart(2,'0');
  inventory.set(symbol,{symbol,board:DA5.boards[i%3],equityEligible:true});
 }
 return {inventory,coverage:DA5.boards.map(board=>({board,status:'RECEIVED',count:[...inventory.values()].filter(x=>x.board===board).length}))};
}
function setup(opts={}){
 const props=makeProps(), cache=makeSheet(DA5_PRICE_COLUMNS), scanSheet=makeSheet(DA5.columns);
 fixture={props,cache,scanSheet,dir:makeDir(),dirCalls:0,authCalls:0,ohlcCalls:0,createFlags:[],opts};
 globalThis.PropertiesService={getScriptProperties:()=>props};
 daNow_=()=>FIX_DAY+' 19:15:00';
 da5Watchlist_=()=>[];
 da5MarketRows_=()=>new Map();
 da5WatchSnapshot_=()=>[];
 da5Finance_=()=>new Map();
 da5EvidenceTtm_=()=>new Map();
 daIndexReadForDay_=()=>[{indexCode:'VNINDEX',verification:'PENDING',sourceUrl:'https://example.invalid'}];
 da5GeminiQuota_=()=>null;
 da5GeminiReview_=()=>{throw Error('UNEXPECTED_AI_CALL');};
 da5Directory_=()=>{fixture.dirCalls++;return fixture.dir;};
 ssiGetToken_=()=>{fixture.authCalls++;return 'fixture';};
 da5DataSheet_=(name,columns,create)=>{fixture.createFlags.push(create);return cache;};
 ssiDateWindow_=()=>({cutoffDate:FIX_DAY});
 ssiRows_=(candles,symbol)=>candles.map(x=>{let cells=[];cells[0]=symbol+x.day;cells[1]=x.day;cells[8]=10000;cells[9]=100000;cells[12]='SSI';cells[13]='https://example.invalid';cells[16]='PENDING';return {cells};});
 ssiGetOhlc_=(symbol,token,window,allow,observe)=>{
   fixture.ohlcCalls++;observe('REQUEST_ATTEMPTED',1,null);
   const code=fixture.opts.failAt===fixture.ohlcCalls?503:200;
   observe('HTTP_RESPONSE',1,code);
   allow({getAllHeaders:()=>({'X-RateLimit-Remaining':'100','x-ratelimit-limit':'120','X-RATELIMIT-RESET':fixture.opts.badReset?'bad\\nreset':'1798111200'}),getResponseCode:()=>code});
   if(code!==200)throw Error('fixture 503');
   return {candles:fixture.opts.emptyAt===fixture.ohlcCalls?[]:[{symbol,day:fixture.opts.staleAt===fixture.ohlcCalls?'2026-12-23':FIX_DAY}]};
 };
 return fixture;
}
function summary(){const s=daScanState_(fixture.props,FIX_DAY);return {state:s,dirCalls:fixture.dirCalls,authCalls:fixture.authCalls,ohlcCalls:fixture.ohlcCalls,createFlags:fixture.createFlags,scanRows:fixture.scanSheet.rows,cacheRows:fixture.cache.rows};}
function runFirst(opts){setup(opts);const out=da5Snapshot_(FIX_DAY);da5StoreScan_(fixture.scanSheet,FIX_DAY,out);return {out,...summary()};}
function runResume(){const out=da5Snapshot_(FIX_DAY,true);da5StoreScan_(fixture.scanSheet,FIX_DAY,out);return {out,...summary()};}
`,ctx);
const ev=s=>vm.runInContext(s,ctx);
if(process.argv[4]==='--baseline'){
 const first=ev('runFirst({failAt:2})');const resumed=ev('runResume()');const post=ev('da5Snapshot_(FIX_DAY)');
 const rows=resumed.scanRows.filter(x=>x[3]==='OHLC_RUN');
 assert.equal(first.out.covered,2269);assert.equal(resumed.state.used,8);assert.equal(resumed.state.finished.length,7);
 assert.equal(post.covered,0);assert.equal(rows.length,0);
 console.log(JSON.stringify({scope:'SYNTHETIC_R01_BASELINE',initialDirectory:first.out.covered,
  directoryAfterResume:post.covered,ohlcRequests:resumed.state.used,finished:resumed.state.finished.length,appendOnlyRunReceipts:rows.length}));
 process.exit(0);
}
let passed=0;
function test(name,fn){fn();console.log('PASS '+name);passed++;}
test('2269-symbol directory lossless and chunked',()=>{
 const r=ev(`setup();da5PersistDirectoryR02_(fixture.props,FIX_DAY,fixture.dir);
  (()=>{const x=da5LoadDirectoryR02_(fixture.props,FIX_DAY);return {count:x.inventory.size,match:JSON.stringify([...x.inventory])===JSON.stringify([...fixture.dir.inventory]),
   coverage:JSON.stringify(x.coverage)===JSON.stringify(fixture.dir.coverage),chunks:[...fixture.props.values].filter(([k])=>/^DA5_SCAN_DIRECTORY_R02_\\d+$/.test(k)).map(([k,v])=>v.length)}})()`);
 assert.equal(r.count,2269);assert.equal(r.match,true);assert.equal(r.coverage,true);assert.ok(r.chunks.length>1);assert.ok(r.chunks.every(n=>n<=6000));
 console.log('MEASURE directory_records='+r.count+' chunks='+r.chunks.length+' bytes='+r.chunks.reduce((a,b)=>a+b,0));
});
test('directory ambiguity and partial source coverage preserved',()=>{
 const r=ev(`setup();fixture.dir.inventory.set('DUP',{symbol:'DUP',board:'AMBIGUOUS'});fixture.dir.coverage[2].status='SKIPPED_QUOTA';
 da5PersistDirectoryR02_(fixture.props,FIX_DAY,fixture.dir);const z=da5LoadDirectoryR02_(fixture.props,FIX_DAY);[z.inventory.get('DUP'),z.coverage[2]]`);
 assert.equal(r[0].board,'AMBIGUOUS');assert.equal(r[0].equityEligible,false);assert.equal(r[1].status,'SKIPPED_QUOTA');
});
test('prior-day directory never reused',()=>assert.equal(ev(`da5LoadDirectoryR02_(fixture.props,'2026-12-25')`),null));
test('tampered chunk blocked',()=>assert.throws(()=>ev(`fixture.props.values.set(DA5_DIR_R02.prefix+'0','tampered');da5LoadDirectoryR02_(fixture.props,FIX_DAY)`),/CHUNK|HASH/));
test('missing chunk blocked',()=>assert.throws(()=>ev(`setup();da5PersistDirectoryR02_(fixture.props,FIX_DAY,fixture.dir);fixture.props.values.delete(DA5_DIR_R02.prefix+'1');da5LoadDirectoryR02_(fixture.props,FIX_DAY)`),/CHUNK/));
test('over-limit directory rejected before writes',()=>{assert.throws(()=>ev(`setup();fixture.dir=makeDir(10000);da5PersistDirectoryR02_(fixture.props,FIX_DAY,fixture.dir)`),/BOUND/);assert.equal(ev('fixture.props.writes.length'),0);});
test('interrupted/unpublished directory blocks further collection',()=>{
 const r=ev(`setup();fixture.props.setProperty('DA5_SCAN_CHECKPOINT',JSON.stringify({day:FIX_DAY,runs:1,used:0,done:false,finished:[],saved:[],directoryAttempted:true,directorySnapshotVersion:1}));da5Snapshot_(FIX_DAY);summary()`);
 assert.equal(r.dirCalls,0);assert.equal(r.authCalls,0);assert.equal(r.ohlcCalls,0);
});
test('two real collector invocations, full directory retained and 8 request cap',()=>{
 const a=ev('runFirst({failAt:2})');assert.equal(a.out.covered,2269);assert.equal(a.state.used,2);assert.equal(a.state.finished.length,1);
 const b=ev('runResume()');assert.equal(b.dirCalls,1);assert.equal(b.ohlcCalls,8);assert.equal(b.state.runs,2);assert.equal(b.state.used,8);assert.equal(b.state.finished.length,7);
 const row=b.scanRows.filter(x=>x[3]==='OHLC_RUN');assert.equal(row.length,2);
 const receipt=JSON.parse(row[1][8]);assert.equal(receipt.fresh,7);assert.equal(receipt.planned,8);assert.equal(receipt.requestAttempts,8);
 assert.equal(ev('da5LoadDirectoryR02_(fixture.props,FIX_DAY).inventory.size'),2269);
 console.log('MEASURE first_requests='+a.state.used+' resumed_total_requests='+b.state.used+' completed_symbols='+receipt.finished+' fresh='+receipt.fresh);
});
test('no third collection: read-only cache & full directory even if initial report missing',()=>{
 const prior=ev('summary()');const z=ev('da5Snapshot_(FIX_DAY)');const b=ev('summary()');
 assert.equal(z.covered,2269);assert.equal(b.ohlcCalls,prior.ohlcCalls);assert.equal(b.authCalls,prior.authCalls);assert.equal(b.createFlags.at(-1),false);
});
test('append-only run evidence does not overwrite SUMMARY or duplicate on replay',()=>{
 const r=ev(`(()=>{const before=JSON.stringify(fixture.scanSheet.rows);
 const s=daScanState_(fixture.props,FIX_DAY);const snap={scanOnly:true,coverage:[],watch:[],indices:[],candidates:[],collection:{trace:{run:s.run,saved:s.saved},sessionReceipts:Object.values(s.ohlcReceipts)}};
 fixture.scanSheet.rows=fixture.scanSheet.rows;da5StoreScan_(fixture.scanSheet,FIX_DAY,snap);return before===JSON.stringify(fixture.scanSheet.rows)})()`);
 assert.equal(r,true);
 assert.equal(ev("fixture.scanSheet.rows.filter(x=>x[3]==='SUMMARY').length"),1);
});
test('existing receipt tamper not silently accepted',()=>assert.throws(()=>ev(`(()=>{const state=daScanState_(fixture.props,FIX_DAY);fixture.scanSheet.rows.find(x=>x[3]==='OHLC_RUN')[8]='{}';
 da5StoreScan_(fixture.scanSheet,FIX_DAY,{scanOnly:true,coverage:[],watch:[],indices:[],candidates:[],collection:{trace:{run:state.run,saved:[]},sessionReceipts:Object.values(state.ohlcReceipts)}})})()`),/READBACK_MISMATCH/));
test('stale and no-data separated from fresh',()=>{
 const r=ev('runFirst({staleAt:1,emptyAt:2})');const x=r.state.ohlcReceipts['1'];
 assert.equal(x.fresh,6);assert.equal(x.stale,1);assert.equal(x.missing,1);assert.equal(x.finished,8);assert.equal(x.dailyQuotaStatus,'DAILY_QUOTA_UNVERIFIED');
});
test('legacy in-flight plan retains unknown denominator label and does not acquire directory again',()=>{
 const r=ev(`setup();fixture.props.setProperty('DA5_SCAN_CHECKPOINT',JSON.stringify({day:FIX_DAY,runs:1,used:7,done:false,finished:[],saved:[],directoryAttempted:true,plan:[{symbol:'Z00',board:'HOSE'}]}));const result=da5Snapshot_(FIX_DAY);({result,...summary()})`);
 assert.equal(r.dirCalls,0);assert.equal(r.ohlcCalls,1);
 assert.ok(r.result.coverage.every(x=>x.status==='LEGACY_PLAN_ONLY'));
});
test('plan identity mismatch blocks without OHLC request',()=>{
 const r=ev(`setup();da5PersistDirectoryR02_(fixture.props,FIX_DAY,fixture.dir);
 fixture.props.setProperty('DA5_SCAN_CHECKPOINT',JSON.stringify({day:FIX_DAY,runs:1,used:1,done:false,finished:[],saved:[],directoryAttempted:true,directorySnapshotVersion:1,plan:[{symbol:'Z00',board:'HNX'}]}));da5Snapshot_(FIX_DAY);summary()`);
 assert.equal(r.ohlcCalls,0);
});
test('same-day persisted empty result recovered before retry, not counted FRESH',()=>{
 const r=ev(`setup();da5PersistDirectoryR02_(fixture.props,FIX_DAY,fixture.dir);
 fixture.cache.appendRow(['Z00','HOSE',FIX_DAY,'','NO_DATA','[]']);
 fixture.props.setProperty('DA5_SCAN_CHECKPOINT',JSON.stringify({day:FIX_DAY,runs:1,used:1,done:false,finished:[],saved:[],directoryAttempted:true,directorySnapshotVersion:1,plan:[{symbol:'Z00',board:'HOSE'}]}));runResume()`);
 assert.equal(r.ohlcCalls,0);assert.equal(r.state.ohlcReceipts['2'].missing,1);assert.equal(r.state.ohlcReceipts['2'].fresh,0);
});
test('cache exchange conflict stops before request',()=>{
 const r=ev(`setup();da5PersistDirectoryR02_(fixture.props,FIX_DAY,fixture.dir);
 fixture.cache.appendRow(['Z00','HNX',FIX_DAY,'','NO_DATA','[]']);
 fixture.props.setProperty('DA5_SCAN_CHECKPOINT',JSON.stringify({day:FIX_DAY,runs:1,used:1,done:false,finished:[],saved:[],directoryAttempted:true,directorySnapshotVersion:1,plan:[{symbol:'Z00',board:'HOSE'}]}));runResume()`);
 assert.equal(r.ohlcCalls,0);assert.equal(r.state.ohlcReceipts['2'].invocation.stopReason,'CACHE_EXCHANGE_CONFLICT');
});
test('cycle limit and reset receipt retained without daily quota inference',()=>{
 const r=ev('runFirst({})');const x=r.state.ohlcReceipts['1'];const first=x.invocation.rateLimitObservations[0];
 assert.equal(first.quotaLimit,120);assert.equal(first.quotaRemaining,100);assert.equal(first.quotaResetRaw,'1798111200');
 assert.equal(x.dailyQuotaStatus,'DAILY_QUOTA_UNVERIFIED');assert.equal(r.ohlcCalls,8);
});
test('invalid reset field discarded, no automatic retry',()=>{
 const r=ev('runFirst({badReset:true})');assert.equal(r.state.ohlcReceipts['1'].invocation.rateLimitObservations[0].quotaResetRaw,null);assert.equal(r.ohlcCalls,8);
});
test('checkpoint fits within property value bound after eight calls with reset metadata',()=>{
 const r=ev('runFirst({})');const n=ev("fixture.props.getProperty('DA5_SCAN_CHECKPOINT').length");
 assert.ok(n<=6000);console.log('MEASURE state_checkpoint_bytes='+n);
});
console.log('TOTAL '+passed+'/'+passed);
