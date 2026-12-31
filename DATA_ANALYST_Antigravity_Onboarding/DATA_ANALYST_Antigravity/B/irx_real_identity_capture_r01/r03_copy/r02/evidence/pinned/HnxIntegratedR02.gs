// Queue-driven, pre-claim issuer enrichment. Acquisition only; never establishes independent registry identity.
function daHIR2Candidates_(input,now) {
  if(!input||Object.keys(input).sort().join(',')!=='excludedSymbols,queue,queueObservedAt,queueSource'||!Array.isArray(input.queue)||input.queue.length>5000||!Array.isArray(input.excludedSymbols)||input.excludedSymbols.length>5000||!input.excludedSymbols.every(daIRR01Symbol_)||typeof input.queueSource!=='string'||!input.queueSource.trim()||input.queueSource.length>1000||!Number.isSafeInteger(input.queueObservedAt)||input.queueObservedAt<0||input.queueObservedAt>now||now-input.queueObservedAt>3600000)throw Error('QUEUE_SNAPSHOT_INVALID_OR_STALE');
  const ids=new Map(), boards=new Map();
  for(const q of input.queue){
    if(!q||typeof q.id!=='string'||!q.id||typeof q.kind!=='string')throw Error('QUEUE_INVALID');
    ids.set(q.id,(ids.get(q.id)||0)+1);
    if(q.kind==='FINANCE_RESEARCH'){
      if(!daIRR01Symbol_(q.symbol)||!daIRR01Board_(q.exchange))throw Error('QUEUE_IDENTITY_INVALID');
      if(!boards.has(q.symbol))boards.set(q.symbol,new Set());boards.get(q.symbol).add(q.exchange);
    }
  }
  const list=input.queue.filter(q=>q.kind==='FINANCE_RESEARCH'&&q.status==='QUEUED'&&q.exchange==='HNX'&&ids.get(q.id)===1&&boards.get(q.symbol).size===1&&!input.excludedSymbols.includes(q.symbol)&&!daG2B1Admit_(q,{policy:{mode:'SANDBOX'},ready:null})).filter(q=>{
    const d=JSON.parse(q.details);return !(d.retryAt>now)&&!q.urlFormula&&!String(q.urlValue||q.url||'').startsWith('=');
  }).sort((a,b)=>b.tradeDate.localeCompare(a.tradeDate)||a.id.localeCompare(b.id));
  const seen=new Set();return list.filter(q=>{if(seen.has(q.symbol))return false;seen.add(q.symbol);return true;}).slice(0,2);
}
function daHIR2Enrich_(q,c,io) {
  const url=daIRR01PlanHnx_(q); if(!url)throw Error('PROFILE_ROUTE_INVALID');
  const raw=daIRCRead_(c,url,200,io);if(!/^\s*<!DOCTYPE html>/i.test(raw))throw Error('PROFILE_HTML_INVALID');
  const uncommented=raw.replace(/<!--[\s\S]*?-->/g,'');
  const script=daIRBOne_(uncommented,/<script\b[^>]*>\s*var _stock_code = '([A-Z0-9]+)';\s*var _market_code = '([A-Z]+)';[\s\S]*?<\/script>/gi);
  const body=uncommented.replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi,'');
  const tbl=daIRBOne_(body,/<table\s+class="tb-data tb-issuer-details"\s*>([\s\S]*?)<\/table>/gi)[1];
  const fields=new Map();for(const row of tbl.matchAll(/<tr\b[^>]*>\s*<td\b[^>]*>([\s\S]*?)<\/td>\s*<td\b[^>]*>([\s\S]*?)<\/td>\s*<\/tr>/gi)){
    const k=daIRBText_(row[1]);if(fields.has(k))throw Error('DUPLICATE_FIELD');fields.set(k,daIRBText_(row[2]));
  }
  if(script[1]!==q.symbol||script[2]!=='NY'||q.exchange!=='HNX'||fields.get('Thị trường:')!=='Niêm yết')throw Error('ISSUER_MARKET_MISMATCH');
  const name=fields.get('Tên TCPH:'),sector=fields.get('Tên ngành:');
  if(!name||name.length>300||/[<>\u0000-\u001f]/.test(name)||!sector)throw Error('ISSUER_FIELDS_INVALID');
  // Narrow exact taxonomy: observed 03000 in captured VHE; official HNX 11000/10000 public listings.
  // Unknown label/code fails closed. No inference from names, no issuer-specific mapping.
  const classes={'03000 - Công nghiệp':'NON_FINANCIAL','11000 - Hoạt động kinh doanh bất động sản':'NON_FINANCIAL','10000 - Tài chính':'FINANCIAL'};
  const sectorClass=Object.prototype.hasOwnProperty.call(classes,sector)?classes[sector]:'UNKNOWN';
  const proof={schema:'HNX_PROFILE_ENRICH_R02',symbol:q.symbol,exchange:q.exchange,queueId:q.id,name,sector,sectorClass,sourceUrl:url,rawSha256:c.sha256,observedAt:c.observedAt,identity:'QUEUE_SYMBOL_BOARD_MATCH_OFFICIAL_PROFILE_NAME_NOT_INDEPENDENTLY_CORROBORATED'};
  return {issuer:{symbol:q.symbol,exchange:q.exchange,name},proof,ref:'HNXENRICH2:'+io.shaText(JSON.stringify(proof))};
}
function daHIR2Acquire_(input,io,opt){
  const out={state:'PARTIAL',calls:0,captures:[],enrichment:[],selection:null,chain:null,document:null,financialVerification:'NOT_TESTED',providerReady:false,registryPublication:'BLOCKED_INDEPENDENT_IDENTITY_REQUIRED'};
  const bytes=new Map();let start;const stop=r=>{out.reason=r;return {report:out,bytes};};
  try{
    if(!opt||opt.mode!=='SANDBOX_CAPTURE_R02'||opt.permission!=='OWNER_ATTESTED'||opt.maxCalls!==5||opt.timeoutSec!==15||opt.budgetMs!==100000||opt.pdfMaxBytes!==8000000||opt.downloadPdf!==true)throw Error('POLICY_REFUSED');
    start=io.now();if(!Number.isSafeInteger(start)||start<0)throw Error('CLOCK_INVALID');
    out.startedAt=start;
    const choices=daHIR2Candidates_(input,start);if(!choices.length)throw Error('NO_ELIGIBLE_DYNAMIC_QUEUE_ROW');
    function fetch(url,role){
      const t=io.now(); if(!Number.isSafeInteger(t)||t<start||t-start+15000>opt.budgetMs||out.calls>=opt.maxCalls)throw Error('BUDGET_STOP');
      out.calls++; const r=io.fetch(url,{timeoutSeconds:15,followRedirects:false,muteHttpExceptions:true,validateHttpsCertificates:true,method:'get'});
      const end=io.now(); if(!r||!r.bytes||!Number.isSafeInteger(end)||end<t)throw Error('RESPONSE_INVALID');
      const h=io.shaBytes(r.bytes), size=r.bytes.length;
      const c={role,url,finalUrl:url,status:r.status,contentType:r.contentType,sha256:h,size,observedAt:end,elapsedMs:end-t,permission:opt.permission,redirect:false,followRedirects:false};
      // Only store safe bounded Location and raw bytes. Never follow unknown or external redirects.
      if(typeof r.location==='string'&&r.location.length<=1200&&/^(?:https:\/\/www\.hnx\.vn)?\/(?!\/)(?:[A-Za-z0-9_./()-]|%20)*$/.test(r.location)&&!r.location.includes('..'))c.location=r.location;
      out.captures.push(c);
      const limit=role==='pdf'?opt.pdfMaxBytes:500000;
      if(!daIRR01Digest_(h)||!Number.isSafeInteger(size)||size<1||size>limit)throw Error('BODY_SIZE_UNSUPPORTED');
      if(role!=='pdf') {
        if(!/^text\/html\s*;\s*charset=utf-8$/i.test(r.contentType||''))throw Error('BODY_TYPE_UNSUPPORTED');
        const text=io.decodeUtf8(r.bytes);
        if(typeof text!=='string'||io.shaText(text)!==h||/cf-chl-|captcha-delivery\.com|(?:api[_-]?key|access[_-]?token|client[_-]?secret|password|authorization|session[_-]?id)\s*[:=]\s*["'][\w./+=-]{8,}|(?:[?&]|&amp;)(?:token|sig|signature|key|session|auth)\s*=/i.test(text))throw Error('RAW_RETENTION_REFUSED');
      } else {
        if(r.status!==200||!/^application\/(?:pdf|octet-stream)(?:\s*;|$)/i.test(r.contentType||''))throw Error('PDF_RESPONSE_UNSUPPORTED');
        const ascii=x=>Array.from(x,v=>String.fromCharCode(v&255)).join('');
        if(!/^%PDF-\d\.\d/.test(ascii(r.bytes.slice(0,8)))||!/%%EOF\s*$/.test(ascii(r.bytes.slice(-1024))))throw Error('PDF_ENVELOPE_INVALID');
      }
      bytes.set(h,r.bytes);
      if(end-start>opt.budgetMs||end-t>15000)throw Error('TRANSPORT_BUDGET_EXCEEDED');
      return c;
    }
    const reader={readBytes:h=>bytes.get(h),shaBytes:io.shaBytes,shaText:io.shaText,decodeUtf8:io.decodeUtf8};
    let issuer,p,parsed;
    for(const q of choices){
      p=fetch(daIRR01PlanHnx_(q),'profile');
      const enriched=daHIR2Enrich_(q,p,reader);out.enrichment.push(enriched);
      if(enriched.proof.sectorClass==='FINANCIAL')continue; // only a positive source classification permits the next candidate
      if(enriched.proof.sectorClass!=='NON_FINANCIAL')throw Error('SECTOR_UNKNOWN');
      issuer=enriched.issuer;out.selection={issuer,queueId:q.id,sectorEvidence:enriched.ref,identity:enriched.proof.identity};
      parsed=daIRBProfile_(issuer,p,reader);if(parsed.type!=='PROFILE_VERIFIED')throw Error(parsed.reason);break;
    }
    if(!issuer)throw Error('NO_NONFINANCIAL_IN_BOUNDED_SET');
    const items=parsed.proof.articles.map(a=>({a,t:daIRCDate_(a.publicationDisplay)})).sort((a,b)=>b.t-a.t);
    if(!items.length||items.length>1&&items[0].t===items[1].t)throw Error('ARTICLE_MISSING_OR_AMBIGUOUS');
    const url=items[0].a.url,prefix='https://www.hnx.vn',path=url.slice(prefix.length);
    if(!/^\/m-niem-yet\/tin-tuc\/(?:[A-Za-z0-9()_-]|%20)+-\d+-\d+\.html$/.test(path))throw Error('ROUTE_INVALID');
    const first=fetch(url,'article_initial');let redirect=null,article=first,dest=url;
    if(first.status===302){
      redirect=first;dest=prefix+'/vi-vn'+path;
      if(![dest,'/vi-vn'+path].includes(first.location))throw Error('REDIRECT_UNSUPPORTED');
      const redirectText=daIRCRead_(first,url,302,reader);
      if(daIRBOne_(redirectText,/<a\s+href="([^"<>]+)"\s*>[\s\S]*?<\/a>/gi)[1]!==first.location)throw Error('REDIRECT_BODY_MISMATCH');
      article=fetch(dest,'article');
    }else if(first.status!==200)throw Error('ARTICLE_STATUS_UNSUPPORTED');
    const chain=daHIR2Chain_(issuer,p,redirect,article,reader);
    if(chain.type!=='DISCLOSURE_LINKS_OBSERVED')throw Error(chain.reason);out.chain=chain;
    // B.4 compatibility check only; not a provider readiness assertion.
    const b4=daB4Documents_({symbol:issuer.symbol,url:dest,domain:'www.hnx.vn',status:'VERIFIED'},{readPage:u=>{if(u!==dest)throw Error('B4_CACHE_MISS');return {status:200,url:u,html:reader.decodeUtf8(bytes.get(article.sha256))};}});
    if(!b4.docs||JSON.stringify(b4.docs.map(x=>x.url).sort())!==JSON.stringify(chain.documents.map(x=>x.url).sort()))throw Error('B4_CHAIN_DISAGREEMENT');
    out.state='DISCOVERY_CAPTURED';
    const vn=chain.documents.filter(d=>/\/\d+_VN_BCTC_/i.test(d.url)),docs=vn.length?vn:chain.documents;
    // Acquisition only: deterministic choice when several candidate reports exist, never infer scope/period/language.
    const chosen=docs.slice().sort((a,b)=>a.url.localeCompare(b.url))[0];if(!chosen)throw Error('PDF_SELECTION_EMPTY');
    out.pdfSelection={url:chosen.url,rule:vn.length?'VN_LABEL_THEN_URL_ASC':'URL_ASC',candidateCount:docs.length,scope:'UNVERIFIED'};
    const pdf=fetch(chosen.url,'pdf');out.document={url:pdf.url,sha256:pdf.sha256,bytes:pdf.size,format:'PDF_ENVELOPE_ONLY',verification:'PENDING',scope:'UNVERIFIED'};
    out.state='PDF_BYTES_CAPTURED';return stop('INDEPENDENT_READBACK_AND_EXTRACTION_REQUIRED');
  }catch(e){const msg=String(e.message||e);return stop(/^[A-Z0-9_]{1,120}$/.test(msg)?msg:'INTERNAL_OR_TRANSPORT_ERROR');}
}
