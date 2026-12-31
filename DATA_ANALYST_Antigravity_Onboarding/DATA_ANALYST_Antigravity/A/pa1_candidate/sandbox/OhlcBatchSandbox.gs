/** SANDBOX adapter draft (V3.2a reviewer patch: snapshot readStaging; optional time-based P4). Replace OhlcBatchSandbox.gs only after independent review.
 * Requires unchanged OhlcRecoveryCore.v32.gs. No trigger or default LIVE entry.
 * task is explicitly authorized configuration; caller must confirm EOD readiness.
 * Initial migration from completed legacy checkpoint only; future V3.2 migration not implemented.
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
 const targetSession=task?.targetSession, previousSession=task?.previousSession;
 if(!task||!oaDay_(targetSession)||!oaDay_(previousSession)||previousSession>=targetSession||!/^OHLC_[A-Za-z0-9_-]{1,80}$/.test(task.taskId)||task.eodConfirmed!==true||!oaUInt_(task.maxSymbols)||task.maxSymbols<1||task.maxSymbols>192||!oaUInt_(task.expectedSymbols)||!oaUInt_(task.expectedCandles)||task.expectedSymbols>task.maxSymbols||oaCanonical_(task.limits)!==oaCanonical_({executions:2,auth:2,ohlc:200,directory:3})||!(task.interruptSeq===null||(oaUInt_(task.interruptSeq)&&task.interruptSeq<task.maxSymbols))||!(task.interruptAfterMs===undefined||(oaUInt_(task.interruptAfterMs)&&task.interruptAfterMs>=1000&&task.interruptAfterMs<=170000)))throw Error('TASK_CONFIG');
 const taskHash=digest(oaCanonical_(task));
 const columns=['symbol','board','attempt_day','saved_at','status','quotes_json','target','mode','filter','median20'];
 const pcols=['taskId','seq','item_json','status','commit_json'];
 const sh=book.getSheetByName('OHLC_BATCH_STAGING');
 if(!sh)throw Error('STAGING_MISSING');
 let ps=book.getSheetByName('OHLC_PLAN'), s=null, plan=[], planIndices=new Map(), active=null, networkStop=null,responseEvidence=null;
 const readControl=()=>{const raw=props.getProperty(key);return raw===null?null:JSON.parse(raw);};
 function save(next,prefetchedFresh){
   oaValidateControl_(next);
   if(!lock.hasLock())throw Error('LOCK_REQUIRED');
   const fresh=prefetchedFresh===undefined?readControl():prefetchedFresh;
   if(oaCanonical_(fresh)!==oaCanonical_(s))throw Error('CONTROL_CHANGED');
   if(fresh)for(const k of Object.keys(fresh.used))if(next.used[k]<fresh.used[k])throw Error('LEDGER_ROLLBACK');
   const raw=JSON.stringify(next);
   if(Utilities.newBlob(raw).getBytes().length>8000)throw Error('CONTROL_SIZE');
   props.setProperty(key,raw);
   const actual=readControl();if(oaCanonical_(actual)!==oaCanonical_(next))throw Error('CONTROL_READBACK');s=actual;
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
 function loadPlan(){
   if(!ps)throw Error('PLAN_MISSING');const all=ps.getDataRange().getValues();if(oaCanonical_(all[0])!==oaCanonical_(pcols))throw Error('PLAN_SCHEMA');
   const out=[];planIndices=new Map();
   for(let i=1;i<all.length;i++){
     const a=all[i];if(a[0]!==task.taskId)continue;
     const item=JSON.parse(a[2]);if(a[1]!==item.seq||planIndices.has(item.seq))throw Error('PLAN_SEQ');
     out.push({taskId:a[0],item,status:a[3],commit:a[4]===''?null:JSON.parse(a[4])});planIndices.set(item.seq,i+1);
   }return out.sort((a,b)=>a.item.seq-b.item.seq);
 }
 function planCells(r){return [r.taskId,r.item.seq,JSON.stringify(r.item),r.status,r.commit?JSON.stringify(r.commit):''];}
 function writeCommit(r){
   const range=ps.getRange(planIndices.get(r.item.seq),1,1,5), expected=planCells(r);
   range.setValues([expected]);SpreadsheetApp.flush();if(oaCanonical_(range.getValues()[0])!==oaCanonical_(expected))throw Error('PLAN_COMMIT_READBACK');
 }
 function validatePlanScope(){
   if(plan.length>task.maxSymbols||plan.filter(r=>r.item.lane==='INHERITED').length!==task.expectedSymbols||plan.reduce((n,r)=>n+r.item.baselineDays.length,0)!==task.expectedCandles)throw Error('PLAN_SCOPE');
   const symbols=new Set(plan.map(r=>r.item.symbol));for(const symbol of rows.keys())if(!symbols.has(symbol))throw Error('STAGING_UNPLANNED_SYMBOL');
   oaValidatePlan_(s,plan,digest,readStaging);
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
   const fresh=readControl();if(oaCanonical_(fresh)!==oaCanonical_(s))throw Error('CONTROL_CHANGED');
   save(oaReserve_(fresh,auth?'auth':ohlc?'ohlc':'directory',inflight,plan,digest,readStaging),fresh);
   const at=Date.now(), response=UrlFetchApp.fetch(url,{...opts,followRedirects:false,muteHttpExceptions:true});
   const httpMs=Date.now()-at;if(ohlc)activeHttpMs+=httpMs;
   const http=response.getResponseCode();const quota=Object.fromEntries(Object.entries(response.getAllHeaders()).filter(([k])=>/^x-ratelimit-/i.test(k)).map(([k,v])=>[k.toLowerCase(),v]));
   let payload;try{payload=JSON.parse(response.getContentText());}catch(_){payload=null;}
   responseEvidence={http,code:payload?.code??null,rows:Array.isArray(payload?.data)?payload.data.length:null,quota};
   Logger.log(JSON.stringify({kind:auth?'auth':ohlc?'ohlc':'directory',inflight,ms:Date.now()-at,...responseEvidence}));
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
   save({schema:2,taskId:task.taskId,taskHash,targetSession,previousSession,limits:task.limits,used:{executions:1,auth:0,ohlc:0,directory:0},status:'RUNNING',phase:'BUILDING',inflight:null,planCount:0,planHash:null});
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
   const admitted=oaAdmit_(s,plan,task,digest,lock.hasLock(),readStaging);save(admitted.control);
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
   const result={processed:plan.length,totals,byBoard,freshByBoard,eligible20,liquid20,positiveTrend,qualified,uniqueCandles:candles,historyPreserved:task.expectedCandles,duplicateKeys:0,coverage:s.coverage,used:s.used,runtimeMs:Date.now()-start,verdict:'PARTIAL',acceptance:'COLLECTOR_COMPLETE_AWAITING_ACCEPTANCE'};
   const {coverage,...summary}=result;save({...s,status:'COMPLETE',inflight:null,result:summary});
   Logger.log(JSON.stringify({event:'V32_COMPLETE',...result}));return result;
 }catch(error){
   // Do not replace uncertain durable state from a catch block. RUNNING is recoverable.
   Logger.log(JSON.stringify({event:'V32_STOP',reason:String(error.message).slice(0,200),used:s?.used,runtimeMs:Date.now()-start}));throw error;
 }
 }finally{lock.releaseLock();}
}
