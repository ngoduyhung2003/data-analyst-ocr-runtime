function kiemTraPdfHpgV6(){
  const lock=LockService.getScriptLock();lock.waitLock(10000);
  try{return da6HistoricalPdf_();}finally{lock.releaseLock();}
}
function da6HistoricalPdf_(){
  const version='layout-1', key='HPG_FY2025_LAYOUT', props=PropertiesService.getScriptProperties();
  const day=daNow_().slice(0,10), state=JSON.parse(props.getProperty(key)||'{}');
  if(state.status==='SUCCESS'){Logger.log('SUCCESS cached http=0');return;}
  if(state.status==='PERMANENT_BLOCKED' && state.version===version){Logger.log('PERMANENT_BLOCKED http=0');return;}
  const attempts=state.day===day?Number(state.attempts):0;
  if(attempts>=2){Logger.log('RETRYABLE_FAILURE DAILY_LIMIT http=0');return;}
  function save(status,details){props.setProperty(key,JSON.stringify({version,day,attempts:attempts+1,status,details}));Logger.log(status+' '+details);}
  save('RETRYABLE_FAILURE','attempt reserved');
  const auth={Authorization:'Bearer '+ScriptApp.getOAuthToken()};
  const capability=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/about?fields=importFormats',{headers:auth,muteHttpExceptions:true,followRedirects:false});
  Logger.log('DRIVE_IMPORT_CAPABILITY HTTP '+capability.getResponseCode());
  const url='https://file.hoaphat.com.vn/hoaphat-com-vn/2026/04/annual-report-2025-hpg.pdf';
  const response=UrlFetchApp.fetch(url,{muteHttpExceptions:true,followRedirects:false});
  Logger.log('PDF HTTP '+response.getResponseCode());
  if(response.getResponseCode()!==200)return save('RETRYABLE_FAILURE','source unavailable');
  const raw=response.getContentText('ISO-8859-1');
  if(!raw.startsWith('%PDF-'))return save('PERMANENT_BLOCKED','source is not PDF');
  const deadline=Date.now()+35000;
  let samples=[],streams=0,fonts=0,matrices=0;
  for(const m of raw.matchAll(/<<(?!<)([^<>]{0,1000})>>\s*stream\r?\n/g)){
    if(Date.now()>deadline)return save('RETRYABLE_FAILURE','time budget');
    const len=Number((m[1].match(/\/Length\s+(\d+)\s*(?=\/|$)/)||[])[1]);
    if(!len||len>500000||m[1].includes('/Image'))continue;
    const start=m.index+m[0].length;let data=raw.substr(start,len);
    try{if(m[1].includes('/FlateDecode'))data=pako.inflate(data,{to:'string'});}catch(err){continue;}
    if(/beginbf(?:char|range)/.test(data))fonts++;
    if(!/\bBT\b/.test(data))continue;
    streams++;matrices+=(data.match(/\bTm\b/g)||[]).length;
    if(samples.length<1 && /\bTm\b/.test(data))samples.push(data.slice(data.indexOf('BT'),data.indexOf('BT')+180));
  }
  Logger.log('LAYOUT streams='+streams+' cmap='+fonts+' matrices='+matrices+' sample='+samples.join(''));
  save('PERMANENT_BLOCKED','layout not validated for this parser revision');
}
// V6: Public disclosure discovery. A link is not a verified financial fact.
function da6Discover_(day) {
  const sources=[['FPT','fpt.com','https://fpt.com/en/ir/information-disclosures'],['HPG','hoaphat.com.vn','https://www.hoaphat.com.vn/quan-he-co-dong/bao-cao-tai-chinh'],['ACB','acb.com.vn','https://acb.com.vn/nha-dau-tu/bao-cao-tai-chinh']];
  const sheet=da5DataSheet_('Research_Status',['day','symbol','status','http_attempts','source_url','details'],true);
  const previous=sheet.getDataRange().getDisplayValues();
  const evidence=da5DataSheet_('Finance_Evidence',DA5_EVIDENCE_COLUMNS,true);
  const ids=new Set(evidence.getDataRange().getDisplayValues().map(r=>r[0]));
  for(const [symbol,domain,url] of sources){
    if(previous.some(r=>r[0].slice(0,10)===day && r[1]===symbol)) continue;
    const row=sheet.getLastRow()+1;
    sheet.getRange(row,1,1,6).setNumberFormat('@').setValues([[day,symbol,'RUNNING','1',url,'']]);
    SpreadsheetApp.flush();
    try {
      const response=UrlFetchApp.fetch(url,{muteHttpExceptions:true,followRedirects:false});
      const http=response.getResponseCode();
      const links=new Set();
      if(http===200){
        for(const m of response.getContentText().matchAll(/href=["']([^"'<>]+)["']/gi)){
          let link=m[1].replace(/&amp;/g,'&');
          if(link.startsWith('/')&&!link.startsWith('//')) link='https://'+url.split('/')[2]+link;
          const host=(link.match(/^https:\/\/([a-z0-9.-]+)\//i)||[])[1];
          if(!host || !(host===domain||host.endsWith('.'+domain)) || !/\.(pdf|xlsx?|xbrl)(?:$|\?)/i.test(link) || !/hop[-_% ]*nhat|consolidated/i.test(link)) continue;
          links.add(link);
        }
      }
      let added=0;
      for(const link of [...links].slice(0,20)){
        const id='DISC:'+symbol+':'+Utilities.base64EncodeWebSafe(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,link));
        if(ids.has(id)) continue;
        evidence.appendRow([id,symbol,'','','','CONSOLIDATED','','','',link,url,'UNVERIFIED','Discovered '+day+'; period, publication and figures pending']);ids.add(id);added++;
      }
      const status=http!==200?'BLOCKED':links.size?'NEEDS_REVIEW':'PARTIAL';
      const detail='HTTP '+http+'; links='+links.size+'; added='+added;
      sheet.getRange(row,3).setValue(status);sheet.getRange(row,6).setValue(detail);
      Logger.log('DA6_IR '+symbol+' '+status+' '+detail);
    } catch(e){sheet.getRange(row,3).setValue('BLOCKED');sheet.getRange(row,6).setValue('Fetch or evidence write failed');}
  }
}
function kiemTraNguonBctcV6(){
  const lock=LockService.getScriptLock();lock.waitLock(10000);
  try{da6Discover_(daNow_().slice(0,10));}finally{lock.releaseLock();}
}
function kiemTraNguonV51() {
  const token=ssiGetToken_();
  const requests=[['SSI_V3',SSI_EOD.baseUrl+'/api/v3/data/securitiesSummary?tradingDate=2026%2F11%2F20',{Authorization:'Bearer '+token}],['SSI_V2','https://fc-data.ssi.com.vn/api/v2/Market/DailyStockPrice?fromDate=20%2F11%2F2026&toDate=20%2F11%2F2026&pageIndex=1&pageSize=10',{}]];
  for (const [name,url,headers] of requests) {
    const r=UrlFetchApp.fetch(url,{headers,followRedirects:false,muteHttpExceptions:true});
    let body={}; try { body=JSON.parse(r.getContentText())||{}; } catch (_) {}
    const data=Array.isArray(body)?body:body.data;
    Logger.log(name+' HTTP='+r.getResponseCode()+' rows='+(Array.isArray(data)?data.length:0)+' status='+String(body.status||'').slice(0,12));
  }
}
function kiemTraV51MoPhong() {
  const symbols='AAA AAN AAS ADC AAM AAH ALT FPT HPG TCB MBB VCB VND SSI VCI DXG GAS VHC DGC GMD PNJ VTP PVS SHS BSR HAH HDC FRT VRE PLX'.split(' ');
  const directory=new Map(symbols.map((s,i)=>[s,{symbol:s,board:DA5.boards[i%3],equityEligible:true}]));
  const cache=new Map();
  for(const day of ['2026-11-20','2026-11-23','2026-11-24']) {
    const picked=da5SelectMarketSymbols_(directory,['FPT'],new Map(),new Map(),cache,day);
    if(picked.length!==8 || picked.includes('FPT') || picked.some(s=>cache.has(s))) throw new Error('Rotation failed');
    picked.forEach(s=>cache.set(s,{attempt:day}));
    Logger.log('V51_SIM '+day+' '+picked.join(','));
  }
}
const DA5 = Object.freeze({
  boards: ['HOSE','HNX','UPCOM'],
  capital: 280000,
  warningLoss: 28000,
  maxLoss: 42000,
  minVolume: 50000,
  maxPe: 25,
  maxFinalists: 3,
  maxCandidateFetches: 8,
  lotRules: 'https://www.ssi.com.vn/khach-hang-ca-nhan/quy-dinh-giao-dich/quy-dinh-giao-dich-co-phieu',
  directorySource: 'https://developers.ssi.com.vn/en/docs/api-reference/data-securitiesByBoard',
  columns: ['scan_id','trade_date','retrieved_at','record_type','symbol','exchange','status',
    'source_url','details_json']
});

function da5Watchlist_() {
  const sheet = daBook_().getSheetByName('Watchlist');
  if (!sheet) throw new Error('DA5_WATCHLIST_MISSING');
  const count = sheet.getLastRow() - 5;
  if (count < 1) return [];
  const symbols = new Set();
  for (const [cell] of sheet.getRange(6,1,count,1).getDisplayValues()) {
    try {
      const symbol = ssiSafeSymbol_(cell);
      if (symbol) symbols.add(symbol);
    } catch (error) {
      Logger.log('DA5_WATCHLIST_INVALID_SYMBOL');
    }
  }
  return [...symbols];
}

function da5WatchBatch_(symbols, day, limit) {
  if (symbols.length <= limit) return symbols;
  const dayNumber = Date.parse(day+'T00:00:00Z') / 86400000;
  const start = (dayNumber * limit) % symbols.length;
  return symbols.concat(symbols).slice(start,start+limit);
}

function da5Directory_(token) {
  const inventory = new Map();
  const coverage = [];
  let stop = false;
  for (const board of DA5.boards) {
    if (stop) {
      coverage.push({board, status:'SKIPPED_QUOTA', count:0});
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
      if (status!==200) {
        coverage.push({board,status:'HTTP_'+status,count:0});
        continue;
      }
      const body = JSON.parse(response.getContentText());
      const data = Array.isArray(body) ? body : body.data;
      if (!Array.isArray(data) || !data.length) throw new Error('EMPTY_DIRECTORY');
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
      coverage.push({board,status:symbols.size?'RECEIVED':'EMPTY',count:symbols.size});
    } catch (error) {
      coverage.push({board,status:'SOURCE_ERROR',count:0});
      stop = true;
    }
  }
  return {inventory,coverage};
}

function da5Finance_(day) {
  const sheet = daBook_().getSheetByName('Finance_Data');
  const records = new Map();
  if (!sheet || sheet.getLastRow()<2) return records;
  const earliest = new Date(Date.parse(day+'T00:00:00Z')-183*86400000).toISOString().slice(0,10);
  const conflicts = new Set();
  for (const row of sheet.getRange(2,1,sheet.getLastRow()-1,14).getValues()) {
    const [id,raw,period,end,published,scope,metric,value,unit,,url,,status] = row;
    const symbol = String(raw||'').trim().toUpperCase();
    const periodEnd = daAiDate_(end);
    const publishedAt = daAiDate_(published);
    const eps = daAiNumber_(value);
    const source = String(url||'');
    if (!id || !/^[A-Z][A-Z0-9]{2,13}$/.test(symbol) || !periodEnd || !publishedAt ||
        periodEnd<earliest || periodEnd>publishedAt || publishedAt>day ||
        String(scope).toUpperCase()!=='CONSOLIDATED' || eps===null || eps<=0 ||
        !/^https:\/\//i.test(source) ||
        !['VERIFIED','SOURCE_CHECKED_NEEDS_SECONDARY_REVIEW'].includes(status) ||
        metric!=='EPS_TTM' || unit!=='VND_PER_SHARE') continue;
    const previous = records.get(symbol);
    if (!previous || periodEnd>previous.periodEnd) {
      records.set(symbol,{id:String(id),period:String(period),periodEnd,publishedAt,eps,url:source,status});
      conflicts.delete(symbol);
    } else if (periodEnd===previous.periodEnd && eps!==previous.eps) {
      conflicts.add(symbol);
    }
  }
  for (const symbol of conflicts) records.delete(symbol);
  return records;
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

function da5Rank_(directory, watchlist, prices, finance, day) {
  const excluded = new Set(watchlist);
  const evaluated = [];
  for (const [symbol,listing] of directory) {
    if (excluded.has(symbol) || listing.board==='AMBIGUOUS') continue;
    const history = da5Price_(prices.get(symbol)||[],day);
    const fact = listing.equityEligible===false ? null : finance.get(symbol);
    const pe = fact && history.last && history.last.day===day ? history.last.close/fact.eps : null;
    const eligible = Boolean(history.qualified && pe>0 && pe<=DA5.maxPe);
    evaluated.push({...listing,history,fact,pe,eligible});
  }
  const picked = evaluated.filter(row=>row.eligible).sort((a,b)=>
    b.history.trend-a.history.trend || a.pe-b.pe ||
    b.history.medianVolume-a.history.medianVolume || a.symbol.localeCompare(b.symbol)
  ).slice(0,DA5.maxFinalists);
  return {evaluated,picked};
}

function da5MarketRows_() {
  const sheet = ssiMarketSheet_();
  const rows = new Map();
  const count = sheet.getLastRow()-1;
  if (count<1) return rows;
  for (const row of sheet.getRange(2,1,count,20).getValues()) {
    const symbol = String(row[2]||'').trim().toUpperCase();
    if (!symbol) continue;
    if (!rows.has(symbol)) rows.set(symbol,[]);
    rows.get(symbol).push({id:String(row[0]),day:daAiDate_(row[1]),
      close:daAiNumber_(row[8]),volume:daAiNumber_(row[9]),source:String(row[12]),
      url:String(row[13]),retrieved:String(row[15]),status:String(row[16]).trim().toUpperCase()});
  }
  return rows;
}

function da5GetScanSheet_() {
  const book = daBook_();
  const sheet = book.getSheetByName('Market_Scan') || book.insertSheet('Market_Scan');
  const range = sheet.getRange(1,1,1,DA5.columns.length);
  if (sheet.getLastRow()===0) range.setValues([DA5.columns]);
  else if (range.getDisplayValues()[0].some((label,i)=>label!==DA5.columns[i])) {
    throw new Error('DA5_MARKET_SCAN_SCHEMA');
  }
  return sheet;
}

function da5GeminiQuota_(day, props) {
  const quota = Number(props.getProperty('DA5_GEMINI_FREE_RPD'));
  const expires = props.getProperty('DA5_GEMINI_FREE_VERIFIED_UNTIL') || '';
  const model = props.getProperty('DA5_GEMINI_FREE_MODEL');
  const project = props.getProperty('DA5_GEMINI_FREE_PROJECT_ID') || '';
  return Number.isInteger(quota) && quota>0 && /^\d{4}-\d{2}-\d{2}$/.test(expires) &&
    day<=expires && model===DA.model && /^[a-z][a-z0-9-]{4,28}[a-z0-9]$/.test(project) ? quota : 0;
}

function da5GeminiReview_(candidate, day, props) {
  const quota = da5GeminiQuota_(day,props);
  if (!quota) return {status:'SKIPPED_FREE_QUOTA_UNVERIFIED'};
  const dayKey = 'DA5_GEMINI_COUNTS';
  const prior = (props.getProperty(dayKey)||'').split('|');
  const used = prior[0]===day ? Number(prior[1]) : 0;
  if (prior[0]===day && (!Number.isInteger(used) || used<0)) return {status:'SKIPPED_COUNTER_INVALID'};
  if (used>=Math.min(quota,DA5.maxFinalists)) return {status:'SKIPPED_DAILY_BUDGET'};
  props.setProperty(dayKey,day+'|'+(used+1));
  try {
    const ai = daAiRequest_('Chỉ nêu luận điểm nghiên cứu, rủi ro và điều kiện cần xác minh cho ứng viên đã chọn. Không nhận định mua hoặc bán.',{
      kind:'STOCK_ANALYSIS', symbol:candidate.symbol, generatedAt:day,
      asOf:day, priceStatus:candidate.history.last.status, financeStatus:candidate.fact.status,
      publicEvidence: {
        price: {close:candidate.history.last.close,ma20:candidate.history.sma20,
          medianVolume:candidate.history.medianVolume,sourceUrl:candidate.history.last.url},
        valuation:{pe:candidate.pe,epsTtm:candidate.fact.eps,sourceUrl:candidate.fact.url,
          periodEnd:candidate.fact.periodEnd,publishedAt:candidate.fact.publishedAt}
      }
    });
    daFq45GuardDraft_(ai);
    return {status:'UNVERIFIED',summary:ai.summary.slice(0,600),risks:ai.risks.slice(0,600)};
  } catch (error) {
    // Dừng các ứng viên còn lại trong ngày nếu dịch vụ có lỗi.
    props.setProperty(dayKey,day+'|'+Math.min(quota,DA5.maxFinalists));
    Logger.log('DA5_GEMINI_STOPPED');
    return {status:'GEMINI_ERROR'};
  }
}

const DA5_PRICE_COLUMNS = ['symbol','exchange','attempt_day','last_saved_at','status','quotes_json'];
const DA5_EVIDENCE_COLUMNS = ['evidence_id','symbol','period_start','period_end','published_at','scope',
  'earnings_vnd','weighted_shares','share_basis','report_url','source_location','verification_status','notes'];

function da5DataSheet_(name, columns, create) {
  const book = daBook_();
  let sheet = book.getSheetByName(name);
  if (!sheet && create) sheet = book.insertSheet(name);
  if (!sheet || (!create && sheet.getLastRow()===0)) return null;
  const range = sheet.getRange(1,1,1,columns.length);
  if (sheet.getLastRow()===0 && create) range.setValues([columns]);
  else if (range.getDisplayValues()[0].some((header,i)=>header!==columns[i])) {
    throw new Error('DA5_SCHEMA '+name);
  }
  return sheet;
}

function da5OpenPriceCache_(prices,create=true,inventory=null) {
  const sheet = da5DataSheet_('Market_Scan_OHLC',DA5_PRICE_COLUMNS,create);
  const entries = new Map();
  if(!sheet) return {sheet:null,entries};
  const size = sheet.getLastRow()-1;
  if (size>0) sheet.getRange(2,1,size,DA5_PRICE_COLUMNS.length).getValues().forEach((row,i)=>{
    const symbol = String(row[0]);
    if (!/^[A-Z][A-Z0-9]{2}$/.test(symbol)) return;
    if (entries.has(symbol)) throw new Error('DA5_DUPLICATE_PRICE_CACHE '+symbol);
    const quotes = JSON.parse(String(row[5]||'[]'));
    if (!Array.isArray(quotes)) throw new Error('DA5_INVALID_PRICE_CACHE '+symbol);
    entries.set(symbol,{row:i+2,board:String(row[1]),attempt:daAiDate_(row[2]),saved:String(row[3]||''),status:String(row[4]),quotes});
    if(!inventory || inventory.get(symbol)?.board===String(row[1])) da5MergeMarketQuotes_(prices,symbol,quotes);
  });
  return {sheet,entries};
}

function da5MergeMarketQuotes_(prices, symbol, quotes) {
  const original = prices.get(symbol)||[];
  const incomingIds = new Set(quotes.map(q=>q.id));
  // A VERIFIED original takes precedence. Keep independent conflicting rows for da5Price_.
  const verifiedDays = new Set(original.filter(q=>q.status==='VERIFIED').map(q=>q.day));
  const kept = original.filter(q=>q.status==='VERIFIED'||!incomingIds.has(q.id));
  prices.set(symbol,kept.concat(quotes.filter(q=>!verifiedDays.has(q.day))));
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

function da5CollectCandidates_(inventory, watchlist, prices, finance, day, token, cache, state) {
  let remaining = DA5.maxCandidateFetches-state.used;
  let allowed = true;
  let calls = 0;
  let attempted = 0;
  let updated = 0;
  let freshCount = 0, staleCount = 0, missingCount = 0;
  let stopReason = 'NONE';
  const started = Date.now();
  const window = ssiDateWindow_(new Date(),45);
  if (!state.plan) {
    state.plan=da5SelectMarketSymbols_(inventory,watchlist,prices,finance,cache.entries,day).map(symbol=>({symbol,board:inventory.get(symbol).board}));
    daScanPersist_(state);
  }
  if(state.plan.some(x=>!inventory.has(x.symbol)||inventory.get(x.symbol).board!==x.board)) throw new Error('DA5_PLAN_DIRECTORY_CONFLICT');
  const selected=state.plan.map(x=>x.symbol).filter(symbol=>!watchlist.includes(symbol) && !state.finished.includes(symbol));
  const trace = {day, run:(state.run || (state.run=Utilities.getUuid())), selected:selected.map(symbol=>({symbol,board:inventory.get(symbol).board,prior:cache.entries.has(symbol)})), requested:[], received:[], responses:[], saved:state.saved};
  Logger.log('V621_SELECTED '+JSON.stringify(trace));
  for (const symbol of selected) {
    if (!allowed || remaining<1) break;
    attempted++;
    const board = inventory.get(symbol).board;
    const previous = cache.entries.get(symbol);
    if(previous && previous.board!==board){
      stopReason='CACHE_EXCHANGE_CONFLICT'; allowed=false; break;
    }
    const recovered=previous?.attempt===day && previous.board===board &&
      ['PENDING','STALE','NO_DATA'].includes(previous.status);
    if(recovered && previous.status==='PENDING' && (!previous.saved?.startsWith(day)||!previous.quotes?.some(q=>q.day===day))){
      stopReason='CACHE_RECEIPT_INCONSISTENT';allowed=false;break;
    }
    if (recovered || (previous?.attempt===day && previous.quotes?.length && previous.saved?.startsWith(day))) {
      const history=da5Price_(prices.get(symbol)||[],day,true);
      const stage=(recovered && previous.status!=='PENDING')||history.last?.day!==day?'NO_SESSION_PRICE':history.medianVolume==null?'INSUFFICIENT_HISTORY':history.medianVolume<DA5.minVolume?'LOW_VOLUME':'RESEARCH_QUEUE';
      trace.saved.push({symbol,board,stage,asOf:history.last?.day||'',medianVolume:history.medianVolume??null,verification:history.last?.status||'',url:history.last?.url||''});
      state.published=false;
      // Prior receipt is same-day and exists in the sheet. Legacy rows with no
      // known status remain unclassified; never infer fresh from saved timestamp.
      if(previous.board===board && ['PENDING','STALE','NO_DATA'].includes(previous.status)){
        state.ohlcOutcomes=state.ohlcOutcomes||{};
        state.ohlcOutcomes[symbol]=previous.status;
      }
      state.finished.push(symbol);
      daScanPersist_(state);
      continue;
    }
    const stamp = daNow_()+' +07:00';
    let quotes = previous?.quotes||[];
    let saved = previous?.saved||'';
    let status = 'SOURCE_ERROR';
    try {
      const result = ssiGetOhlc_(symbol,token,window,response=>{

        const headers = response.getAllHeaders();
        const key = Object.keys(headers).find(name=>name.toLowerCase()==='x-ratelimit-remaining');
        const code = response.getResponseCode();
        const header=(name)=>{
          const k=Object.keys(headers).find(x=>x.toLowerCase()===name);
          return k?String(headers[k]).trim():'';
        };
        const integerHeader=(raw)=>/^\d+$/.test(raw)&&Number.isSafeInteger(Number(raw))?Number(raw):null;
        const raw = key ? String(headers[key]).trim() : '';
        const quota = integerHeader(raw);
        const quotaLimit=integerHeader(header('x-ratelimit-limit'));
        const resetRaw=header('x-ratelimit-reset');
        // Retain bounded printable time metadata only. Do not infer its time unit
        // or treat a cycle reset as a verified account daily quota.
        const quotaResetRaw=resetRaw && resetRaw.length<=80 && /^[A-Za-z0-9 ,.:+\/-]+$/.test(resetRaw)?resetRaw:null;
        stopReason = code===429?'HTTP_429':code!==200?'HTTP_'+code:
          !key?'QUOTA_HEADER_MISSING':quota===null?'QUOTA_HEADER_INVALID':quota===0?'QUOTA_REMAINING_ZERO':remaining<=0?'TASK_BUDGET_EXHAUSTED':'NONE';
        trace.responses.push({symbol,board,http:code,quotaLimit,quotaRemaining:quota,quotaResetRaw,stopReason});
        if (!key || quota===null || quota===0 || code===429 || (code>=400 && code<500)) {state.done=true; daScanPersist_(state);}
        allowed = stopReason==='NONE';
        return allowed;
      }, (event,page,http)=>{
        if (event==='REQUEST_ATTEMPTED') {
          if (state.used>=DA5.maxCandidateFetches) throw new Error('DA5_DAILY_LIMIT');
          state.used++;
          daScanPersist_(state);
          calls++;
          remaining--;
          trace.requested.push({symbol,board,page});
        }
        Logger.log(event+' '+JSON.stringify({run:trace.run,day,symbol,board,page,http,error:event==='HTTP_RESPONSE' && http===null?'NO_RESPONSE':undefined}));
      });
      const returned = [...new Set(result.candles.map(bar=>String(bar.symbol||'').trim().toUpperCase()))];
      Logger.log('RECEIVED '+JSON.stringify({run:trace.run,symbol,returned,bars:result.candles.length,match:returned.length===1 && returned[0]===symbol}));
      const fresh = ssiRows_(result.candles,symbol,window,stamp).map(({cells:r})=>({
        id:String(r[0]),day:daAiDate_(r[1]),close:daAiNumber_(r[8]),
        volume:daAiNumber_(r[9]),source:String(r[12]),url:String(r[13]),
        retrieved:stamp,status:String(r[16]).trim().toUpperCase()
      }));
      if (fresh.length) trace.received.push({symbol:result.candles[0].symbol, count:fresh.length});
      if (fresh.length) {
        quotes = fresh.slice(-45);
        saved = stamp;
        da5MergeMarketQuotes_(prices,symbol,quotes);
        updated++;
      }
      status = fresh.some(r=>r.day===day)?'PENDING':fresh.length?'STALE':'NO_DATA';
    } catch (error) {
      if (stopReason==='NONE') stopReason='TRANSPORT_OR_PARSER_ERROR';
      Logger.log('DA5_CANDIDATE_OHLC_UNAVAILABLE '+symbol+' '+stopReason);
      allowed = false;
    }
    if (status==='SOURCE_ERROR') break;
    const row = [symbol,board,day,saved,status,JSON.stringify(quotes)];
    const rowIndex = previous ? previous.row : cache.sheet.getLastRow()+1;
    if (previous) cache.sheet.getRange(rowIndex,1,1,row.length).setValues([row]);
    else cache.sheet.appendRow(row);
    SpreadsheetApp.flush();
    const readback = cache.sheet.getRange(rowIndex,1,1,row.length).getValues()[0];
    if (String(readback[0])!==symbol || String(readback[1])!==board || daAiDate_(readback[2])!==day ||
        String(readback[4])!==status || String(readback[5])!==row[5]) {
      throw new Error('DA5_OHLC_READBACK_MISMATCH');
    }
    state.ohlcOutcomes=state.ohlcOutcomes||{};
    state.ohlcOutcomes[symbol]=status;
    if (status==='PENDING') freshCount++;
    else if (status==='STALE') staleCount++;
    else missingCount++;
    if (saved===stamp && status!=='SOURCE_ERROR') {
      const history = da5Price_(prices.get(symbol)||[],day,true);
      const stage = history.last?.day!==day ? 'NO_SESSION_PRICE' : history.medianVolume==null ? 'INSUFFICIENT_HISTORY' : history.medianVolume<DA5.minVolume ? 'LOW_VOLUME' : 'RESEARCH_QUEUE';
      trace.saved.push({symbol,board,stage,asOf:history.last?.day||'',medianVolume:history.medianVolume??null,verification:history.last?.status||'',url:history.last?.url||''});
    }
    state.published=false;
    state.finished.push(symbol);
    daScanPersist_(state);
  }
  if (selected.every(symbol=>state.finished.includes(symbol))) state.done=true;
  const collection={trace,calls,attempted,updated,planned:selected.length,stopped:!allowed,
    freshCount,staleCount,missingCount,stopReason,runtimeMs:Date.now()-started,
    dailyQuotaStatus:'DAILY_QUOTA_UNVERIFIED'};
  const receipt=da5SessionReceiptR02_(state,collection);
  state.ohlcReceipts=state.ohlcReceipts||{};
  // At most two run ordinals under the unchanged retry policy.
  state.ohlcReceipts[String(state.runs)]=receipt;
  state.published=false;
  collection.sessionReceipts=Object.values(state.ohlcReceipts);
  daScanPersist_(state);
  Logger.log('V621_TRACE '+JSON.stringify(trace));
  Logger.log('DA5_OHLC_SESSION_R02 '+JSON.stringify(receipt));
  return collection;
}

function da5DeriveTtm_(rows, day) {
  const grouped = new Map();
  const oneDay = 86400000;
  const cutoff = Date.parse(day+'T00:00:00Z');
  const stamp = value=>Date.parse(value+'T00:00:00Z');
  for (const row of rows) {
    const [id,raw,startRaw,endRaw,pubRaw,scope,earnRaw,sharesRaw,basis,url,location,status] = row;
    const symbol = String(raw||'').trim().toUpperCase();
    const start = daAiDate_(startRaw), end = daAiDate_(endRaw), pub = daAiDate_(pubRaw);
    const earnings = daAiNumber_(earnRaw), shares = daAiNumber_(sharesRaw);
    const length = (stamp(end)-stamp(start))/oneDay+1;
    if (!id || !/^[A-Z][A-Z0-9]{2}$/.test(symbol) || scope!=='CONSOLIDATED' ||
        !start || !end || !pub || pub<end || pub>day || !(length>=89 && length<=92) ||
        !Number.isFinite(earnings) || !Number.isFinite(shares) || shares<=0 ||
        !String(basis||'').trim() || !String(location||'').trim() ||
        !/^https:\/\/[^\s]+$/i.test(String(url||'')) ||
        !['VERIFIED','SOURCE_CHECKED_NEEDS_SECONDARY_REVIEW'].includes(status)) continue;
    if (!grouped.has(symbol)) grouped.set(symbol,new Map());
    const periods = grouped.get(symbol);
    if (!periods.has(end)) periods.set(end,[]);
    periods.get(end).push({id:String(id),start,end,pub,earnings,shares,length,basis:String(basis),
      url:String(url),location:String(location),status});
  }
  const result = new Map();
  for (const [symbol,byEnd] of grouped) {
    const ends = [...byEnd.keys()].sort().slice(-4);
    if (ends.length!==4 || cutoff-stamp(ends[3])>183*oneDay) continue;
    const quarters = ends.map(end=>byEnd.get(end));
    if (quarters.some(items=>items.some(x=>x.start!==items[0].start||x.basis!==items[0].basis||
        x.earnings!==items[0].earnings||x.shares!==items[0].shares))) continue;
    const facts = quarters.map(items=>items.slice().sort((a,b)=>
      b.pub.localeCompare(a.pub) || Number(b.status==='VERIFIED')-Number(a.status==='VERIFIED'))[0]);
    if (facts.some((x,i)=>x.basis!==facts[0].basis || (i>0 && stamp(x.start)-stamp(facts[i-1].end)!==oneDay))) continue;
    const length = facts.reduce((sum,x)=>sum+x.length,0);
    if (length<365 || length>366) continue;
    const earnings = facts.reduce((sum,x)=>sum+x.earnings,0);
    const shares = facts.reduce((sum,x)=>sum+x.shares*x.length,0)/length;
    const eps = earnings/shares;
    if (!Number.isFinite(eps)) continue;
    const latest = facts[3];
    result.set(symbol,{id:'TTM:'+symbol+':'+latest.end,period:'TTM '+facts[0].start+' – '+latest.end,
      periodEnd:latest.end,publishedAt:facts.map(x=>x.pub).sort().pop(),eps,url:latest.url,
      status:facts.every(x=>x.status==='VERIFIED')?'VERIFIED':'SOURCE_CHECKED_NEEDS_SECONDARY_REVIEW',
      derivation:'SUM_EPS_EARNINGS_DIVIDED_BY_DAY_WEIGHTED_SHARES',references:facts,
      weightedShares:shares,earningsVnd:earnings});
  }
  return result;
}

function da5EvidenceTtm_(day, create=true) {
  const sheet = da5DataSheet_('Finance_Evidence',DA5_EVIDENCE_COLUMNS,create);
  if (!sheet) return new Map();
  const count = sheet.getLastRow()-1;
  return da5DeriveTtm_(count>0?sheet.getRange(2,1,count,DA5_EVIDENCE_COLUMNS.length).getValues():[],day);
}

function da5WatchSnapshot_(watchlist, prices, day) {
  return watchlist.map(symbol=>{
    const price = da5Price_(prices.get(symbol)||[],day);
    const last = price.last;
    return {symbol,last,status:!last?'NO_SOURCE':last.day!==day?'STALE':last.status,
      sma20:price.sma20??null,medianVolume:price.medianVolume??null,
      action:!last || last.day!==day || last.status!=='VERIFIED'
        ? 'Chờ giá cùng phiên được đối chiếu' : 'Theo dõi và kiểm tra phí/lô lẻ trước khi cân nhắc'};
  });
}

function da5StoreScan_(sheet, day, snapshot) {
  const generatedAt = daNow_()+' +07:00';
  const key = 'SCAN:'+day;
  const count = sheet.getLastRow()-1;
  const existingIds=count>0?sheet.getRange(2,1,count,1).getDisplayValues().map(row=>row[0]):[];
  const ids = new Set(existingIds);
  const toStore = [];
  function checkReceiptRow(index,id,details){
    const row=sheet.getRange(index,1,1,DA5.columns.length).getValues()[0];
    if(row[0]!==id||daAiDate_(row[1])!==day||row[3]!=='OHLC_RUN'||row[4]!==''||row[5]!==''||row[6]!=='PARTIAL'||row[8]!==details)
      throw new Error('DA5_OHLC_RUN_READBACK_MISMATCH');
  }
  function add(kind,symbol,exchange,status,url,details) {
    const id = [key,kind,symbol].join(':');
    if (!ids.has(id)) toStore.push([id,day,generatedAt,kind,symbol,exchange,status,url,JSON.stringify(details)]);
    ids.add(id);
  }
  for (const board of snapshot.coverage) {
    add('DIRECTORY',board.board,board.board,board.status,DA5.directorySource,board);
  }
  for (const item of snapshot.watch) {
    add('WATCH',item.symbol,'',item.status,item.last?.url||'',item);
  }
  for (const index of snapshot.indices) {
    add('INDEX',index.indexCode,'',index.verification,index.sourceUrl,index);
  }
  for (const item of snapshot.candidates) {
    add('CANDIDATE',item.symbol,item.board,'RESEARCH_ONLY',item.history.last.url,item);
  }
  for (const item of snapshot.derivedFinance || []) {
    add('FINANCE_TTM',item.symbol,'',item.status,item.url,item);
  }
  for (const item of snapshot.prices || []) {
    add('PRICE_INPUT',item.symbol,item.board,item.status,item.url,item);
  }
  for (const item of snapshot.collection?.trace?.saved || []) {
    add('PREFILTER',item.symbol,item.board,item.stage,item.url,item);
    if (item.stage==='RESEARCH_QUEUE') add('FINANCE_RESEARCH',item.symbol,item.board,'QUEUED',item.url,{...item, attempts:0, run:snapshot.collection.trace.run});
  }
  for(const receipt of snapshot.collection?.sessionReceipts||[]){
    if(receipt.day!==day || ![1,2].includes(receipt.runOrdinal)) throw new Error('DA5_OHLC_RECEIPT_INVALID');
    const id=[key,'OHLC_RUN',receipt.runOrdinal].join(':');
    const details=JSON.stringify(receipt);
    if(!ids.has(id)) toStore.push([id,day,generatedAt,'OHLC_RUN','','','PARTIAL',DA5.directorySource,details]);
    else{
      const i=existingIds.indexOf(id);
      if(i<0||existingIds.lastIndexOf(id)!==i) throw new Error('DA5_OHLC_RUN_DUPLICATE');
      checkReceiptRow(i+2,id,details);
    }
    ids.add(id);
  }
  if (!snapshot.scanOnly) add('SUMMARY','','',snapshot.status,DA5.directorySource,{
    covered:snapshot.covered,scored:snapshot.scored,financeCount:snapshot.financeCount,
    outside:snapshot.outside,apiCalls:snapshot.apiCalls,watchCount:snapshot.watch.length,
    collection:snapshot.collection||{},financeDerived:snapshot.derivedFinance?.length||0,
    rejections:snapshot.rejections,geminiStatus:snapshot.geminiStatus||'NOT_EVALUATED',
    picked:snapshot.candidates.map(item=>item.symbol)
  });
  if (toStore.length) {
    const start = sheet.getLastRow()+1;
    const needed = start+toStore.length-1-sheet.getMaxRows();
    if (needed>0) sheet.insertRowsAfter(sheet.getMaxRows(),needed);
    sheet.getRange(start,1,toStore.length,DA5.columns.length).setValues(toStore);
    if (snapshot.collection?.trace) {
      SpreadsheetApp.flush();
      const idsWritten = sheet.getRange(start,1,toStore.length,1).getDisplayValues().flat();
      toStore.forEach((row,i)=>{
        if(row[3]==='OHLC_RUN') checkReceiptRow(start+i,row[0],row[8]);
        if (idsWritten[i]===row[0] && ['PREFILTER','FINANCE_RESEARCH'].includes(row[3])) {
          Logger.log((row[3]==='PREFILTER'?'PREFILTER':'FINANCE_QUEUED')+' '+JSON.stringify({run:snapshot.collection.trace.run,id:row[0],status:row[6]}));
        }
      });
    }
  }
}

// R02: bounded day-scoped checkpoint, not an additional directory acquisition.
// Separate from the small DA5_SCAN_CHECKPOINT; never use a prior-day snapshot.
const DA5_DIR_R02 = Object.freeze({prefix:'DA5_SCAN_DIRECTORY_R02_', chunk:6000, maxChunks:12});

function da5DirectoryDigest_(raw) {
  return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, raw, Utilities.Charset.UTF_8)
    .map(x=>(x & 255).toString(16).padStart(2,'0')).join('');
}

function da5PersistDirectoryR02_(props,day,directory) {
  const raw=JSON.stringify({day,coverage:directory.coverage,
    items:[...directory.inventory].map(([symbol,item])=>[symbol,DA5.boards.concat('AMBIGUOUS').indexOf(item.board),item.equityEligible===true?1:0])});
  const n=Math.ceil(raw.length/DA5_DIR_R02.chunk);
  if (!n || n>DA5_DIR_R02.maxChunks || /[^\x20-\x7e]/.test(raw)) throw new Error('DA5_DIRECTORY_SNAPSHOT_BOUND');
  const chunks={};
  for(let i=0;i<n;i++) chunks[DA5_DIR_R02.prefix+i]=raw.slice(i*DA5_DIR_R02.chunk,(i+1)*DA5_DIR_R02.chunk);
  props.setProperties(chunks);
  for(const key of Object.keys(chunks)) if(props.getProperty(key)!==chunks[key]) throw new Error('DA5_DIRECTORY_SNAPSHOT_WRITE');
  // Publish the receipt last. Interrupted writes cannot be used as a valid snapshot.
  const meta=JSON.stringify({v:1,day,n,size:raw.length,sha256:da5DirectoryDigest_(raw)});
  props.setProperty(DA5_DIR_R02.prefix+'META',meta);
  if(props.getProperty(DA5_DIR_R02.prefix+'META')!==meta) throw new Error('DA5_DIRECTORY_SNAPSHOT_WRITE');
}

function da5LoadDirectoryR02_(props,day) {
  const metaRaw=props.getProperty(DA5_DIR_R02.prefix+'META');
  if(!metaRaw) return null;
  const meta=JSON.parse(metaRaw);
  if(meta.day!==day) return null;
  if(meta.v!==1 || !Number.isInteger(meta.n) || meta.n<1 || meta.n>DA5_DIR_R02.maxChunks ||
     !Number.isInteger(meta.size) || meta.size<1 || meta.size>DA5_DIR_R02.chunk*meta.n ||
     !/^[a-f0-9]{64}$/.test(meta.sha256)) throw new Error('DA5_DIRECTORY_SNAPSHOT_META');
  let raw='';
  for(let i=0;i<meta.n;i++){
    const chunk=props.getProperty(DA5_DIR_R02.prefix+i);
    if(typeof chunk!=='string'||!chunk.length||chunk.length>DA5_DIR_R02.chunk) throw new Error('DA5_DIRECTORY_SNAPSHOT_CHUNK');
    raw+=chunk;
  }
  if(raw.length!==meta.size || da5DirectoryDigest_(raw)!==meta.sha256) throw new Error('DA5_DIRECTORY_SNAPSHOT_HASH');
  const data=JSON.parse(raw);
  if(data.day!==day || !Array.isArray(data.items) || !Array.isArray(data.coverage) ||
      data.coverage.length!==DA5.boards.length ||
      !DA5.boards.every(b=>data.coverage.filter(c=>c.board===b && Number.isSafeInteger(c.count) && c.count>=0 &&
        typeof c.status==='string').length===1)) throw new Error('DA5_DIRECTORY_SNAPSHOT_SCHEMA');
  const inventory=new Map();
  for(const row of data.items){
    if(!Array.isArray(row)||row.length!==3||!(/^[A-Z][A-Z0-9]{2,13}$/).test(row[0])||
       ![0,1,2,3].includes(row[1])||![0,1].includes(row[2])||
       (row[1]===3&&row[2]===1)||inventory.has(row[0])) throw new Error('DA5_DIRECTORY_SNAPSHOT_IDENTITY');
    inventory.set(row[0],{symbol:row[0],board:DA5.boards.concat('AMBIGUOUS')[row[1]],equityEligible:row[2]===1});
  }
  return {inventory,coverage:data.coverage};
}

function da5SessionReceiptR02_(state,collection) {
  const finished=new Set(state.finished);
  const outcomes=Object.entries(state.ohlcOutcomes||{}).filter(([symbol])=>finished.has(symbol)).map(([,status])=>status);
  const count=(status)=>outcomes.filter(x=>x===status).length;
  return {version:1,day:state.day,run:state.run||'',runOrdinal:state.runs,
    requestAttempts:state.used,planned:(state.plan||[]).length,finished:finished.size,
    fresh:count('PENDING'),stale:count('STALE'),missing:count('NO_DATA'),
    legacyOrUnclassifiedFinished:Math.max(0,finished.size-outcomes.length),
    invocation:{requests:collection.calls,attempted:collection.attempted,updated:collection.updated,stopReason:collection.stopReason,
      rateLimitObservations:collection.trace.responses},
    dailyQuotaStatus:'DAILY_QUOTA_UNVERIFIED',scope:'READBACK_CONFIRMED_CANDIDATE_PLAN_ONLY'};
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
  let directory = {inventory:new Map(),coverage:DA5.boards.map(board=>({board,status:'NO_SAME_DAY_SOURCE',count:0}))};
  let collection={calls:0,attempted:0,updated:0,planned:0,stopped:false};
  const props = PropertiesService.getScriptProperties();
  const state=daScanState_(props,day);
  let directoryRestored=false, directoryBlocked=false;
  if(observedSession && state.directoryAttempted) {
    try {
      const restored=da5LoadDirectoryR02_(props,day);
      if(restored){directory=restored;directoryRestored=true;}
      else if(state.directorySnapshotVersion===1) throw new Error('DA5_DIRECTORY_SNAPSHOT_MISSING');
      else if(state.plan) {
        // Historical in-flight checkpoint has only the plan. Do not claim full coverage.
        directory.inventory=new Map(state.plan.map(x=>[x.symbol,{...x,equityEligible:true}]));
        directory.coverage=DA5.boards.map(board=>({board,status:'LEGACY_PLAN_ONLY',count:0}));
      }
    } catch(error) {
      directoryBlocked=true;
      directory.coverage=DA5.boards.map(board=>({board,status:'DIRECTORY_SNAPSHOT_NEEDS_REVIEW',count:0}));
      Logger.log('DA5_DIRECTORY_SNAPSHOT_NEEDS_REVIEW');
    }
  }
  const canFetch=!directoryBlocked && daScanCanResume_(state);
  if (observedSession && !canFetch && !directoryRestored && !directoryBlocked && !state.plan) {
    directory.coverage = DA5.boards.map(board=>({board,status:'SKIPPED_ALREADY_ATTEMPTED',count:0}));
  }
  if (observedSession && canFetch) {
    // Reserve the day's bounded SSI fetches even if persisting the report later fails.
    state.runs++;
    daScanPersist_(state);
    props.setProperty('DA5_SSI_SCAN_DAY',day);
    try {
      const token = ssiGetToken_();
      if (!state.directoryAttempted) {
        state.directoryAttempted=true;
        state.directorySnapshotVersion=1;
        daScanPersist_(state);
        directory=da5Directory_(token);
        da5PersistDirectoryR02_(props,day,directory);
        // Validate the actual readback before letting any candidate depend on it.
        directory=da5LoadDirectoryR02_(props,day);
      } else if(state.plan && !directoryRestored && !directory.inventory.size) {
        // Legacy checkpoint that predates the directory receipt.
        directory.inventory=new Map(state.plan.map(x=>[x.symbol,{...x,equityEligible:true}]));
        directory.coverage=DA5.boards.map(board=>({board,status:'LEGACY_PLAN_ONLY',count:0}));
      }
      try {
        const cache = da5OpenPriceCache_(prices,true,directory.inventory);
        collection = da5CollectCandidates_(directory.inventory,watchlist,prices,finance,day,token,cache,state);
      } catch (error) {
        Logger.log('DA5_OHLC_CACHE_UNAVAILABLE');
        collection.stopped = true;
      }
    } catch (error) {
      Logger.log('DA5_DIRECTORY_UNAVAILABLE');
      if(state.directorySnapshotVersion===1 && !directoryRestored) directory.inventory=new Map();
      if(!directoryRestored) directory.coverage = DA5.boards.map(board=>({board,status:'SOURCE_ERROR',count:0}));
    }
  }
  if(observedSession && !canFetch && directory.inventory.size) {
    // Read existing cache only, no SSI access and no extra collection reservation.
    try { da5OpenPriceCache_(prices,false,directory.inventory); }
    catch(error){Logger.log('DA5_OHLC_CACHE_UNAVAILABLE');directory.inventory=new Map();}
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

function da5ReportRow_(day,id,snapshot) {
  const venues = snapshot.coverage.map(x=>x.board+' '+x.count+' ('+x.status+')').join('; ');
  const watchFound = snapshot.watch.filter(x=>x.last?.day===day).length;
  const watch = snapshot.watch.map(x=>x.symbol).join(', ')||'Trống';
  const indexInfo = ['VNINDEX','VN30'].map(code=>{
    const index = snapshot.indices.find(x=>x.indexCode===code);
    return index ? code+' '+index.indexPoints+' điểm, '+index.changePct+'%, '+index.verification :
      code+' thiếu dữ liệu cùng ngày';
  }).join('; ');
  const candidates = snapshot.candidates.map(x=>{
    const price = x.history.last;
    return x.symbol+' ('+x.board+') | Giá nguồn '+price.close+' VND/cp, '+price.status+
      ' | P/E tham khảo '+x.pe.toFixed(2)+'x trên EPS TTM ('+x.fact.status+')'+
      ' | Tối đa '+Math.floor(DA5.capital/price.close)+' cp trước phí theo giá tham chiếu, cần xác nhận giá lô lẻ'+
      ' | Giá trên MA20 '+(x.history.trend*100).toFixed(1)+'%, KL trung vị '+
      Math.round(x.history.medianVolume)+' cp/phiên | '+x.risks+' '+x.condition+
      ' Gemini: '+x.review.status+(x.review.summary?' · '+x.review.summary+' '+x.review.risks:'');
  }).join('\n');
  const summary = [
    'Watchlist '+watchFound+'/'+snapshot.watch.length+' mã có giá cùng phiên. Chi tiết từng mã ở Market_Scan.',
    'Danh mục SSI: '+venues+'. '+snapshot.covered+' mã chứng khoán duy nhất, '+
      snapshot.outside+' ngoài Watchlist có sàn rõ, '+snapshot.financeCount+
      ' có EPS TTM phù hợp và '+snapshot.scored+' có đủ dữ liệu để chấm định lượng.',
    'OHLC ngoài Watchlist: '+(snapshot.collection?.attempted||0)+' mã đã yêu cầu, '+
      (snapshot.collection?.updated||0)+' mã cập nhật, '+(snapshot.apiCalls||0)+' lượt gọi.',
    'EPS TTM tính từ chứng cứ hợp nhất: '+(snapshot.derivedFinance?.length||0)+' mã. Gemini: '+
      (snapshot.geminiStatus||'NOT_EVALUATED')+'.',
    'Bộ lọc: 20 phiên có nguồn, khối lượng trung vị ≥ '+DA5.minVolume+
      ' cp/phiên, giá trên MA20, EPS TTM dương, P/E tham khảo ≤ '+DA5.maxPe+'x.',
    'Ứng viên nghiên cứu '+snapshot.candidates.length+'/3: '+(candidates||'Chưa đủ chứng cứ.'),
    'Trạng thái phiên: '+snapshot.status+'. Chỉ kiểm tra các nguồn đã ghi nhận.'
  ].join('\n');
  const risk = 'Vốn mới '+DA5.capital+' VND. Cảnh báo lỗ '+DA5.warningLoss+
    ' VND (10%); giới hạn lỗ toàn vốn mới '+DA5.maxLoss+' VND (15%). '+
    'Tính trên tổng các vị thế dự kiến và gồm phí mua, phí/thuế bán, trượt giá. '+
    'Chưa có giá lô lẻ và biểu phí tài khoản đã xác nhận nên chưa tính số cổ phiếu khả dụng. '+
    'Kiểm tra lô 1–99 cp, khả năng khớp và tiền còn lại với công ty chứng khoán. '+
    'Giới hạn theo kịch bản, giá thực tế có thể vượt ngưỡng.';
  const refs = snapshot.candidates.flatMap(x=>[x.history.last.id,x.fact.id])
    .concat(snapshot.indices.map(x=>x.recordId));
  const urls = [...new Set([DA5.directorySource,DA5.lotRules]
    .concat(snapshot.candidates.flatMap(x=>[x.history.last.url,x.fact.url]))
    .concat(snapshot.indices.map(x=>x.sourceUrl)).filter(Boolean))];
  return [id,day,daNow_(),snapshot.status,refs.join(', '),daText_(summary),indexInfo,
    'Khối lượng trung vị dùng cp/phiên; xem Market_Scan.','Chưa đối chiếu dòng tiền theo ngành',
    daText_(watch), 'Theo dõi mã có đủ nguồn và duy trì xu hướng.',
    'Chờ xác minh nguồn, phí, thuế và lô lẻ.',
    'Hoãn cân nhắc nếu thanh khoản hoặc độ tin cậy giảm.',risk,
    'CHỜ XÁC MINH. Chỉ cân nhắc sau khi chứng cứ, chi phí và kịch bản lỗ phù hợp.',
    urls.join('\n'),'','','NEEDS_REVIEW','','DA5_MARKET_SCAN | '+(snapshot.apiCalls||0)+' yêu cầu OHLC ứng viên.'];
}

function da5SendDigest_(id,row,props,bookUrl) {
  const key = 'DA5_DIGEST_DELIVERY';
  if ((props.getProperty(key)||'').split('|')[0]===id) return 'ALREADY_RESERVED';
  if (MailApp.getRemainingDailyQuota()<1) return 'QUOTA';
  // Đặt chỗ trước khi gửi. Kết quả mơ hồ phải đối chiếu hộp thư trước khi gửi lại.
  props.setProperty(key,id+'|RESERVED');
  try {
    MailApp.sendEmail(DA_ALERT_RECIPIENT,'[DATA ANALYST] Tổng hợp cuối ngày '+id.slice(4),
      'Mã báo cáo: '+id+'\n\n'+row[5]+'\n\n'+row[6]+'\n\n'+row[13]+
      '\n\nChi tiết Watchlist, ứng viên và nguồn: Daily_Reports / Market_Scan\n'+bookUrl);
    props.setProperty(key,id+'|SENT');
    Logger.log('DA5_DIGEST_SENT '+id);
    return 'SENT';
  } catch (error) {
    Logger.log('DA5_DIGEST_NEEDS_RECONCILIATION '+id);
    return 'AMBIGUOUS';
  }
}

function da5Tick_() {
  const at = daNow_();
  const day = at.slice(0,10);
  const time = at.slice(11,16);
  // Đợi cửa sổ SSI 18–19 giờ kết thúc. Dừng trước báo cáo ChatGPT 20:30.
  if (time<'19:10' || time>'20:20' || [0,6].includes(new Date(day+'T00:00:00Z').getUTCDay())) return;
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) return;
  try {
    const id = 'EOD:'+day;
    const props = PropertiesService.getScriptProperties();
    const deliveryReserved=(props.getProperty('DA5_DIGEST_DELIVERY')||'').split('|')[0]===id;
    const sheet = daEodValidateReportsSheet_();
    const rows = sheet.getLastRow()>1 ? sheet.getRange(2,1,sheet.getLastRow()-1,21).getDisplayValues() : [];
    let row = rows.find(record=>record[0]===id);
    if (row || deliveryReserved) {
      const state=daScanState_(props,day);
      if (!state.published && (state.saved.length || Object.keys(state.ohlcReceipts||{}).length)) {
        const collection={trace:{run:state.run, saved:state.saved},sessionReceipts:Object.values(state.ohlcReceipts||{})};
        da5StoreScan_(da5GetScanSheet_(),day,{scanOnly:true,coverage:[],watch:[],indices:[],candidates:[],collection});
        state.published=true;
        daScanPersist_(state);
      }
      if (daScanCanResume_(state)) {
        const late=da5Snapshot_(day,true);
        if (late.collection.trace) da5StoreScan_(da5GetScanSheet_(),day,late);
        else Logger.log('DA5_SCAN '+late.status);
      }
      if (deliveryReserved) return;
    }
    if (row && !row[20].startsWith('DA5_MARKET_SCAN')) return;
    if (!row) {
      try { da6Discover_(day); } catch (error) { Logger.log('DA6_DISCOVERY_UNAVAILABLE'); }
      const snapshot = da5Snapshot_(day);
      da5StoreScan_(da5GetScanSheet_(),day,snapshot);
      row = da5ReportRow_(day,id,snapshot);
      sheet.appendRow(row);
      SpreadsheetApp.flush();
      if (sheet.getRange(sheet.getLastRow(),1).getDisplayValue()!==id) {
        throw new Error('DA5_REPORT_WRITE_NOT_CONFIRMED');
      }
      Logger.log('EOD_REPORT_CREATED: '+id+' | DA5_MARKET_SCAN');
    }
    da5SendDigest_(id,row,props,daBook_().getUrl());
  } catch (error) {
    Logger.log('DA5_EOD_ERROR '+String(error.message||error).slice(0,150));
  } finally {
    lock.releaseLock();
  }
}

/** Kiểm tra trực tiếp các tab nguồn. Chỉ đọc Google Sheets, không gọi SSI/Gemini hay gửi thư. */
function kiemTraSangLocCuoiNgay() {
  const day = daEodToday_();
  const watch = da5Watchlist_();
  const prices = da5MarketRows_();
  const finance = da5Finance_(day);
  const indices = daIndexReadForDay_(day);
  daEodValidateReportsSheet_();
  const status = da5WatchSnapshot_(watch,prices,day);
  const props = PropertiesService.getScriptProperties();
  const derived = da5EvidenceTtm_(day,false);
  const aiAvailable = da5GeminiQuota_(day,props)>0;
  Logger.log('DA5_READ_ONLY_OK watch='+watch.length+', quoteSymbols='+prices.size+
    ', sameDayWatch='+status.filter(x=>x.last?.day===day).length+
    ', EPS_TTM='+finance.size+', EPS_TTM_DERIVED='+derived.size+', indices='+indices.length+
    ', GeminiFreeGate='+aiAvailable+', mailQuota='+MailApp.getRemainingDailyQuota());
}

!function(e){if("object"==typeof exports&&"undefined"!=typeof module)module.exports=e();else if("function"==typeof define&&define.amd)define([],e);else{("undefined"!=typeof window?window:"undefined"!=typeof global?global:"undefined"!=typeof self?self:this).pako=e()}}(function(){return function r(o,s,f){function l(t,e){if(!s[t]){if(!o[t]){var i="function"==typeof require&&require;if(!e&&i)return i(t,!0);if(d)return d(t,!0);var n=new Error("Cannot find module '"+t+"'");throw n.code="MODULE_NOT_FOUND",n}var a=s[t]={exports:{}};o[t][0].call(a.exports,function(e){return l(o[t][1][e]||e)},a,a.exports,r,o,s,f)}return s[t].exports}for(var d="function"==typeof require&&require,e=0;e<f.length;e++)l(f[e]);return l}({1:[function(e,t,i){"use strict";var n="undefined"!=typeof Uint8Array&&"undefined"!=typeof Uint16Array&&"undefined"!=typeof Int32Array;i.assign=function(e){for(var t,i,n=Array.prototype.slice.call(arguments,1);n.length;){var a=n.shift();if(a){if("object"!=typeof a)throw new TypeError(a+"must be non-object");for(var r in a)t=a,i=r,Object.prototype.hasOwnProperty.call(t,i)&&(e[r]=a[r])}}return e},i.shrinkBuf=function(e,t){return e.length===t?e:e.subarray?e.subarray(0,t):(e.length=t,e)};var a={arraySet:function(e,t,i,n,a){if(t.subarray&&e.subarray)e.set(t.subarray(i,i+n),a);else for(var r=0;r<n;r++)e[a+r]=t[i+r]},flattenChunks:function(e){var t,i,n,a,r,o;for(t=n=0,i=e.length;t<i;t++)n+=e[t].length;for(o=new Uint8Array(n),t=a=0,i=e.length;t<i;t++)r=e[t],o.set(r,a),a+=r.length;return o}},r={arraySet:function(e,t,i,n,a){for(var r=0;r<n;r++)e[a+r]=t[i+r]},flattenChunks:function(e){return[].concat.apply([],e)}};i.setTyped=function(e){e?(i.Buf8=Uint8Array,i.Buf16=Uint16Array,i.Buf32=Int32Array,i.assign(i,a)):(i.Buf8=Array,i.Buf16=Array,i.Buf32=Array,i.assign(i,r))},i.setTyped(n)},{}],2:[function(e,t,i){"use strict";var f=e("./common"),a=!0,r=!0;try{String.fromCharCode.apply(null,[0])}catch(e){a=!1}try{String.fromCharCode.apply(null,new Uint8Array(1))}catch(e){r=!1}for(var l=new f.Buf8(256),n=0;n<256;n++)l[n]=252<=n?6:248<=n?5:240<=n?4:224<=n?3:192<=n?2:1;function d(e,t){if(t<65534&&(e.subarray&&r||!e.subarray&&a))return String.fromCharCode.apply(null,f.shrinkBuf(e,t));for(var i="",n=0;n<t;n++)i+=String.fromCharCode(e[n]);return i}l[254]=l[254]=1,i.string2buf=function(e){var t,i,n,a,r,o=e.length,s=0;for(a=0;a<o;a++)55296==(64512&(i=e.charCodeAt(a)))&&a+1<o&&56320==(64512&(n=e.charCodeAt(a+1)))&&(i=65536+(i-55296<<10)+(n-56320),a++),s+=i<128?1:i<2048?2:i<65536?3:4;for(t=new f.Buf8(s),a=r=0;r<s;a++)55296==(64512&(i=e.charCodeAt(a)))&&a+1<o&&56320==(64512&(n=e.charCodeAt(a+1)))&&(i=65536+(i-55296<<10)+(n-56320),a++),i<128?t[r++]=i:(i<2048?t[r++]=192|i>>>6:(i<65536?t[r++]=224|i>>>12:(t[r++]=240|i>>>18,t[r++]=128|i>>>12&63),t[r++]=128|i>>>6&63),t[r++]=128|63&i);return t},i.buf2binstring=function(e){return d(e,e.length)},i.binstring2buf=function(e){for(var t=new f.Buf8(e.length),i=0,n=t.length;i<n;i++)t[i]=e.charCodeAt(i);return t},i.buf2string=function(e,t){var i,n,a,r,o=t||e.length,s=new Array(2*o);for(i=n=0;i<o;)if((a=e[i++])<128)s[n++]=a;else if(4<(r=l[a]))s[n++]=65533,i+=r-1;else{for(a&=2===r?31:3===r?15:7;1<r&&i<o;)a=a<<6|63&e[i++],r--;1<r?s[n++]=65533:a<65536?s[n++]=a:(a-=65536,s[n++]=55296|a>>10&1023,s[n++]=56320|1023&a)}return d(s,n)},i.utf8border=function(e,t){var i;for((t=t||e.length)>e.length&&(t=e.length),i=t-1;0<=i&&128==(192&e[i]);)i--;return i<0?t:0===i?t:i+l[e[i]]>t?i:t}},{"./common":1}],3:[function(e,t,i){"use strict";t.exports=function(e,t,i,n){for(var a=65535&e|0,r=e>>>16&65535|0,o=0;0!==i;){for(i-=o=2e3<i?2e3:i;r=r+(a=a+t[n++]|0)|0,--o;);a%=65521,r%=65521}return a|r<<16|0}},{}],4:[function(e,t,i){"use strict";t.exports={Z_NO_FLUSH:0,Z_PARTIAL_FLUSH:1,Z_SYNC_FLUSH:2,Z_FULL_FLUSH:3,Z_FINISH:4,Z_BLOCK:5,Z_TREES:6,Z_OK:0,Z_STREAM_END:1,Z_NEED_DICT:2,Z_ERRNO:-1,Z_STREAM_ERROR:-2,Z_DATA_ERROR:-3,Z_BUF_ERROR:-5,Z_NO_COMPRESSION:0,Z_BEST_SPEED:1,Z_BEST_COMPRESSION:9,Z_DEFAULT_COMPRESSION:-1,Z_FILTERED:1,Z_HUFFMAN_ONLY:2,Z_RLE:3,Z_FIXED:4,Z_DEFAULT_STRATEGY:0,Z_BINARY:0,Z_TEXT:1,Z_UNKNOWN:2,Z_DEFLATED:8}},{}],5:[function(e,t,i){"use strict";var s=function(){for(var e,t=[],i=0;i<256;i++){e=i;for(var n=0;n<8;n++)e=1&e?3988292384^e>>>1:e>>>1;t[i]=e}return t}();t.exports=function(e,t,i,n){var a=s,r=n+i;e^=-1;for(var o=n;o<r;o++)e=e>>>8^a[255&(e^t[o])];return-1^e}},{}],6:[function(e,t,i){"use strict";t.exports=function(){this.text=0,this.time=0,this.xflags=0,this.os=0,this.extra=null,this.extra_len=0,this.name="",this.comment="",this.hcrc=0,this.done=!1}},{}],7:[function(e,t,i){"use strict";t.exports=function(e,t){var i,n,a,r,o,s,f,l,d,c,u,h,b,m,w,k,_,g,v,p,x,y,S,E,Z;i=e.state,n=e.next_in,E=e.input,a=n+(e.avail_in-5),r=e.next_out,Z=e.output,o=r-(t-e.avail_out),s=r+(e.avail_out-257),f=i.dmax,l=i.wsize,d=i.whave,c=i.wnext,u=i.window,h=i.hold,b=i.bits,m=i.lencode,w=i.distcode,k=(1<<i.lenbits)-1,_=(1<<i.distbits)-1;e:do{b<15&&(h+=E[n++]<<b,b+=8,h+=E[n++]<<b,b+=8),g=m[h&k];t:for(;;){if(h>>>=v=g>>>24,b-=v,0===(v=g>>>16&255))Z[r++]=65535&g;else{if(!(16&v)){if(0==(64&v)){g=m[(65535&g)+(h&(1<<v)-1)];continue t}if(32&v){i.mode=12;break e}e.msg="invalid literal/length code",i.mode=30;break e}p=65535&g,(v&=15)&&(b<v&&(h+=E[n++]<<b,b+=8),p+=h&(1<<v)-1,h>>>=v,b-=v),b<15&&(h+=E[n++]<<b,b+=8,h+=E[n++]<<b,b+=8),g=w[h&_];i:for(;;){if(h>>>=v=g>>>24,b-=v,!(16&(v=g>>>16&255))){if(0==(64&v)){g=w[(65535&g)+(h&(1<<v)-1)];continue i}e.msg="invalid distance code",i.mode=30;break e}if(x=65535&g,b<(v&=15)&&(h+=E[n++]<<b,(b+=8)<v&&(h+=E[n++]<<b,b+=8)),f<(x+=h&(1<<v)-1)){e.msg="invalid distance too far back",i.mode=30;break e}if(h>>>=v,b-=v,(v=r-o)<x){if(d<(v=x-v)&&i.sane){e.msg="invalid distance too far back",i.mode=30;break e}if(S=u,(y=0)===c){if(y+=l-v,v<p){for(p-=v;Z[r++]=u[y++],--v;);y=r-x,S=Z}}else if(c<v){if(y+=l+c-v,(v-=c)<p){for(p-=v;Z[r++]=u[y++],--v;);if(y=0,c<p){for(p-=v=c;Z[r++]=u[y++],--v;);y=r-x,S=Z}}}else if(y+=c-v,v<p){for(p-=v;Z[r++]=u[y++],--v;);y=r-x,S=Z}for(;2<p;)Z[r++]=S[y++],Z[r++]=S[y++],Z[r++]=S[y++],p-=3;p&&(Z[r++]=S[y++],1<p&&(Z[r++]=S[y++]))}else{for(y=r-x;Z[r++]=Z[y++],Z[r++]=Z[y++],Z[r++]=Z[y++],2<(p-=3););p&&(Z[r++]=Z[y++],1<p&&(Z[r++]=Z[y++]))}break}}break}}while(n<a&&r<s);n-=p=b>>3,h&=(1<<(b-=p<<3))-1,e.next_in=n,e.next_out=r,e.avail_in=n<a?a-n+5:5-(n-a),e.avail_out=r<s?s-r+257:257-(r-s),i.hold=h,i.bits=b}},{}],8:[function(e,t,i){"use strict";var z=e("../utils/common"),R=e("./adler32"),N=e("./crc32"),O=e("./inffast"),C=e("./inftrees"),I=1,D=2,T=0,U=-2,F=1,n=852,a=592;function L(e){return(e>>>24&255)+(e>>>8&65280)+((65280&e)<<8)+((255&e)<<24)}function r(){this.mode=0,this.last=!1,this.wrap=0,this.havedict=!1,this.flags=0,this.dmax=0,this.check=0,this.total=0,this.head=null,this.wbits=0,this.wsize=0,this.whave=0,this.wnext=0,this.window=null,this.hold=0,this.bits=0,this.length=0,this.offset=0,this.extra=0,this.lencode=null,this.distcode=null,this.lenbits=0,this.distbits=0,this.ncode=0,this.nlen=0,this.ndist=0,this.have=0,this.next=null,this.lens=new z.Buf16(320),this.work=new z.Buf16(288),this.lendyn=null,this.distdyn=null,this.sane=0,this.back=0,this.was=0}function o(e){var t;return e&&e.state?(t=e.state,e.total_in=e.total_out=t.total=0,e.msg="",t.wrap&&(e.adler=1&t.wrap),t.mode=F,t.last=0,t.havedict=0,t.dmax=32768,t.head=null,t.hold=0,t.bits=0,t.lencode=t.lendyn=new z.Buf32(n),t.distcode=t.distdyn=new z.Buf32(a),t.sane=1,t.back=-1,T):U}function s(e){var t;return e&&e.state?((t=e.state).wsize=0,t.whave=0,t.wnext=0,o(e)):U}function f(e,t){var i,n;return e&&e.state?(n=e.state,t<0?(i=0,t=-t):(i=1+(t>>4),t<48&&(t&=15)),t&&(t<8||15<t)?U:(null!==n.window&&n.wbits!==t&&(n.window=null),n.wrap=i,n.wbits=t,s(e))):U}function l(e,t){var i,n;return e?(n=new r,(e.state=n).window=null,(i=f(e,t))!==T&&(e.state=null),i):U}var d,c,u=!0;function H(e){if(u){var t;for(d=new z.Buf32(512),c=new z.Buf32(32),t=0;t<144;)e.lens[t++]=8;for(;t<256;)e.lens[t++]=9;for(;t<280;)e.lens[t++]=7;for(;t<288;)e.lens[t++]=8;for(C(I,e.lens,0,288,d,0,e.work,{bits:9}),t=0;t<32;)e.lens[t++]=5;C(D,e.lens,0,32,c,0,e.work,{bits:5}),u=!1}e.lencode=d,e.lenbits=9,e.distcode=c,e.distbits=5}function j(e,t,i,n){var a,r=e.state;return null===r.window&&(r.wsize=1<<r.wbits,r.wnext=0,r.whave=0,r.window=new z.Buf8(r.wsize)),n>=r.wsize?(z.arraySet(r.window,t,i-r.wsize,r.wsize,0),r.wnext=0,r.whave=r.wsize):(n<(a=r.wsize-r.wnext)&&(a=n),z.arraySet(r.window,t,i-n,a,r.wnext),(n-=a)?(z.arraySet(r.window,t,i-n,n,0),r.wnext=n,r.whave=r.wsize):(r.wnext+=a,r.wnext===r.wsize&&(r.wnext=0),r.whave<r.wsize&&(r.whave+=a))),0}i.inflateReset=s,i.inflateReset2=f,i.inflateResetKeep=o,i.inflateInit=function(e){return l(e,15)},i.inflateInit2=l,i.inflate=function(e,t){var i,n,a,r,o,s,f,l,d,c,u,h,b,m,w,k,_,g,v,p,x,y,S,E,Z=0,B=new z.Buf8(4),A=[16,17,18,0,8,7,9,6,10,5,11,4,12,3,13,2,14,1,15];if(!e||!e.state||!e.output||!e.input&&0!==e.avail_in)return U;12===(i=e.state).mode&&(i.mode=13),o=e.next_out,a=e.output,f=e.avail_out,r=e.next_in,n=e.input,s=e.avail_in,l=i.hold,d=i.bits,c=s,u=f,y=T;e:for(;;)switch(i.mode){case F:if(0===i.wrap){i.mode=13;break}for(;d<16;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}if(2&i.wrap&&35615===l){B[i.check=0]=255&l,B[1]=l>>>8&255,i.check=N(i.check,B,2,0),d=l=0,i.mode=2;break}if(i.flags=0,i.head&&(i.head.done=!1),!(1&i.wrap)||(((255&l)<<8)+(l>>8))%31){e.msg="incorrect header check",i.mode=30;break}if(8!=(15&l)){e.msg="unknown compression method",i.mode=30;break}if(d-=4,x=8+(15&(l>>>=4)),0===i.wbits)i.wbits=x;else if(x>i.wbits){e.msg="invalid window size",i.mode=30;break}i.dmax=1<<x,e.adler=i.check=1,i.mode=512&l?10:12,d=l=0;break;case 2:for(;d<16;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}if(i.flags=l,8!=(255&i.flags)){e.msg="unknown compression method",i.mode=30;break}if(57344&i.flags){e.msg="unknown header flags set",i.mode=30;break}i.head&&(i.head.text=l>>8&1),512&i.flags&&(B[0]=255&l,B[1]=l>>>8&255,i.check=N(i.check,B,2,0)),d=l=0,i.mode=3;case 3:for(;d<32;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}i.head&&(i.head.time=l),512&i.flags&&(B[0]=255&l,B[1]=l>>>8&255,B[2]=l>>>16&255,B[3]=l>>>24&255,i.check=N(i.check,B,4,0)),d=l=0,i.mode=4;case 4:for(;d<16;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}i.head&&(i.head.xflags=255&l,i.head.os=l>>8),512&i.flags&&(B[0]=255&l,B[1]=l>>>8&255,i.check=N(i.check,B,2,0)),d=l=0,i.mode=5;case 5:if(1024&i.flags){for(;d<16;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}i.length=l,i.head&&(i.head.extra_len=l),512&i.flags&&(B[0]=255&l,B[1]=l>>>8&255,i.check=N(i.check,B,2,0)),d=l=0}else i.head&&(i.head.extra=null);i.mode=6;case 6:if(1024&i.flags&&(s<(h=i.length)&&(h=s),h&&(i.head&&(x=i.head.extra_len-i.length,i.head.extra||(i.head.extra=new Array(i.head.extra_len)),z.arraySet(i.head.extra,n,r,h,x)),512&i.flags&&(i.check=N(i.check,n,h,r)),s-=h,r+=h,i.length-=h),i.length))break e;i.length=0,i.mode=7;case 7:if(2048&i.flags){if(0===s)break e;for(h=0;x=n[r+h++],i.head&&x&&i.length<65536&&(i.head.name+=String.fromCharCode(x)),x&&h<s;);if(512&i.flags&&(i.check=N(i.check,n,h,r)),s-=h,r+=h,x)break e}else i.head&&(i.head.name=null);i.length=0,i.mode=8;case 8:if(4096&i.flags){if(0===s)break e;for(h=0;x=n[r+h++],i.head&&x&&i.length<65536&&(i.head.comment+=String.fromCharCode(x)),x&&h<s;);if(512&i.flags&&(i.check=N(i.check,n,h,r)),s-=h,r+=h,x)break e}else i.head&&(i.head.comment=null);i.mode=9;case 9:if(512&i.flags){for(;d<16;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}if(l!==(65535&i.check)){e.msg="header crc mismatch",i.mode=30;break}d=l=0}i.head&&(i.head.hcrc=i.flags>>9&1,i.head.done=!0),e.adler=i.check=0,i.mode=12;break;case 10:for(;d<32;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}e.adler=i.check=L(l),d=l=0,i.mode=11;case 11:if(0===i.havedict)return e.next_out=o,e.avail_out=f,e.next_in=r,e.avail_in=s,i.hold=l,i.bits=d,2;e.adler=i.check=1,i.mode=12;case 12:if(5===t||6===t)break e;case 13:if(i.last){l>>>=7&d,d-=7&d,i.mode=27;break}for(;d<3;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}switch(i.last=1&l,d-=1,3&(l>>>=1)){case 0:i.mode=14;break;case 1:if(H(i),i.mode=20,6!==t)break;l>>>=2,d-=2;break e;case 2:i.mode=17;break;case 3:e.msg="invalid block type",i.mode=30}l>>>=2,d-=2;break;case 14:for(l>>>=7&d,d-=7&d;d<32;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}if((65535&l)!=(l>>>16^65535)){e.msg="invalid stored block lengths",i.mode=30;break}if(i.length=65535&l,d=l=0,i.mode=15,6===t)break e;case 15:i.mode=16;case 16:if(h=i.length){if(s<h&&(h=s),f<h&&(h=f),0===h)break e;z.arraySet(a,n,r,h,o),s-=h,r+=h,f-=h,o+=h,i.length-=h;break}i.mode=12;break;case 17:for(;d<14;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}if(i.nlen=257+(31&l),l>>>=5,d-=5,i.ndist=1+(31&l),l>>>=5,d-=5,i.ncode=4+(15&l),l>>>=4,d-=4,286<i.nlen||30<i.ndist){e.msg="too many length or distance symbols",i.mode=30;break}i.have=0,i.mode=18;case 18:for(;i.have<i.ncode;){for(;d<3;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}i.lens[A[i.have++]]=7&l,l>>>=3,d-=3}for(;i.have<19;)i.lens[A[i.have++]]=0;if(i.lencode=i.lendyn,i.lenbits=7,S={bits:i.lenbits},y=C(0,i.lens,0,19,i.lencode,0,i.work,S),i.lenbits=S.bits,y){e.msg="invalid code lengths set",i.mode=30;break}i.have=0,i.mode=19;case 19:for(;i.have<i.nlen+i.ndist;){for(;k=(Z=i.lencode[l&(1<<i.lenbits)-1])>>>16&255,_=65535&Z,!((w=Z>>>24)<=d);){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}if(_<16)l>>>=w,d-=w,i.lens[i.have++]=_;else{if(16===_){for(E=w+2;d<E;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}if(l>>>=w,d-=w,0===i.have){e.msg="invalid bit length repeat",i.mode=30;break}x=i.lens[i.have-1],h=3+(3&l),l>>>=2,d-=2}else if(17===_){for(E=w+3;d<E;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}d-=w,x=0,h=3+(7&(l>>>=w)),l>>>=3,d-=3}else{for(E=w+7;d<E;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}d-=w,x=0,h=11+(127&(l>>>=w)),l>>>=7,d-=7}if(i.have+h>i.nlen+i.ndist){e.msg="invalid bit length repeat",i.mode=30;break}for(;h--;)i.lens[i.have++]=x}}if(30===i.mode)break;if(0===i.lens[256]){e.msg="invalid code -- missing end-of-block",i.mode=30;break}if(i.lenbits=9,S={bits:i.lenbits},y=C(I,i.lens,0,i.nlen,i.lencode,0,i.work,S),i.lenbits=S.bits,y){e.msg="invalid literal/lengths set",i.mode=30;break}if(i.distbits=6,i.distcode=i.distdyn,S={bits:i.distbits},y=C(D,i.lens,i.nlen,i.ndist,i.distcode,0,i.work,S),i.distbits=S.bits,y){e.msg="invalid distances set",i.mode=30;break}if(i.mode=20,6===t)break e;case 20:i.mode=21;case 21:if(6<=s&&258<=f){e.next_out=o,e.avail_out=f,e.next_in=r,e.avail_in=s,i.hold=l,i.bits=d,O(e,u),o=e.next_out,a=e.output,f=e.avail_out,r=e.next_in,n=e.input,s=e.avail_in,l=i.hold,d=i.bits,12===i.mode&&(i.back=-1);break}for(i.back=0;k=(Z=i.lencode[l&(1<<i.lenbits)-1])>>>16&255,_=65535&Z,!((w=Z>>>24)<=d);){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}if(k&&0==(240&k)){for(g=w,v=k,p=_;k=(Z=i.lencode[p+((l&(1<<g+v)-1)>>g)])>>>16&255,_=65535&Z,!(g+(w=Z>>>24)<=d);){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}l>>>=g,d-=g,i.back+=g}if(l>>>=w,d-=w,i.back+=w,i.length=_,0===k){i.mode=26;break}if(32&k){i.back=-1,i.mode=12;break}if(64&k){e.msg="invalid literal/length code",i.mode=30;break}i.extra=15&k,i.mode=22;case 22:if(i.extra){for(E=i.extra;d<E;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}i.length+=l&(1<<i.extra)-1,l>>>=i.extra,d-=i.extra,i.back+=i.extra}i.was=i.length,i.mode=23;case 23:for(;k=(Z=i.distcode[l&(1<<i.distbits)-1])>>>16&255,_=65535&Z,!((w=Z>>>24)<=d);){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}if(0==(240&k)){for(g=w,v=k,p=_;k=(Z=i.distcode[p+((l&(1<<g+v)-1)>>g)])>>>16&255,_=65535&Z,!(g+(w=Z>>>24)<=d);){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}l>>>=g,d-=g,i.back+=g}if(l>>>=w,d-=w,i.back+=w,64&k){e.msg="invalid distance code",i.mode=30;break}i.offset=_,i.extra=15&k,i.mode=24;case 24:if(i.extra){for(E=i.extra;d<E;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}i.offset+=l&(1<<i.extra)-1,l>>>=i.extra,d-=i.extra,i.back+=i.extra}if(i.offset>i.dmax){e.msg="invalid distance too far back",i.mode=30;break}i.mode=25;case 25:if(0===f)break e;if(h=u-f,i.offset>h){if((h=i.offset-h)>i.whave&&i.sane){e.msg="invalid distance too far back",i.mode=30;break}h>i.wnext?(h-=i.wnext,b=i.wsize-h):b=i.wnext-h,h>i.length&&(h=i.length),m=i.window}else m=a,b=o-i.offset,h=i.length;for(f<h&&(h=f),f-=h,i.length-=h;a[o++]=m[b++],--h;);0===i.length&&(i.mode=21);break;case 26:if(0===f)break e;a[o++]=i.length,f--,i.mode=21;break;case 27:if(i.wrap){for(;d<32;){if(0===s)break e;s--,l|=n[r++]<<d,d+=8}if(u-=f,e.total_out+=u,i.total+=u,u&&(e.adler=i.check=i.flags?N(i.check,a,u,o-u):R(i.check,a,u,o-u)),u=f,(i.flags?l:L(l))!==i.check){e.msg="incorrect data check",i.mode=30;break}d=l=0}i.mode=28;case 28:if(i.wrap&&i.flags){for(;d<32;){if(0===s)break e;s--,l+=n[r++]<<d,d+=8}if(l!==(4294967295&i.total)){e.msg="incorrect length check",i.mode=30;break}d=l=0}i.mode=29;case 29:y=1;break e;case 30:y=-3;break e;case 31:return-4;case 32:default:return U}return e.next_out=o,e.avail_out=f,e.next_in=r,e.avail_in=s,i.hold=l,i.bits=d,(i.wsize||u!==e.avail_out&&i.mode<30&&(i.mode<27||4!==t))&&j(e,e.output,e.next_out,u-e.avail_out)?(i.mode=31,-4):(c-=e.avail_in,u-=e.avail_out,e.total_in+=c,e.total_out+=u,i.total+=u,i.wrap&&u&&(e.adler=i.check=i.flags?N(i.check,a,u,e.next_out-u):R(i.check,a,u,e.next_out-u)),e.data_type=i.bits+(i.last?64:0)+(12===i.mode?128:0)+(20===i.mode||15===i.mode?256:0),(0===c&&0===u||4===t)&&y===T&&(y=-5),y)},i.inflateEnd=function(e){if(!e||!e.state)return U;var t=e.state;return t.window&&(t.window=null),e.state=null,T},i.inflateGetHeader=function(e,t){var i;return e&&e.state?0==(2&(i=e.state).wrap)?U:((i.head=t).done=!1,T):U},i.inflateSetDictionary=function(e,t){var i,n=t.length;return e&&e.state?0!==(i=e.state).wrap&&11!==i.mode?U:11===i.mode&&R(1,t,n,0)!==i.check?-3:j(e,t,n,n)?(i.mode=31,-4):(i.havedict=1,T):U},i.inflateInfo="pako inflate (from Nodeca project)"},{"../utils/common":1,"./adler32":3,"./crc32":5,"./inffast":7,"./inftrees":9}],9:[function(e,t,i){"use strict";var I=e("../utils/common"),D=[3,4,5,6,7,8,9,10,11,13,15,17,19,23,27,31,35,43,51,59,67,83,99,115,131,163,195,227,258,0,0],T=[16,16,16,16,16,16,16,16,17,17,17,17,18,18,18,18,19,19,19,19,20,20,20,20,21,21,21,21,16,72,78],U=[1,2,3,4,5,7,9,13,17,25,33,49,65,97,129,193,257,385,513,769,1025,1537,2049,3073,4097,6145,8193,12289,16385,24577,0,0],F=[16,16,16,16,17,17,18,18,19,19,20,20,21,21,22,22,23,23,24,24,25,25,26,26,27,27,28,28,29,29,64,64];t.exports=function(e,t,i,n,a,r,o,s){var f,l,d,c,u,h,b,m,w,k=s.bits,_=0,g=0,v=0,p=0,x=0,y=0,S=0,E=0,Z=0,B=0,A=null,z=0,R=new I.Buf16(16),N=new I.Buf16(16),O=null,C=0;for(_=0;_<=15;_++)R[_]=0;for(g=0;g<n;g++)R[t[i+g]]++;for(x=k,p=15;1<=p&&0===R[p];p--);if(p<x&&(x=p),0===p)return a[r++]=20971520,a[r++]=20971520,s.bits=1,0;for(v=1;v<p&&0===R[v];v++);for(x<v&&(x=v),_=E=1;_<=15;_++)if(E<<=1,(E-=R[_])<0)return-1;if(0<E&&(0===e||1!==p))return-1;for(N[1]=0,_=1;_<15;_++)N[_+1]=N[_]+R[_];for(g=0;g<n;g++)0!==t[i+g]&&(o[N[t[i+g]]++]=g);if(0===e?(A=O=o,h=19):1===e?(A=D,z-=257,O=T,C-=257,h=256):(A=U,O=F,h=-1),_=v,u=r,S=g=B=0,d=-1,c=(Z=1<<(y=x))-1,1===e&&852<Z||2===e&&592<Z)return 1;for(;;){for(b=_-S,o[g]<h?(m=0,w=o[g]):o[g]>h?(m=O[C+o[g]],w=A[z+o[g]]):(m=96,w=0),f=1<<_-S,v=l=1<<y;a[u+(B>>S)+(l-=f)]=b<<24|m<<16|w|0,0!==l;);for(f=1<<_-1;B&f;)f>>=1;if(0!==f?(B&=f-1,B+=f):B=0,g++,0==--R[_]){if(_===p)break;_=t[i+o[g]]}if(x<_&&(B&c)!==d){for(0===S&&(S=x),u+=v,E=1<<(y=_-S);y+S<p&&!((E-=R[y+S])<=0);)y++,E<<=1;if(Z+=1<<y,1===e&&852<Z||2===e&&592<Z)return 1;a[d=B&c]=x<<24|y<<16|u-r|0}}return 0!==B&&(a[u+B]=_-S<<24|64<<16|0),s.bits=x,0}},{"../utils/common":1}],10:[function(e,t,i){"use strict";t.exports={2:"need dictionary",1:"stream end",0:"","-1":"file error","-2":"stream error","-3":"data error","-4":"insufficient memory","-5":"buffer error","-6":"incompatible version"}},{}],11:[function(e,t,i){"use strict";t.exports=function(){this.input=null,this.next_in=0,this.avail_in=0,this.total_in=0,this.output=null,this.next_out=0,this.avail_out=0,this.total_out=0,this.msg="",this.state=null,this.data_type=2,this.adler=0}},{}],"/lib/inflate.js":[function(e,t,i){"use strict";var c=e("./zlib/inflate"),u=e("./utils/common"),h=e("./utils/strings"),b=e("./zlib/constants"),n=e("./zlib/messages"),a=e("./zlib/zstream"),r=e("./zlib/gzheader"),m=Object.prototype.toString;function o(e){if(!(this instanceof o))return new o(e);this.options=u.assign({chunkSize:16384,windowBits:0,to:""},e||{});var t=this.options;t.raw&&0<=t.windowBits&&t.windowBits<16&&(t.windowBits=-t.windowBits,0===t.windowBits&&(t.windowBits=-15)),!(0<=t.windowBits&&t.windowBits<16)||e&&e.windowBits||(t.windowBits+=32),15<t.windowBits&&t.windowBits<48&&0==(15&t.windowBits)&&(t.windowBits|=15),this.err=0,this.msg="",this.ended=!1,this.chunks=[],this.strm=new a,this.strm.avail_out=0;var i=c.inflateInit2(this.strm,t.windowBits);if(i!==b.Z_OK)throw new Error(n[i]);if(this.header=new r,c.inflateGetHeader(this.strm,this.header),t.dictionary&&("string"==typeof t.dictionary?t.dictionary=h.string2buf(t.dictionary):"[object ArrayBuffer]"===m.call(t.dictionary)&&(t.dictionary=new Uint8Array(t.dictionary)),t.raw&&(i=c.inflateSetDictionary(this.strm,t.dictionary))!==b.Z_OK))throw new Error(n[i])}function s(e,t){var i=new o(t);if(i.push(e,!0),i.err)throw i.msg||n[i.err];return i.result}o.prototype.push=function(e,t){var i,n,a,r,o,s=this.strm,f=this.options.chunkSize,l=this.options.dictionary,d=!1;if(this.ended)return!1;n=t===~~t?t:!0===t?b.Z_FINISH:b.Z_NO_FLUSH,"string"==typeof e?s.input=h.binstring2buf(e):"[object ArrayBuffer]"===m.call(e)?s.input=new Uint8Array(e):s.input=e,s.next_in=0,s.avail_in=s.input.length;do{if(0===s.avail_out&&(s.output=new u.Buf8(f),s.next_out=0,s.avail_out=f),(i=c.inflate(s,b.Z_NO_FLUSH))===b.Z_NEED_DICT&&l&&(i=c.inflateSetDictionary(this.strm,l)),i===b.Z_BUF_ERROR&&!0===d&&(i=b.Z_OK,d=!1),i!==b.Z_STREAM_END&&i!==b.Z_OK)return this.onEnd(i),!(this.ended=!0);s.next_out&&(0!==s.avail_out&&i!==b.Z_STREAM_END&&(0!==s.avail_in||n!==b.Z_FINISH&&n!==b.Z_SYNC_FLUSH)||("string"===this.options.to?(a=h.utf8border(s.output,s.next_out),r=s.next_out-a,o=h.buf2string(s.output,a),s.next_out=r,s.avail_out=f-r,r&&u.arraySet(s.output,s.output,a,r,0),this.onData(o)):this.onData(u.shrinkBuf(s.output,s.next_out)))),0===s.avail_in&&0===s.avail_out&&(d=!0)}while((0<s.avail_in||0===s.avail_out)&&i!==b.Z_STREAM_END);return i===b.Z_STREAM_END&&(n=b.Z_FINISH),n===b.Z_FINISH?(i=c.inflateEnd(this.strm),this.onEnd(i),this.ended=!0,i===b.Z_OK):n!==b.Z_SYNC_FLUSH||(this.onEnd(b.Z_OK),!(s.avail_out=0))},o.prototype.onData=function(e){this.chunks.push(e)},o.prototype.onEnd=function(e){e===b.Z_OK&&("string"===this.options.to?this.result=this.chunks.join(""):this.result=u.flattenChunks(this.chunks)),this.chunks=[],this.err=e,this.msg=this.strm.msg},i.Inflate=o,i.inflate=s,i.inflateRaw=function(e,t){return(t=t||{}).raw=!0,s(e,t)},i.ungzip=s},{"./utils/common":1,"./utils/strings":2,"./zlib/constants":4,"./zlib/gzheader":6,"./zlib/inflate":8,"./zlib/messages":10,"./zlib/zstream":11}]},{},[])("/lib/inflate.js")});

function kiemTraLoiDriveEPS() {
  const endpoint = 'https://www.googleapis.com/drive/v3/about?fields=importFormats';
  const response = UrlFetchApp.fetch(endpoint, {headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken()}, muteHttpExceptions: true, followRedirects: false});
  const body = JSON.parse(response.getContentText());
  const error = body.error || {};
  Logger.log(JSON.stringify({endpoint: endpoint, http: response.getResponseCode(), status: error.status, message: error.message, reasons: (error.details || []).map(function(item) {return item.reason;})}));
}

function yeuCauQuyenDriveFile() {
  ScriptApp.requireScopes(ScriptApp.AuthMode.FULL, ['https://www.googleapis.com/auth/drive.file']);
  kiemTraLoiDriveEPS();
}


function thuOcrHpg2025() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) throw new Error('OCR_ALREADY_RUNNING');
  try {
    thuOcrHpg2025_();
  } finally {
    lock.releaseLock();
  }
}

