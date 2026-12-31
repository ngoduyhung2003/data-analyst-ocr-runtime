const S=require('./sim_crash.cjs');
const {makeWorld,createPlan,runExecution,SPEC,LIMITS,task,Crash,clone,hash,c,candle,days,row,TARGET,PREV,finalSnapshot}=S;
const out=[];const rec=(id,res)=>{out.push(id+': '+res);};
const attempt=fn=>{try{return {ok:true,v:fn()};}catch(e){return {ok:false,e:e.message,t:e.constructor.name};}};
const rsOf=w=>sym=>{const r=w.staging[sym];return r?clone(r):null;};

// ---------- D1: double crash classification (limit executions=2)
{
  const ref=makeWorld(SPEC);createPlan(ref,SPEC,LIMITS);runExecution(ref,SPEC,task);const N=ref.writes;
  const modes=['before','after','httpbefore','httpafter'];
  let total=0,recovered=0,stuckAllCommitted=0,stuckPartial=0;
  for(let k1=0;k1<=N;k1++)for(const m1 of modes){
    // find exec2 length by dry run
    const probe=makeWorld(SPEC);createPlan(probe,SPEC,LIMITS);probe.crashAt=k1;probe.crashMode=m1;
    try{runExecution(probe,SPEC,task);}catch(e){if(!(e instanceof Crash))continue;}
    if(probe.control.status==='COMPLETE')continue;
    for(let k2=0;k2<=N;k2++)for(const m2 of modes){
      const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);w.crashAt=k1;w.crashMode=m1;
      try{runExecution(w,SPEC,task);}catch(e){if(!(e instanceof Crash))throw e;}
      w.writes=0;w.crashAt=k2;w.crashMode=m2;
      try{runExecution(w,SPEC,task);}catch(e){if(!(e instanceof Crash))throw e;}
      if(w.control.status==='COMPLETE')continue; // exec2 finished before crash point
      total++;
      w.crashAt=-1;
      const third=attempt(()=>runExecution(w,SPEC,task));
      if(third.ok)recovered++;
      else{const all=w.plan.every(r=>r.status==='COMMITTED');if(all)stuckAllCommitted++;else stuckPartial++;}
    }
  }
  rec('D1 double-crash',`cases=${total} thirdExecutionRejected=${total-recovered} (allRowsCommittedButNotCOMPLETE=${stuckAllCommitted}, partial=${stuckPartial}) thirdAllowed=${recovered}`);
}

// ---------- D2: safe pause then single crash in exec2
{
  const pr=makeWorld(SPEC);createPlan(pr,SPEC,LIMITS);
  runExecution(pr,SPEC,task,{pauseAfter:2});
  rec('D2 pause state',`status=${pr.control.status} inflight=${JSON.stringify(pr.control.inflight)} used=${JSON.stringify(pr.control.used)}`);
  const w1=makeWorld(SPEC);createPlan(w1,SPEC,LIMITS);runExecution(w1,SPEC,task,{pauseAfter:2});
  const r=attempt(()=>runExecution(w1,SPEC,task));
  rec('D2 resume clean',`ok=${r.ok} final=${r.ok?r.v:r.e} snapEqualsRef=${finalSnapshot(w1)===S.refSnap} ohlc=${w1.control.used.ohlc} http=${w1.http}`);
}

// ---------- CE1: ledger can be lowered/reset without detection
{
  const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);
  w.crashAt=12;w.crashMode='before';
  try{runExecution(w,SPEC,task);}catch(e){}
  w.crashAt=-1;
  const committed=w.plan.filter(r=>r.status==='COMMITTED').length;
  const ctl=clone(w.control);ctl.used.ohlc=0; // stale/overwritten control copy
  const r=attempt(()=>c.oaAdmit_(ctl,clone(w.plan),task,hash,true,rsOf(w)));
  rec('CE1 ledger reset',`committedRows=${committed} realHttp=${w.http} control.used.ohlc forced to 0 -> admit ok=${r.ok}${r.ok?' action='+r.v.action:' err='+r.e}`);
}

