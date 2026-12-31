// Independent crash-injection simulation. Adapter written by reviewer from the
// contract comments in the V3 core. No Google services, no network.
const fs=require('node:fs'),crypto=require('node:crypto');
eval(fs.readFileSync(__dirname+'/'+(process.env.CORE||'OhlcRecoveryCore.draft.gs'),'utf8')+'\nglobalThis.core={oaCanonical_,oaInherit_,oaMakeItem_,oaCheckBaseline_,oaPlanHash_,oaValidateControl_,oaReserve_,oaValidatePlan_,oaAdmit_,oaCommitEvidence_};');
const c=globalThis.core,hash=x=>crypto.createHash('sha256').update(x).digest('hex');
const clone=x=>x===undefined?undefined:JSON.parse(JSON.stringify(x));
const TARGET='2026-11-27',PREV='2026-11-26';
class Crash extends Error{}

function days(from,to){const out=[];for(let t=Date.parse(from);t<=Date.parse(to);t+=86400000){const d=new Date(t).toISOString().slice(0,10);const w=new Date(t).getUTCDay();if(w!==0&&w!==6)out.push(d);}return out;}
const candle=(sym,day)=>({id:sym+':'+day,day,close:1000+(sym.charCodeAt(0)*7+Date.parse(day)/86400000)%97,volume:100+sym.charCodeAt(1),status:'PENDING'});

function makeWorld(spec){
  // spec: [{symbol,board,lane,history:[days],suspended,noTarget}]
  const staging={};
  for(const s of spec){ if(s.lane==='INHERITED'){ const q=s.history.map(d=>candle(s.symbol,d)); staging[s.symbol]=row(s,PREV,q,q.length?'FRESH':'MISSING'); } }
  return {staging,control:null,plan:null,http:0,writes:0,crashAt:-1,crashMode:'before',log:[]};
}
function row(s,day,quotes,status){return [s.symbol,s.board,'D:'+day,'2026-11-27T00:00:00.000Z',status,JSON.stringify(quotes),'D:'+day,'INCREMENTAL','INSUFFICIENT_DATA',''];}

// durable write boundary: crash before or after the effect
function durable(w,fn){ const k=w.writes++; if(w.crashAt===k&&w.crashMode==='before')throw new Crash('before#'+k); const r=fn(); if(w.crashAt===k&&w.crashMode==='after')throw new Crash('after#'+k); return r; }

function provider(spec,sym,from,to){
  const s=spec.find(x=>x.symbol===sym);
  if(s.empty)return [];
  let ds=days(from,to);
  if(s.noTarget)ds=ds.filter(d=>d!==TARGET);
  if(s.neverTraded)return [];
  return ds.map(d=>candle(sym,d));
}

function readControl(w){return w.control?clone(w.control):null;}
function readPlan(w){return clone(w.plan);}
function readStagingMap(w){return clone(w.staging);}

function createPlan(w,spec,limits){
  const stagingRows=Object.values(w.staging).map(r=>({symbol:r[0],board:r[1]}));
  const prior={done:true,plan:spec.filter(s=>s.lane==='INHERITED').map(s=>({symbol:s.symbol,board:s.board})),newPlan:[]};
  const inh=c.oaInherit_(prior,stagingRows);
  const items=[];let seq=0;
  for(const st of inh){const r=JSON.parse(w.staging[st.symbol][5]);items.push(c.oaMakeItem_(st,r,TARGET,PREV,'INHERITED',seq++,hash));}
  for(const s of spec.filter(x=>x.lane==='NEW'))items.push(c.oaMakeItem_({symbol:s.symbol,board:s.board},[],TARGET,PREV,'NEW',seq++,hash));
  const rows=items.map(item=>({taskId:'T',item,status:'PENDING'}));
  const ctl={schema:2,taskId:'T',targetSession:TARGET,previousSession:PREV,status:'READY',limits,used:{executions:0,auth:0,ohlc:0,directory:0},inflight:null,planCount:rows.length,planHash:c.oaPlanHash_(rows,hash)};
  w.plan=rows;w.control=ctl;
}

