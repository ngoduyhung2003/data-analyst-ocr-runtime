process.env.ADAPTER='OhlcBatchSandbox.adapter.v32b.gs';
const {setup}=require('./ce_adapter.cjs');
function fakeDate(c){return class D extends Date{static now(){return c.t} constructor(...a){a.length?super(...a):super(c.t)}}}
function trial(perSym,task){
 const clock={t:Date.UTC(2026,10,27,9,0,0)};
 const x=setup({Date:fakeDate(clock),task,fetch:({kind})=>{clock.t+=(kind==='ohlc'?perSym:1000)}});
 const log=[];
 for(let i=0;i<2;i++){try{x.run();log.push('COMPLETE');break}catch(e){log.push(e.message.slice(0,28))}x.expire();clock.t+=60000;}
 const c=x.control();const n=x.sheets.get('OHLC_PLAN').data.slice(1).filter(r=>r[3]==='COMMITTED').length;
 return {perSym,task:JSON.stringify(task).replace(/"(taskId|targetSession|previousSession|eodConfirmed|maxSymbols|expectedSymbols|expectedCandles|limits)"[^,}]*[,}]?/g,'').slice(0,40),log:log.join(' | '),status:c.status,committed:n,P4fired:log.some(l=>/TEST_P4/.test(l))};
}
console.log('model: all-in seconds per symbol charged at OHLC fetch; +1s per auth/directory; no admission-validation overhead');
for(const ps of [1000,1500,2000,2500]){
 for(const t of [{interruptSeq:57},{interruptSeq:null,interruptAfterMs:150000},{interruptSeq:null,interruptAfterMs:120000}]){
  const r=trial(ps,t);console.log(ps,JSON.stringify(t),'=>',r.log,'| status',r.status,'| committed',r.committed,'| P4',r.P4fired);}}
