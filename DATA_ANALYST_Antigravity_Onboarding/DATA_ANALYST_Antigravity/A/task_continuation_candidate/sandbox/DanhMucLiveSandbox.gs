function nghiemThuDanhMucLive() {
 const props=PropertiesService.getScriptProperties(), lock=LockService.getScriptLock(); lock.waitLock(5000);
 try {
 const key='SSI_LIVE_20261125', previous=props.getProperty(key); if(previous){console.log(previous);return;}
 const apiKey=props.getProperty('SSI_API_KEY'), apiSecret=props.getProperty('SSI_API_SECRET');
 const report={keyPresent:!!(apiKey||'').trim(),secretPresent:!!(apiSecret||'').trim(),requests:[],coverage:[],planned:[],ohlc:0};
 if(!report.keyPresent||!report.secretPresent){console.log(JSON.stringify(report));return;}
 const base='https://api.ssi.com.vn', day=Utilities.formatDate(new Date(),'Asia/Ho_Chi_Minh','yyyy-MM-dd');
 function request(url, options, label){
 if(report.requests.some(x=>x.label===label))throw Error('Duplicate request');
 const event={label,time:new Date().toISOString()};report.requests.push(event);props.setProperty(key,JSON.stringify(report));
 const r=UrlFetchApp.fetch(url,Object.assign({},options,{followRedirects:false,muteHttpExceptions:true}));event.http=r.getResponseCode();event.quota={};for(const [k,v] of Object.entries(r.getAllHeaders()))if(/^x-ratelimit-(limit|remaining|reset)$/i.test(k))event.quota[k]=v;
 let b;try{b=JSON.parse(r.getContentText());}catch(_){} if(b&&!Array.isArray(b)){event.code=String(b.code??'').replace(/[^a-z0-9_-]/gi,'').slice(0,16);event.msg=String(b.msg||'').replaceAll(apiKey,'[redacted]').replaceAll(apiSecret,'[redacted]').replace(/[A-Za-z0-9._=-]{24,}/g,'[redacted]').slice(0,100);}
 if([401,403,429].includes(Number(event.code))||[401,403,429].includes(event.http))throw Error('Access stopped');return r;}
 function getToken(){const r=request(base+'/api/v3/auth/token',{method:'post',contentType:'application/json',payload:JSON.stringify({apiKey,apiSecret})},'TOKEN');if(r.getResponseCode()!==200)throw Error('Authentication');const b=JSON.parse(r.getContentText());const token=b.accessToken||b.data?.accessToken;if(!token)throw Error('Missing token');return token;}
 try{runDirectory();}finally{props.setProperty(key,JSON.stringify(report)); console.log(props.getProperty(key));}
 function runDirectory(){
  const DA5={boards:['HOSE','HNX','UPCOM'],maxCandidateFetches:8};
const SSI_EOD={baseUrl:base};let planned=[],session=false;
 const UrlFetchApp={fetch(url,opts){const board=DA5.boards.find(b=>url===base+'/api/v3/data/securitiesByBoard?board='+b);if(!board)throw Error('Unexpected endpoint');return request(url,opts,board);}};
  const da5Watchlist_=()=>[], da5MarketRows_=()=>new Map(),da5WatchSnapshot_=()=>[],da5Finance_=()=>new Map(),da5EvidenceTtm_=()=>new Map(),daIndexReadForDay_=()=>session?[{}]:[], PropertiesService={getScriptProperties:()=>({setProperty(){}})},daScanState_=()=>({runs:0,used:0}),daScanPersist_=()=>{},ssiGetToken_=getToken,da5OpenPriceCache_=()=>({entries:new Map()}),da5Price_=()=>({sma20:null});
  function da5CollectCandidates_(inventory,w,p,f,day,t,cache){planned=da5SelectMarketSymbols_(inventory,w,p,f,cache.entries,day);return {planned:planned.length};}
  function daScanCanResume_(state) {
  return !state.done && state.runs<2 && state.used<DA5.maxCandidateFetches;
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
const result=da5Snapshot_(day,true);report.priceStatus=result.status;report.planned=planned;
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
      const response = UrlFetchApp.fetch(url,{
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
  report.coverage=coverage.map(({msg,...safe})=>safe);return {inventory,coverage,allowOhlc:!stop};
}
function da5Snapshot_(day, scanOnly=false) {
  const watchlist = da5Watchlist_();
  const prices = da5MarketRows_();
  const watch = da5WatchSnapshot_(watchlist,prices,day);
  const finance = da5Finance_(day);
  let derived = new Map();
  try {
    derived = da5EvidenceTtm_(day);
    for (const [symbol,fact] of derived) {
      if (finance.has(symbol)) continue;
      if (fact.eps>0) finance.set(symbol,fact);
    }
  } catch (error) {
    Logger.log('DA5_FINANCE_EVIDENCE_UNAVAILABLE');
  }
  const indices = daIndexReadForDay_(day);
  const observedSession = indices.length>0 || [...prices.values()].some(rows=>rows.some(row=>row.day===day));
  let directory = {inventory:new Map(),coverage:DA5.boards.map(board=>({board,status:'DIRECTORY_NOT_REQUESTED',count:null}))};
  let collection={calls:0,attempted:0,updated:0,planned:0,stopped:false};
  const props = PropertiesService.getScriptProperties();
  const state=daScanState_(props,day);
  const canFetch=daScanCanResume_(state);
  if (!canFetch) {
    directory.coverage = DA5.boards.map(board=>({board,status:'SKIPPED_ALREADY_ATTEMPTED',count:0}));
  }
  if (canFetch) {
    // Reserve the day's bounded SSI fetches even if persisting the report later fails.
    state.runs++;
    daScanPersist_(state);
    props.setProperty('DA5_SSI_SCAN_DAY',day);
    try {
      const token = ssiGetToken_();
      if (state.plan) directory.inventory=new Map(state.plan.map(x=>[x.symbol,x]));
      else if (!state.directoryAttempted) {
        state.directoryAttempted=true;
        daScanPersist_(state);
        directory=da5Directory_(token);
        if (!directory.allowOhlc || !directory.inventory.size) collection.stopped=true;
      }
      try {
        if (!collection.stopped) {
        const cache = da5OpenPriceCache_(prices);
        collection = da5CollectCandidates_(directory.inventory,watchlist,prices,finance,day,token,cache,state);
        }
      } catch (error) {
        Logger.log('DA5_OHLC_CACHE_UNAVAILABLE');
        collection.stopped = true;
      }
    } catch (error) {
      Logger.log('DA5_DIRECTORY_UNAVAILABLE');
      directory.coverage = DA5.boards.map(board=>({board,status:'SOURCE_ERROR',count:0}));
    }
  }
  if (scanOnly) return {scanOnly:true,watch:[],indices:[],coverage:[],candidates:[],collection,status:observedSession?'PARTIAL':'NO_SAME_DAY_SOURCE'};
  const ranking = da5Rank_(directory.inventory,watchlist,prices,finance,day);
  const candidates = ranking.picked.map(item=>({...item,review:da5GeminiReview_(item,day,props),
    condition:'Đối chiếu giá không điều chỉnh và EPS TTM. Xác nhận báo giá lô lẻ, phí mua/bán và thuế trước khi cân nhắc.',
    risks:'Rủi ro dữ liệu điều chỉnh, chênh lệch lô lẻ, thanh khoản và định giá. Không có đảm bảo khớp hoặc giới hạn được lỗ.'}));
  return {watch,indices,candidates,apiCalls:collection.calls,collection,coverage:directory.coverage,
    rejections:ranking.evaluated.reduce((counts,item)=>{
      const reason = !item.equityEligible ? 'NON_EQUITY_OR_UNKNOWN' : !item.history.sma20 ? 'MISSING_CURRENT_20_SESSIONS' : !item.history.qualified ? 'PRICE_OR_VOLUME' : !item.fact ? 'MISSING_EPS' : !item.eligible ? 'VALUATION' : 'PASSED';
      counts[reason]=(counts[reason]||0)+1;
      return counts;
    },{}),
    derivedFinance:[...derived].map(([symbol,item])=>({symbol,...item})),
    geminiStatus:!candidates.length?
      (da5GeminiQuota_(day,props)?'SKIPPED_NO_QUALIFIED_CANDIDATES':'SKIPPED_NO_QUALIFIED_CANDIDATES; FREE_QUOTA_UNVERIFIED'):
      [...new Set(candidates.map(item=>item.review.status))].join(','),
    covered:directory.inventory.size,outside:ranking.evaluated.length,
    prices:ranking.evaluated.filter(item=>item.history.last?.day===day).map(item=>({
      symbol:item.symbol,board:item.board,...item.history.last,
      priceQualified:item.history.qualified,medianVolume:item.history.medianVolume??null,
      sma20:item.history.sma20??null,finance:item.fact??null,pe:item.pe
    })),
    scored:ranking.evaluated.filter(item=>Number.isFinite(item.history.sma20)&&item.fact).length,
    financeCount:ranking.evaluated.filter(item=>item.fact).length,
    status:observedSession?'PARTIAL':'NO_SAME_DAY_SOURCE'};
}
}
} finally {lock.releaseLock();}
}