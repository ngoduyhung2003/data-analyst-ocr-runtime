// Reviewer counterexamples for OhlcBatchSandbox adapter draft + Core V3.2. All Google services and SSI mocked.
const fs=require('fs'),vm=require('vm'),crypto=require('crypto'),assert=require('assert/strict');
const ADAPTER=process.env.ADAPTER||'OhlcBatchSandbox.adapter.draft.gs', CORE=process.env.CORE||'OhlcRecoveryCore.v32.gs';
const core=fs.readFileSync(__dirname+'/'+CORE,'utf8'), adapter=fs.readFileSync(__dirname+'/'+ADAPTER,'utf8');
const sha=s=>crypto.createHash('sha256').update(s).digest('hex');
function setup(o={}){
 const copy=x=>JSON.parse(JSON.stringify(x));
 const cols=['symbol','board','attempt_day','saved_at','status','quotes_json','target','mode','filter','median20'];
 const stocks=Array.from({length:192},(_,i)=>({symbol:String.fromCharCode(65+Math.floor(i/26))+String.fromCharCode(65+i%26)+'A',board:['HOSE','HNX','UPCOM'][i%3]}));
 const base=stocks.slice(0,48).map((s,i)=>{const n=i<5?0:i<11?23:22;const q=Array.from({length:n},(_,j)=>{const day=new Date(Date.UTC(2026,10,26-n+1+j)).toISOString().slice(0,10);return {id:'SSI-V3:'+day+':'+s.symbol+':1D',day,open:10000,high:11000,low:9000,close:10000,volume:60000,turnover:600000000,status:'PENDING',url:'https://developers.ssi.com.vn/docs/api-reference/data-ohlc'};});return [s.symbol,s.board,'D:2026-11-26','2026-11-26T12:00:00.000Z',n?'FRESH':'MISSING',JSON.stringify(q),'D:2026-11-26','BACKFILL','INSUFFICIENT_DATA',i<26?60000:''];});
 const ops={stageGet:0,planGet:0,stageSet:0,planSet:0,flush:0,propGet:0,propSet:0,http:0,byKind:{auth:0,directory:0,ohlc:0}};
 class Sheet{constructor(name,data){this.name=name;this.data=copy(data);this.max=1000;}
  getDataRange(){return {getValues:()=>{ops[this.name==='OHLC_PLAN'?'planGet':'stageGet']++;return copy(this.data)}}}
  getLastRow(){return this.data.length}getMaxRows(){return this.max}insertRowsAfter(_,n){this.max+=n}
  getRange(row,col,n,m){return {setValues:(a)=>{ops[this.name==='OHLC_PLAN'?'planSet':'stageSet']++;
     for(let i=0;i<n;i++){while(this.data.length<row+i)this.data.push([]);const dest=this.data[row+i-1];for(let j=0;j<m;j++)dest[col+j-1]=a[i][j];}
     if(o.afterSet)o.afterSet(this.name,row,n,this);},
   getValues:()=>{ops[this.name==='OHLC_PLAN'?'planGet':'stageGet']++;return Array.from({length:n},(_,i)=>Array.from({length:m},(_,j)=>this.data[row+i-1]?.[col+j-1]??''))}}}}
 const sheets=new Map([['OHLC_BATCH_STAGING',new Sheet('OHLC_BATCH_STAGING',[cols,...base])]]);
 const legacy={done:true,plan:stocks.slice(0,24),newPlan:stocks.slice(24,48),historyCandles:499,readback:{uniqueCandles:952}};
 const props=new Map([['OHLC_BATCH_2026-11-26',JSON.stringify(legacy)],['SSI_API_KEY','fixture'],['SSI_API_SECRET','fixture']]);
 let held=false,cached=null;const requests=[],logs=[];
 const control=()=>JSON.parse(props.get('OHLC_V32_ACTIVE')||'null');
 const defaultOhlc=(u,symbol,page)=>({code:200,data:[{symbol,market:stocks.find(x=>x.symbol===symbol).board,tradingDate:'2026/11/27',open:10000,high:11000,low:9000,close:10000,volume:60000,value:600000000}]});
 const context=vm.createContext({...(o.Date?{Date:o.Date}:{}),console,Logger:{log:s=>logs.push(s)},
  SpreadsheetApp:{getActiveSpreadsheet:()=>({getId:()=>'1awaIB8ksA-qCaTaMO3zOoFFoSlmSLnl23peRPLsdZ24',getSheetByName:n=>sheets.get(n)||null,insertSheet:n=>{const sh=new Sheet(n,[]);sheets.set(n,sh);return sh;}}),flush:()=>{ops.flush++;}},
  LockService:{getScriptLock:()=>({waitLock:()=>{assert(!held);held=true},hasLock:()=>held,releaseLock:()=>{held=false}})},
  PropertiesService:{getScriptProperties:()=>({getProperty:k=>{ops.propGet++;return props.get(k)??null},setProperty:(k,v)=>{ops.propSet++;props.set(k,v)}})},
  CacheService:{getScriptCache:()=>({get:()=>cached,put:(_,t)=>{cached=t;}})},
  Utilities:{DigestAlgorithm:{SHA_256:'sha'},Charset:{UTF_8:'utf8'},computeDigest:(_,x)=>Array.from(Buffer.from(sha(x),'hex')),newBlob:x=>({getBytes:()=>Buffer.from(x)})},
  UrlFetchApp:{fetch:(url,opts)=>{assert(held);const u=new URL(url);const kind=u.pathname.endsWith('/token')?'auth':u.pathname.endsWith('/securitiesByBoard')?'directory':'ohlc';
    const s=control();assert(s.used[kind]>ops.byKind[kind],'reserve before HTTP');ops.byKind[kind]++;ops.http++;requests.push({kind,url});
    const symbol=u.searchParams.get('symbol'),page=Number(u.searchParams.get('pageIndex'));
    const ov=o.fetch&&o.fetch({url,kind,symbol,page,board:u.searchParams.get('board'),n:ops.byKind[kind],requests});
    if(ov&&ov.throw)throw Error(ov.throw);
    let data,http=200,headers={'x-ratelimit-remaining':'19'};
    if(ov){data=ov.data;http=ov.http??200;if(ov.headers)headers=ov.headers;}
    else if(kind==='auth')data={accessToken:'fixture'};
    else if(kind==='directory')data={data:stocks.filter(x=>x.board===u.searchParams.get('board'))};
    else data=defaultOhlc(url,symbol,page);
    return {getResponseCode:()=>http,getAllHeaders:()=>headers,getContentText:()=>JSON.stringify(data)};}}});
 vm.runInContext(core+'\n'+adapter,context);
 const task={taskId:'OHLC_TEST',targetSession:'2026-11-27',previousSession:'2026-11-26',eodConfirmed:true,maxSymbols:192,expectedSymbols:48,expectedCandles:952,limits:{executions:2,auth:2,ohlc:200,directory:3},interruptSeq:null,...(o.task||{})};
 const run=(t=task)=>vm.runInContext('oaRunSandboxTask_('+JSON.stringify(t)+')',context);
 return {run,task,sheets,props,requests,control,logs,ops,stocks,base,expire:()=>{cached=null},reset:()=>{for(const k of Object.keys(ops))if(typeof ops[k]==='number')ops[k]=0;}};
}
const res=[];function test(n,f){try{const r=f();res.push(['PASS',n,r]);console.log('PASS '+n+(r?'  -> '+r:''))}catch(e){res.push(['FAIL',n]);console.log('FAIL '+n+'  -> '+String(e.message).split('\n')[0]);}}
module.exports={setup,test,assert,res};
if(require.main===module){
// ---- CE-P1: multi-page (100 bars page1, 3 bars page2) at a NEW row; commit, next row lazy clear, ledger floor, resume
test('P1 two-page row commits; next row reserves; run completes with exact ledger',()=>{
 const x=setup({fetch:({kind,symbol,page})=>{if(kind==='ohlc'&&symbol==='CAA'){ // seq>=48 NEW
   const days=[];for(let d=0;d<100;d++)days.push(new Date(Date.UTC(2026,9,13+(d%45))).toISOString().slice(0,10).replace(/-/g,'/'));
   const mk=(t)=>({symbol,market:'HOSE',tradingDate:t,open:10000,high:11000,low:9000,close:10000,volume:60000,value:600000000});
   return {data:{code:200,data:page===1?days.map((t,i)=>mk(t.slice(0,8)+String((i%28)+1).padStart(2,'0'))):[mk('2026/11/27')]}};}}});
 const out=x.run();assert.equal(out.processed,192);
 return 'used.ohlc='+out.used.ohlc+' (expect 193)';
});
// ---- CE-P2: kill at page 2 request, then resume
test('P2 kill on page-2 request then resume (attempt 2, page 1)',()=>{
 let killed=false;
 const x=setup({fetch:({kind,symbol,page})=>{if(kind==='ohlc'&&symbol==='CAA'){
   const mk=(t)=>({symbol,market:'HOSE',tradingDate:t,open:10000,high:11000,low:9000,close:10000,volume:60000,value:600000000});
   if(page===2&&!killed){killed=true;return {throw:'KILL_PAGE2'};}
   if(page===1)return {data:{code:200,data:Array.from({length:100},(_,i)=>mk('2026/10/'+String((i%28)+1).padStart(2,'0')))}};
   return {data:{code:200,data:[mk('2026/11/27')]}};}}});
 assert.throws(()=>x.run(),/KILL_PAGE2/);const c=x.control();assert.equal(c.inflight.page,2);
 x.expire();const out=x.run();return 'exec2 ok; used.ohlc='+out.used.ohlc+' exec='+out.used.executions;
});
// ---- CE-B1: directory board returns 500 once
test('B1 directory transient failure on 3rd board is recoverable in execution 2',()=>{
 const x=setup({fetch:({kind,board})=>{if(kind==='directory'&&board==='UPCOM')return {http:500,data:{code:500}};}});
 assert.throws(()=>x.run(),/DIRECTORY_INCOMPLETE|HTTP_OR_QUOTA/);
 const c=x.control();const before={d:c.used.directory,a:c.used.auth,e:c.used.executions,phase:c.phase};
 x.expire();let r;try{x.run();r='resumed';}catch(e){r='BLOCKED:'+e.message}
 assert.equal(r,'resumed',JSON.stringify(before)+' then '+r);
});
// ---- CE-B2: kill during PLAN_WRITING
test('B2 kill while writing OHLC_PLAN is recoverable in execution 2',()=>{
 let armed=true;
 const x=setup({afterSet:(name,row,n)=>{if(name==='OHLC_PLAN'&&n>1&&armed){armed=false;throw Error('KILL_PLAN_WRITE');}}});
 assert.throws(()=>x.run(),/KILL_PLAN_WRITE/);const c=x.control();
 x.expire();let r;try{x.run();r='resumed';}catch(e){r='BLOCKED:'+e.message+' phase='+c.phase+' dirUsed='+c.used.directory}
 assert.equal(r,'resumed',r);
});
// ---- CE-R1: Sheets/Properties op counts for a full 2-execution run (P4 at 57 as in ChatGPT test)
test('R1 operation counts per full run (capacity evidence, not timing)',()=>{
 const x=setup({task:{interruptSeq:57}});assert.throws(()=>x.run(),/TEST_P4/);const a={...x.ops,byKind:{...x.ops.byKind}};
 x.expire();x.run();const t=x.ops;
 return 'exec1 stageGet='+a.stageGet+' planGet='+a.planGet+' stageSet='+a.stageSet+' planSet='+a.planSet+' flush='+a.flush+' propGet='+a.propGet+' propSet='+a.propSet+
  ' | total stageGet='+t.stageGet+' planGet='+t.planGet+' stageSet='+t.stageSet+' planSet='+t.planSet+' flush='+t.flush+' propGet='+t.propGet+' propSet='+t.propSet+' http='+t.http;
});
test('R2 where do staging reads come from in execution 2 (admission + final validation)',()=>{
 const x=setup({task:{interruptSeq:57}});assert.throws(()=>x.run(),/TEST_P4/);x.expire();x.reset();
 // run exec 2 but count reads before first HTTP
 let first=null;const o2=x;const origFetch=null;
 x.run();return 'exec2 stageGet='+x.ops.stageGet+' for 135 rows (reads per row ~ '+(x.ops.stageGet/135).toFixed(2)+')';
});
}
