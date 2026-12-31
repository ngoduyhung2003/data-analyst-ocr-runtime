/** DRAFT V3.2: pure coordination helpers for OhlcBatchSandbox.gs.
 * Not an entry point; no Google service access, no network, no production use.
 * SHA-256 injected by caller (Utilities.computeDigest or Node crypto).
 */
var OA_MAX_ATTEMPTS_PER_ROW = 3; // stop-safe bound; rows stay RETRYABLE, nothing is isolated
var OA_MAX_PAGES_PER_ATTEMPT = 4; // adapter must assert equality with SSI_HIST42.maxPages
function oaCanonical_(value) {
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return JSON.stringify(value);
  if (typeof value === 'number' && Number.isFinite(value)) return JSON.stringify(value);
  if (Array.isArray(value)) return '[' + value.map(oaCanonical_).join(',') + ']';
  if (value && Object.getPrototypeOf(value) === Object.prototype) return '{' + Object.keys(value).sort().map(k => JSON.stringify(k) + ':' + oaCanonical_(value[k])).join(',') + '}';
  throw Error('NON_CANONICAL_VALUE');
}
function oaDay_(d) {
  return typeof d === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0,10) === d;
}
function oaUInt_(n) { return Number.isSafeInteger(n) && n >= 0; }
function oaInherit_(prior, staging) {
  if (!prior || prior.done !== true) throw Error('PRIOR_NOT_COMPLETE');
  // Legacy arrays OR prior v2 plan supplied by caller after verified Sheets readback.
  if (!Array.isArray(prior.plan) || !Array.isArray(staging)) throw Error('PRIOR_SCHEMA');
  if (prior.newPlan != null && !Array.isArray(prior.newPlan)) throw Error('PRIOR_NEWPLAN_SCHEMA');
  const map = new Map(), seenRows = new Set();
  function add(s, b) {
    if (typeof s !== 'string' || !/^[A-Z][A-Z0-9]{2,13}$/.test(s) || !['HOSE','HNX','UPCOM'].includes(b)) throw Error('INVALID_SYMBOL_BOARD');
    if (map.has(s) && map.get(s).board !== b) throw Error('BOARD_CONFLICT:' + s);
    if (!map.has(s)) map.set(s,{symbol:s,board:b});
  }
  for (const x of prior.plan.concat(prior.newPlan || [])) add(x.symbol,x.board);
  for (const x of staging) {
    if (seenRows.has(x.symbol)) throw Error('DUPLICATE_STAGING_SYMBOL');
    seenRows.add(x.symbol); add(x.symbol,x.board);
  }
  return [...map.values()];
}
function oaMakeItem_(stock, quotes, target, previous, lane, seq, digest) {
  if (!oaDay_(target) || !oaDay_(previous) || previous >= target || !oaUInt_(seq)) throw Error('INVALID_PLAN_INPUT');
  if (!['INHERITED','NEW'].includes(lane) || !Array.isArray(quotes)) throw Error('INVALID_PLAN_INPUT');
  const sorted = quotes.slice().sort((a,b)=>a.day.localeCompare(b.day));
  const days = sorted.map(q=>q.day);
  if (days.some(d=>!oaDay_(d)||d>previous) || new Set(days).size!==days.length) throw Error('INVALID_BASELINE_DAYS');
  const last = days.length ? days[days.length-1] : null;
  if (lane === 'NEW' && days.length) throw Error('NEW_HAS_HISTORY');
  const from = last || new Date(Date.parse(target)-45*86400000).toISOString().slice(0,10);
  // Original candle subset, not an entire-row or prefix hash. Catchup may insert earlier dates.
  return {seq,symbol:stock.symbol,board:stock.board,lane,from,to:target,
    mode:!last?'BACKFILL':last<previous?'CATCHUP':'INCREMENTAL',lastCandleDate:last,
    baselineDays:days,baselineHash:digest(oaCanonical_(sorted))};
}
function oaCheckBaseline_(item, quotes, digest) {
  const map = new Map();
  for (const q of quotes) { if (!oaDay_(q.day) || q.day>item.to || map.has(q.day)) throw Error('STAGING_INTEGRITY'); map.set(q.day,q); }
  if (!item.baselineDays.every(d=>map.has(d))) return false;
  return digest(oaCanonical_(item.baselineDays.map(d=>map.get(d)))) === item.baselineHash;
}
function oaPlanHash_(plan,digest) {
  const items=plan.map((row,i)=>{
    const x=row.item;
    if (!x || x.seq!==i || !oaDay_(x.from) || !oaDay_(x.to) || x.from>x.to) throw Error('PLAN_ROW_INVALID');
    return x;
  });
  if (new Set(items.map(x=>x.symbol)).size!==items.length) throw Error('PLAN_DUPLICATE_SYMBOL');
  return digest(oaCanonical_(items));
}
function oaValidateControl_(s) {
  if (!s || s.schema!==2 || typeof s.taskId!=='string' || !s.taskId || !oaDay_(s.targetSession) || !oaDay_(s.previousSession) || s.previousSession>=s.targetSession) throw Error('CONTROL_SCHEMA');
  if (!['PLAN_WRITING','READY','RUNNING','PAUSED_SAFE','INTERRUPTED','COMPLETE','ABORTED'].includes(s.status)) throw Error('CONTROL_STATUS');
  if (!s.limits || !s.used) throw Error('CONTROL_BUDGET');
  for (const k of ['executions','auth','ohlc','directory']) {
    if (!oaUInt_(s.limits[k]) || !oaUInt_(s.used[k]) || s.used[k]>s.limits[k]) throw Error('CONTROL_BUDGET:'+k);
  }
  if (s.inflight!==null && (!s.inflight || !oaUInt_(s.inflight.seq) || typeof s.inflight.symbol!=='string' || (!oaUInt_(s.inflight.attempt) || s.inflight.attempt<1 || s.inflight.attempt>OA_MAX_ATTEMPTS_PER_ROW || !oaUInt_(s.inflight.page) || s.inflight.page<1 || s.inflight.page>OA_MAX_PAGES_PER_ATTEMPT))) throw Error('CONTROL_INFLIGHT');
  if (s.status==='READY' && s.inflight!==null) throw Error('READY_INFLIGHT');
  return s;
}
// Adapter contract: use freshly read rows at admission; keep the in-memory plan
// synchronized only after durable readback of a commit. Never regenerate baseline on resume.
function oaReserve_(s,kind,inflight,rows,digest,readStaging) {
  oaValidateControl_(s);
  if (s.status!=='RUNNING'||s.used.executions<1) throw Error('RESERVE_NOT_RUNNING');
  if (!['auth','ohlc','directory'].includes(kind)) throw Error('BUDGET_KIND');
  if (s.used[kind]>=s.limits[kind]) throw Error('BUDGET_'+kind);
  const next={...s,used:{...s.used,[kind]:s.used[kind]+1}};
  if (kind==='ohlc') {
    if (!Array.isArray(rows)||rows.length!==s.planCount) throw Error('RESERVE_PLAN_REQUIRED');
    const i=rows.findIndex(r=>r.status!=='COMMITTED');
    const row=rows[i];
    if (!inflight||!row?.item||inflight.seq!==i||row.item.seq!==i||inflight.symbol!==row.item.symbol) throw Error('INFLIGHT_ORDER');
    // F2: reserve must not trust a COMMITTED prefix that carries no evidence (shape only; content is verified at admission).
    for (let j=0;j<i;j++) { const p=rows[j]; if (!p||p.status!=='COMMITTED'||p.taskId!==s.taskId||!p.item||p.item.seq!==j||!p.commit||p.commit.seq!==j||p.commit.symbol!==p.item.symbol||!/^[a-f0-9]{64}$/.test(p.commit.rowHash||'')) throw Error('RESERVE_PREFIX_EVIDENCE'); }
    // V3.2: one attempt may consume up to four page reservations.
    const page=inflight.page===undefined?1:inflight.page;
    if (!oaUInt_(page)||page<1||page>OA_MAX_PAGES_PER_ATTEMPT) throw Error('PAGE_LIMIT');
    const retry=s.inflight!==null&&s.inflight.seq===i&&s.inflight.symbol===inflight.symbol;
    if (page>1&&(!retry||page!==s.inflight.page+1)) throw Error('PAGE_ORDER');
    const attempt=retry?s.inflight.attempt+(page===1?1:0):1;
    if (attempt>OA_MAX_ATTEMPTS_PER_ROW) throw Error('ATTEMPTS_ROW:'+row.item.symbol);
    if (s.inflight!==null && (s.inflight.seq!==i||s.inflight.symbol!==inflight.symbol)) {
      // Lazy clear: only the immediately preceding durable, verified commit.
      const prev=rows[i-1];
      if (i<1||s.inflight.seq!==i-1||prev?.status!=='COMMITTED'||prev.taskId!==s.taskId||prev.item?.seq!==i-1||prev.item?.symbol!==s.inflight.symbol||!prev.commit||typeof digest!=='function'||typeof readStaging!=='function') throw Error('INFLIGHT_NOT_RECONCILED');
      const actual=oaCommitEvidence_(s,prev,readStaging,digest);
      if (oaCanonical_(prev.commit)!==oaCanonical_(actual)) throw Error('COMMIT_INTEGRITY');
    }
    oaLedgerFloor_(s,rows);
    next.inflight={seq:i,symbol:row.item.symbol,attempt,page};
  }
  return oaValidateControl_(next); // caller MUST persist+read back before side effect
}
// Return canonical evidence from the ACTUAL 10-cell staging row, not a supplied hash.
// readStaging is injected; SANDBOX adapter must return a fresh readback or a cache
// populated from it, and null only for an actually absent symbol.
function oaStagingEvidence_(item,readStaging,digest,hashRow=false) {
  if (typeof readStaging!=='function') throw Error('STAGING_READER_REQUIRED');
  const row=readStaging(item.symbol);
  if (row===null) {
    if (item.lane==='INHERITED'||item.baselineDays.length) throw Error('STAGING_ROW_MISSING');
    return {row:null,hash:null};
  }
  if (!Array.isArray(row)||row.length!==10||row[0]!==item.symbol||row[1]!==item.board||typeof row[5]!=='string') throw Error('STAGING_ROW_SCHEMA');
  let quotes;
  try { quotes=JSON.parse(row[5]); } catch (_) { throw Error('STAGING_QUOTES_SCHEMA'); }
  if (!Array.isArray(quotes)) throw Error('STAGING_QUOTES_SCHEMA');
  if (!oaCheckBaseline_(item,quotes,digest)) throw Error('BASELINE_MISMATCH:'+item.symbol);
  if (!hashRow) return {row,hash:null,quotes};
  // Sheets getValues may yield a Date in saved_at; normalize that cell only.
  // Do not silently coerce other cells, e.g. median20 or target/session.
  const canonicalRow=row.slice();
  if (canonicalRow[3] instanceof Date) {
    if (!Number.isFinite(canonicalRow[3].getTime())) throw Error('STAGING_TIMESTAMP_INVALID');
    canonicalRow[3]=canonicalRow[3].toISOString();
  }
  if (typeof canonicalRow[3]!=='string'||!Number.isFinite(Date.parse(canonicalRow[3]))||new Date(canonicalRow[3]).toISOString()!==canonicalRow[3]) throw Error('STAGING_TIMESTAMP_INVALID');
  if (canonicalRow[9]!==''&&(typeof canonicalRow[9]!=='number'||!Number.isFinite(canonicalRow[9])||canonicalRow[9]<0)) throw Error('STAGING_MEDIAN_INVALID');
  return {row,hash:digest(oaCanonical_(canonicalRow)),quotes};
}
function oaCommitEvidence_(s,r,readStaging,digest) {
  const e=oaStagingEvidence_(r.item,readStaging,digest,true);
  if (!e.row||e.row[6]!=='D:'+s.targetSession||e.row[2]!=='D:'+s.targetSession||!['FRESH','STALE','MISSING','NEEDS_REVIEW'].includes(e.row[4])) throw Error('COMMIT_STAGING_SCOPE');
  const fresh=e.quotes.some(q=>q.day===s.targetSession);
  if ((e.row[4]==='FRESH'&&!fresh)||(e.row[4]==='STALE'&&(!e.quotes.length||fresh))||(e.row[4]==='MISSING'&&e.quotes.length)) throw Error('COMMIT_STAGING_QUALITY');
  return {seq:r.item.seq,symbol:r.item.symbol,targetSession:s.targetSession,rowHash:e.hash};
}
function oaValidatePlan_(s,rows,digest,readStaging) {
  oaValidateControl_(s);
  if (!Array.isArray(rows)||!oaUInt_(s.planCount)||rows.length!==s.planCount||!rows.every(r=>r&&r.item&&r.taskId===s.taskId&&r.item.to===s.targetSession)||oaPlanHash_(rows,digest)!==s.planHash) throw Error('PLAN_INTEGRITY');
  let sawPending=false, sawNew=false;
  for (const r of rows) {
    if (!['PENDING','RETRYABLE','COMMITTED'].includes(r.status)) throw Error('PLAN_STATUS');
    const days=r.item.baselineDays;
    if (!Array.isArray(days)||days.some((d,i)=>!oaDay_(d)||d>s.previousSession||(i>0&&days[i-1]>=d))||!/^([a-f0-9]{64})$/.test(r.item.baselineHash||'')) throw Error('BASELINE_SCHEMA');
    const last=days.length?days[days.length-1]:null;
    const expFrom=last||new Date(Date.parse(s.targetSession)-45*86400000).toISOString().slice(0,10);
    const expMode=!last?'BACKFILL':last<s.previousSession?'CATCHUP':'INCREMENTAL';
    if (r.item.lastCandleDate!==last||r.item.from!==expFrom||r.item.mode!==expMode) throw Error('PLAN_ITEM_INCONSISTENT');
    if (r.item.lane==='NEW') sawNew=true;
    else if (r.item.lane!=='INHERITED'||sawNew) throw Error('PLAN_ORDER');
    if (r.status==='COMMITTED') {
      if (s.status==='READY'||sawPending||!r.commit||!/^([a-f0-9]{64})$/.test(r.commit.rowHash||'')) throw Error('COMMIT_INTEGRITY');
      const actual=oaCommitEvidence_(s,r,readStaging,digest);
      if (oaCanonical_(r.commit)!==oaCanonical_(actual)) throw Error('COMMIT_INTEGRITY');
    } else { sawPending=true; oaStagingEvidence_(r.item,readStaging,digest); }
  }
  const first=rows.findIndex(x=>x.status!=='COMMITTED');
  if (s.inflight!==null) {
    const r=rows[s.inflight.seq];
    if (!r||r.item.symbol!==s.inflight.symbol) throw Error('INFLIGHT_MISMATCH');
    const next=first===-1?rows.length:first;
    if (r.status==='COMMITTED' ? s.inflight.seq!==next-1 : s.inflight.seq!==next) throw Error('INFLIGHT_ORDER');
    if (s.status==='PAUSED_SAFE'&&r.status!=='COMMITTED') throw Error('PAUSED_WITH_INFLIGHT'); // F5
  }
  oaLedgerFloor_(s,rows);
  return true;
}
// Lower bound only; cannot prove monotonicity across a consistent old snapshot.
function oaLedgerFloor_(s,rows) {
  let floor=rows.filter(x=>x.status==='COMMITTED').length;
  if (s.inflight!==null) {
    const r=rows[s.inflight.seq];
    if (!r||r.item.symbol!==s.inflight.symbol) throw Error('INFLIGHT_MISMATCH');
    // If already committed, its first request is included in the prefix count.
    floor+=s.inflight.attempt-1+s.inflight.page-(r.status==='COMMITTED'?1:0);
  }
  if (s.used.ohlc<floor) throw Error('LEDGER_BELOW_COMMITS');
}
function oaAdmit_(s,rows,task,digest,lockHeld,readStaging) {
  if (lockHeld!==true) throw Error('LOCK_REQUIRED');
  oaValidateControl_(s);
  if (!task||s.taskId!==task.taskId||s.targetSession!==task.targetSession||s.previousSession!==task.previousSession||oaCanonical_(s.limits)!==oaCanonical_(task.limits)) throw Error('TASK_MISMATCH');
  if (!['READY','RUNNING','PAUSED_SAFE','INTERRUPTED'].includes(s.status)) throw Error('CHECKPOINT_STATE');
  oaValidatePlan_(s,rows,digest,readStaging);
  const first=rows.find(r=>r.status!=='COMMITTED');
  // Finalization may write state, so it also consumes an admitted execution.
  if (s.used.executions>=s.limits.executions) throw Error('BUDGET_executions');
  if (first && s.used.ohlc>=s.limits.ohlc) throw Error('BUDGET_ohlc');
  const action=!first?'FINALIZE_NO_NETWORK':s.status==='RUNNING'||s.status==='INTERRUPTED'?'RESUME_AFTER_INTERRUPT':s.status==='PAUSED_SAFE'?'RESUME_CLEAN':'START';
  const inflight=s.inflight!==null&&rows[s.inflight.seq].status==='COMMITTED'?null:s.inflight;
  const control=oaValidateControl_({...s,status:'RUNNING',used:{...s.used,executions:s.used.executions+1},inflight});
  return {action,next:first?first.item.seq:null,control}; // persist+readback before side effects
}
