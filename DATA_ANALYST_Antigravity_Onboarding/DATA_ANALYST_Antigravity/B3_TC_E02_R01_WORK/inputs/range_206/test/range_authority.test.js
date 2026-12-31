'use strict';
const assert=require('node:assert/strict'), crypto=require('node:crypto'),fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm');
const {createSnapshot,readSnapshot,sha}=require('../legacy/gate/proof_store');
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
const CHUNK=524288, etag='"strong-test-v1"';
function rangeFixture({change=()=>{},receiptChange=()=>{},bodyChange=()=>{},total=CHUNK+128}={}){
  const f=fixture(), baseSnap=readSnapshot(f.input.db,f.input.pin), objs=[...baseSnap.objects.values()];
  const pdf=Buffer.alloc(total);
  for(let start=0,j=0;start<total;start+=CHUNK,j++)pdf.fill(0x41+j,start,Math.min(start+CHUNK,total));
  pdf.write('%PDF-1.7\n',0);pdf.write('startxref\n10\n%%EOF\n',pdf.length-19);
  // Add actual newline at end (the synthetic buffer is envelope-only).
  pdf[pdf.length-1]=10;bodyChange(pdf);
  const raw=[],parts=[];for(let start=0;start<pdf.length;start+=CHUNK)raw.push(pdf.subarray(start,Math.min(start+CHUNK,pdf.length)));
  const r={...f.r,schema:'DA_EXCHANGE_DOCUMENT_AUTHORITY_R01_RANGE_206',sources:{...f.r.sources}};
  let pos=0;
  const records=raw.map((b,j)=>{
    const end=pos+b.length-1;
    const v={url:doc,status:206,headers:{'content-type':'application/pdf','content-length':String(b.length),'content-range':`bytes ${pos}-${end}/${pdf.length}`,etag},invalidHeaders:[],requestRange:`bytes=${pos}-${j===0?CHUNK-1:end}`,requestIfMatch:j?etag:null,size:b.length,sha256:sha(b),elapsedMs:5,observedAt:now-5000+j*100};
    pos=end+1;return v;
  });
  const transports=records.map(()=>({tlsVerified:true,followRedirects:false,location:null,requestAcceptEncoding:'identity'}));
  const spec={transport:'HTTP_206_RANGE',url:doc,size:pdf.length,sha256:sha(pdf),etag,chunkSize:CHUNK};
  change({records,raw,transports,spec});
  // Archive the exact measured record; mutations after packing simulate signed-but-inconsistent metadata.
  for(const [j,capture] of records.entries()){
    const transport=transports[j],body=raw[j];
    const a=pack(body,{...capture,...transport,sha256:sha(body),bytes:body.length,captured_at:new Date(capture.observedAt).toISOString()});
    objs.push(...a.objects);parts.push({ref:a.ref,capture,transport});
  }
  r.sources.pdf={...spec,parts};
  const db=path.join(temp,++serial+'.db'),pin=createSnapshot(db,[...new Map(objs.map(o=>[o.digest,o])).values()],[],'HISTORICAL_QUARANTINE').snapshotSha256;
  r.snapshotPin=pin;
  receiptChange(r);
  const input={...f.input,db,pin};return {input:sign(input,r),r,pdf};
}
function rangeGood(x,pdf){good(x);assert.deepEqual(x.pdf,pdf);assert.equal(x.transport.mode,'HTTP_206_RANGE');assert.equal(x.transport.partStatus,206);assert.equal(x.transport.parts,Math.ceil(pdf.length/CHUNK));assert.equal(x.transport.assemblySha256,sha(pdf));assert.equal(x.transport.assemblySize,pdf.length);}
function changeRecord(fn){return rangeFixture({change:({records})=>fn(records)}).input;}
function changeSigned(fn){return rangeFixture({receiptChange:r=>fn(r.sources.pdf,r)}).input;}
try{
 const f=rangeFixture(),i=f.input,r=f.r;
 run('range_full_authority_pipeline_synthetic',()=>rangeGood(verify(i),f.pdf));
 run('range_single_206_clamped_request',()=>{const x=rangeFixture({total:128});rangeGood(verify(x.input),x.pdf);});
 run('range_16_piece_full_scope_signed',()=>{const x=rangeFixture({total:7868701});const start=performance.now(),result=verify(x.input);rangeGood(result,x.pdf);console.log(JSON.stringify({test:'16_part_end_to_end_synthetic',bytes:x.pdf.length,parts:16,verifyMs:Math.round(performance.now()-start)}));});
 run('range_real_root_unconfigured',()=>assert.equal(openExchangeDocumentAuthority(i).reason,'TRUST_ROOT_NOT_CONFIGURED'));
 run('range_signature_tamper',()=>reject({...i,signature:Buffer.alloc(64)},'ATTESTATION_SIGNATURE_INVALID'));
 run('range_wrong_signer',()=>reject(i,'ATTESTATION_SIGNATURE_INVALID',other.publicKey));
 run('range_signed_content_tamper',()=>reject({...i,receiptBytes:Buffer.from(canonical({...r,documentUrl:doc+'x'}))},'ATTESTATION_SIGNATURE_INVALID'));
 run('range_live_lane_confusion',()=>reject(sign(i,{...r,lane:'SANDBOX_EXCHANGE_CAPTURE'}),'ATTESTATION_SCOPE_OR_PIN'));
 run('range_issuer_scope_escalation',()=>reject(sign(i,{...r,scope:'ISSUER_AUTHORITY'}),'ATTESTATION_SCOPE_OR_PIN'));
 run('range_no_admission',()=>assert.equal(previewAdmission(cells,verify(i),{mode:'EXCHANGE_DOCUMENT_ONLY'}).reason,'LIVE_ADMISSION_NOT_IMPLEMENTED'));
 run('range_no_real_provider',()=>assert.equal(openProvider({db:i.db,pin:i.pin,mode:'EXCHANGE_DOCUMENT_ONLY',authority:verify(i)}).ok,false));
 run('range_snapshot_read_only',()=>{const before=sha(fs.readFileSync(i.db));rangeGood(verify(i),f.pdf);assert.equal(sha(fs.readFileSync(i.db)),before);});
 run('range_missing_last_piece',()=>reject(changeSigned(s=>s.parts.pop()),'RANGE_COUNT'));
 run('range_duplicate_ref',()=>reject(changeSigned(s=>s.parts[1].ref=s.parts[0].ref),'RANGE_PART_ATTESTATION'));
 run('range_cross_role_ref',()=>reject(changeSigned((s,r)=>s.parts[0].ref=r.sources.hnx.ref),'RANGE_PART_ATTESTATION'));
 run('range_aggregate_hash_mismatch',()=>reject(changeSigned(s=>s.sha256='0'.repeat(64)),'RANGE_ASSEMBLY_HASH_OR_SIZE'));
 run('range_aggregate_total_mismatch',()=>reject(changeSigned(s=>s.size++),'RANGE_CONTENT_OR_ETAG'));
 run('range_aggregate_fake_status',()=>reject(changeSigned(s=>s.status=200),'RANGE_SOURCE_SHAPE'));
 run('range_one_response_fake_200',()=>reject(changeRecord(a=>a[1].status=200),'RANGE_RECORD_SHAPE'));
 run('range_size_budget',()=>reject(changeSigned(s=>s.size=8000001),'RANGE_REPRESENTATION_PIN'));
 run('range_chunk_size_policy',()=>reject(changeSigned(s=>s.chunkSize=262144),'RANGE_REPRESENTATION_PIN'));
 run('range_missing_measured_metadata',()=>reject(changeSigned(s=>delete s.parts[0].transport.requestAcceptEncoding),'RANGE_PART_ATTESTATION'));
 run('range_missing_header',()=>reject(changeRecord(a=>delete a[1].headers['content-range']),'RANGE_CONTENT_OR_ETAG'));
 run('range_weak_etag',()=>reject(changeSigned(s=>s.etag='W/'+etag),'RANGE_REPRESENTATION_PIN'));
 run('range_etag_changes',()=>reject(changeRecord(a=>a[1].headers.etag='"different"'),'RANGE_CONTENT_OR_ETAG'));
 run('range_ifmatch_missing',()=>reject(changeRecord(a=>a[1].requestIfMatch=null),'RANGE_REQUEST_BINDING'));
 run('range_seed_ifmatch_invented',()=>reject(changeRecord(a=>a[0].requestIfMatch=etag),'RANGE_REQUEST_BINDING'));
 run('range_gap',()=>reject(changeRecord(a=>a[1].headers['content-range']=`bytes ${CHUNK+1}-${CHUNK+127}/${CHUNK+128}`),'RANGE_CONTENT_OR_ETAG'));
 run('range_overlap',()=>reject(changeRecord(a=>a[1].headers['content-range']=`bytes ${CHUNK-1}-${CHUNK+127}/${CHUNK+128}`),'RANGE_CONTENT_OR_ETAG'));
 run('range_duplicate_offset',()=>reject(changeRecord(a=>a[1].requestRange=a[0].requestRange),'RANGE_REQUEST_BINDING'));
 run('range_reordered',()=>reject(changeSigned(s=>s.parts.reverse()),'RANGE_REQUEST_BINDING'));
 run('range_wrong_total_header',()=>reject(changeRecord(a=>a[1].headers['content-range']=`bytes ${CHUNK}-${CHUNK+127}/${CHUNK+129}`),'RANGE_CONTENT_OR_ETAG'));
 run('range_wildcard_total',()=>reject(changeRecord(a=>a[1].headers['content-range']=`bytes ${CHUNK}-${CHUNK+127}/*`),'RANGE_CONTENT_OR_ETAG'));
 run('range_header_duplicate',()=>reject(changeRecord(a=>a[1].headers.ETag=etag),'RANGE_HEADER_SHAPE'));
 run('range_header_ambiguous',()=>reject(changeRecord(a=>a[1].invalidHeaders=['etag']),'RANGE_HEADER_SHAPE'));
 run('range_header_length_conflict',()=>reject(changeRecord(a=>a[1].headers['content-length']='127'),'RANGE_CONTENT_OR_ETAG'));
 run('range_compressed_bytes',()=>reject(changeRecord(a=>a[1].headers['content-encoding']='gzip'),'RANGE_MIME_OR_ENCODING'));
 run('range_mime_mismatch',()=>reject(changeRecord(a=>a[1].headers['content-type']='application/octet-stream'),'RANGE_MIME_OR_ENCODING'));
 run('range_multipart_refused',()=>reject(changeRecord(a=>a[1].headers['content-type']='multipart/byteranges'),'RANGE_MIME_OR_ENCODING'));
 run('range_content_length_and_transfer_encoding',()=>reject(changeRecord(a=>a[1].headers['transfer-encoding']='chunked'),'RANGE_MIME_OR_ENCODING'));
 run('range_chunk_hash_conflict',()=>reject(changeSigned(s=>s.parts[1].capture.sha256='0'.repeat(64)),'RANGE_SOURCE_READBACK_CONFLICT'));
 run('range_archived_metadata_conflict',()=>reject(changeSigned(s=>s.parts[1].capture.headers['last-modified']='Fri, 30 Oct 2026 09:18:58 GMT'),'RANGE_SOURCE_READBACK_CONFLICT'));
 run('range_tls_not_verified',()=>reject(changeSigned(s=>s.parts[1].transport.tlsVerified=false),'RANGE_PART_ATTESTATION'));
 run('range_redirect_followed',()=>reject(changeSigned(s=>s.parts[1].transport.followRedirects=true),'RANGE_PART_ATTESTATION'));
 run('range_encoding_request_not_identity',()=>reject(changeSigned(s=>s.parts[1].transport.requestAcceptEncoding='gzip'),'RANGE_PART_ATTESTATION'));
 run('range_changed_document_url',()=>reject(changeRecord(a=>a[1].url=doc.replace('1_VN','2_VN')),'RANGE_RECORD_SHAPE'));
 run('range_future_part',()=>reject(changeRecord(a=>a[1].observedAt=now+1),'SOURCE_STALE_OR_INVALID'));
 run('range_stale_first_part_even_when_last_fresh',()=>reject(changeRecord(a=>a[0].observedAt=now-86400000),'SOURCE_STALE_OR_INVALID'));
 run('range_capture_start_before_article',()=>reject(changeRecord(a=>a[0].observedAt=now-20000),'DOCUMENT_LINK_CONFLICT'));
 run('range_time_overlap',()=>reject(changeRecord(a=>a[1].observedAt=a[0].observedAt+1),'RANGE_TIME_ORDER'));
 run('range_malformed_pdf_envelope',()=>reject(rangeFixture({bodyChange:b=>b.fill(0x41,b.length-30)}).input,'RANGE_PDF_ENVELOPE'));
 run('range_schema_downgrade',()=>reject(sign(i,{...r,schema:'DA_EXCHANGE_DOCUMENT_AUTHORITY_R01'}),'SOURCE_STALE_OR_INVALID'));
 run('range_bad_snapshot',()=>reject({...i,pin:'0'.repeat(64)},'ATTESTATION_SCOPE_OR_PIN'));
 run('range_clock_expires_during_verify',()=>{const t=[now,now+86400000];reject(i,'AUTHORITY_EXPIRED_DURING_VERIFY',publicKey,()=>t.shift());});
}finally{fs.rmSync(temp,{recursive:true,force:true});}
console.log(JSON.stringify({pass,fail,total:pass+fail,scope:'ISOLATED_SYNTHETIC_RANGE_AUTHORITY',real_provider:'BLOCKED',queue_claims:0,network:0,production_writes:0}));
process.exitCode=fail?1:0;
