// R01B: isolated captured-profile reader. No fetch, queue, storage or LIVE entrypoint.
// Narrow HNX mobile profile grammar; unknown shape fails closed.
function daIRBText_(s) {
  const entities={amp:'&',quot:'"',apos:"'",lt:'<',gt:'>',nbsp:' '};
  return s.replace(/<[^>]*>/g,' ').replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi,(m,k)=>{
    if(k[0]!=='#') return entities[k.toLowerCase()] ?? m;
    const n=k[1].toLowerCase()==='x'?parseInt(k.slice(2),16):Number(k.slice(1));
    if(!Number.isInteger(n)||n<32||n>0x10ffff||(n>=0xd800&&n<=0xdfff)) throw Error('ENTITY_INVALID');
    return String.fromCodePoint(n);
  }).normalize('NFC').trim().replace(/\s+/g,' ');
}
function daIRBOne_(s,re) { const a=Array.from(s.matchAll(re)); if(a.length!==1) throw Error('SHAPE_AMBIGUOUS');return a[0]; }
function daIRBProfile_(issuer, capture, io) {
  const fail=reason=>({type:'UNAVAILABLE',reason});
  try {
    const expected=daIRR01PlanHnx_(issuer);
    if(!expected||!capture||capture.url!==expected||capture.finalUrl!==expected||capture.status!==200||capture.permission!=='OWNER_ATTESTED'||capture.redirect!==false||!/^text\/html\s*;\s*charset=utf-8$/i.test(capture.contentType||'')||!daIRR01Digest_(capture.sha256)||!Number.isSafeInteger(capture.observedAt)||capture.observedAt<0||!Number.isSafeInteger(capture.size)||capture.size<=0||capture.size>500000) return fail('CAPTURE_METADATA_INVALID');
    const bytes=io.readBytes(capture.sha256);
    if(!bytes||bytes.length!==capture.size||io.shaBytes(bytes)!==capture.sha256) return fail('RAW_HASH_OR_SIZE_MISMATCH');
    const html=io.decodeUtf8(bytes);
    if(typeof html!=='string'||html.includes('\uFFFD')||io.shaText(html)!==capture.sha256||!/^\s*<!DOCTYPE html>/i.test(html)) return fail('UTF8_OR_HTML_INVALID');
    const uncommented=html.replace(/<!--[\s\S]*?-->/g,'');
    const script=daIRBOne_(uncommented,/<script\b[^>]*>\s*var _stock_code = '([A-Z0-9]+)';\s*var _market_code = '([A-Z]+)';[\s\S]*?<\/script>/gi);
    const body=html.replace(/<!--[\s\S]*?-->|<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi,'');
    const tbl=daIRBOne_(body,/<table\s+class="tb-data tb-issuer-details"\s*>([\s\S]*?)<\/table>/gi)[1];
    const fields=new Map();
    for(const row of tbl.matchAll(/<tr\b[^>]*>\s*<td\b[^>]*>([\s\S]*?)<\/td>\s*<td\b[^>]*>([\s\S]*?)<\/td>\s*<\/tr>/gi)) {
      const k=daIRBText_(row[1]);if(fields.has(k))return fail('DUPLICATE_FIELD');fields.set(k,daIRBText_(row[2]));
    }
    // NY and Niêm yết are observed on the pinned real HNX fixture. UPCOM mapping not yet verified.
    if(issuer.exchange!=='HNX'||script[2]!=='NY'||fields.get('Thị trường:')!=='Niêm yết')return fail('MARKET_UNSUPPORTED_OR_MISMATCH');
    const name=fields.get('Tên TCPH:');
    if(script[1]!==issuer.symbol||!daIRR01SameIssuer_(issuer,{symbol:script[1],exchange:'HNX',name}))return fail('ISSUER_MISMATCH');
    const list=daIRBOne_(body,/<div\s+class="show-hide"\s+id="dTinCongBo"\s*>\s*(<table\b[\s\S]*?<\/table>)/gi)[1];
    const tbody=daIRBOne_(list,/<tbody\b[^>]*>([\s\S]*?)<\/tbody>/gi)[1];
    const items=[], seen=new Set();
    const trs=Array.from(tbody.matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/gi));
    if(!trs.length||trs.length>100)return fail('DISCLOSURE_SHAPE_INVALID');
    for(const tr of trs){
      const m=daIRBOne_(tr[1],/^\s*<td\b[^>]*>([\s\S]*?)<\/td>\s*<td\b[^>]*>\s*<a\s+class="news-link"\s+href="([^"<>]+)">([\s\S]*?)<\/a>\s*<\/td>\s*$/gi);
      const date=daIRBText_(m[1]), label=daIRBText_(m[3]);
      if(!/^\d{2}\/\d{2}\/\d{4} \d{2}:\d{2}$/.test(date)) return fail('DISCLOSURE_DATE_INVALID');
      if(!/^Báo cáo tài chính(?:\s|$)/i.test(label))continue;
      const href=m[2];
      // Exact observed relative article grammar. Only plain ASCII slug; no query, percent, traversal or alternate host.
      if(!/^\/m-niem-yet\/tin-tuc\/[A-Za-z0-9 ()_-]+-\d+-\d+\.html$/.test(href)||href.length>1000)return fail('ARTICLE_ROUTE_UNSUPPORTED');
      const url='https://www.hnx.vn'+href.replace(/ /g,'%20');
      if(seen.has(url))return fail('DUPLICATE_DISCLOSURE');seen.add(url);
      items.push({url,rawHref:href,label,publicationDisplay:date,verification:'PENDING',kind:'DISCLOSURE_ARTICLE',scope:'UNVERIFIED'});
    }
    const proof={schema:'HNX_PROFILE_R01B',issuer:{symbol:issuer.symbol,exchange:issuer.exchange,name},sourceUrl:expected,rawSha256:capture.sha256,observedAt:capture.observedAt,websiteObserved:fields.get('Website:')||'',industry:fields.get('Tên ngành:')||'',marketCode:script[2],articles:items,coverage:'FIRST_PAGE_ONLY',permission:capture.permission};
    return {type:'PROFILE_VERIFIED',proof,ref:'HNX1:'+io.shaText(JSON.stringify(proof)),providerReady:false};
  }catch(e){return fail('PROFILE_PARSE_OR_READ_ERROR');}
}