function runExecution(w,spec,task,opt={}){
  const rs=sym=>{const r=w.staging[sym];return r?clone(r):null;}; // fresh readback
  let ctl=readControl(w),rows=readPlan(w);
  const adm=c.oaAdmit_(ctl,rows,task,hash,true,rs);
  ctl=adm.control; durable(w,()=>{w.control=clone(ctl);});          // persist admission
  if(adm.next===null){ // finalize, no network
    ctl={...ctl,status:'COMPLETE'}; durable(w,()=>{w.control=clone(ctl);}); return 'COMPLETE';
  }
  for(let i=adm.next;i<rows.length;i++){
    const row0=rows[i];
    const pages=row0.item.symbol==='AAA'?4:row0.item.symbol==='BBB'?2:1;
    const all=provider(spec,row0.item.symbol,row0.item.from,row0.item.to),fetched=[];
    for(let page=1;page<=pages;page++){
      ctl=readControl(w); // fresh durable control before each request
      ctl=c.oaReserve_(ctl,'ohlc',{seq:i,symbol:row0.item.symbol,page},rows,hash,rs);
      durable(w,()=>{w.control=clone(ctl);});
      if(c.oaCanonical_(readControl(w))!==c.oaCanonical_(ctl))throw Error('CONTROL_READBACK');
      if(w.crashAt===w.writes&&w.crashMode==='httpbefore')throw new Crash('httpbefore');
      w.http++;
      fetched.push(...all.slice(Math.floor((page-1)*all.length/pages),Math.floor(page*all.length/pages)));
      if(w.crashAt===w.writes&&w.crashMode==='httpafter')throw new Crash('httpafter');
    }
    // merge into staging in two durable steps (P3 partial write)
    const cur=w.staging[row0.item.symbol]?clone(w.staging[row0.item.symbol]):row({symbol:row0.item.symbol,board:row0.item.board},PREV,[],'MISSING');
    const have=new Map(JSON.parse(cur[5]).map(q=>[q.day,q]));
    for(const q of fetched)if(!have.has(q.day))have.set(q.day,q);
    const quotes=[...have.values()].sort((a,b)=>a.day.localeCompare(b.day));
    const status=quotes.some(q=>q.day===TARGET)?'FRESH':quotes.length?'STALE':'MISSING';
    durable(w,()=>{const r=clone(cur);r[5]=JSON.stringify(quotes);w.staging[row0.item.symbol]=r;});   // step 1: quotes only
    durable(w,()=>{const r=clone(w.staging[row0.item.symbol]);r[2]='D:'+TARGET;r[6]='D:'+TARGET;r[4]=status;w.staging[row0.item.symbol]=r;}); // step 2
    const rb=rs(row0.item.symbol);                                    // durable readback
    const evidence=c.oaCommitEvidence_(ctl,row0,sym=>sym===row0.item.symbol?rb:rs(sym),hash);
    durable(w,()=>{w.plan[i]={...w.plan[i],status:'COMMITTED',commit:evidence};});   // commit row
    rows[i]={...rows[i],status:'COMMITTED',commit:evidence};          // sync memory after durable commit
    if(opt.pauseAfter!==undefined&&i-adm.next+1>=opt.pauseAfter&&i<rows.length-1){ctl={...ctl,status:'PAUSED_SAFE'};durable(w,()=>{w.control=clone(ctl);});return 'PAUSED_SAFE';}
  }
  ctl={...ctl,status:'COMPLETE'}; durable(w,()=>{w.control=clone(ctl);});
  return 'COMPLETE';
}

const SPEC=[
 {symbol:'AAA',board:'HOSE',lane:'INHERITED',history:days('2026-10-26',PREV)},
 {symbol:'BBB',board:'HNX',lane:'INHERITED',history:days('2026-10-20','2026-11-20')}, // catchup
 {symbol:'CCC',board:'UPCOM',lane:'INHERITED',history:[],empty:true},               // MISSING inherited
 {symbol:'DDD',board:'HOSE',lane:'INHERITED',history:days('2026-10-26',PREV),noTarget:true},
 {symbol:'EEE',board:'HOSE',lane:'NEW'},
 {symbol:'FFF',board:'HNX',lane:'NEW',noTarget:true},
];
const LIMITS={executions:2,auth:2,ohlc:200,directory:3};
const task={taskId:'T',targetSession:TARGET,previousSession:PREV,limits:LIMITS};

function finalSnapshot(w){return hash(JSON.stringify(Object.keys(w.staging).sort().map(k=>[k,w.staging[k]])));}

// reference run
const ref=makeWorld(SPEC);createPlan(ref,SPEC,LIMITS);
runExecution(ref,SPEC,task);
const refSnap=finalSnapshot(ref);
const totalWrites=ref.writes;
console.log('reference: writes='+totalWrites+' http='+ref.http+' snap='+refSnap.slice(0,12));

let fails=0,cases=0,maxExtra=0;
const modes=['before','after','httpbefore','httpafter'];
for(let k=0;k<=totalWrites+1;k++){
 for(const mode of modes){
  const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);
  w.crashAt=k;w.crashMode=mode;
  let crashed=false,note='';
  try{runExecution(w,SPEC,task);}catch(e){ if(e instanceof Crash)crashed=true; else {note='EXEC1 NON-CRASH ERROR '+e.message;} }
  w.crashAt=-1;
  let res='';
  if(!note){
    try{ if(w.control.status!=='COMPLETE'){ res=runExecution(w,SPEC,task);} else res='COMPLETE'; }
    catch(e){note='EXEC2 ERROR '+e.message;}
  }
  cases++;
  const okSnap=finalSnapshot(w)===refSnap;
  const committed=w.plan.every(r=>r.status==='COMMITTED');
  const budgetOk=w.control.used.ohlc>=w.http&&w.control.used.ohlc<=LIMITS.ohlc;
  const dup=w.http-ref.http; maxExtra=Math.max(maxExtra,dup);
  if(note||!okSnap||!committed||!budgetOk||w.control.status!=='COMPLETE'||dup>4){fails++;console.log('FAIL k='+k+' '+mode+' crashed='+crashed+' '+note+' snap='+okSnap+' committed='+committed+' ledger='+JSON.stringify(w.control.used)+' http='+w.http+' status='+w.control.status);}
 }
}
console.log('multipage single-crash cases='+cases+' fails='+fails+' maxExtraHTTP='+maxExtra);
if(fails)process.exitCode=1;

module.exports={makeWorld,createPlan,runExecution,SPEC,LIMITS,task,Crash,durable,clone,hash,c,candle,days,row,TARGET,PREV,finalSnapshot,refSnap,totalWrites};
