function nghiemThuEodBulk() {
 const props=PropertiesService.getScriptProperties(), lock=LockService.getScriptLock(), key='SSI_BULK_20261125_RESULT'; lock.waitLock(5000);
 try {
 if(props.getProperty(key)){Logger.log(props.getProperty(key));return;}
 const day='2026/11/25', result={day,events:[],pages:[],dailyQuota:'DAILY_QUOTA_UNVERIFIED'}, headers={}, observed=new Map();
 const directory=JSON.parse(props.getProperty('SSI_LIVE_20261125_RESULT')||'{}');result.referenceFields=Object.keys(directory);result.reference=directory.coverage;
 function save(){props.setProperty(key,JSON.stringify(result));}
 function call(path,params,auth){
 if(result.events.length>=7)throw Error('Budget');
 const query=Object.entries(params).map(([k,v])=>k+'='+encodeURIComponent(v)).join('&');
 const event={path,params,time:new Date().toISOString()};result.events.push(event);save();const start=Date.now();
 const options={method:auth?'post':'get',muteHttpExceptions:true,followRedirects:false,headers};
 if(auth){options.contentType='application/json';options.payload=JSON.stringify({apiKey:props.getProperty('SSI_API_KEY'),apiSecret:props.getProperty('SSI_API_SECRET')});}
 const r=UrlFetchApp.fetch('https://api.ssi.com.vn/api/v3/'+path+(query?'?'+query:''),options);event.ms=Date.now()-start;event.http=r.getResponseCode();event.quota={};for(const [k,v] of Object.entries(r.getAllHeaders()))if(/^x-ratelimit-(limit|remaining|reset)$/i.test(k))event.quota[k.toLowerCase()]=v;
 let b;try{b=JSON.parse(r.getContentText());}catch(e){throw Error('INVALID_JSON');}event.code=b.code??null;
 if(event.http!==200||[401,403,429].includes(Number(b.code))){if(!auth)event.msg=String(b.msg||b.message||'').slice(0,160);throw Error('HTTP_OR_API_ERROR');}if(Number(event.quota['x-ratelimit-remaining'])<=2)throw Error('QUOTA_STOP');return b;}
 try{
 const auth=call('auth/token',{},true), token=auth.accessToken||auth.data?.accessToken;if(!token)throw Error('TOKEN_MISSING');headers.Authorization='Bearer '+token;
 const list=call('data/indexList',{}), indices=Array.isArray(list)?list:list.data;if(!Array.isArray(indices))throw Error('INDEX_SCHEMA');result.indexSample=indices[0];
 const norm=s=>String(s||'').toUpperCase().replace(/[^A-Z0-9]/g,'');
 const codes=indices.map(i=>typeof i==='string'?i:(i.indexCode||i.indexId||i.indexID||i.indexSymbol||i.index||i.symbol||i.code)).filter(x=>typeof x==='string');result.indexCodes=codes.slice(0,80);
 const broad=[['VNINDEX','VN'],['HNXINDEX','HNX'],['UPCOMINDEX','UPCOM']].map(names=>codes.find(c=>names.includes(norm(c))));
 function summary(selector,pageIndex){const params=Object.assign({},selector,{from:day,to:day,pageIndex,pageSize:1000});const b=call('data/securitiesSummary',params);if(!Array.isArray(b.data))throw Error('SUMMARY_SCHEMA');const page={selector,pageIndex,returnedPage:b.pageIndex,size:b.pageSize,pages:b.pagesCount,total:b.itemsCount,rows:b.data.length,wrongDay:0,missing:0,duplicates:0,conflicts:0};result.pages.push(page);const seen=new Set(),valid=new Set();
 for(const r of b.data){const symbol=String(r.symbol||'').trim(),date=String(r.tradingDate||'').slice(0,10).replace(/-/g,'/');if(date!==day){page.wrongDay++;continue;}const number=v=>(typeof v==='number'||typeof v==='string'&&/^\d+(\.\d+)?$/.test(v.trim()))?Number(v):NaN;const close=number(r.close),vol=number(r.totalMatch);if(!symbol||!Number.isFinite(close)||close<=0||!Number.isFinite(vol)||vol<0){page.missing++;continue;}const id=symbol+'|'+date, pair=JSON.stringify([close,vol]);if(seen.has(id)||selector.index&&observed.has(id))page.duplicates++;seen.add(id);if(observed.has(id)&&observed.get(id)!==pair)page.conflicts++;if(selector.index)observed.set(id,pair);valid.add(symbol);if(!page.sample&&vol>0)page.sample={symbol,tradingDate:r.tradingDate,close:r.close,totalMatch:r.totalMatch,totalDeal:r.totalDeal,totalMatchValue:r.totalMatchValue};}page.unique=new Set(b.data.map(x=>x.symbol).filter(Boolean)).size;page.validUnique=valid.size;return page;}
 for(const index of broad.filter(Boolean))summary({index},1);if(!broad.some(Boolean))throw Error('NO_BROAD_INDEX_MATCH');const second=result.pages.find(p=>Number(p.pages)>1);if(second)summary(second.selector,2);const sample=result.pages.find(p=>p.sample)?.sample;if(sample){const check=summary({symbol:sample.symbol},1);result.match=check.sample?.symbol===sample.symbol&&check.conflicts===0&&check.validUnique===1;}
 result.validUnique=observed.size;
 }catch(e){result.stop=String(e.message).slice(0,100);}finally{save();Logger.log(props.getProperty(key));}
 }finally{lock.releaseLock();}
}