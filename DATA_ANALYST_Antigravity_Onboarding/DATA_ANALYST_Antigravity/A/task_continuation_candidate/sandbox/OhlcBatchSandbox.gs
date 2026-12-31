/** SANDBOX adapter V3.2c (PA1 + safe-boundary Task Continuation). Replace OhlcBatchSandbox.gs only after independent review.
 * Requires unchanged OhlcRecoveryCore.v32.gs. No trigger or default LIVE entry.
 * task is explicitly authorized configuration; caller must confirm EOD readiness.
 * Separates task, target-session, and execution-day budgets (DAILY_QUOTA_UNVERIFIED) without multi-key atomic setProperties assumptions.
 */
function checkEod26Sandbox(){throw Error('LEGACY_NETWORK_ENTRY_DISABLED');}
function nghiemThuOhlcBatch(){throw Error('EXPLICIT_TASK_REQUIRED');}
function collectOhlcBatch_(targetSession,previousSession){throw Error('LEGACY_NETWORK_ENTRY_DISABLED');}
function oaRunSandboxTask_(task){
 const start=Date.now(), deadline=start+195000;
 const book=SpreadsheetApp.getActiveSpreadsheet();
 if(!book||book.getId()!=='1awaIB8ksA-qCaTaMO3zOoFFoSlmSLnl23peRPLsdZ24')throw Error('SANDBOX_ONLY');
 const lock=LockService.getScriptLock();lock.waitLock(4000);
 try {
 const props=PropertiesService.getScriptProperties(), key='OHLC_V32_ACTIVE';
 const digestCache=new Map();
 const rawDigest=x=>Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,x,Utilities.Charset.UTF_8).map(b=>((b+256)%256).toString(16).padStart(2,'0')).join('');
 const digest=x=>{if(typeof x!=='string')return rawDigest(x);let h=digestCache.get(x);if(h===undefined){if(digestCache.size>=4096)digestCache.clear();h=rawDigest(x);digestCache.set(x,h);}return h;};
 const budgetKeys=['auth','directory','executions','ohlc'];
 const validLimits=b=>Boolean(b)&&Object.getPrototypeOf(b)===Object.prototype&&oaCanonical_(Object.keys(b).sort())===oaCanonical_(budgetKeys)&&budgetKeys.every(k=>oaUInt_(b[k]))&&b.executions>=1;
 const targetSession=task?.targetSession, previousSession=task?.previousSession, cont=task?.continuation;
 const validCont=cont===undefined||(Boolean(cont)&&Object.getPrototypeOf(cont)===Object.prototype&&/^OHLC_[A-Za-z0-9_-]{1,80}$/.test(cont.parentTaskId)&&cont.parentTaskId!==task?.taskId&&/^[a-f0-9]{64}$/.test(cont.parentTaskHash||'')&&/^[a-f0-9]{64}$/.test(cont.parentPlanHash||'')&&oaUInt_(cont.expectedParentCommitted)&&cont.expectedParentCommitted>=1&&oaUInt_(cont.expectedProtectedCandles)&&oaUInt_(cont.expectedBaselineCandles)&&(cont.expectedProtectedSymbols===undefined||(oaUInt_(cont.expectedProtectedSymbols)&&cont.expectedProtectedSymbols>=cont.expectedParentCommitted)));
 const hasScopedLimits=cont!==undefined||task?.sessionLimits!==undefined||task?.executionDayLimits!==undefined;
 if(!task||Object.getPrototypeOf(task)!==Object.prototype||!oaDay_(targetSession)||!oaDay_(previousSession)||previousSession>=targetSession||!/^OHLC_[A-Za-z0-9_-]{1,80}$/.test(task.taskId)||task.eodConfirmed!==true||!oaUInt_(task.maxSymbols)||task.maxSymbols<1||task.maxSymbols>192||!oaUInt_(task.expectedSymbols)||!oaUInt_(task.expectedCandles)||task.expectedSymbols>task.maxSymbols||!validLimits(task.limits)||!validCont||(cont!==undefined&&(task.limits.directory!==0||!validLimits(task.sessionLimits)||!validLimits(task.executionDayLimits)||budgetKeys.some(k=>task.limits[k]>task.sessionLimits[k])))||(cont===undefined&&hasScopedLimits&&(!validLimits(task.sessionLimits)||!validLimits(task.executionDayLimits)||budgetKeys.some(k=>task.limits[k]>task.sessionLimits[k])))||!(task.interruptSeq===null||(oaUInt_(task.interruptSeq)&&task.interruptSeq<task.maxSymbols))||!(task.interruptAfterMs===undefined||(oaUInt_(task.interruptAfterMs)&&task.interruptAfterMs>=1000&&task.interruptAfterMs<=170000)))throw Error('TASK_CONFIG');
 const taskHash=digest(oaCanonical_(task));
 const sessionKey='OHLC_V32_SESSION_'+targetSession;
 const vnDay=()=>{const d=typeof Utilities.formatDate==='function'?Utilities.formatDate(new Date(Date.now()),'Asia/Ho_Chi_Minh','yyyy-MM-dd'):new Date(Date.now()+25200000).toISOString().slice(0,10);if(!oaDay_(d))throw Error('EXECUTION_DAY_INVALID');return d;};
 const columns=['symbol','board','attempt_day','saved_at','status','quotes_json','target','mode','filter','median20'];
 const pcols=['taskId','seq','item_json','status','commit_json'];
 const lcols=['parentTaskId','childTaskId','targetSession','parentControl_json','seal_json'];
 const sh=book.getSheetByName('OHLC_BATCH_STAGING');
 if(!sh)throw Error('STAGING_MISSING');
 let ps=book.getSheetByName('OHLC_PLAN'), ls=book.getSheetByName('OHLC_TASK_LEDGER'), s=null, plan=[], planIndices=new Map(), protectedSet=new Set(), dayLedger=null, sessionLedger=null, active=null, networkStop=null, responseEvidence=null;
 const readPropJson=k=>{const raw=props.getProperty(k);return raw===null?null:JSON.parse(raw);};
 const readControl=()=>readPropJson(key);
 function validateScopedLedger(led,scope,expectedDay){
   if(!led||led.schema!==1||led.scope!==scope||led.dailyQuota!=='DAILY_QUOTA_UNVERIFIED'||!validLimits(led.limits)||!led.used)throw Error(scope+'_LEDGER_SCHEMA');
   for(const k of budgetKeys)if(!oaUInt_(led.used[k])||led.used[k]>led.limits[k])throw Error(scope+'_LEDGER_BUDGET:'+k);
   if(scope==='EXECUTION_DAY'&&led.calendarDay!==expectedDay)throw Error('EXECUTION_DAY_LEDGER_MISMATCH');
   if(scope==='TARGET_SESSION'&&(led.targetSession!==targetSession||led.previousSession!==previousSession||!Array.isArray(led.seededTasks)||!led.handoffs||Object.getPrototypeOf(led.handoffs)!==Object.prototype))throw Error('TARGET_SESSION_LEDGER_MISMATCH');
   return led;
 }
 function writeScopedLedger(propKey,expectedPrev,nextLed,scope,expectedDay){
   validateScopedLedger(nextLed,scope,expectedDay);
   if(!lock.hasLock())throw Error('LOCK_REQUIRED');
   const fresh=readPropJson(propKey);
   if(oaCanonical_(fresh)!==oaCanonical_(expectedPrev))throw Error(scope+'_LEDGER_CHANGED');
   if(fresh)for(const k of budgetKeys)if(nextLed.used[k]<fresh.used[k])throw Error('LEDGER_ROLLBACK');
   const raw=JSON.stringify(nextLed);
   if(Utilities.newBlob(raw).getBytes().length>8000)throw Error(scope+'_LEDGER_SIZE');
   props.setProperty(propKey,raw);
   const actual=readPropJson(propKey);
   if(oaCanonical_(actual)!==oaCanonical_(nextLed))throw Error(scope+'_LEDGER_READBACK');
   return actual;
 }
 function save(next,prefetchedFresh){
   oaValidateControl_(next);
   if(!lock.hasLock())throw Error('LOCK_REQUIRED');
   const fresh=prefetchedFresh===undefined?readControl():prefetchedFresh;
   if(oaCanonical_(fresh)!==oaCanonical_(s))throw Error('CONTROL_CHANGED');
   if(fresh){
     if(next.taskId!==fresh.taskId)throw Error('TASK_SWITCH_REQUIRES_SEAL');
     for(const k of Object.keys(fresh.used))if(next.used[k]<fresh.used[k])throw Error('LEDGER_ROLLBACK');
   }
   const raw=JSON.stringify(next);
   if(Utilities.newBlob(raw).getBytes().length>8000)throw Error('CONTROL_SIZE');
   props.setProperty(key,raw);
   const actual=readControl();if(oaCanonical_(actual)!==oaCanonical_(next))throw Error('CONTROL_READBACK');s=actual;
 }
 function readSealLedger(){
   ls=book.getSheetByName('OHLC_TASK_LEDGER');
   const byParent=new Map();
   if(!ls)return {byParent,nextRow:2,hasHeader:false};
   const all=ls.getDataRange().getValues();
   if(!all.length||(all.length===1&&all[0].every(x=>x==='')))return {byParent,nextRow:2,hasHeader:false};
   if(oaCanonical_(all[0])!==oaCanonical_(lcols))throw Error('SEAL_LEDGER_SCHEMA');
   let nextRow=2;
   for(let i=1;i<all.length;i++){
     const r=all[i];if(r.every(x=>x===''))continue;
     const parentControl=JSON.parse(r[3]), seal=JSON.parse(r[4]);
     oaValidateControl_(parentControl);
     if(r[0]!==parentControl.taskId||r[0]!==seal?.parentTaskId||r[1]!==seal?.childTaskId||r[2]!==parentControl.targetSession||byParent.has(r[0]))throw Error('SEAL_LEDGER_INTEGRITY');
     const {sealHash,...sealBody}=seal;
     if(!/^[a-f0-9]{64}$/.test(sealHash||'')||digest(oaCanonical_(sealBody))!==sealHash)throw Error('SEAL_HASH_MISMATCH');
     byParent.set(r[0],{rowNum:i+1,parentTaskId:r[0],childTaskId:r[1],targetSession:r[2],parentControl,seal});
     nextRow=i+2;
   }
   return {byParent,nextRow,hasHeader:true};
 }
 function writeSealRow(parentControl,seal){
   if(!lock.hasLock())throw Error('LOCK_REQUIRED');
   let state=readSealLedger();
   if(state.byParent.has(parentControl.taskId)){
     const cur=state.byParent.get(parentControl.taskId);
     if(cur.childTaskId!==seal.childTaskId)throw Error('PARENT_ALREADY_SUPERSEDED');
     if(oaCanonical_(cur.parentControl)!==oaCanonical_(parentControl)||oaCanonical_(cur.seal)!==oaCanonical_(seal))throw Error('SEAL_LEDGER_MISMATCH');
     return cur;
   }
   if(!ls)ls=book.insertSheet('OHLC_TASK_LEDGER');
   if(!state.hasHeader){
     const hr=ls.getRange(1,1,1,5);hr.setValues([lcols]);SpreadsheetApp.flush();
     if(oaCanonical_(hr.getValues()[0])!==oaCanonical_(lcols))throw Error('SEAL_LEDGER_HEADER_READBACK');
     state=readSealLedger();
   }
   if(state.nextRow>ls.getMaxRows())ls.insertRowsAfter(ls.getMaxRows(),state.nextRow-ls.getMaxRows());
   const expected=[parentControl.taskId,seal.childTaskId,parentControl.targetSession,JSON.stringify(parentControl),JSON.stringify(seal)];
   const range=ls.getRange(state.nextRow,1,1,5);
   range.setValues([expected]);SpreadsheetApp.flush();
   if(oaCanonical_(range.getValues()[0])!==oaCanonical_(expected))throw Error('SEAL_LEDGER_READBACK');
   return readSealLedger().byParent.get(parentControl.taskId);
 }
 function activateChildControl(childCtl,expectedParentCtl,execDay){
   oaValidateControl_(childCtl);
   if(!lock.hasLock())throw Error('LOCK_REQUIRED');
   const fresh=readControl();
   if(!fresh||oaCanonical_(fresh)!==oaCanonical_(expectedParentCtl))throw Error('CONTROL_CHANGED');
   if(childCtl.taskId===fresh.taskId||childCtl.parentTaskId!==fresh.taskId||childCtl.parentTaskHash!==fresh.taskHash)throw Error('SEAL_LINK_INVALID');
   const byParent=readSealLedger().byParent, entry=byParent.get(fresh.taskId);
   if(!entry||oaCanonical_(entry.parentControl)!==oaCanonical_(fresh)||entry.childTaskId!==childCtl.taskId||entry.seal.childTaskHash!==childCtl.taskHash||entry.seal.childPlanHash!==childCtl.planHash||entry.seal.protectedDigest!==childCtl.protectedDigest||entry.seal.sealHash!==childCtl.sealHash)throw Error('SEAL_PROOF_MISSING_OR_MISMATCH');
   const freshSess=validateScopedLedger(readPropJson(sessionKey),'TARGET_SESSION',null);
   const freshDay=validateScopedLedger(readPropJson('OHLC_V32_DAY_'+execDay),'EXECUTION_DAY',execDay);
   if(freshSess.handoffs[fresh.taskId]?.sealHash!==childCtl.sealHash)throw Error('SESSION_SEAL_MISMATCH');
   const sealedFloor={auth:0,directory:0,executions:0,ohlc:0};
   let curId=fresh.taskId;
   while(curId){
     const ae=byParent.get(curId);if(!ae)throw Error('SEAL_LEDGER_MISSING:'+curId);
     for(const k of budgetKeys)sealedFloor[k]+=ae.parentControl.used[k];
     curId=ae.parentControl.parentTaskId||null;
   }
   if(freshDay.used.executions<1)throw Error('LEDGER_ROLLBACK');
   for(const k of budgetKeys){
     if(freshSess.used[k]<sealedFloor[k]+childCtl.used[k])throw Error('LEDGER_ROLLBACK');
   }
   const raw=JSON.stringify(childCtl);
   if(Utilities.newBlob(raw).getBytes().length>8000)throw Error('CONTROL_SIZE');
   props.setProperty(key,raw);
   const actual=readControl();if(oaCanonical_(actual)!==oaCanonical_(childCtl))throw Error('CONTROL_READBACK');s=actual;
 }
 let nextStagingRow=2;
 function staging(){
   const data=sh.getDataRange().getValues();
   if(oaCanonical_(data[0])!==oaCanonical_(columns))throw Error('STAGING_SCHEMA');
   const out=new Map();
   let nextRow=2;
   for(let i=1;i<data.length;i++){
     const r=data[i];if(r.every(x=>x===''))continue;
     if(!/^[A-Z][A-Z0-9]{2,13}$/.test(r[0])||!['HOSE','HNX','UPCOM'].includes(r[1])||out.has(r[0])||typeof r[5]!=='string')throw Error('STAGING_SCHEMA');
     const qs=JSON.parse(r[5]);if(!Array.isArray(qs))throw Error('STAGING_QUOTES_SCHEMA');
     const candles=new Map();for(const q of qs){if(!oaDay_(q.day)||q.day>targetSession||candles.has(q.day)||q.id!=='SSI-V3:'+q.day+':'+r[0]+':1D')throw Error('STAGING_INTEGRITY');candles.set(q.day,q);}
     out.set(r[0],{index:i+1,row:r,candles});
     nextRow=i+2;
   }
   nextStagingRow=nextRow;
   return out;
 }
 let rows=staging();
 function readStaging(symbol){const rec=rows.get(symbol);return rec?rec.row:null;} // rec.row = fresh full-range read (staging()) or post-write readback (update); never a pre-write value
 function readPlanRows(tid){
   if(!ps)throw Error('PLAN_MISSING');const all=ps.getDataRange().getValues();if(oaCanonical_(all[0])!==oaCanonical_(pcols))throw Error('PLAN_SCHEMA');
   const out=[], indices=new Map();
   for(let i=1;i<all.length;i++){
     const a=all[i];if(a.every(x=>x==='')||a[0]!==tid)continue;
     const item=JSON.parse(a[2]);if(a[1]!==item.seq||indices.has(item.seq))throw Error('PLAN_SEQ');
     out.push({taskId:a[0],item,status:a[3],commit:a[4]===''?null:JSON.parse(a[4])});indices.set(item.seq,i+1);
   }
   return {rows:out.sort((a,b)=>a.item.seq-b.item.seq),indices};
 }
 function loadPlan(){const r=readPlanRows(task.taskId);planIndices=r.indices;return r.rows;}
 function planCells(r){return [r.taskId,r.item.seq,JSON.stringify(r.item),r.status,r.commit?JSON.stringify(r.commit):''];}
 function writeCommit(r){
   const range=ps.getRange(planIndices.get(r.item.seq),1,1,5), expected=planCells(r);
   range.setValues([expected]);SpreadsheetApp.flush();if(oaCanonical_(range.getValues()[0])!==oaCanonical_(expected))throw Error('PLAN_COMMIT_READBACK');
 }
 function inspectChildPlanSlot(expectedLen){
   if(!ps)throw Error('PLAN_MISSING');
   const all=ps.getDataRange().getValues();
   if(oaCanonical_(all[0])!==oaCanonical_(pcols))throw Error('PLAN_SCHEMA');
   let lastNonEmpty=1, lastOtherRow=1, childFirst=null, childLast=null, childCount=0;
   for(let i=1;i<all.length;i++){
     const a=all[i];if(a.every(x=>x===''))continue;
     const rowNum=i+1;lastNonEmpty=rowNum;
     if(a[0]===task.taskId){
       if(a[3]!=='PENDING'||a[4]!=='')throw Error('CHILD_PLAN_UNEXPECTED_STATE');
       if(childFirst===null)childFirst=rowNum;
       else if(rowNum!==childLast+1)throw Error('CHILD_PLAN_NON_CONTIGUOUS');
       childLast=rowNum;childCount++;
     }else{
       if(childFirst!==null)throw Error('CHILD_PLAN_INTERLEAVED');
       lastOtherRow=rowNum;
     }
   }
   if(childCount>expectedLen)throw Error('CHILD_PLAN_OVERFLOW');
   const first=childFirst!==null?childFirst:lastNonEmpty+1;
   if(first<=lastOtherRow)throw Error('CHILD_PLAN_OVERWRITE_GUARD');
   return {first,childCount};
 }
 function writeChildPlanIdempotent(childPlan){
   const slot=inspectChildPlanSlot(childPlan.length);
   if(slot.childCount===childPlan.length){
     const loaded=loadPlan();
     if(oaCanonical_(loaded)===oaCanonical_(childPlan))return;
   }
   if(slot.first+childPlan.length-1>ps.getMaxRows())ps.insertRowsAfter(ps.getMaxRows(),slot.first+childPlan.length-1-ps.getMaxRows());
   const range=ps.getRange(slot.first,1,childPlan.length,5), expected=childPlan.map(planCells);
   range.setValues(expected);SpreadsheetApp.flush();
   if(oaCanonical_(range.getValues())!==oaCanonical_(expected))throw Error('CHILD_PLAN_READBACK');
 }
 function verifyProtectedChain(pendingEntry){
   const byParent=new Map(readSealLedger().byParent);
   if(pendingEntry){
     if(byParent.has(pendingEntry.parentTaskId)){
       const cur=byParent.get(pendingEntry.parentTaskId);
       if(cur.childTaskId!==pendingEntry.childTaskId)throw Error('PARENT_ALREADY_SUPERSEDED');
       if(oaCanonical_(cur.parentControl)!==oaCanonical_(pendingEntry.parentControl)||oaCanonical_(cur.seal)!==oaCanonical_(pendingEntry.seal))throw Error('SEAL_LEDGER_MISMATCH');
     }else byParent.set(pendingEntry.parentTaskId,pendingEntry);
   }
   const chain=[], visited=new Set();
   let curId=cont.parentTaskId;
   while(curId){
     if(visited.has(curId))throw Error('SEAL_CHAIN_CYCLE');
     visited.add(curId);
     const entry=byParent.get(curId);
     if(!entry)throw Error('SEAL_LEDGER_MISSING:'+curId);
     if(curId===cont.parentTaskId&&(entry.childTaskId!==task.taskId||entry.seal.childTaskHash!==taskHash||entry.parentControl.taskHash!==cont.parentTaskHash||entry.parentControl.planHash!==cont.parentPlanHash))throw Error('SEAL_LINK_MISMATCH');
     if(entry.parentControl.targetSession!==targetSession||entry.parentControl.previousSession!==previousSession)throw Error('SEAL_SESSION_MISMATCH');
     chain.push(entry);
     curId=entry.parentControl.parentTaskId||null;
   }
   chain.reverse();
   const symSet=new Set(), evidences=[];
   let protectedCandles=0, baselineCandles=0;
   for(const entry of chain){
     const ancPlan=readPlanRows(entry.parentTaskId).rows;
     if(ancPlan.length!==entry.parentControl.planCount||oaPlanHash_(ancPlan,digest)!==entry.parentControl.planHash)throw Error('PARENT_PLAN_INTEGRITY');
     const k=entry.seal.committedCount;
     if(!oaUInt_(k)||k<1||k>=ancPlan.length)throw Error('SEAL_COMMITTED_COUNT');
     for(let i=0;i<k;i++){
       const pr=ancPlan[i];
       if(pr.status!=='COMMITTED'||!pr.commit)throw Error('COMMIT_INTEGRITY');
       // Re-verify rowHash directly from actual 10-cell staging row (not cached commit array).
       const actual=oaCommitEvidence_(entry.parentControl,pr,readStaging,digest);
       if(oaCanonical_(actual)!==oaCanonical_(pr.commit))throw Error('COMMIT_INTEGRITY');
       if(symSet.has(pr.item.symbol))throw Error('PROTECTED_DUPLICATE_SYMBOL');
       symSet.add(pr.item.symbol);
       evidences.push({taskId:entry.parentTaskId,...actual});
       protectedCandles+=rows.get(pr.item.symbol).candles.size;
       baselineCandles+=pr.item.baselineDays.length;
     }
     for(let i=k;i<ancPlan.length;i++){
       const tr=ancPlan[i];
       if(tr.status!=='PENDING'||tr.commit!==null)throw Error('PARENT_TAIL_MUTATED');
     }
   }
   const imm=chain[chain.length-1];
   const expectedProtectedSymbols=cont.expectedProtectedSymbols??cont.expectedParentCommitted;
   const actualDigest=digest(oaCanonical_(evidences));
   if(imm.seal.committedCount!==cont.expectedParentCommitted||symSet.size!==expectedProtectedSymbols||protectedCandles!==cont.expectedProtectedCandles||baselineCandles!==cont.expectedBaselineCandles||actualDigest!==imm.seal.protectedDigest)throw Error('PROTECTED_DIGEST_OR_COUNT_MISMATCH');
   if(s&&s.taskId===task.taskId&&s.protectedDigest!==actualDigest)throw Error('PROTECTED_DIGEST_OR_COUNT_MISMATCH');
   return {symSet,actualDigest,protectedCandles,baselineCandles};
 }
 function validatePlanScope(){
   const lenOk=cont?plan.length===task.maxSymbols:plan.length<=task.maxSymbols;
   if(!lenOk||plan.filter(r=>r.item.lane==='INHERITED').length!==task.expectedSymbols||plan.reduce((n,r)=>n+r.item.baselineDays.length,0)!==task.expectedCandles)throw Error('PLAN_SCOPE');
   const symbols=new Set(plan.map(r=>r.item.symbol));
   if(cont){
     const prot=verifyProtectedChain(null);
     protectedSet=prot.symSet;
     for(const sym of protectedSet)if(symbols.has(sym))throw Error('PROTECTED_SYMBOL_OVERLAP');
     for(const symbol of rows.keys())if(!symbols.has(symbol)&&!protectedSet.has(symbol))throw Error('STAGING_UNPLANNED_SYMBOL');
   }else{
     protectedSet=new Set();
     for(const symbol of rows.keys())if(!symbols.has(symbol))throw Error('STAGING_UNPLANNED_SYMBOL');
   }
   oaValidatePlan_(s,plan,digest,readStaging);
 }
 function reserveScopedExecution(requirePendingOhlc){
   const execDay=vnDay(), dayKey='OHLC_V32_DAY_'+execDay;
   const prevDay=readPropJson(dayKey);
   if(prevDay!==null){validateScopedLedger(prevDay,'EXECUTION_DAY',execDay);if(oaCanonical_(prevDay.limits)!==oaCanonical_(task.executionDayLimits))throw Error('EXECUTION_DAY_LIMITS_MISMATCH');}
   const baseDay=prevDay||{schema:1,scope:'EXECUTION_DAY',calendarDay:execDay,dailyQuota:'DAILY_QUOTA_UNVERIFIED',limits:task.executionDayLimits,used:{executions:0,auth:0,ohlc:0,directory:0}};
   const prevSess=readPropJson(sessionKey);
   if(prevSess!==null){validateScopedLedger(prevSess,'TARGET_SESSION',null);if(oaCanonical_(prevSess.limits)!==oaCanonical_(task.sessionLimits))throw Error('SESSION_LIMITS_MISMATCH');}
   const baseSess=prevSess||{schema:1,scope:'TARGET_SESSION',targetSession,previousSession,dailyQuota:'DAILY_QUOTA_UNVERIFIED',limits:task.sessionLimits,used:{executions:0,auth:0,ohlc:0,directory:0},seededTasks:[],handoffs:{}};
   if(baseDay.used.executions>=baseDay.limits.executions)throw Error('BUDGET_EXECUTION_DAY_executions');
   if(baseSess.used.executions>=baseSess.limits.executions)throw Error('BUDGET_SESSION_executions');
   if(requirePendingOhlc){
     if(baseDay.used.ohlc>=baseDay.limits.ohlc)throw Error('BUDGET_EXECUTION_DAY_ohlc');
     if(baseSess.used.ohlc>=baseSess.limits.ohlc)throw Error('BUDGET_SESSION_ohlc');
   }
   dayLedger=writeScopedLedger(dayKey,prevDay,{...baseDay,used:{...baseDay.used,executions:baseDay.used.executions+1}},'EXECUTION_DAY',execDay);
   sessionLedger=writeScopedLedger(sessionKey,prevSess,{...baseSess,used:{...baseSess.used,executions:baseSess.used.executions+1}},'TARGET_SESSION',null);
   return execDay;
 }
 const DA5={boards:['HOSE','HNX','UPCOM'],maxCandidateFetches:task.maxSymbols-task.expectedSymbols,minVolume:50000}, SSI_HIST42={maxPages:4};
 if(SSI_HIST42.maxPages!==OA_MAX_PAGES_PER_ATTEMPT)throw Error('PAGE_CONFIG');
 let activeHttpMs=0;
 let token=CacheService.getScriptCache().get('OHLC_BATCH_MD_TOKEN');
 function request(url,opts){
   if(networkStop)throw Error(networkStop);if(Date.now()>=deadline)throw Error('BUDGET_TIME');
   const auth=url===SSI_EOD.baseUrl+'/api/v3/auth/token'&&opts.method==='post';
   const ohlc=url.startsWith(SSI_EOD.baseUrl+'/api/v3/data/ohlc?')&&opts.method==='get';
   const dir=url.startsWith(SSI_EOD.baseUrl+'/api/v3/data/securitiesByBoard?')&&opts.method==='get';
   if(!auth&&!ohlc&&!dir)throw Error('ENDPOINT_NOT_ALLOWED');if(!auth&&!token)throw Error('NO_EXISTING_TOKEN');
   if(dir&&s.phase!=='BUILDING')throw Error('DIRECTORY_PHASE');
   let inflight=null;
   if(ohlc){
     if(s.phase!=='ACTIVE'||!active)throw Error('OHLC_PHASE');
     const page=Number(/[?&]pageIndex=(\d+)(?:&|$)/.exec(url)?.[1]);
     const symbol=decodeURIComponent(/[?&]symbol=([^&]+)/.exec(url)?.[1]||'');
     if(symbol!==active.symbol)throw Error('REQUEST_SYMBOL');inflight={seq:active.seq,symbol,page};
   }
   if(!lock.hasLock())throw Error('LOCK_REQUIRED');
   const kind=auth?'auth':ohlc?'ohlc':'directory';
   const fresh=readControl();if(oaCanonical_(fresh)!==oaCanonical_(s))throw Error('CONTROL_CHANGED');
   const nextControl=oaReserve_(fresh,kind,inflight,plan,digest,readStaging);
   if(hasScopedLimits){
     const execDay=vnDay(), dayKey='OHLC_V32_DAY_'+execDay;
     const prevDay=readPropJson(dayKey);
     if(prevDay!==null){validateScopedLedger(prevDay,'EXECUTION_DAY',execDay);if(oaCanonical_(prevDay.limits)!==oaCanonical_(task.executionDayLimits))throw Error('EXECUTION_DAY_LIMITS_MISMATCH');}
     const baseDay=prevDay||{schema:1,scope:'EXECUTION_DAY',calendarDay:execDay,dailyQuota:'DAILY_QUOTA_UNVERIFIED',limits:task.executionDayLimits,used:{executions:0,auth:0,ohlc:0,directory:0}};
     const prevSess=validateScopedLedger(readPropJson(sessionKey),'TARGET_SESSION',null);
     if(oaCanonical_(prevSess.limits)!==oaCanonical_(task.sessionLimits))throw Error('SESSION_LIMITS_MISMATCH');
     if(baseDay.used[kind]>=baseDay.limits[kind])throw Error('BUDGET_EXECUTION_DAY_'+kind);
     if(prevSess.used[kind]>=prevSess.limits[kind])throw Error('BUDGET_SESSION_'+kind);
     dayLedger=writeScopedLedger(dayKey,prevDay,{...baseDay,used:{...baseDay.used,[kind]:baseDay.used[kind]+1}},'EXECUTION_DAY',execDay);
     sessionLedger=writeScopedLedger(sessionKey,prevSess,{...prevSess,used:{...prevSess.used,[kind]:prevSess.used[kind]+1}},'TARGET_SESSION',null);
   }
   save(nextControl,fresh);
   const at=Date.now(), response=UrlFetchApp.fetch(url,{...opts,followRedirects:false,muteHttpExceptions:true});
   const httpMs=Date.now()-at;if(ohlc)activeHttpMs+=httpMs;
   const http=response.getResponseCode();const quota=Object.fromEntries(Object.entries(response.getAllHeaders()).filter(([k])=>/^x-ratelimit-/i.test(k)).map(([k,v])=>[k.toLowerCase(),v]));
   let payload;try{payload=JSON.parse(response.getContentText());}catch(_){payload=null;}
   responseEvidence={http,code:payload?.code??null,rows:Array.isArray(payload?.data)?payload.data.length:null,quota};
   Logger.log(JSON.stringify({kind,inflight,ms:Date.now()-at,...responseEvidence}));
   if([401,403].includes(http)||[401,403].includes(Number(payload?.code)))networkStop='EXISTING_TOKEN_REJECTED';
   else if(!gate(http,quota['x-ratelimit-remaining']))networkStop='HTTP_OR_QUOTA_'+http;
   if(networkStop)throw Error(networkStop);return response;
 }
 function ensureToken(){
   if(token)return;
   const apiKey=props.getProperty('SSI_API_KEY'),apiSecret=props.getProperty('SSI_API_SECRET');if(!apiKey||!apiSecret)throw Error('AUTH_CONFIG');
   const r=request(SSI_EOD.baseUrl+'/api/v3/auth/token',{method:'post',contentType:'application/json',payload:JSON.stringify({apiKey,apiSecret})});
   const data=JSON.parse(r.getContentText());token=data.accessToken||data.data?.accessToken;if(!token)throw Error('AUTH_TOKEN_MISSING');
   CacheService.getScriptCache().put('OHLC_BATCH_MD_TOKEN',token,240);
 }
 const SSI_EOD = Object.freeze({
  baseUrl: 'https://api.ssi.com.vn',
  sourceName: 'SSI FastConnect V3 — OHLC REST',
  sourcePage: 'https://developers.ssi.com.vn/docs/api-reference/data-ohlc',
  lookbackDays: 35, // Lịch cuối ngày KHÔNG đổi phạm vi
  pageSize: 100,
  maxSymbolsPerRun: 25,
  earliestHourVn: 16,   // Trong ngày trước 16:00: chỉ lấy các phiên trước.
  maxPriceVnd: 10000000,
  minPriceVnd: 100,
  minTurnoverRatio: 0.97, // VWAP từ value/volume có thể sai khác nhỏ do số làm tròn.
  maxTurnoverRatio: 1.03
});
 const gate=(http,remaining)=>http===200&&remaining!==undefined&&Number.isFinite(Number(remaining))&&Number(remaining)>2;
 if(gate(429,19)||gate(200,2)||gate(200,undefined)||!gate(200,3))throw Error('QUOTA_GATE_TEST');

 function ssiCheckHttp_(response){
   const payload=JSON.parse(response.getContentText());
   if(payload.code!=null&&![200,204,0].includes(Number(payload.code)))throw Error('API_CODE_'+payload.code);
 }
 function ssiGetOhlc_(symbol, token, window, allowNextPage, observe) {
  // SSI hỗ trợ phân trang. Nếu một trang đủ 100 nến, tiếp tục tới trang kế.
  // Không suy đoán có dữ liệu nếu API bỏ qua pageIndex hoặc trùng trang.
  const all=[],seenPage=new Set();
  for(let page=1;page<=SSI_HIST42.maxPages;page++){
    const q=[
      'symbol='+encodeURIComponent(symbol),
      'from='+encodeURIComponent(window.fromText),
      'to='+encodeURIComponent(window.toText),
      'timeFrame=1d','pageIndex='+page,'pageSize='+SSI_EOD.pageSize
    ];
    const url=SSI_EOD.baseUrl+'/api/v3/data/ohlc?'+q.join('&');
    if (observe) observe('REQUEST_ATTEMPTED',page,null);
    let res;
    try {
      res=request(url,{
      method:'get',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
      muteHttpExceptions:true
    });
    } catch (error) {
      if (observe) observe('HTTP_RESPONSE',page,null);
      throw error;
    }
    if (observe) observe('HTTP_RESPONSE',page,res.getResponseCode());
    const canContinue = allowNextPage ? allowNextPage(res) : true;
    ssiCheckHttp_(res,'OHLC '+symbol+' trang '+page);
    let obj;
    try{obj=JSON.parse(res.getContentText());}
    catch(e){throw new Error('SSI OHLC '+symbol+': JSON không hợp lệ trang '+page);}
    if(!Array.isArray(obj?.data))Logger.log(JSON.stringify({symbol,apiCode:obj?.code,keys:Object.keys(obj||{}),dataType:typeof obj?.data}));if(Number(obj?.code)===204&&obj?.data==null){Logger.log('NO_DATA '+symbol+' API_204');break;}if(!obj||!Array.isArray(obj.data))throw new Error('SSI OHLC '+symbol+': Thiếu mảng data trang '+page);
    const bars=obj.data;
    if(!bars.length)break;
    const head=bars[0],tail=bars[bars.length-1];
    const sig=String(head.tradingDate)+'|'+String(tail.tradingDate)+'|'+bars.length;
    if(seenPage.has(sig))throw new Error('SSI OHLC '+symbol+': API trả trùng trang '+page+'; đã dừng để tránh thiếu nến.');
    seenPage.add(sig);
    all.push(...bars);
    if(bars.length<SSI_EOD.pageSize)break;
    if(!canContinue) throw new Error('SSI OHLC: hết quota phân trang; bỏ dữ liệu thiếu.');
    if(page===SSI_HIST42.maxPages)throw new Error('SSI OHLC '+symbol+': đạt giới hạn '+page+' trang; KHÔNG ghi dữ liệu thiếu.');
  }
  return {candles:all,sourceUrl:SSI_EOD.sourcePage};
}
function ssiNormalize_(candle, requestedSymbol, window, stamp) {
  const symbol = ssiSafeSymbol_(candle.symbol);
  if (symbol !== requestedSymbol) throw new Error('Mã trả về không khớp: ' + symbol);
  const tradeDate = ssiTradeDate_(candle.tradingDate);
  if (tradeDate > window.cutoffDate) throw new Error('Nến nằm sau ngày được phép: ' + tradeDate);
  const o=ssiNumeric_(candle.open,'open');
  const h=ssiNumeric_(candle.high,'high');
  const l=ssiNumeric_(candle.low,'low');
  const c=ssiNumeric_(candle.close,'close');
  const v=ssiNumeric_(candle.volume,'volume');
  const turnover=ssiNumeric_(candle.value,'value');
  if (!(l>0 && o>=l && o<=h && c>=l && c<=h && h>=l && v>0 && Number.isSafeInteger(v) && turnover>0)) {
    throw new Error('OHLC/khối lượng/giá trị không nhất quán.');
  }
  const vwapVnd=turnover/v;
  // Suy ra đơn vị chỉ nếu value/volume rơi trong vùng [low,high] với 1 hoặc 1000.
  const candidates=[1,1000].filter(function(scale) {
    const low=l*scale, high=h*scale;
    return low >= SSI_EOD.minPriceVnd && high <= SSI_EOD.maxPriceVnd &&
      vwapVnd>=low*SSI_EOD.minTurnoverRatio &&
      vwapVnd<=high*SSI_EOD.maxTurnoverRatio;
  });
  if (candidates.length!==1) {
    throw new Error('Chưa xác minh được đơn vị giá từ value/volume (ứng viên=' + candidates.length + ').');
  }
  const scale=candidates[0];
  // SSI trả trường candle.value; KHÔNG tự tính close*volume. Tuy nhiên nếu
  // value đúng bằng giá đóng cửa * khối lượng thì KHÔNG thể xác minh đây là
  // tổng giá trị khớp lệnh. Dữ liệu gốc được giữ nguyên trong turnover_vnd.
  const turnoverLooksLikeNotional=daTurnoverMatchesCloseVolume_(turnover,c*scale,v);
  const market=String(candle.market || candle.exchange || '').toUpperCase();
  const exchange=['HOSE','HNX','UPCOM'].indexOf(market)>=0 ? market : '';
  // Không suy đoán ETF/cổ phiếu khi SSI OHLC không có trường loại tài sản.
  const key='SSI-V3:' + tradeDate + ':' + symbol + ':1D';
  const note='AUTO_VALIDATED_INTERNAL: price_scale=' + scale +
    '; turnover_origin=SSI.candle.value; turnover_quality=' +
    (turnoverLooksLikeNotional?'MATCH_CLOSE_X_VOLUME_NOT_VERIFIED':'SSI_VALUE_NOT_INDEPENDENTLY_VERIFIED') +
    '; value_div_volume chỉ để suy luận đơn vị giá (KHÔNG PHẢI VWAP đã kiểm chứng); ' +
    'turnover_vnd KHÔNG được coi là giá trị khớp lệnh/thanh khoản thực tế đã xác minh; ' +
    'chưa xác minh độc lập OHLC, điều chỉnh giá, nguồn thứ hai; KHÔNG dùng đặt lệnh';
  return {key:key,date:tradeDate,symbol:symbol,exchange:exchange,
    open:o*scale,high:h*scale,low:l*scale,close:c*scale,
    volume:v,turnover:turnover,stamp:stamp,note:note};
}
function ssiSafeSymbol_(raw) {
  const s = String(raw == null ? '' : raw).toUpperCase().trim();
  if (!s) return '';
  if (!/^[A-Z0-9]{2,14}$/.test(s)) {
    throw new Error('Mã không hợp lệ: ' + s.slice(0,20));
  }
  // Chỉ số cần API index-summary riêng. Không ghi điểm chỉ số vào cột giá VND/CP.
  if (/^(VNINDEX|VN30|VN100|HNXINDEX|HNX30|UPCOMINDEX|VNALL)$/.test(s)) {
    throw new Error('Mã ' + s + ' là chỉ số; cần API chỉ số riêng, không dùng OHLC cổ phiếu.');
  }
  return s;
}
function ssiTradeDate_(raw) {
  const s = String(raw == null ? '' : raw).trim();
  let y,m,d, match;
  if ((match = /^(\d{4})[\/-](\d{1,2})[\/-](\d{1,2})(?:[T\s].*)?$/.exec(s))) {
    y=Number(match[1]);m=Number(match[2]);d=Number(match[3]);
  } else if ((match = /^(\d{1,2})[\/-](\d{1,2})[\/-](\d{4})(?:\s.*)?$/.exec(s))) {
    d=Number(match[1]);m=Number(match[2]);y=Number(match[3]);
  } else { throw new Error('Ngày giao dịch không hỗ trợ: ' + s.slice(0,25)); }
  if (y < 2000 || y > 2100 || m < 1 || m > 12 || d < 1 || d > 31) throw new Error('Ngày giao dịch không hợp lệ.');
  const dt = new Date(Date.UTC(y,m-1,d));
  if (dt.getUTCFullYear()!==y || dt.getUTCMonth()!==m-1 || dt.getUTCDate()!==d) throw new Error('Ngày giao dịch không tồn tại.');
  return [y,String(m).padStart(2,'0'),String(d).padStart(2,'0')].join('-');
}
function ssiNumeric_(value, field) {
  if (value === '' || value === null || value === undefined) throw new Error('Thiếu ' + field);
  const str = String(value).trim();
  if (!/^-?\d+(?:\.\d+)?$/.test(str)) throw new Error(field + ' không phải số hợp lệ.');
  const num = Number(str);
  if (!Number.isFinite(num)) throw new Error(field + ' không hữu hạn.');
  return num;
}
function daTurnoverMatchesCloseVolume_(turnover,close,volume) {
  if(![turnover,close,volume].every(x=>typeof x==='number' && Number.isFinite(x)) ||
     !(turnover>0 && close>0 && volume>0)) return false;
  const expected=close*volume;
  return Number.isFinite(expected) &&
    Math.abs(turnover-expected)<=Math.max(1,Math.abs(turnover)*1e-9);
}
function da5Price_(rows, day, liquidityOnly=false) {
  const days = new Map();
  const conflicts = new Set();
  for (const row of rows) {
    if (!row.day || row.day>day || !row.id || !/^https:\/\//i.test(row.url) ||
        !['PENDING','VERIFIED'].includes(row.status) || !(row.close>0 && row.volume>0)) continue;
    const current = days.get(row.day);
    if (current && (current.close!==row.close || current.volume!==row.volume)) {
      conflicts.add(row.day);
    } else if (!current || current.status!=='VERIFIED') days.set(row.day,row);
  }
  for (const key of conflicts) days.delete(key);
  const dates = [...days.keys()].sort().slice(-20);
  const last = dates.length ? days.get(dates[dates.length-1]) : null;
  if (!last || conflicts.has(day) || last.day!==day || dates.length<20) return {last,qualified:false};
  const sample = dates.map(date=>days.get(date));
  const volumes = sample.map(x=>x.volume).sort((a,b)=>a-b);
  const medianVolume = (volumes[9]+volumes[10])/2;
  if (liquidityOnly) return {last, medianVolume};
  const sma20 = sample.reduce((sum,item)=>sum+item.close,0)/20;
  const trend = last.close/sma20-1;
  return {last,qualified:medianVolume>=DA5.minVolume && trend>0,trend,medianVolume,sma20,
    allVerified:sample.every(row=>row.status==='VERIFIED')};
}
function da5SelectMarketSymbols_(inventory, watchlist, prices, finance, cache, day) {
  const excluded = new Set(watchlist);
  const buckets = new Map(DA5.boards.map(board=>[board,[]]));
  for (const [symbol,stock] of inventory) {
    if (excluded.has(symbol)||!stock.equityEligible||!buckets.has(stock.board)) continue;
    const entry = cache.get(symbol);
    if (entry?.attempt===day || da5Price_(prices.get(symbol)||[],day).sma20!=null) continue;
    buckets.get(stock.board).push(symbol);
  }
  // V5.1: distribute equal-age symbols independently of alphabetical order.
  function rotationKey(symbol) {
    let hash = 2166136261;
    for (const c of day + '/' + symbol) hash = Math.imul(hash ^ c.charCodeAt(0), 16777619);
    hash ^= hash >>> 16;
    hash = Math.imul(hash, 0x85ebca6b);
    return (hash ^ (hash >>> 13)) >>> 0;
  }
  const oldestFirst = (a,b)=>
    (cache.get(a)?.attempt||'').localeCompare(cache.get(b)?.attempt||'') || rotationKey(a)-rotationKey(b);
  const offset = Math.floor(Date.parse(day+'T00:00:00Z')/86400000)%DA5.boards.length;
  const boards = DA5.boards.slice(offset).concat(DA5.boards.slice(0,offset));
  for (const symbols of buckets.values()) symbols.sort(oldestFirst);
  const priority = [...buckets.values()].flat().filter(symbol=>finance.has(symbol)).sort(oldestFirst)
    .slice(0,Math.floor(DA5.maxCandidateFetches/2));
  const selected = new Set(priority);
  for (const symbols of buckets.values()) {
    for (let i=symbols.length-1;i>=0;i--) if (selected.has(symbols[i])) symbols.splice(i,1);
  }
  while (selected.size<DA5.maxCandidateFetches) {
    const count = selected.size;
    for (const board of boards) {
      const symbol = buckets.get(board).shift();
      if (symbol) selected.add(symbol);
      if (selected.size>=DA5.maxCandidateFetches) break;
    }
    if (count===selected.size) break;
  }
  return [...selected];
}
function da5Directory_(token) {
  const inventory = new Map();
  const coverage = [];
  let stopReason='';
  let stop = false;
  for (const board of DA5.boards) {
    if (stop) {
      coverage.push({board, status:stopReason||'SKIPPED_QUOTA', count:null});
      continue;
    }
    try {
      const url = SSI_EOD.baseUrl+'/api/v3/data/securitiesByBoard?board='+board;
      const response = request(url,{
        method:'get', followRedirects:false, muteHttpExceptions:true,
        headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'}
      });
      const status = response.getResponseCode();
      const headers = response.getAllHeaders();
      const remaining = Object.keys(headers).find(name=>name.toLowerCase()==='x-ratelimit-remaining');
      stop = status===429 || !remaining || !(Number(headers[remaining])>0);
      stopReason=status===429?'SKIPPED_RATE_LIMIT':!remaining?'SKIPPED_QUOTA_UNKNOWN':'SKIPPED_QUOTA';
      if (status!==200) {
        let err={};try{err=JSON.parse(response.getContentText())||{};}catch (_){}
        coverage.push({board,status:'HTTP_'+status,http:status,apiCode:err.code||null,msg:String(err.msg||'').slice(0,160),count:null});
        if(status===401||status===403){stop=true;stopReason='SKIPPED_AUTH';}
        continue;
      }
      let body;try{body=JSON.parse(response.getContentText());}catch(_){coverage.push({board,status:'INVALID_JSON',http:status,count:null});continue;}
      const data = Array.isArray(body) ? body : body?.data;
      if (!Array.isArray(data)||!data.length){coverage.push({board,status:!Array.isArray(data)?'UNEXPECTED_SCHEMA':'EMPTY_RESPONSE',http:status,count:null});continue;}
      const symbols = new Set();
      for (const row of data) {
        const symbol = String(row.symbol||'').trim().toUpperCase();
        if (!/^[A-Z][A-Z0-9]{2,13}$/.test(symbol) || String(row.board||'').toUpperCase()!==board) continue;
        // Danh mục SSI gồm nhiều loại chứng khoán. Chỉ dùng mã có BCTC đủ chuẩn để chấm.
        symbols.add(symbol);
        if (!inventory.has(symbol)) inventory.set(symbol,{symbol,board,
          equityEligible:/^[A-Z][A-Z0-9]{2}$/.test(symbol) && !row.cwUnderlyingSymbol});
        else if (inventory.get(symbol).board!==board) inventory.set(symbol,{symbol,board:'AMBIGUOUS'});
      }
      coverage.push({board,status:symbols.size?'RECEIVED':'NO_VALID_SYMBOLS',http:status,remaining:remaining?headers[remaining]:null,rawCount:data.length,count:symbols.size||null});
    } catch (error) {
      coverage.push({board,status:'SOURCE_ERROR',count:null});
      stop = true;
    }
  }
  return {inventory,coverage,allowOhlc:!stop};
}

 function update(item){
   const symbolStart=Date.now();activeHttpMs=0;
   const {symbol,board,from,mode}=item;
   if(protectedSet.has(symbol))throw Error('PROTECTED_STAGING_WRITE:'+symbol);
   const record=rows.get(symbol), candles=new Map(record?.candles||[]);
   const window={fromText:from.replace(/-/g,'/')+' 00:00:00',
     toText:targetSession.replace(/-/g,'/')+' 23:59:59',cutoffDate:targetSession};
   const stamp=new Date().toISOString();
   responseEvidence=null;
   const bars=ssiGetOhlc_(symbol,token,window,()=>true).candles;
   const seen=new Set(), fields=['open','high','low','close','volume','turnover'];
   const reasons=[];
   for(const bar of bars||[]){
     try {
       const day=ssiTradeDate_(bar.tradingDate);
       const quote=ssiNormalize_(bar,symbol,window,stamp);
       if(quote.date<from||seen.has(quote.date)||(quote.exchange&&quote.exchange!==board))
         throw Error('OUT_OF_WINDOW_DUPLICATE_OR_BOARD '+quote.date);
       seen.add(quote.date);
       const old=candles.get(quote.date);
       if(old){
         if(fields.some(field=>old[field]!==quote[field]))throw Error('OVERLAP_CONFLICT '+quote.date);
         continue;
       }
       candles.set(quote.date,{id:quote.key,day:quote.date,open:quote.open,high:quote.high,low:quote.low,
         close:quote.close,volume:quote.volume,turnover:quote.turnover,url:SSI_EOD.sourcePage,status:'PENDING'});
     } catch(error){reasons.push(String(error.message).slice(0,160));}
   }
   const quotes=[...(reasons.length?record?.candles||new Map():candles).values()]
     .sort((a,b)=>a.day.localeCompare(b.day));
   const lastCandleDate=quotes.length?quotes[quotes.length-1].day:null;
   const status=reasons.length?'NEEDS_REVIEW':lastCandleDate===targetSession?'FRESH':lastCandleDate?'STALE':'MISSING';
   if(status==='STALE'||status==='MISSING')reasons.push(bars.length?'TARGET_DATE_ABSENT':'SSI_RETURNED_NO_CANDLES');
   const metrics=da5Price_(quotes,targetSession);
   const qualified=status==='FRESH'&&metrics.qualified;
   const filter=status==='NEEDS_REVIEW'?'NEEDS_REVIEW':status!=='FRESH'||metrics.medianVolume==null?'INSUFFICIENT_DATA':
     qualified?'RESEARCH_QUEUE':metrics.medianVolume<DA5.minVolume?'LOW_VOLUME':'TREND_NOT_POSITIVE';
   const values=[symbol,board,'D:'+targetSession,stamp,status,JSON.stringify(quotes),'D:'+targetSession,
     mode,filter,metrics.medianVolume??''];
   if(values[5].length>50000)throw Error('STAGING_CELL_LIMIT:'+symbol);
   const isNewStagingRow=!record;
   const index=record?record.index:nextStagingRow;
   const range=sh.getRange(index,1,1,10);
   const stageStart=Date.now();
   range.setValues([values]);
   SpreadsheetApp.flush();
   const actual=range.getValues()[0];
   if(JSON.stringify(actual)!==JSON.stringify(values))throw Error('READBACK '+symbol);
   rows.set(symbol,{index,row:actual,candles:new Map(quotes.map(q=>[q.day,q]))});
   if(isNewStagingRow)nextStagingRow=index+1;
   const stagingMs=Date.now()-stageStart;
   if(s.used.executions===1&&(task.interruptSeq===item.seq||(task.interruptAfterMs!==undefined&&Date.now()-start>=task.interruptAfterMs))){
     Logger.log(JSON.stringify({event:'TEST_P4_AFTER_STAGING_READBACK',seq:item.seq,symbol,used:s.used,httpMs:activeHttpMs,stagingMs,commitMs:null,symbolMs:Date.now()-symbolStart,runtimeMs:Date.now()-start}));
     throw Error('TEST_P4_AFTER_STAGING_READBACK');
   }
   const commitStart=Date.now();
   const r=plan[item.seq];
   const evidence=oaCommitEvidence_(s,r,readStaging,digest);
   const committed={...r,status:'COMMITTED',commit:evidence};
   writeCommit(committed);
   plan[item.seq]=committed;
   Logger.log(JSON.stringify({event:'V32_SYMBOL_PHASE',seq:item.seq,symbol,httpMs:activeHttpMs,stagingMs,commitMs:Date.now()-commitStart,symbolMs:Date.now()-symbolStart}));
   Logger.log(JSON.stringify({event:'SYMBOL_READBACK',symbol,board,targetSession,mode,from,lastCandleDate,status,
     reasons:reasons.slice(0,5),reasonCount:reasons.length,rawRows:bars?.length??null,response:responseEvidence,
     median20:metrics.medianVolume??null,trend:metrics.trend??null,qualified}));
 } // Initialization charges the first execution before any SSI request.
 // If BUILDING or PLAN_WRITING is interrupted, fail closed; never rebuild from mutated staging.
 s=readControl();
 if(!cont){
   if(s===null){
     const prior=JSON.parse(props.getProperty('OHLC_BATCH_'+previousSession)||'null');
     const inherited=oaInherit_(prior,[...rows.values()].map(r=>({symbol:r.row[0],board:r.row[1]})));
     const n=[...rows.values()].reduce((a,r)=>a+r.candles.size,0);
     if(inherited.length!==task.expectedSymbols||rows.size!==task.expectedSymbols||n!==task.expectedCandles||prior.readback?.uniqueCandles!==n)throw Error('LEGACY_BASELINE_COUNT');
     const oldItems=inherited.map((stock,i)=>{
       const rec=rows.get(stock.symbol);if(!rec||rec.row[6]!=='D:'+previousSession)throw Error('LEGACY_STAGING_SCOPE');
       const item=oaMakeItem_(stock,[...rec.candles.values()],targetSession,previousSession,'INHERITED',i,digest);
       oaStagingEvidence_(item,readStaging,digest,true);return {taskId:task.taskId,item,status:'PENDING',commit:null};
     });
     if(ps){const existing=ps.getDataRange().getValues();if(oaCanonical_(existing[0])!==oaCanonical_(pcols)||existing.slice(1).some(r=>r[0]===task.taskId))throw Error('PLAN_ALREADY_EXISTS_OR_SCHEMA');}
     if(hasScopedLimits){
       reserveScopedExecution(true);
       const prevSess=readPropJson(sessionKey);
       sessionLedger=writeScopedLedger(sessionKey,prevSess,{...prevSess,seededTasks:[...prevSess.seededTasks,task.taskId]},'TARGET_SESSION',null);
     }
     save({schema:2,taskId:task.taskId,taskHash,targetSession,previousSession,limits:task.limits,used:{executions:1,auth:0,ohlc:0,directory:0},status:'RUNNING',phase:'BUILDING',inflight:null,planCount:0,planHash:null,...(hasScopedLimits?{dailyQuota:'DAILY_QUOTA_UNVERIFIED'}:{})});
     ensureToken();
     const directory=da5Directory_(token);
     if(!directory.allowOhlc||directory.coverage.some(b=>b.status!=='RECEIVED'))throw Error('DIRECTORY_INCOMPLETE');
     const selected=da5SelectMarketSymbols_(directory.inventory,[...rows.keys()],new Map(),new Map(),new Map(),targetSession);
     plan=oldItems.concat(selected.map((symbol,i)=>({taskId:task.taskId,item:oaMakeItem_({symbol,board:directory.inventory.get(symbol).board},[],targetSession,previousSession,'NEW',oldItems.length+i,digest),status:'PENDING',commit:null})));
     const planHash=oaPlanHash_(plan,digest);
     save({...s,status:'PLAN_WRITING',phase:'PLAN_WRITING',planCount:plan.length,planHash,coverage:directory.coverage});
     if(!ps){ps=book.insertSheet('OHLC_PLAN');ps.getRange(1,1,1,5).setValues([pcols]);}
     const first=ps.getLastRow()+1;
     if(first+plan.length-1>ps.getMaxRows())ps.insertRowsAfter(ps.getMaxRows(),first+plan.length-1-ps.getMaxRows());
     ps.getRange(first,1,plan.length,5).setValues(plan.map(planCells));SpreadsheetApp.flush();
     plan=loadPlan();validatePlanScope();
     save({...s,status:'RUNNING',phase:'ACTIVE'});
   }else{
     if(s.taskHash!==taskHash||s.taskId!==task.taskId||s.phase!=='ACTIVE')throw Error('ACTIVE_TASK_OR_PLAN_NOT_RECOVERABLE');
     plan=loadPlan();validatePlanScope();
     const admitted=oaAdmit_(s,plan,task,digest,lock.hasLock(),readStaging);
     if(hasScopedLimits)reserveScopedExecution(admitted.next!==null);
     save(admitted.control);
   }
 }else if(s===null){
   throw Error('HANDOFF_PARENT_NOT_ACTIVE');
 }else if(s.taskId===cont.parentTaskId){
   oaValidateControl_(s);
   if(s.taskHash!==cont.parentTaskHash||s.planHash!==cont.parentPlanHash||s.targetSession!==targetSession||s.previousSession!==previousSession||s.phase!=='ACTIVE'||!['RUNNING','PAUSED_SAFE','INTERRUPTED'].includes(s.status))throw Error('HANDOFF_PARENT_MISMATCH');
   const parentPlan=readPlanRows(cont.parentTaskId).rows;
   if(parentPlan.length!==s.planCount||oaPlanHash_(parentPlan,digest)!==s.planHash)throw Error('PARENT_PLAN_INTEGRITY');
   const firstPending=parentPlan.findIndex(r=>r.status!=='COMMITTED');
   if(firstPending!==cont.expectedParentCommitted||parentPlan.length-firstPending!==task.maxSymbols)throw Error('HANDOFF_SCOPE_MISMATCH');
   if(!(s.used.executions>=s.limits.executions||s.used.ohlc>=s.limits.ohlc))throw Error('HANDOFF_PARENT_NOT_EXHAUSTED');
   if(s.inflight!==null&&(s.inflight.seq!==firstPending-1||parentPlan[s.inflight.seq]?.status!=='COMMITTED'||parentPlan[s.inflight.seq]?.item?.symbol!==s.inflight.symbol))throw Error('HANDOFF_UNSAFE_INFLIGHT');
   oaValidatePlan_(s,parentPlan,digest,readStaging);
   const tail=parentPlan.slice(firstPending);
   for(const tr of tail){
     if(tr.status!=='PENDING'||tr.commit!==null)throw Error('HANDOFF_UNSAFE_TAIL_STATUS');
     const rec=rows.get(tr.item.symbol);
     if(tr.item.lane==='NEW'?rec!==undefined:(!rec||rec.row[2]!=='D:'+previousSession||rec.row[6]!=='D:'+previousSession))throw Error('HANDOFF_UNSAFE_PARTIAL_STAGING');
   }
   const childPlan=tail.map((tr,idx)=>({taskId:task.taskId,item:{...tr.item,seq:idx},status:'PENDING',commit:null}));
   if(childPlan.filter(r=>r.item.lane==='INHERITED').length!==task.expectedSymbols||childPlan.reduce((n,r)=>n+r.item.baselineDays.length,0)!==task.expectedCandles)throw Error('PLAN_SCOPE');
   const childPlanHash=oaPlanHash_(childPlan,digest);
   inspectChildPlanSlot(childPlan.length);
   const expectedProtectedSymbols=cont.expectedProtectedSymbols??cont.expectedParentCommitted;
   // Compute protected digest from freshly recomputed staging evidences across ancestor chain + parent.
   const existingSeals=readSealLedger().byParent;
   if(existingSeals.has(s.taskId)&&existingSeals.get(s.taskId).childTaskId!==task.taskId)throw Error('PARENT_ALREADY_SUPERSEDED');
   const ancestorChain=[], ancVisited=new Set();
   let ancId=s.parentTaskId||null;
   while(ancId){
     if(ancVisited.has(ancId))throw Error('SEAL_CHAIN_CYCLE');ancVisited.add(ancId);
     const ae=existingSeals.get(ancId);if(!ae)throw Error('SEAL_LEDGER_MISSING:'+ancId);
     ancestorChain.push(ae);ancId=ae.parentControl.parentTaskId||null;
   }
   ancestorChain.reverse();
   const preEvidences=[];
   for(const ae of ancestorChain){
     const ap=readPlanRows(ae.parentTaskId).rows;
     for(let i=0;i<ae.seal.committedCount;i++)preEvidences.push({taskId:ae.parentTaskId,...oaCommitEvidence_(ae.parentControl,ap[i],readStaging,digest)});
   }
   for(let i=0;i<firstPending;i++)preEvidences.push({taskId:s.taskId,...oaCommitEvidence_(s,parentPlan[i],readStaging,digest)});
   const protectedDigest=digest(oaCanonical_(preEvidences));
   const sealBody={schema:1,parentTaskId:s.taskId,parentTaskHash:s.taskHash,parentPlanHash:s.planHash,childTaskId:task.taskId,childTaskHash:taskHash,childPlanHash,targetSession,previousSession,committedCount:firstPending,uncommittedStartSeq:firstPending,uncommittedCount:childPlan.length,protectedSymbolsCount:expectedProtectedSymbols,protectedCandles:cont.expectedProtectedCandles,baselineCandles:cont.expectedBaselineCandles,protectedDigest,reconciledInflight:null,dailyQuota:'DAILY_QUOTA_UNVERIFIED'};
   const seal={...sealBody,sealHash:digest(oaCanonical_(sealBody))};
   verifyProtectedChain({parentTaskId:s.taskId,childTaskId:task.taskId,targetSession,parentControl:s,seal});
   const execDay=vnDay(), dayKey='OHLC_V32_DAY_'+execDay;
   const prevDay=readPropJson(dayKey);
   if(prevDay!==null){validateScopedLedger(prevDay,'EXECUTION_DAY',execDay);if(oaCanonical_(prevDay.limits)!==oaCanonical_(task.executionDayLimits))throw Error('EXECUTION_DAY_LIMITS_MISMATCH');}
   const baseDay=prevDay||{schema:1,scope:'EXECUTION_DAY',calendarDay:execDay,dailyQuota:'DAILY_QUOTA_UNVERIFIED',limits:task.executionDayLimits,used:{executions:0,auth:0,ohlc:0,directory:0}};
   const prevSess=readPropJson(sessionKey);
   if(prevSess!==null){
     validateScopedLedger(prevSess,'TARGET_SESSION',null);
     const priorHandoff=prevSess.handoffs[s.taskId];
     if(priorHandoff){
       if(priorHandoff.childTaskId!==task.taskId)throw Error('PARENT_ALREADY_SUPERSEDED');
       if(priorHandoff.sealHash!==seal.sealHash||priorHandoff.childTaskHash!==taskHash)throw Error('HANDOFF_MANIFEST_MISMATCH');
     }
     for(const k of budgetKeys)if(task.sessionLimits[k]<prevSess.used[k])throw Error('SESSION_LIMIT_BELOW_USED:'+k);
   }
   const baseSess=prevSess?{...prevSess,limits:task.sessionLimits}:{schema:1,scope:'TARGET_SESSION',targetSession,previousSession,dailyQuota:'DAILY_QUOTA_UNVERIFIED',limits:task.sessionLimits,used:{executions:0,auth:0,ohlc:0,directory:0},seededTasks:[],handoffs:{}};
   const seededUsed={...baseSess.used}, seededTasks=baseSess.seededTasks.slice();
   if(!seededTasks.includes(s.taskId)){
     for(const k of budgetKeys)seededUsed[k]+=s.used[k];
     seededTasks.push(s.taskId);
   }
   if(!seededTasks.includes(task.taskId))seededTasks.push(task.taskId);
   for(const k of budgetKeys)if(seededUsed[k]>task.sessionLimits[k])throw Error('BUDGET_SESSION_'+k);
   const nextInitExecs=(baseSess.handoffs[s.taskId]?.initExecutions||0)+1;
   if(nextInitExecs>task.limits.executions)throw Error('BUDGET_executions');
   if(task.limits.ohlc<1)throw Error('BUDGET_ohlc');
   if(baseDay.used.executions>=baseDay.limits.executions)throw Error('BUDGET_EXECUTION_DAY_executions');
   if(baseDay.used.ohlc>=baseDay.limits.ohlc)throw Error('BUDGET_EXECUTION_DAY_ohlc');
   if(seededUsed.executions>=task.sessionLimits.executions)throw Error('BUDGET_SESSION_executions');
   if(seededUsed.ohlc>=task.sessionLimits.ohlc)throw Error('BUDGET_SESSION_ohlc');
   // H1a: Execution-day ledger; H1b: Target-session manifest; H2: Immutable task seal ledger; H3: Child plan; H4: Active control.
   dayLedger=writeScopedLedger(dayKey,prevDay,{...baseDay,used:{...baseDay.used,executions:baseDay.used.executions+1}},'EXECUTION_DAY',execDay);
   const handoffEntry={childTaskId:task.taskId,childTaskHash:taskHash,parentTaskHash:s.taskHash,parentPlanHash:s.planHash,childPlanHash,sealHash:seal.sealHash,protectedDigest,committedCount:firstPending,uncommittedCount:childPlan.length,protectedCandles:cont.expectedProtectedCandles,initExecutions:nextInitExecs};
   sessionLedger=writeScopedLedger(sessionKey,prevSess,{...baseSess,used:{...seededUsed,executions:seededUsed.executions+1},seededTasks,handoffs:{...baseSess.handoffs,[s.taskId]:handoffEntry}},'TARGET_SESSION',null);
   writeSealRow(s,seal);
   writeChildPlanIdempotent(childPlan);
   plan=loadPlan();
   const childCtl={schema:2,taskId:task.taskId,taskHash,targetSession,previousSession,limits:task.limits,used:{executions:nextInitExecs,auth:0,ohlc:0,directory:0},status:'RUNNING',phase:'ACTIVE',inflight:null,planCount:plan.length,planHash:childPlanHash,coverage:s.coverage??null,dailyQuota:'DAILY_QUOTA_UNVERIFIED',parentTaskId:s.taskId,parentTaskHash:s.taskHash,parentPlanHash:s.planHash,protectedCount:expectedProtectedSymbols,protectedCandles:cont.expectedProtectedCandles,baselineCandles:cont.expectedBaselineCandles,protectedDigest,sealHash:seal.sealHash};
   activateChildControl(childCtl,s,execDay);
   validatePlanScope();
   Logger.log(JSON.stringify({event:'V32_HANDOFF_ACTIVATED',parentTaskId:cont.parentTaskId,childTaskId:task.taskId,committedPreserved:firstPending,childPlanCount:plan.length,protectedCandles:cont.expectedProtectedCandles,executionDay:execDay,dailyQuota:'DAILY_QUOTA_UNVERIFIED'}));
 }else if(s.taskId===task.taskId){
   if(s.taskHash!==taskHash||s.phase!=='ACTIVE'||s.parentTaskId!==cont.parentTaskId||s.parentTaskHash!==cont.parentTaskHash||s.parentPlanHash!==cont.parentPlanHash)throw Error('ACTIVE_TASK_OR_PLAN_NOT_RECOVERABLE');
   plan=loadPlan();validatePlanScope();
   const admitted=oaAdmit_(s,plan,task,digest,lock.hasLock(),readStaging);
   reserveScopedExecution(admitted.next!==null);
   save(admitted.control);
 }else{
   const existingSeal=readSealLedger().byParent.get(cont.parentTaskId);
   const sessHandoff=readPropJson(sessionKey)?.handoffs?.[cont.parentTaskId];
   if((existingSeal&&existingSeal.childTaskId!==task.taskId)||(sessHandoff&&sessHandoff.childTaskId!==task.taskId))throw Error('PARENT_ALREADY_SUPERSEDED');
   throw Error('ACTIVE_TASK_OR_PLAN_NOT_RECOVERABLE');
 }
 try {
   if(plan.some(r=>r.status!=='COMMITTED'))ensureToken();
   for(const r of plan){
     if(r.status==='COMMITTED')continue;
     if(Date.now()>=deadline)throw Error('BUDGET_TIME');
     active=r.item;update(active);active=null;
   }
   rows=staging();plan=loadPlan();validatePlanScope();
   if(plan.some(r=>r.status!=='COMMITTED'))throw Error('INCOMPLETE_PLAN');
   const totals={FRESH:0,STALE:0,MISSING:0,NEEDS_REVIEW:0};let candles=0,qualified=0,eligible20=0,liquid20=0,positiveTrend=0;
   const byBoard={}, freshByBoard={HOSE:0,HNX:0,UPCOM:0};
   for(const rec of rows.values()){
     const status=rec.row[4],board=rec.row[1];totals[status]++;candles+=rec.candles.size;
     const b=byBoard[board]||(byBoard[board]={FRESH:0,STALE:0,MISSING:0,NEEDS_REVIEW:0});b[status]++;
     if(status==='FRESH')freshByBoard[board]++;
     const metrics=da5Price_([...rec.candles.values()],targetSession);
     if(status==='FRESH'&&metrics.medianVolume!=null){eligible20++;if(metrics.medianVolume>=DA5.minVolume)liquid20++;if(metrics.trend>0)positiveTrend++;}
     if(rec.row[8]==='RESEARCH_QUEUE')qualified++;
   }
   // COMPLETE denotes the plan's durable processing state, not acceptance of LIVE/EOD.
   // Independent acceptance must review the P4 interruption evidence, source session and coverage.
   const extraSummary=cont?{sessionProcessed:protectedSet.size+plan.length,protectedSymbolsPreserved:protectedSet.size,protectedCandlesPreserved:cont.expectedProtectedCandles,parentTaskId:cont.parentTaskId,dailyQuota:'DAILY_QUOTA_UNVERIFIED',sessionUsed:sessionLedger?.used??null,executionDayUsed:dayLedger?.used??null}:(hasScopedLimits?{dailyQuota:'DAILY_QUOTA_UNVERIFIED',sessionUsed:sessionLedger?.used??null,executionDayUsed:dayLedger?.used??null}:{});
   const historyPreserved=cont?cont.expectedBaselineCandles+task.expectedCandles:task.expectedCandles;
   const result={processed:plan.length,...extraSummary,totals,byBoard,freshByBoard,eligible20,liquid20,positiveTrend,qualified,uniqueCandles:candles,historyPreserved,duplicateKeys:0,coverage:s.coverage,used:s.used,runtimeMs:Date.now()-start,verdict:'PARTIAL',acceptance:'COLLECTOR_COMPLETE_AWAITING_ACCEPTANCE'};
   const {coverage,...summary}=result;save({...s,status:'COMPLETE',inflight:null,result:summary});
   Logger.log(JSON.stringify({event:'V32_COMPLETE',...result}));return result;
 }catch(error){
   // Do not replace uncertain durable state from a catch block. RUNNING is recoverable.
   Logger.log(JSON.stringify({event:'V32_STOP',reason:String(error.message).slice(0,200),used:s?.used,runtimeMs:Date.now()-start}));throw error;
 }
 }finally{lock.releaseLock();}
}