function thuOcrHpg2025_() {
  const state = PropertiesService.getScriptProperties();
  const resultKey = 'DA6_HPG_FY2025_PAGE50_OCR_V1';
  const previous = state.getProperty(resultKey);
  if (previous) {
    Logger.log('OCR_CACHED http=0 ' + previous);
    return;
  }
  const url = 'https://file.hoaphat.com.vn/hoaphat-com-vn/2026/03/20260327-hpg-bctc-hop-nhat-nam-2025-sau-kiem-toan.pdf';
  const response = UrlFetchApp.fetch(url, {muteHttpExceptions: true, followRedirects: false, headers: {Range: 'bytes=7656076-7806895'}});
  if (response.getResponseCode() !== 206) throw new Error('SOURCE_HTTP ' + response.getResponseCode());
  const image = response.getBlob().setContentType('image/jpeg').setName('HPG-2025-page-50.jpg');
  const bytes = image.getBytes();
  const hash = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, bytes).map(b => ('0' + (b & 255).toString(16)).slice(-2)).join('');
  if (hash !== '723f581f04411f01272da79861efcf4b368924d8df19ffabebc4cade8b02cdad') throw new Error('NEEDS_REVIEW: page image checksum mismatch');
  Logger.log('SOURCE_HTTP 206 page=50 bytes=' + bytes.length);
  const file = Drive.Files.create({name: 'DATA_ANALYST HPG 2025 OCR TEMP', mimeType: 'application/vnd.google-apps.document'}, image, {ocrLanguage: 'vi', fields: 'id,mimeType'});
  let evidence;
  try {
    const exported = UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/' + encodeURIComponent(file.id) + '/export?mimeType=text%2Fplain&alt=media', {headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken()}, muteHttpExceptions: true, followRedirects: false});
    if (exported.getResponseCode() !== 200) throw new Error('OCR_EXPORT_HTTP ' + exported.getResponseCode());
    const text = exported.getContentText();
    const normalized = text.normalize('NFC').replace(/\s+/g, ' ');
    const block = normalized.match(/LÃI CƠ BẢN TRÊN CỔ PHIẾU.*?Năm nay Năm trước \(Trình bày lại\) (.*?) Tại ngày 31 tháng 12 năm 2025/i);
    if (!block || !/HÒA PHÁT.*?BÁO CÁO TÀI CHÍNH HỢP NHẤT/i.test(normalized)) {
      Logger.log('NEEDS_REVIEW: OCR section or year headers missing');
      return;
    }
    const cells = block[1].split(' ');
    // The plain export moves the prior-year share count after both EPS cells.
    if (cells.length !== 10 || cells.some(cell => !/^\(?\d{1,3}(?:\.\d{3})+\)?$/.test(cell)) || cells[6] !== cells[9]) {
      Logger.log('NEEDS_REVIEW: OCR column layout changed');
      return;
    }
    const values = cells.map(cell => Number(cell.replace(/[.()]/g, '')));
    const [parent, priorParent, fund, priorFund, numerator, priorNumerator, shares, reported, priorReported] = values;
    if (parent - fund !== numerator || priorParent - priorFund !== priorNumerator || Math.round(numerator / shares) !== reported || Math.round(priorNumerator / shares) !== priorReported) {
      Logger.log('NEEDS_REVIEW: OCR values fail reconciliation');
      return;
    }
    evidence = {period: '2025-12-31', url, pdfPage: 50, printedPage: 48, note: 38, hash, parent, fund, numerator, shares, eps: numerator / shares, reported};
  } finally {
    const result = Drive.Files.update({trashed: true}, file.id, null, {fields: 'trashed'});
    Logger.log('OCR_TEMP_TRASHED=' + result.trashed);
    if (result.trashed !== true) throw new Error('OCR_CLEANUP_UNCONFIRMED');
  }
  state.setProperty(resultKey, JSON.stringify(evidence));
  Logger.log('OCR_RECONCILED ' + JSON.stringify(evidence));
}