// ---------- CE2: reserve trusts unverified in-memory rows when inflight===null
{
  const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);
  const ad=c.oaAdmit_(clone(w.control),clone(w.plan),task,hash,true,rsOf(w));
  const rows=clone(w.plan);rows[0]={...rows[0],status:'COMMITTED'};rows[1]={...rows[1],status:'COMMITTED'}; // forged, no commit evidence
  const r=attempt(()=>c.oaReserve_(ad.control,'ohlc',{seq:2,symbol:rows[2].item.symbol},rows,hash,rsOf(w)));
  rec('CE2 forged COMMITTED prefix',`reserve(seq=2) ok=${r.ok}${r.ok?'':' err='+r.e} (rows 0,1 marked COMMITTED with no commit evidence)`);
}

// ---------- CE3: unbounded retries of one row
{
  const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);
  const ad=c.oaAdmit_(clone(w.control),clone(w.plan),task,hash,true,rsOf(w));
  let ctl=ad.control,n=0;
  try{for(;;){ctl=c.oaReserve_(ctl,'ohlc',{seq:0,symbol:w.plan[0].item.symbol},clone(w.plan),hash,rsOf(w));n++;}}catch(e){var err=e.message;}
  rec('CE3 same-row retries',`reserves on one row before stop=${n}/${LIMITS.ohlc} stop=${err}`);
}

// ---------- CE4: long catch-up window
{
  const it=c.oaMakeItem_({symbol:'ZZZ',board:'HNX'},[candle('ZZZ','2025-01-02')],TARGET,PREV,'INHERITED',0,hash);
  const span=(Date.parse(it.to)-Date.parse(it.from))/86400000;
  rec('CE4 catch-up window',`mode=${it.mode} from=${it.from} to=${it.to} spanDays=${span} tradingDays~${Math.round(span*5/7)} (no cap, 1 request budgeted)`);
}

// ---------- CE5: baseline hash covers whole quote objects (status/url mutation blocks task)
{
  const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);
  const r=clone(w.staging.AAA);const q=JSON.parse(r[5]);q[0].status='DONE';r[5]=JSON.stringify(q);w.staging.AAA=r;
  const a=attempt(()=>c.oaAdmit_(clone(w.control),clone(w.plan),task,hash,true,rsOf(w)));
  rec('CE5 non-price field mutated in baseline candle',`admit ok=${a.ok}${a.ok?'':' err='+a.e}`);
}

// ---------- CE6: committed-row hash covers volatile columns
{
  const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);
  w.crashAt=20;w.crashMode='before';try{runExecution(w,SPEC,task);}catch(e){}
  w.crashAt=-1;
  const sym=w.plan.find(r=>r.status==='COMMITTED').item.symbol;
  const r=clone(w.staging[sym]);r[9]=12345; // e.g. median20 recomputed by another flow
  w.staging[sym]=r;
  const a=attempt(()=>c.oaAdmit_(clone(w.control),clone(w.plan),task,hash,true,rsOf(w)));
  rec('CE6 median20 (col 9) written after commit',`committed symbol=${sym} admit ok=${a.ok}${a.ok?'':' err='+a.e}`);
  const w2=makeWorld(SPEC);createPlan(w2,SPEC,LIMITS);w2.crashAt=20;w2.crashMode='before';try{runExecution(w2,SPEC,task);}catch(e){}
  const sym2=w2.plan.find(r=>r.status==='COMMITTED').item.symbol;
  const r2=clone(w2.staging[sym2]);r2[3]='2026-11-27T00:00:00Z'; // ISO without ms
  w2.staging[sym2]=r2;
  const b=attempt(()=>c.oaAdmit_(clone(w2.control),clone(w2.plan),task,hash,true,rsOf(w2)));
  rec('CE6b saved_at ISO without ms on committed row',`admit ok=${b.ok}${b.ok?'':' err='+b.e}`);
}

