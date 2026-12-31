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

function da5StoreScan_(sheet, day, snapshot) {
  const generatedAt = daNow_()+' +07:00';
  const key = 'SCAN:'+day;
  const count = sheet.getLastRow()-1;
  const ids = new Set(count>0?sheet.getRange(2,1,count,1).getDisplayValues().map(row=>row[0]):[]);
  const toStore = [];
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
        if (idsWritten[i]===row[0] && ['PREFILTER','FINANCE_RESEARCH'].includes(row[3])) {
          Logger.log((row[3]==='PREFILTER'?'PREFILTER':'FINANCE_QUEUED')+' '+JSON.stringify({run:snapshot.collection.trace.run,id:row[0],status:row[6]}));
        }
      });
    }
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
      if (!state.published && state.saved.length) {
        const collection={trace:{run:state.run, saved:state.saved}};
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
