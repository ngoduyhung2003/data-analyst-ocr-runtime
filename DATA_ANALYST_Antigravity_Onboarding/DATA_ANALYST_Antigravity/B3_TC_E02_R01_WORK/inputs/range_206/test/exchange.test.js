'use strict';
const assert=require('node:assert/strict'), crypto=require('node:crypto'),fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm');
const {createSnapshot,sha}=require('../legacy/gate/proof_store');
const {pack}=require('../legacy/gate/real_archive');
const {canonical}=require('../legacy/r02/src/registry');
const {openProvider}=require('../legacy/gate/provider');
const {previewAdmission}=require('../legacy/queue/queue_admission');
const {openExchangeDocumentAuthority,verifySyntheticExchangeDocument}=require('../src/exchange_document_authority');
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'exchange-authority-'));
const {publicKey,privateKey}=crypto.generateKeyPairSync('ed25519');
const other=crypto.generateKeyPairSync('ed25519');
const now=Date.parse('2026-12-29T12:00:00Z'), identity={symbol:'TST',exchange:'HNX',name:'Công ty Cổ phần Mẫu',issuerId:'0123456789',isin:'VN0000000TST'};
const route='/m-niem-yet/tin-tuc/bao-cao-1-1.html',base='https://www.hnx.vn',doc='https://owa.hnx.vn/ftp///cims/2026/123/1_VN_BCTC_Q3.pdf',title='Báo cáo tài chính quý 3/2026',date='28/12/2026 10:00';
const marketUrl='https://example.invalid/market/TST';
const cells=['SCAN:2026-12-28:FINANCE_RESEARCH:TST','2026-12-28','2026-12-28T12:00:00Z','FINANCE_RESEARCH','TST','HNX','QUEUED',marketUrl,JSON.stringify({symbol:'TST',board:'HNX',stage:'RESEARCH_QUEUE',verification:'PENDING',url:marketUrl,attempts:0,asOf:'2026-12-28'})];
const ctx=vm.createContext({});
for(const f of ['IRRegistryProvider','HnxProfileReader','HnxDisclosureChain','HnxChainR02'])vm.runInContext(fs.readFileSync(path.join(__dirname,'../legacy/hnx',f+'.gs'),'utf8'),ctx);
let serial=0;
function fixture({redirect=false,change=()=>{},receiptChange=()=>{}}={}){
 const fields=f=>Object.entries(f).map(([k,v])=>'<tr><td>'+k+'</td><td>'+v+'</td></tr>').join('');
 const html=f=>'<!DOCTYPE html><table>'+fields(f)+'</table>';
 const profile='<!DOCTYPE html><script>var _stock_code = \'TST\'; var _market_code = \'NY\';</script><table class="tb-data tb-issuer-details">'+fields({'Thị trường:':'Niêm yết','Tên TCPH:':identity.name,'Tên ngành:':'Mẫu'})+'</table><div class="show-hide" id="dTinCongBo"><table><tbody><tr><td>'+date+'</td><td><a class="news-link" href="'+route+'">'+title+'</a></td></tr></tbody></table></div>';
 const article='<!DOCTYPE html><div class="mh-small">Niêm yết</div><div class="news-title">'+title+'</div><div class="news-public-time">'+date+'</div><div class="news-file-attach"><div>File đính kèm:</div><p><a href="'+doc+'" download="true">1. TST_2026.12.28_abcd_VN_BCTC_Q3.pdf</a></p></div>';
 // Synthetic envelope only, NOT a real financial report or parseable-PDF proof.
 const defs={
 hnx:{url:'https://hnx.vn/vi-vn/cophieu-etfs/chi-tiet-chung-khoan-ny-tst.html',body:html({'Mã CK':'TST','Tên TCPH':identity.name,'GPTL/ĐKKD':identity.issuerId})},
 vsdc:{url:'https://vsdc.vn/vi/ad1/123456',body:html({'Tên tổ chức đăng ký chứng khoán:':identity.name,'Mã chứng khoán:':'TST','Mã ISIN:':identity.isin,'Nơi giao dịch:':'HNX'})},
 profile:{url:base+'/vi-vn/m-tim-kiem-TST.html',body:profile},
 ...(redirect?{redirect:{url:base+route,body:'<!DOCTYPE html><a href="/vi-vn'+route+'">Moved</a>',status:302,location:'/vi-vn'+route}}:{}),
 article:{url:base+(redirect?'/vi-vn':'')+route,body:article},
 pdf:{url:doc,body:'%PDF-1.7\n% synthetic envelope, no financial content\n%%EOF\n',contentType:'application/pdf'}
 };
 change(defs);
 const sources={},objs=[],capt={},bodies=new Map();
 let t=now-10000;
 for(const [k,d] of Object.entries(defs)){
  const body=Buffer.from(d.body), m={url:d.url,sha256:sha(body),bytes:body.length,captured_at:new Date(d.observedAt??t++).toISOString(),status:d.status??200,contentType:d.contentType??'text/html; charset=utf-8',location:d.location??null,tlsVerified:d.tlsVerified??true,followRedirects:d.followRedirects??false};
  const a=pack(body,m);objs.push(...a.objects);sources[k]={ref:a.ref,url:m.url,sha256:m.sha256,size:m.bytes,observedAt:Date.parse(m.captured_at),status:m.status,contentType:m.contentType,location:m.location,tlsVerified:m.tlsVerified,followRedirects:m.followRedirects};
  capt[k]={...sources[k],finalUrl:m.url,permission:'OWNER_ATTESTED',redirect:false};bodies.set(m.sha256,body);
 }
 const db=path.join(temp,++serial+'.db'),pin=createSnapshot(db,[...new Map(objs.map(o=>[o.digest,o])).values()],[],'HISTORICAL_QUARANTINE').snapshotSha256;
 const c=ctx.daHIR2Chain_(identity,capt.profile,capt.redirect??null,capt.article,{readBytes:h=>bodies.get(h),shaBytes:sha,shaText:sha,decodeUtf8:b=>b.toString('utf8')});
 const r={schema:'DA_EXCHANGE_DOCUMENT_AUTHORITY_R01',scope:'EXCHANGE_DOCUMENT_ONLY',lane:'SYNTHETIC_TEST',snapshotPin:pin,rowHash:sha(JSON.stringify(cells)),identity:{...identity},sources,documentUrl:doc,chainRef:c.ref??'UNAVAILABLE'};
 receiptChange(r);
 const input={db,pin,cells:[...cells],documentUrl:doc};return {input:sign(input,r),r,chain:c};
}
function sign(input,r,key=privateKey){const receiptBytes=Buffer.from(typeof r==='string'?r:canonical(r));return {...input,receiptBytes,signature:crypto.sign(null,receiptBytes,key)};}
let pass=0,fail=0;
function run(name,fn){try{fn();console.log('PASS '+name);pass++;}catch(e){console.log('FAIL '+name+' '+e.message);fail++;}}
function verify(i,key=publicKey,clock=()=>now){return verifySyntheticExchangeDocument(i,key,clock);}
function reject(i,reason,key=publicKey,clock=()=>now){const x=verify(i,key,clock);assert.equal(x.ok,false);assert.equal(x.reason,reason);assert.equal(x.provider_ready,false);assert.equal(x.queue_admission,'BLOCKED');assert.equal(x.valuationAllowed,false);assert.equal(x.pdf,undefined);}
function good(x){assert.equal(x.ok,true,JSON.stringify(x));assert.equal(x.lane,'SYNTHETIC_TEST');assert.equal(x.provider_ready,false);assert.equal(x.queue_admission,'BLOCKED');assert.equal(x.issuer_authority,'UNVERIFIED');assert.equal(x.financial_verification,'PENDING');assert.equal(x.valuationAllowed,false);assert.equal(x.documentId,'SHA256:'+sha(x.pdf));}
try{
 const f=fixture(),i=f.input,r=f.r;
 run('direct_200_scoped_positive',()=>good(verify(i)));
 run('bounded_302_scoped_positive',()=>good(verify(fixture({redirect:true}).input)));
 run('real_entry_unprovisioned',()=>assert.equal(openExchangeDocumentAuthority(i).reason,'TRUST_ROOT_NOT_CONFIGURED'));
 run('synthetic_key_cannot_bootstrap_real',()=>assert.equal(openExchangeDocumentAuthority(sign(i,{...r,lane:'SANDBOX_EXCHANGE_CAPTURE'})).reason,'TRUST_ROOT_NOT_CONFIGURED'));
 run('legacy_provider_remains_closed',()=>{const x=openProvider({db:i.db,pin:i.pin,mode:'REAL_AUTHORITY_OFFLINE',now,ttlMs:86400000});assert.equal(x.ok,false);assert.equal(x.provider.readiness().ready,false);});
 run('legacy_historical_quarantine',()=>assert.equal(openProvider({db:i.db,pin:i.pin,mode:'SYNTHETIC_OFFLINE',now,ttlMs:86400000}).reason,'INDEPENDENT_AUTHORITY_AND_LIVE_TRANSPORT_MISSING'));
 run('legacy_AT07_self_attested_trust_denied',()=>{
  const identity2={...identity,domain:'issuer.example.invalid'},sources={},refs={},objects=[];
  for(const [k,url] of Object.entries({hnx:'https://hnx.vn/example',vsdc:'https://vsdc.vn/example',ir:'https://issuer.example.invalid/example',certificate:doc})){
   const body=Buffer.from('synthetic issuer proof '+k);
   const m={url,sha256:sha(body),bytes:body.length,captured_at:new Date(now-1000).toISOString()};
   const a=pack(body,m);objects.push(...a.objects);refs[k]=a.ref;sources[k]=m;
  }
  const db=path.join(temp,++serial+'.db'),pin=createSnapshot(db,objects,[],'HISTORICAL_QUARANTINE').snapshotSha256;
  const cert={...sources.certificate,source_url:doc,http_status:200,content_type:'application/pdf',registered_domain:identity2.domain,chain_trusted:true};
  const receiptBytes=Buffer.from(JSON.stringify({schema:'IRX_SCOPED_REAL_AUTHORITY_RECEIPT_R01',identity:identity2,certificate:cert,capture_sources:{hnx:sources.hnx,vsdc:sources.vsdc,ir:sources.ir}}));
  const p=openProvider({db,pin,mode:'REAL_AUTHORITY_OFFLINE',now,ttlMs:86400000,authority:{receiptBytes,receiptPin:sha(receiptBytes),refs,identity:identity2}});
  assert.equal(p.reason,'TRUSTED_AUTHORITY_VERIFIER_REQUIRED');assert.equal(p.authorityEvidence.documentaryEvidence,'PINNED_BYTES_MATCH');assert.equal(p.provider.readiness().ready,false);
 });
 run('existing_queue_seam_rejects_exchange_scope',()=>{const x=verify(i);const result=previewAdmission(cells,x,{mode:'EXCHANGE_DOCUMENT_ONLY'});assert.equal(result.reason,'LIVE_ADMISSION_NOT_IMPLEMENTED');assert.equal(result.boundRow,null);});
 run('readback_non_mutating',()=>{const before=sha(fs.readFileSync(i.db));good(verify(i));assert.equal(sha(fs.readFileSync(i.db)),before);});
 run('forged_signature',()=>reject({...i,signature:Buffer.alloc(64)},'ATTESTATION_SIGNATURE_INVALID'));
 run('unknown_signer',()=>reject(i,'ATTESTATION_SIGNATURE_INVALID',other.publicKey));
 run('tampered_bytes',()=>reject({...i,receiptBytes:Buffer.concat([i.receiptBytes,Buffer.from(' ')])},'ATTESTATION_SIGNATURE_INVALID'));
 run('real_lane_confusion',()=>reject(sign(i,{...r,lane:'SANDBOX_EXCHANGE_CAPTURE'}),'ATTESTATION_SCOPE_OR_PIN'));
 run('issuer_scope_escalation',()=>reject(sign(i,{...r,scope:'ISSUER_AUTHORITY'}),'ATTESTATION_SCOPE_OR_PIN'));
 run('extra_input_override',()=>reject({...i,root:publicKey},'INPUT_SHAPE'));
 run('receipt_duplicate_key',()=>reject(sign(i,'{"schema":"fake",'+canonical(r).slice(1)),'ATTESTATION_NON_CANONICAL'));
 run('pin_mismatch',()=>reject({...i,pin:'0'.repeat(64)},'ATTESTATION_SCOPE_OR_PIN'));
 run('snapshot_actual_mismatch',()=>reject({...i,db:fixture({redirect:true}).input.db},'SNAPSHOT_PIN_MISMATCH'));
 run('row_replay',()=>reject({...i,cells:i.cells.map((s,j)=>j===2?'2026-12-27T12:00:00Z':s)},'JOB_IDENTITY_CONFLICT'));
 run('leased_row',()=>{const c=[...cells];c[8]=JSON.stringify({...JSON.parse(c[8]),leaseId:'other'});reject(sign({...i,cells:c},{...r,rowHash:sha(JSON.stringify(c))}),'ROW_NOT_FRESH_UNBOUND');});
 run('missing_producer_asOf',()=>{const c=[...cells],d=JSON.parse(c[8]);delete d.asOf;c[8]=JSON.stringify(d);reject(sign({...i,cells:c},{...r,rowHash:sha(JSON.stringify(c))}),'ROW_NOT_FRESH_UNBOUND');});
 run('null_commit_refused',()=>{const c=[...cells];c[8]=JSON.stringify({...JSON.parse(c[8]),commit:null});reject(sign({...i,cells:c},{...r,rowHash:sha(JSON.stringify(c))}),'ROW_NOT_FRESH_UNBOUND');});
 run('wrong_official_route',()=>reject(fixture({change:d=>d.vsdc.url='https://vsdc.vn/unrelated/123'}).input,'DIRECTORY_ROUTE_UNSUPPORTED'));
 run('future_publication',()=>reject(fixture({change:d=>{d.profile.body=d.profile.body.replace(date,'30/12/2026 10:00');d.article.body=d.article.body.replace(date,'30/12/2026 10:00');}}).input,'PUBLICATION_IN_FUTURE'));
 run('identity_conflict',()=>reject(sign(i,{...r,identity:{...identity,issuerId:'9999999999'}}),'DIRECTORY_IDENTITY_CONFLICT'));
 run('wrong_hnx_symbol',()=>reject(fixture({change:d=>d.hnx.body=d.hnx.body.replace('TST','BAD')}).input,'DIRECTORY_IDENTITY_CONFLICT'));
 run('ambiguous_vsdc_fields',()=>reject(fixture({change:d=>d.vsdc.body+='<p>Mã ISIN:</p><p>VN0000000TST</p>'}).input,'DIRECTORY_IDENTITY_CONFLICT'));
 run('missing_source',()=>{const s={...r.sources};delete s.vsdc;reject(sign(i,{...r,sources:s}),'SOURCE_SET_OR_COLLISION');});
 run('same_archive_ref',()=>reject(sign(i,{...r,sources:{...r.sources,vsdc:{...r.sources.vsdc,ref:r.sources.hnx.ref}}}),'SOURCE_SET_OR_COLLISION'));
 run('wrong_raw_hash',()=>reject(sign(i,{...r,sources:{...r.sources,pdf:{...r.sources.pdf,sha256:'0'.repeat(64)}}}),'SOURCE_READBACK_CONFLICT'));
 run('untrusted_host',()=>reject(fixture({change:d=>d.vsdc.url='https://vsdc.vn.example.invalid/vi/ad1/123456'}).input,'SOURCE_ORIGIN_OR_TRANSPORT'));
 run('userinfo',()=>reject(fixture({change:d=>d.vsdc.url='https://a@vsdc.vn/vi/ad1/123456'}).input,'SOURCE_ORIGIN_OR_TRANSPORT'));
 run('tls_not_verified',()=>reject(fixture({change:d=>d.pdf.tlsVerified=false}).input,'SOURCE_ORIGIN_OR_TRANSPORT'));
 run('auto_redirect',()=>reject(fixture({change:d=>d.pdf.followRedirects=true}).input,'SOURCE_ORIGIN_OR_TRANSPORT'));
 run('future_capture',()=>reject(fixture({change:d=>d.pdf.observedAt=now+1}).input,'SOURCE_STALE_OR_INVALID'));
 run('stale_capture',()=>reject(fixture({change:d=>d.pdf.observedAt=now-86400000}).input,'SOURCE_STALE_OR_INVALID'));
 run('offhost_redirect',()=>reject(fixture({redirect:true,change:d=>{d.redirect.location='https://example.invalid/';d.redirect.body='<a href="https://example.invalid/">Moved</a>';}}).input,'DISCLOSURE_CHAIN_CONFLICT'));
 run('wrong_article_identity',()=>reject(fixture({change:d=>d.article.body=d.article.body.replace(title,'OTHER')}).input,'DISCLOSURE_CHAIN_CONFLICT'));
 run('wrong_attachment_symbol',()=>reject(fixture({change:d=>d.article.body=d.article.body.replace('1. TST_','1. BAD_')}).input,'DISCLOSURE_CHAIN_CONFLICT'));
 run('unlinked_pdf',()=>reject(fixture({change:d=>d.pdf.url=doc.replace('1_VN','2_VN'),receiptChange:r=>r.documentUrl=doc.replace('1_VN','2_VN')}).input,'DOCUMENT_LINK_CONFLICT'));
 run('missing_eof',()=>reject(fixture({change:d=>d.pdf.body='%PDF-1.7\ntruncated'}).input,'PDF_ENVELOPE'));
 run('wrong_mime',()=>reject(fixture({change:d=>d.pdf.contentType='text/html; charset=utf-8'}).input,'SOURCE_ORIGIN_OR_TRANSPORT'));
 run('pdf_before_article',()=>reject(fixture({change:d=>d.pdf.observedAt=now-20000}).input,'DOCUMENT_LINK_CONFLICT'));
 run('clock_rollback',()=>{const t=[now,now-1];reject(i,'AUTHORITY_EXPIRED_DURING_VERIFY',publicKey,()=>t.shift());});
 run('expiry_during_verify',()=>{const t=[now,now+86400000];reject(i,'AUTHORITY_EXPIRED_DURING_VERIFY',publicKey,()=>t.shift());});
 run('result_not_reusable_as_authority',()=>{const x=verify(i);assert.equal(openExchangeDocumentAuthority(x).ok,false);assert.equal(openProvider({db:i.db,pin:i.pin,mode:'EXCHANGE_DOCUMENT_ONLY',authority:x}).ok,false);});
}finally{fs.rmSync(temp,{recursive:true,force:true});}
console.log(JSON.stringify({pass,fail,total:pass+fail,scope:'ISOLATED_SYNTHETIC',real_provider:'BLOCKED',queue_claims:0,network:0,production_writes:0}));
process.exitCode=fail?1:0;
