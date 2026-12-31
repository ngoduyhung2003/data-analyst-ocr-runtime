// Dependency-injected, no queue/Sheets/registry writes. RangeCoreR01 is reused unchanged.
function daAcqRequire_(condition, reason){if(!condition)throw Error(reason);}
function daAcqSha_(v){return typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);}
function daAcqJson_(io,bytes){return JSON.parse(io.decode(bytes));}
function daAcqChunkName_(start){return 'chunk-'+String(start)+'.bin';}
function daAcqManifest_(files,io){
 const keys=Object.keys(files).sort();return io.encode(keys.map(k=>io.shaBytes(files[k])+'  '+k).join('\n')+'\n');
}
function daAcqVerifyFiles_(files,io){
 const names=Object.keys(files);daAcqRequire_(names.length<=40&&names.includes('SHA256SUMS.txt'),'MANIFEST_MISSING');
 const seen=new Set();const lines=io.decode(files['SHA256SUMS.txt']).trimEnd().split('\n');
 for(const line of lines){const m=/^([a-f0-9]{64})  ([A-Za-z0-9_.-]+)$/.exec(line);
  daAcqRequire_(m&&!seen.has(m[2])&&m[2]!=='SHA256SUMS.txt'&&Object.prototype.hasOwnProperty.call(files,m[2])&&io.shaBytes(files[m[2]])===m[1],'MANIFEST_INVALID');seen.add(m[2]);}
 daAcqRequire_(seen.size===names.length-1,'MANIFEST_COVERAGE');
}
function daAcqConfig_(planText,cfgText,io){
 const p=JSON.parse(planText),d=JSON.parse(cfgText);
 daAcqRequire_(d.schema==='HNX_RANGE_DISPATCH_R01'&&p.schema==='HNX_PDF_RECOVERY_PLAN_R01'&&d.planSha256===io.shaBytes(io.encode(planText)),'PLAN_PIN');
 daAcqRequire_(/^https:\/\/owa\.hnx\.vn\/ftp\/\/\/cims\/\d{4}\/[A-Za-z0-9_-]+\/\d+_[A-Za-z0-9_.-]+\.pdf$/.test(p.documentUrl)&&!p.documentUrl.includes('..'),'URL_SCOPE');
 const a=d.resumeAuthorization,old=p.previousObservedAt+86400000;
 daAcqRequire_(Number.isSafeInteger(p.previousObservedAt)&&a&&a.mode==='CONDITIONAL_REVALIDATION'&&a.originalExpiresAt===old&&Number.isSafeInteger(a.notBefore)&&a.notBefore>old&&d.expiresAt===a.notBefore+86400000&&d.input.kind==='CHECKPOINT'&&a.parentSha256===d.input.sha256&&Number.isSafeInteger(a.parentOffset)&&a.parentOffset>0&&a.parentOffset%d.chunkSize===0&&a.parentOffset<d.total&&d.maxGets===Math.ceil((d.total-a.parentOffset)/d.chunkSize),'REVALIDATION_DISPATCH_PIN');
 daAcqRequire_(Number.isSafeInteger(d.total)&&d.total>d.chunkSize&&d.total<=8000000&&d.chunkSize===524288&&daRangeStrong_(d.etag),'REPRESENTATION_PIN');
 daAcqRequire_([d.seedArchiveSha256,d.seedChunkSha256,d.seedReportSha256,d.input.sha256].every(daAcqSha_)&&['PROBE','CHECKPOINT'].includes(d.input.kind)&&/^[A-Za-z0-9_-]{10,100}$/.test(d.input.driveId),'INPUT_PIN');
 daAcqRequire_(Number.isSafeInteger(d.maxGets)&&d.maxGets>=1&&d.maxGets<=Math.ceil(d.total/d.chunkSize)-1,'REQUEST_BUDGET');
 if(d.input.kind==='PROBE')daAcqRequire_(d.input.sha256===d.seedArchiveSha256,'SEED_ARCHIVE_PIN');
 return {p,d};
}
function daAcqValidateRecord_(r,b,start,d,p,io,seed){
 const end=Math.min(start+d.chunkSize-1,d.total-1),range='bytes='+start+'-'+end;
 daAcqRequire_(r&&r.url===p.documentUrl&&r.requestRange===range&&r.status===206&&r.size===b.length&&r.sha256===io.shaBytes(b)&&Number.isSafeInteger(r.elapsedMs)&&r.elapsedMs>=0&&r.elapsedMs<=60000&&Number.isSafeInteger(r.observedAt)&&r.observedAt>=p.previousObservedAt&&r.observedAt<=d.expiresAt+60000&&r.observedAt-r.elapsedMs<=d.expiresAt,'CHUNK_RECORD');
 const h=daRangeHeaders_(r.headers);daAcqRequire_(Array.isArray(r.invalidHeaders)&&!r.invalidHeaders.length&&!h.invalid.length&&Object.keys(h.out).length===Object.keys(r.headers).length,'CHUNK_HEADERS');
 daAcqRequire_(daRangeCheck_(206,h.out,[],b,start,end,d.total,d.etag)==='RANGE_VALID_STRONG_ETAG','CHUNK_VALIDATION');
 daAcqRequire_(r.requestIfMatch===(seed?null:d.etag),'IF_MATCH_RECORD');
 if(seed)daAcqRequire_(r.sha256===d.seedChunkSha256,'SEED_CHUNK_PIN');
 return end+1;
}
function daAcqLoad_(input,planText,cfg,io){
 const {p,d}=cfg;
 daAcqRequire_(input.sha256===d.input.sha256,'INPUT_ARCHIVE_HASH');
 const f=input.files;daAcqVerifyFiles_(f,io);
 daAcqRequire_(io.decode(f['plan.json'])===planText&&io.shaBytes(f['plan.json'])===d.planSha256,'INPUT_PLAN_PIN');
 let records=[],chunks=[],next=0;
 if(d.input.kind==='PROBE'){
  daAcqRequire_(io.shaBytes(f['report.json'])===d.seedReportSha256,'SEED_REPORT_PIN');
  const r=daAcqJson_(io,f['report.json']);daAcqRequire_(r.schema==='HNX_PDF_RANGE_PROBE_R01'&&r.planSha256===d.planSha256&&r.state==='RANGE_CAPABILITY_CAPTURED'&&r.reason==='RANGE_VALID_STRONG_ETAG'&&r.calls===1&&r.bodyRetained===true&&r.providerReady===false&&r.documentAccess==='NOT_TESTED'&&r.financialVerification==='NOT_TESTED'&&r.startedAt>=p.previousObservedAt&&r.startedAt<=d.expiresAt&&r.capture.observedAt-r.startedAt===r.capture.elapsedMs,'SEED_REPORT');
  const b=f[d.seedChunkSha256+'.bin'];daAcqRequire_(b&&Object.keys(f).length===4,'SEED_FILES');
  const c=Object.assign({},r.capture,{requestIfMatch:null});
  next=daAcqValidateRecord_(c,b,0,d,p,io,true);records=[c];chunks=[b];
 }else{
  const s=daAcqJson_(io,f['checkpoint.json']);
  daAcqRequire_(s.schema==='HNX_RANGE_CHECKPOINT_R01'&&s.state==='PARTIAL_BUDGET'&&['REQUEST_BUDGET','RUNTIME_RESERVE','PLAN_EXPIRED'].includes(s.reason)&&s.planSha256===d.planSha256&&s.seedArchiveSha256===d.seedArchiveSha256&&s.seedReportSha256===d.seedReportSha256&&s.total===d.total&&s.etag===d.etag&&s.chunkSize===d.chunkSize&&s.documentAccess==='NOT_TESTED'&&s.financialVerification==='NOT_TESTED'&&s.providerReady===false&&s.rejected===null&&Array.isArray(s.records)&&s.records.length>=2&&s.records.length<Math.ceil(d.total/d.chunkSize)&&s.totalNewGets===s.records.length-1&&s.acceptedNewChunks===s.records.length-1&&Number.isSafeInteger(s.initialCount)&&s.initialCount>=1&&s.calls>=1&&s.calls===s.records.length-s.initialCount,'CHECKPOINT_SCOPE');
  daAcqRequire_(Object.keys(f).length===s.records.length+3,'CHECKPOINT_FILE_COUNT');
  for(const r of s.records){const b=f[daAcqChunkName_(next)];daAcqRequire_(b,'CHECKPOINT_CHUNK_MISSING');const pos=next;next=daAcqValidateRecord_(r,b,pos,Object.assign({},d,{expiresAt:d.resumeAuthorization.originalExpiresAt}),p,io,pos===0);if(records.length)daAcqRequire_(r.observedAt>=records[records.length-1].observedAt,'CHUNK_TIME_ORDER');records.push(r);chunks.push(b);}
  daAcqRequire_(next===s.nextOffset&&next===d.resumeAuthorization.parentOffset&&next<d.total,'CHECKPOINT_OFFSET');
 }
 return {records,chunks,next};
}
function daAcqEnvelope_(bytes){
 const h=Array.from(bytes.slice(0,8),x=>String.fromCharCode(x&255)).join('');
 const tail=Array.from(bytes.slice(Math.max(0,bytes.length-2048)),x=>String.fromCharCode(x&255)).join('');
 const m=/startxref[\x00\t\n\f\r ]+(\d+)[\x00\t\n\f\r ]+%%EOF[\x00\t\n\f\r ]*$/.exec(tail);
 return /^%PDF-\d\.\d$/.test(h)&&!!m&&Number.isSafeInteger(Number(m[1]))&&Number(m[1])>0&&Number(m[1])<bytes.length;
}
function daAcqAssemble_(chunks,total){
 // Avoid spread/apply on huge arrays. Preserve Apps Script signed-byte representation.
 const out=new Array(total);let i=0;for(const b of chunks)for(let j=0;j<b.length;j++)out[i++]=b[j];
 daAcqRequire_(i===total&&out.length===total,'ASSEMBLY_LENGTH');return out;
}
function daAcqRun_(planText,cfgText,input,io,runStart){
 let cfg,s;try{cfg=daAcqConfig_(planText,cfgText,io);s=daAcqLoad_(input,planText,cfg,io);}catch(e){return {state:'BLOCKED',reason:String(e.message||e),calls:0,files:null};}
 const {p,d}=cfg;const initialCount=s.records.length;
 const out={schema:'HNX_RANGE_CHECKPOINT_R01',state:'PARTIAL_BUDGET',reason:null,planSha256:d.planSha256,dispatchSha256:io.shaBytes(io.encode(cfgText)),seedArchiveSha256:d.seedArchiveSha256,seedReportSha256:d.seedReportSha256,inputArchiveSha256:d.input.sha256,inputKind:d.input.kind,etag:d.etag,total:d.total,chunkSize:d.chunkSize,startedAt:runStart,initialCount,calls:0,totalNewGets:initialCount-1,acceptedNewChunks:initialCount-1,records:s.records,nextOffset:s.next,rejected:null,assembly:null,providerReady:false,documentAccess:'NOT_TESTED',financialVerification:'NOT_TESTED'};
 let rejectedBody=null;
 while(s.next<d.total){
  const t=io.now();if(!Number.isSafeInteger(t)||t<runStart||t<d.resumeAuthorization.notBefore||t>d.expiresAt){out.reason='PLAN_EXPIRED';break;}
  if(out.calls>=d.maxGets){out.reason='REQUEST_BUDGET';break;}
  // 6min GAS limit: stop admitting GETs at 240s, reserve 60s request + 60s finalization.
  if(t-runStart>=240000){out.reason='RUNTIME_RESERVE';break;}
  const start=s.next,end=Math.min(start+d.chunkSize-1,d.total-1);
  const opt={method:'get',timeoutSeconds:60,followRedirects:false,muteHttpExceptions:true,validateHttpsCertificates:true,headers:{Range:'bytes='+start+'-'+end,'Accept-Encoding':'identity','If-Match':d.etag}};
  try{io.preflight(p.documentUrl,opt);}catch(e){out.state='NEEDS_REVIEW';out.reason='REQUEST_SHAPE';break;}
  const admitted=io.now();if(admitted<d.resumeAuthorization.notBefore||admitted>d.expiresAt||admitted-runStart>=240000){out.reason=(admitted<d.resumeAuthorization.notBefore||admitted>d.expiresAt)?'PLAN_EXPIRED':'RUNTIME_RESERVE';break;}
  out.calls++;out.totalNewGets=initialCount-1+out.calls;
  let x;try{x=io.fetch(p.documentUrl,opt);}catch(e){out.state='NEEDS_REVIEW';out.reason='TRANSPORT_EXCEPTION';break;}
  try{
  const now=io.now();if(!x||!x.bytes){out.state='NEEDS_REVIEW';out.reason='RESPONSE_INVALID';break;}
  const hs=daRangeHeaders_(x.headers);if(!Number.isSafeInteger(x.bytes.length)||x.bytes.length>8000000){out.state='NEEDS_REVIEW';out.reason='BODY_SIZE_UNSUPPORTED';out.rejected={url:p.documentUrl,status:x.status,headers:hs.out,invalidHeaders:hs.invalid,requestRange:opt.headers.Range,requestIfMatch:d.etag,size:x.bytes.length,sha256:null,elapsedMs:now-t,observedAt:now,bodyRetained:false};break;}
  const r={url:p.documentUrl,status:x.status,headers:hs.out,invalidHeaders:hs.invalid,requestRange:opt.headers.Range,requestIfMatch:d.etag,size:x.bytes.length,sha256:io.shaBytes(x.bytes),elapsedMs:now-t,observedAt:now};
  let reason=daRangeCheck_(x.status,hs.out,hs.invalid,x.bytes,start,end,d.total,d.etag);
  if(!Number.isSafeInteger(now)||now<t||now-t>60000||now>d.expiresAt+60000)reason='TRANSPORT_BUDGET_EXCEEDED';
  if(now<s.records[s.records.length-1].observedAt)reason='TIME_ORDER';
  if(reason!=='RANGE_VALID_STRONG_ETAG'){
   out.state='NEEDS_REVIEW';out.reason=reason;out.rejected=Object.assign({},r,{bodyRetained:false});
   const pdfLike=/^application\/(pdf|octet-stream)(?:\s*;|$)/i.test(hs.out['content-type']||'')||Array.from(x.bytes.slice(0,5),v=>String.fromCharCode(v&255)).join('')==='%PDF-';
   if(pdfLike&&x.bytes.length>0&&x.bytes.length<=8000000){rejectedBody=x.bytes;out.rejected.bodyRetained=true;}
   break;
  }
  s.records.push(r);s.chunks.push(x.bytes);s.next=end+1;out.nextOffset=s.next;out.acceptedNewChunks=s.records.length-1;
  }catch(e){out.state='NEEDS_REVIEW';out.reason='RESPONSE_PROCESSING_FAILED';break;}
 }
 if(s.next===d.total){
  try{const b=daAcqAssemble_(s.chunks,d.total);const ok=daAcqEnvelope_(b);out.assembly={size:b.length,sha256:io.shaBytes(b),envelope:ok?'PASS':'FAIL',structure:'NOT_TESTED'};
   out.state=ok?'ASSEMBLED_ENVELOPE_PASS':'NEEDS_REVIEW';out.reason=ok?'FULL_BYTES_CAPTURED':'PDF_ENVELOPE_INVALID';
  }catch(e){out.state='NEEDS_REVIEW';out.reason='ASSEMBLY_FAILED';}
 }
 out.finishedAt=io.now();
 // No archive side effect when no request issued. Only verified previous checkpoint stays authoritative.
 if(out.calls===0)return {state:'BLOCKED',reason:out.reason,calls:0,files:null};
 const f=Object.create(null);f['plan.json']=io.encode(planText);f['checkpoint.json']=io.encode(JSON.stringify(out,null,2)+'\n');
 let pos=0;for(const b of s.chunks){f[daAcqChunkName_(pos)]=b;pos+=b.length;}
 if(rejectedBody!==null)f['rejected.bin']=rejectedBody;
 f['SHA256SUMS.txt']=daAcqManifest_(f,io);
 return {state:out.state,reason:out.reason,calls:out.calls,checkpoint:out,files:f};
}
