const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const [main,scan]=process.argv.slice(2); if(!main||!scan) throw Error('usage: node test.cjs main.gs patched.gs');
const ctx=vm.createContext({Logger:{log(){}},Utilities:{getUuid:()=> 'fixture-run'},SpreadsheetApp:{flush(){} }});
vm.runInContext(fs.readFileSync(main,'utf8')+'\n'+fs.readFileSync(scan,'utf8'),ctx);
let n=0;function test(name,fn){fn();console.log('PASS '+name);n++;}
test('existing rotation selftest',()=>vm.runInContext('kiemTraV51MoPhong()',ctx));
test('existing checkpoint selftest',()=>vm.runInContext('kiemTraTrangThaiPhien()',ctx));
vm.runInContext(`
function fixture(opts){
 const day='2026-12-24', inventory=new Map([['AAA',{board:'HOSE',equityEligible:true}],['BBB',{board:'HNX',equityEligible:true}]]);
 const state={day,used:opts.used||0,finished:[],saved:[],runs:1,done:false};
 let rows=[], requests=0;
 daScanPersist_=()=>{}; daNow_=()=>day+' 19:15:00'; ssiDateWindow_=()=>({});
 ssiRows_=(candles,symbol)=>candles.map(x=>{let cells=[];cells[0]=symbol+x.day;cells[1]=x.day;cells[8]=10000;cells[9]=100000;cells[12]='SSI';cells[13]='https://example.invalid';cells[16]='PENDING';return {cells};});
 ssiGetOhlc_=(symbol,token,window,allow,observe)=>{
 requests++;observe('REQUEST_ATTEMPTED',1,null);
 if(opts.transport){observe('HTTP_RESPONSE',1,null);throw Error('transport');}
 const code=opts.code||200;observe('HTTP_RESPONSE',1,code);
 allow({getAllHeaders:()=>opts.headers,getResponseCode:()=>code});
 if(code!==200)throw Error('HTTP');
 return {candles:opts.empty?[]:[{symbol,day:opts.stale?'2026-12-23':day}]};
 };
 const sheet={getLastRow:()=>rows.length+1,appendRow:r=>rows.push(r),getRange:(i)=>({getValues:()=>[opts.badRead?[]:rows[i-2]]})};
 const result=da5CollectCandidates_(inventory,[],new Map(),new Map(),day,'fixture',{entries:new Map(),sheet},state);
 return {result,state,requests,rows};
}`,ctx);
function run(opts){return vm.runInContext('fixture('+JSON.stringify(opts)+')',ctx)}
const good={'X-RateLimit-Remaining':'10'};
test('200 positive header two fresh',()=>{let x=run({headers:good});assert.equal(x.result.freshCount,2);assert.equal(x.requests,2);assert.equal(x.result.stopReason,'NONE');});
test('stale not fresh',()=>{let x=run({headers:good,stale:true});assert.equal(x.result.staleCount,2);assert.equal(x.result.freshCount,0);});
test('empty not zero volume',()=>{let x=run({headers:good,empty:true});assert.equal(x.result.missingCount,2);assert.equal(x.rows[0][5],'[]');});
for(const [name,opts,reason] of [['missing header',{headers:{}},'QUOTA_HEADER_MISSING'],['invalid header',{headers:{'x-ratelimit-remaining':'abc'}},'QUOTA_HEADER_INVALID'],['zero quota',{headers:{'x-ratelimit-remaining':'0'}},'QUOTA_REMAINING_ZERO'],['429',{headers:good,code:429},'HTTP_429'],['503',{headers:good,code:503},'HTTP_503'],['transport',{headers:good,transport:true},'TRANSPORT_OR_PARSER_ERROR'],['budget',{headers:good,used:7},'TASK_BUDGET_EXHAUSTED']])test(name,()=>{let x=run(opts);assert.equal(x.requests,1);assert.equal(x.result.stopReason,reason);assert.equal(x.result.stopped,true);assert.ok(x.state.used<=8);});
test('readback mismatch blocks completion',()=>assert.throws(()=>run({headers:good,badRead:true}),/DA5_OHLC_READBACK_MISMATCH/));
const parser=vm.createContext({Logger:{log(){}},UrlFetchApp:{fetch(){throw Error('fixture not configured')}}});
vm.runInContext(fs.readFileSync(main,'utf8'),parser);
function parseFixture(code,body){parser.fixtureCode=code;parser.fixtureBody=body;return vm.runInContext(`UrlFetchApp.fetch=()=>({getResponseCode:()=>fixtureCode,getContentText:()=>fixtureBody});ssiGetOhlc_('AAA','fixture',{fromText:'2026/12/01',toText:'2026/12/24'},()=>true)`,parser);}
test('unchanged SSI parser valid page',()=>assert.equal(parseFixture(200,JSON.stringify({data:[{tradingDate:'2026-12-24'}]})).candles.length,1));
test('unchanged SSI parser rejects malformed JSON',()=>assert.throws(()=>parseFixture(200,'{'),/JSON/));
test('unchanged SSI parser rejects HTTP 429',()=>assert.throws(()=>parseFixture(429,'{}'),/HTTP 429/));
console.log('TOTAL '+n+'/'+n);