function kiemThuNguonBctcV61() {
  const sheet = da5DataSheet_('Finance_Evidence', DA5_EVIDENCE_COLUMNS, false);
  const symbols = sheet.getRange(2, 2, sheet.getLastRow()-1, 1).getDisplayValues().flat();
  const urls = sheet.getRange(2, 10, symbols.length, 1).getDisplayValues().flat();
  const domains = {FPT:'fpt.com', HPG:'hoaphat.com.vn', VNM:'vinamilk.com.vn'};
  for (const symbol of Object.keys(domains)) {
    const reports = urls.filter((url,i) => {
      const host = (url.match(/^https:\/\/([a-z0-9.-]+)\//i)||[])[1];
      return symbols[i] === symbol && host && (host === domains[symbol] || host.endsWith('.'+domains[symbol]));
    });
    const url = reports.find(u => /\.(xlsx|xbrl)(\?|$)/i.test(u)) || reports.find(u=>/2025.*(?:consolidated|hop)|(?:consolidated|hop).*2025/i.test(u)) || reports[0];
    if (!url) { Logger.log(symbol+' BLOCKED no official evidence URL http=0'); continue; }
    const response = UrlFetchApp.fetch(url,{headers:{Range:'bytes=0-65535'},muteHttpExceptions:true,followRedirects:false});
    const bytes = response.getContent();
    const signature = String.fromCharCode.apply(null,bytes.slice(0,8));
    const type = signature.startsWith('%PDF-')?'PDF':signature.startsWith('PK')?'ZIP_CONTAINER':'OTHER';
    Logger.log(JSON.stringify({symbol,url,http:1,status:response.getResponseCode(),type,bytes:bytes.length,ocr:0,result:'NEEDS_REVIEW',reason:'EPS section and period not verified'}));
  }
  thuOcrHpg2025();
}

function kiemThuThiTruongV62() {
  const book = daBook_();
  const prices = da5MarketRows_();
  const cache = da5OpenPriceCache_(prices);
  const watch = new Set(da5Watchlist_());
  const scan = book.getSheetByName('Market_Scan').getDataRange().getValues().slice(1);
  const summary = scan.filter(r=>r[3]==='SUMMARY').pop();
  if (!summary) throw new Error('Missing scan summary');
  const day = daAiDate_(summary[1]);
  const prior = JSON.parse(summary[8]);
  const rows = [];
  for (const [symbol,entry] of cache.entries) {
    if (watch.has(symbol)) continue;
    const price = da5Price_(prices.get(symbol)||[], day, true);
    let stage = 'NO_SESSION_PRICE';
    if (price.last?.day===day) {
      stage = price.medianVolume==null ? 'INSUFFICIENT_HISTORY' : price.medianVolume < DA5.minVolume ? 'LOW_VOLUME' : 'RESEARCH_QUEUE';
    }
    rows.push({symbol, stage, medianVolume:price.medianVolume||0, source:price.last?.url||'', verification:price.last?.status||''});
  }
  rows.sort((a,b)=>b.medianVolume-a.medianVolume);
  const details = JSON.stringify({day,reference:prior.covered, priorCollection:prior.collection, minVolume:DA5.minVolume, rows, httpSSI:0});
  const id='V62_PREFILTER:'+day;
  const existing=scan.find(r=>r[0]===id);
  if (!existing) book.getSheetByName('Market_Scan').appendRow([id,day,daNow_(),'PREFILTER_REPLAY','','','RESEARCH_ONLY','',details]);
  Logger.log((existing?'REPLAY':'SAVED')+' '+details);
}

function kiemTraLichThuThapV621() {
  const now = daNow_();
  const props = PropertiesService.getScriptProperties();
  Logger.log(JSON.stringify({now,weekday:new Date(now.slice(0,10)+'T00:00:00Z').getUTCDay(),reservedSession:props.getProperty('DA5_SSI_SCAN_DAY'),limit:DA5.maxCandidateFetches,triggers:ScriptApp.getProjectTriggers().map(t=>t.getHandlerFunction()),http:0}));
}

function daScanState_(props,day) {
  const state = JSON.parse(props.getProperty('DA5_SCAN_CHECKPOINT') || 'null');
  if (state && state.day===day) return state;
  return {day, runs:0, used:0, done:props.getProperty('DA5_SSI_SCAN_DAY')===day, finished:[], saved:[]};
}
function daScanPersist_(state) {
  PropertiesService.getScriptProperties().setProperty('DA5_SCAN_CHECKPOINT',JSON.stringify(state));
}
function daScanCanResume_(state) {
  return !state.done && state.runs<2 && state.used<DA5.maxCandidateFetches;
}

function kiemTraTrangThaiPhien() {
  const day='2026-11-23';
  const values={DA5_SSI_SCAN_DAY:'2026-11-20'};
  const props={getProperty:key=>values[key]};
  const state=daScanState_(props,day);
  function check(name,yes){if(!yes)throw new Error(name); Logger.log('PASS '+name);}
  check('new session',daScanCanResume_(state));
  values.DA5_SSI_SCAN_DAY=day;
  check('legacy reservation protected',!daScanCanResume_(daScanState_(props,day)));
  state.runs=1;state.used=1;state.finished=['TEST'];
  values.DA5_SCAN_CHECKPOINT=JSON.stringify(state);
  const resumed=daScanState_(props,day);
  check('resume checkpoint',daScanCanResume_(resumed)&&resumed.finished[0]==='TEST'&&resumed.used===1);
  resumed.used=DA5.maxCandidateFetches;check('budget stop',!daScanCanResume_(resumed));
  resumed.used=1;resumed.runs=2;check('retry stop',!daScanCanResume_(resumed));
}