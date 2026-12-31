const {setup,test,assert}=require('./ce_adapter.cjs');
const P4=57;
function afterP4(){const x=setup({task:{interruptSeq:P4}});assert.throws(()=>x.run(),/TEST_P4/);x.expire();return x;}
test('T1 committed staging row edited between executions -> blocked, 0 new HTTP',()=>{
 const x=afterP4();const n=x.requests.length;const r=x.sheets.get('OHLC_BATCH_STAGING').data[3];r[8]='RESEARCH_QUEUE';
 assert.throws(()=>x.run({...x.task}),/COMMIT_INTEGRITY/);assert.equal(x.requests.length,n);return 'filter cell change is detected via rowHash';});
test('T2 plan row forged COMMITTED with fake hash -> blocked',()=>{
 const x=afterP4();const n=x.requests.length;const ps=x.sheets.get('OHLC_PLAN');const row=ps.data.find(r=>r[1]===70);row[3]='COMMITTED';row[4]=JSON.stringify({seq:70,symbol:JSON.parse(row[2]).symbol,targetSession:'2026-11-27',rowHash:'a'.repeat(64)});
 assert.throws(()=>x.run({...x.task}),/COMMIT_INTEGRITY|PLAN_INTEGRITY|STAGING_ROW_MISSING/);assert.equal(x.requests.length,n);});
test('T3 control rolled back used.ohlc=0 -> blocked',()=>{
 const x=afterP4();const n=x.requests.length;const c=x.control();c.used.ohlc=0;x.props.set('OHLC_V32_ACTIVE',JSON.stringify(c));
 assert.throws(()=>x.run({...x.task}),/LEDGER_BELOW_COMMITS/);assert.equal(x.requests.length,n);});
test('T4 final control size and per-row plan cell size',()=>{
 const x=afterP4();x.run({...x.task});const raw=x.props.get('OHLC_V32_ACTIVE');const ps=x.sheets.get('OHLC_PLAN').data;const mx=Math.max(...ps.slice(1).map(r=>r[2].length+r[4].length));
 assert(raw.length<8000);return 'control bytes='+raw.length+' (limit 8000 guard / 9216 Property); max plan item+commit chars='+mx;});
test('T5 staging quotes cell size for a 31-candle row (real shape)',()=>{
 const q=Array.from({length:31},(_,i)=>({id:'SSI-V3:2026-10-'+String(i+1).padStart(2,'0')+':AAA:1D',day:'2026-10-'+String(i+1).padStart(2,'0'),open:10000,high:11000,low:9000,close:10000,volume:60000,turnover:600000000,url:'https://developers.ssi.com.vn/docs/api-reference/data-ohlc',status:'PENDING'}));
 return 'quotes_json chars='+JSON.stringify(q).length+' (guard 50000)';});