// ---------- CE7: all rows committed, crash before COMPLETE in last allowed execution
{
  const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);
  runExecution(w,SPEC,task,{pauseAfter:1});
  // exec2 completes all rows but dies before COMPLETE write
  w.writes=0;w.crashAt=S.totalWrites-1;w.crashMode='before';
  // find the last durable write index in exec2 by running a clone
  const probe=makeWorld(SPEC);createPlan(probe,SPEC,LIMITS);runExecution(probe,SPEC,task,{pauseAfter:1});probe.writes=0;runExecution(probe,SPEC,task);
  const last=probe.writes-1;
  w.crashAt=last;w.crashMode='before';
  try{runExecution(w,SPEC,task);}catch(e){}
  w.crashAt=-1;
  const a=attempt(()=>runExecution(w,SPEC,task));
  rec('CE7 finalize-only stuck',`rows committed=${w.plan.filter(r=>r.status==='COMMITTED').length}/${w.plan.length} status=${w.control.status} used.executions=${w.control.used.executions} third admit ok=${a.ok}${a.ok?'':' err='+a.e}`);
}

// ---------- CE8: malformed input errors
{
  const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);
  const ad=c.oaAdmit_(clone(w.control),clone(w.plan),task,hash,true,rsOf(w));
  const rows=clone(w.plan);rows[3]=null;
  const a=attempt(()=>c.oaReserve_(ad.control,'ohlc',{seq:0,symbol:rows[0].item.symbol},rows,hash,rsOf(w)));
  const b=attempt(()=>c.oaInherit_({done:true,plan:[null],newPlan:[]},[]));
  rec('CE8 malformed',`reserve with null row: ok=${a.ok} type=${a.t} msg=${a.e}; inherit null: type=${b.t} msg=${b.e}`);
}

// ---------- CE9: forged plan consistent with its own hash
{
  const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);
  const rows=clone(w.plan);rows[0].item.from='2024-01-01';
  const ctl=clone(w.control);ctl.planHash=c.oaPlanHash_(rows,hash);
  const a=attempt(()=>c.oaAdmit_(ctl,rows,task,hash,true,rsOf(w)));
  rec('CE9 item.from inconsistent with baseline (hash re-derived)',`admit ok=${a.ok}${a.ok?' from='+rows[0].item.from+' lastCandle='+rows[0].item.lastCandleDate:' err='+a.e}`);
}

// ---------- CE10: PAUSED_SAFE with unresolved inflight on a pending row
{
  const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);
  const ad=c.oaAdmit_(clone(w.control),clone(w.plan),task,hash,true,rsOf(w));
  let ctl=c.oaReserve_(ad.control,'ohlc',{seq:0,symbol:w.plan[0].item.symbol},clone(w.plan),hash,rsOf(w));
  ctl={...ctl,status:'PAUSED_SAFE'};
  const a=attempt(()=>c.oaAdmit_(ctl,clone(w.plan),task,hash,true,rsOf(w)));
  rec('CE10 PAUSED_SAFE with request possibly in flight',`admit ok=${a.ok} action=${a.ok?a.v.action:a.e} (labelled CLEAN though a request may have been sent)`);
}

// ---------- CE11: counter-ledger invariant would hold on every legit state in the sim
{
  let viol=0,checked=0;
  const ref=makeWorld(SPEC);createPlan(ref,SPEC,LIMITS);
  const N=(()=>{const p=makeWorld(SPEC);createPlan(p,SPEC,LIMITS);runExecution(p,SPEC,task);return p.writes;})();
  for(let k=0;k<=N;k++)for(const m of ['before','after','httpbefore','httpafter']){
    const w=makeWorld(SPEC);createPlan(w,SPEC,LIMITS);w.crashAt=k;w.crashMode=m;
    try{runExecution(w,SPEC,task);}catch(e){}
    const committed=w.plan.filter(r=>r.status==='COMMITTED').length;
    const inf=w.control.inflight;
    const pend=inf!==null&&w.plan[inf.seq].status!=='COMMITTED'?1:0;
    checked++;if(w.control.used.ohlc<committed+pend)viol++;
  }
  rec('CE11 invariant used.ohlc >= committedRows + (pending inflight?1:0)',`checked ${checked} post-crash states, violations=${viol}`);
}
console.log(out.join('\n'));
