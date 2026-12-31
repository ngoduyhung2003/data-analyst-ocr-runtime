// Offline evidence-chain reader. No transport, provider activation, storage or queue writes.
function daIRCDate_(s) {
  const m=/^(\d{2})\/(\d{2})\/(\d{4}) (\d{2}):(\d{2})$/.exec(s);
  if(!m)throw Error('DATE_INVALID');
  const [,d,mo,y,h,mi]=m.map(Number), t=Date.UTC(y,mo-1,d,h,mi);
  const x=new Date(t);if(x.getUTCFullYear()!==y||x.getUTCMonth()!==mo-1||x.getUTCDate()!==d||x.getUTCHours()!==h||x.getUTCMinutes()!==mi)throw Error('DATE_INVALID');return t;
}
function daIRCRead_(c,url,status,io) {
  if(!c||c.url!==url||c.finalUrl!==url||c.status!==status||c.permission!=='OWNER_ATTESTED'||c.followRedirects!==false||!/^text\/html\s*;\s*charset=utf-8$/i.test(c.contentType||'')||!daIRR01Digest_(c.sha256)||!Number.isSafeInteger(c.size)||c.size<1||c.size>500000||!Number.isSafeInteger(c.observedAt)||c.observedAt<0)throw Error('CAPTURE_INVALID');
  const b=io.readBytes(c.sha256);if(!b||b.length!==c.size||io.shaBytes(b)!==c.sha256)throw Error('CAPTURE_HASH_MISMATCH');
  const html=io.decodeUtf8(b);if(typeof html!=='string'||html.includes('\uFFFD')||io.shaText(html)!==c.sha256)throw Error('CAPTURE_DECODE_INVALID');return html;
}
function daIRCChain_(issuer,profileCapture,redirectCapture,articleCapture,io) {
  try {
    const p=daIRBProfile_(issuer,profileCapture,io);if(p.type!=='PROFILE_VERIFIED')throw Error(p.reason);
    const items=p.proof.articles.map(a=>({a,t:daIRCDate_(a.publicationDisplay)})).sort((a,b)=>b.t-a.t);
    if(!items.length)throw Error('NO_ARTICLES_OBSERVED');
    if(items.length>1&&items[0].t===items[1].t)throw Error('LATEST_AMBIGUOUS');
    const a=items[0].a, original=a.url;
    const prefix='https://www.hnx.vn', path=original.slice(prefix.length);
    if(!/^\/m-niem-yet\/tin-tuc\/(?:[A-Za-z0-9()_-]|%20)+-\d+-\d+\.html$/.test(path))throw Error('ROUTE_INVALID');
    const dest=prefix+'/vi-vn'+path, location='/vi-vn'+path;
    const r=daIRCRead_(redirectCapture,original,302,io);
    if(redirectCapture.location!==location&&redirectCapture.location!==dest)throw Error('REDIRECT_TARGET_INVALID');
    const anchor=daIRBOne_(r,/<a\s+href="([^"<>]+)"\s*>[\s\S]*?<\/a>/gi)[1];
    if(anchor!==redirectCapture.location)throw Error('REDIRECT_BODY_MISMATCH');
    const raw=daIRCRead_(articleCapture,dest,200,io);
    if(!(profileCapture.observedAt<=redirectCapture.observedAt&&redirectCapture.observedAt<=articleCapture.observedAt))throw Error('CAPTURE_ORDER_INVALID');
    if(!/^\s*<!DOCTYPE html>/i.test(raw))throw Error('ARTICLE_HTML_INVALID');
    const html=raw.replace(/<!--[\s\S]*?-->|<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi,'');
    const field=k=>daIRBText_(daIRBOne_(html,new RegExp('<div class="'+k+'">([^<]*)<\\/div>','gi'))[1]);
    if(field('mh-small')!=='Niêm yết'||field('news-title')!==a.label||field('news-public-time')!==a.publicationDisplay)throw Error('ARTICLE_IDENTITY_MISMATCH');
    const block=daIRBOne_(html,/<div class="news-file-attach">\s*<div>([^<]*)<\/div>([\s\S]*?)<\/div>/gi);
    if(daIRBText_(block[1])!=='File đính kèm:')throw Error('ATTACHMENT_BLOCK_INVALID');
    const rest=block[2], rows=Array.from(rest.matchAll(/<p>\s*<a href="([^"<>]+)" download="true">([^<]+)<\/a>\s*<\/p>/gi));
    if(!rows.length||rows.length>30||rest.replace(/<p>\s*<a href="[^"<>]+" download="true">[^<]+<\/a>\s*<\/p>/gi,'').trim())throw Error('ATTACHMENT_SHAPE_INVALID');
    const seen=new Set(), attachments=[];
    for(const row of rows){
      const url=row[1],label=daIRBText_(row[2]), m=/^\d+\. ([A-Z0-9]+)_\d{4}\.\d{1,2}\.\d{1,2}_[a-f0-9]+_([A-Za-z0-9_.-]+\.pdf)$/.exec(label);
      if(!m||m[1]!==issuer.symbol||!/^https:\/\/owa\.hnx\.vn\/ftp\/\/\/cims\/\d{4}\/[A-Za-z0-9_-]+\/\d+_[A-Za-z0-9_.-]+\.pdf$/.test(url)||url.includes('..')||m[2].includes('..')||url.split('/').pop().replace(/^\d+_/,'')!==m[2]||seen.has(url))throw Error('ATTACHMENT_BINDING_INVALID');
      seen.add(url);const filename=m[2];
      const kind=/(?:^|_)BCTC(?:_|\.)/i.test(filename)&&!/(?:giai_trinh|explanation)/i.test(filename)?'BCTC_CANDIDATE':/(?:giai_trinh|explanation)/i.test(filename)?'EXPLANATION':'OTHER';
      attachments.push({url,label,kind,verification:'PENDING',scope:'UNVERIFIED'});
    }
    const documents=attachments.filter(x=>x.kind==='BCTC_CANDIDATE');if(!documents.length)throw Error('NO_BCTC_LINK_OBSERVED');
    const proof={schema:'HNX_DISCLOSURE_CHAIN_R01',profileRef:p.ref,issuer:p.proof.issuer,profileHash:profileCapture.sha256,redirectHash:redirectCapture.sha256,articleHash:articleCapture.sha256,observedAt:[profileCapture.observedAt,redirectCapture.observedAt,articleCapture.observedAt],original,dest,publication:a.publicationDisplay,title:a.label,attachments,identity:'CHAIN_AND_FILENAME_MATCH',coverage:'LATEST_FIRST_PAGE_ONLY'};
    return {type:'DISCLOSURE_LINKS_OBSERVED',proof,ref:'HNXCHAIN1:'+io.shaText(JSON.stringify(proof)),documents,providerReady:false,documentAccess:'NOT_TESTED',financialVerification:'NOT_TESTED'};
  }catch(e){return {type:'UNAVAILABLE',reason:String(e.message||e),providerReady:false};}
}
