const fs=require('fs'),vm=require('vm'),crypto=require('crypto'),assert=require('assert/strict');
const core=fs.readFileSync(__dirname+'/OhlcRecoveryCore.v32.gs','utf8');
const adapter=fs.readFileSync(__dirname+'/OhlcBatchSandbox.adapter.v32b.gs','utf8');
const digest=s=>crypto.createHash('sha256').update(s).digest('hex');
function setup(){
 const copy=x=>JSON.parse(JSON.stringify(x));
 const cols=['symbol','board','attempt_day','saved_at','status','quotes_json','target','mode','filter','median20'];
 const stocks=Array.from({length:192},(_,i)=>({symbol:String.fromCharCode(65+Math.floor(i/26))+String.fromCharCode(65+i%26)+'A',board:['HOSE','HNX','UPCOM'][i%3]}));
 const base=stocks.slice(0,48).map((s,i)=>{const n=i<5?0:i<11?23:22;const q=Array.from({length:n},(_,j)=>{const day=new Date(Date.UTC(2026,10,26-n+1+j)).toISOString().slice(0,10);return {id:'SSI-V3:'+day+':'+s.symbol+':1D',day,open:10000,high:11000,low:9000,close:10000,volume:60000,turnover:600000000,status:'PENDING',url:'https://developers.ssi.com.vn/docs/api-reference/data-ohlc'};});return [s.symbol,s.board,'D:2026-11-26','2026-11-26T12:00:00.000Z',n?'FRESH':'MISSING',JSON.stringify(q),'D:2026-11-26','BACKFILL','INSUFFICIENT_DATA',i<26?60000:''];});
 assert.equal(base.reduce((n,r)=>n+JSON.parse(r[5]).length,0),952);
 class Sheet{constructor(data){this.data=copy(data);this.max=1000;}getDataRange(){return {getValues:()=>copy(this.data)}}getLastRow(){return this.data.length}getMaxRows(){return this.max}insertRowsAfter(_,n){this.max+=n}getRange(row,col,n,m){return {setValues:(a)=>{for(let i=0;i<n;i++){while(this.data.length<row+i)this.data.push([]);const dest=this.data[row+i-1];for(let j=0;j<m;j++)dest[col+j-1]=a[i][j];}},getValues:()=>Array.from({length:n},(_,i)=>Array.from({length:m},(_,j)=>this.data[row+i-1]?.[col+j-1]??''))}}}
 const sheets=new Map([['OHLC_BATCH_STAGING',new Sheet([cols,...base])]]);
 const legacy={done:true,plan:stocks.slice(0,24),newPlan:stocks.slice(24,48),historyCandles:499,readback:{uniqueCandles:952}};
 const props=new Map([['OHLC_BATCH_2026-11-26',JSON.stringify(legacy)],['SSI_API_KEY','fixture'],['SSI_API_SECRET','fixture']]);
 let held=false, cached=null, requests=[], logs=[];
 const control=()=>JSON.parse(props.get('OHLC_V32_ACTIVE')||'null');
 const context=vm.createContext({console,Logger:{log:s=>logs.push(s)},SpreadsheetApp:{getActiveSpreadsheet:()=>({getId:()=> '1awaIB8ksA-qCaTaMO3zOoFFoSlmSLnl23peRPLsdZ24',getSheetByName:n=>sheets.get(n)||null,insertSheet:n=>{const sh=new Sheet([]);sheets.set(n,sh);return sh;}}),flush:()=>{}},LockService:{getScriptLock:()=>({waitLock:()=>{assert(!held);held=true},hasLock:()=>held,releaseLock:()=>{held=false}})},PropertiesService:{getScriptProperties:()=>({getProperty:k=>props.get(k)??null,setProperty:(k,v)=>props.set(k,v)})},CacheService:{getScriptCache:()=>({get:()=>cached,put:(_,t)=>{cached=t;}})},Utilities:{DigestAlgorithm:{SHA_256:'sha'},Charset:{UTF_8:'utf8'},computeDigest:(_,x)=>Array.from(Buffer.from(digest(x),'hex')),newBlob:x=>({getBytes:()=>Buffer.from(x)})},UrlFetchApp:{fetch:(url,opts)=>{assert(held);const u=new URL(url);const kind=u.pathname.endsWith('/token')?'auth':u.pathname.endsWith('/securitiesByBoard')?'directory':'ohlc';const s=control();assert(s.used[kind]>requests.filter(r=>r.kind===kind).length,'reserve before HTTP');requests.push({kind,url});let data;if(kind==='auth')data={accessToken:'fixture'};else if(kind==='directory')data={data:stocks.filter(x=>x.board===u.searchParams.get('board'))};else{const symbol=u.searchParams.get('symbol');data={code:200,data:[{symbol,market:stocks.find(x=>x.symbol===symbol).board,tradingDate:'2026/11/27',open:10000,high:11000,low:9000,close:10000,volume:60000,value:600000000}]};}return {getResponseCode:()=>200,getAllHeaders:()=>({'x-ratelimit-remaining':'19'}),getContentText:()=>JSON.stringify(data)};}}});
 vm.runInContext(core+'\n'+adapter,context);
 const task={taskId:'OHLC_TEST',targetSession:'2026-11-27',previousSession:'2026-11-26',eodConfirmed:true,maxSymbols:192,expectedSymbols:48,expectedCandles:952,limits:{executions:2,auth:2,ohlc:200,directory:3},interruptSeq:57};
 // Inject data through JSON in the VM so objects are native to that realm.
 const run=(t=task)=>vm.runInContext('oaRunSandboxTask_('+JSON.stringify(t)+')',context);
 return {run,task,context,base,sheets,props,requests,control,logs,expire:()=>{cached=null}};
}
// Apps Script stub returns host objects, normalize to VM-native objects for canonical checks.
// All arrays are cross-realm Array.isArray compatible. Quotes/control parsed by VM JSON.
const tests=[];function test(n,f){try{f();tests.push(n);console.log('PASS '+n)}catch(e){console.error('FAIL '+n,e.stack);process.exitCode=1;}}
test('P4 actual adapter path, 192 rows, 952 original candles, budget and second execution',()=>{
 const x=setup();assert.throws(()=>x.run(),/TEST_P4/);assert.equal(x.control().used.ohlc,58);assert.equal(x.control().used.directory,3);assert.equal(x.control().used.executions,1);
 x.expire();const out=x.run();assert.equal(out.processed,192);assert.equal(out.historyPreserved,952);assert.equal(out.uniqueCandles,1144);assert.equal(out.duplicateKeys,0);assert.equal(out.used.ohlc,193);assert.equal(out.used.auth,2);assert.equal(out.used.directory,3);assert.equal(out.used.executions,2);assert.equal(x.control().status,'COMPLETE');
 const rows=x.sheets.get('OHLC_BATCH_STAGING').data.slice(1);assert.equal(rows.length,192);for(const b of x.base){const r=rows.find(r=>r[0]===b[0]);const map=new Map(JSON.parse(r[5]).map(q=>[q.day,q]));for(const q of JSON.parse(b[5]))assert.deepEqual(map.get(q.day),q);}
 assert.throws(()=>x.run(),/CHECKPOINT_STATE/);assert.equal(x.requests.length,198);
});
test('EOD flag absent: no network',()=>{const x=setup();assert.throws(()=>x.run({...x.task,eodConfirmed:false}),/TASK_CONFIG/);assert.equal(x.requests.length,0)});
test('legacy baseline discrepancy: no network',()=>{const x=setup();const p=JSON.parse(x.props.get('OHLC_BATCH_2026-11-26'));p.readback.uniqueCandles=951;x.props.set('OHLC_BATCH_2026-11-26',JSON.stringify(p));assert.throws(()=>x.run(),/LEGACY_BASELINE_COUNT/);assert.equal(x.requests.length,0)});
test('legacy entry points disabled: no network',()=>{const x=setup();assert.throws(()=>vm.runInContext('checkEod26Sandbox()',x.context),/LEGACY_NETWORK_ENTRY_DISABLED/);assert.throws(()=>vm.runInContext('nghiemThuOhlcBatch()',x.context),/EXPLICIT_TASK_REQUIRED/);assert.equal(x.requests.length,0)});
test('modified task cannot resume',()=>{const x=setup();assert.throws(()=>x.run(),/TEST_P4/);const n=x.requests.length;assert.throws(()=>x.run({...x.task,interruptSeq:null}),/ACTIVE_TASK_OR_PLAN_NOT_RECOVERABLE/);assert.equal(x.requests.length,n)});
test('baseline tamper blocks resume before network',()=>{const x=setup();assert.throws(()=>x.run(),/TEST_P4/);const n=x.requests.length;const r=x.sheets.get('OHLC_BATCH_STAGING').data[10];const q=JSON.parse(r[5]);q[0].status='VERIFIED';r[5]=JSON.stringify(q);assert.throws(()=>x.run(),/BASELINE_MISMATCH/);assert.equal(x.requests.length,n)});
console.log('PASS count '+tests.length+'/6; synthetic fixture, no real SSI/Sheets');
