'use strict';
// Transport-only reconstruction. No authority, network, queue, or financial readiness.
// Reuses exact historical range/header/envelope validators; fresh authority is checked by the caller.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {sha}=require('../legacy/gate/proof_store');
const ctx=vm.createContext({}, {codeGeneration:{strings:false,wasm:false}});
for(const f of ['RangeCoreR01','AcquisitionCoreR01'])
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../legacy/acq',f+'.gs'),'utf8'),ctx,{filename:f});
const MAX_DOC=8000000, CHUNK=524288, MAX_PARTS=Math.ceil(MAX_DOC/CHUNK);
const hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
const exact=(o,keys)=>o&&typeof o==='object'&&!Array.isArray(o)&&Object.keys(o).length===keys.length&&keys.every(k=>Object.hasOwn(o,k));
function need(ok,reason){if(!ok)throw Error(reason);}
const RECORD_FIELDS=['url','status','headers','invalidHeaders','requestRange','requestIfMatch','size','sha256','elapsedMs','observedAt'];
function verifyRangeSequence(spec,readChunk){
  need(exact(spec,['url','size','sha256','etag','chunkSize','records']),'RANGE_SPEC_SHAPE');
  const {url,size,sha256,etag,chunkSize,records}=spec;
  need(typeof url==='string'&&/^https:\/\/owa\.hnx\.vn\/ftp\/\/\/cims\/\d{4}\/[A-Za-z0-9_-]+\/\d+_[A-Za-z0-9_.-]+\.pdf$/.test(url)&&!url.includes('..'),'RANGE_DOCUMENT_URL');
  need(Number.isSafeInteger(size)&&size>0&&size<=MAX_DOC&&hex(sha256)&&chunkSize===CHUNK&&ctx.daRangeStrong_(etag),'RANGE_REPRESENTATION_PIN');
  need(Array.isArray(records)&&records.length===Math.ceil(size/CHUNK)&&records.length<=MAX_PARTS,'RANGE_COUNT');
  const chunks=[];let offset=0,previousAt=0,firstAt=null;
  for(const [index,r] of records.entries()){
    need(exact(r,RECORD_FIELDS)&&r.url===url&&r.status===206&&hex(r.sha256)&&Number.isSafeInteger(r.size)&&r.size>0&&r.size<=CHUNK,'RANGE_RECORD_SHAPE');
    need(Number.isSafeInteger(r.observedAt)&&r.observedAt>0&&Number.isSafeInteger(r.elapsedMs)&&r.elapsedMs>=0&&r.elapsedMs<=60000&&r.observedAt-r.elapsedMs>0&&r.observedAt-r.elapsedMs>=previousAt,'RANGE_TIME_ORDER');
    const start=offset, end=Math.min(start+CHUNK-1,size-1), requestEnd=index===0?CHUNK-1:end;
    need(r.requestRange===`bytes=${start}-${requestEnd}`&&r.requestIfMatch===(index===0?null:etag),'RANGE_REQUEST_BINDING');
    need(r.headers&&typeof r.headers==='object'&&!Array.isArray(r.headers)&&Array.isArray(r.invalidHeaders)&&r.invalidHeaders.length===0,'RANGE_HEADER_SHAPE');
    const h=ctx.daRangeHeaders_(r.headers);
    // Never silently normalize away duplicate, unknown or invalid headers. This is the
    // selected normalized header set produced by existing acquisition core, not raw wire headers.
    need(h.invalid.length===0&&Object.keys(h.out).length===Object.keys(r.headers).length&&Object.keys(h.out).every(k=>r.headers[k]===h.out[k]),'RANGE_HEADER_SHAPE');
    need(h.out['content-type']==='application/pdf'&&(!h.out['content-encoding']||h.out['content-encoding'].toLowerCase()==='identity')&&(!h.out['transfer-encoding']||h.out['transfer-encoding'].toLowerCase()==='chunked')&&!(h.out['transfer-encoding']&&h.out['content-length']),'RANGE_MIME_OR_ENCODING');
    const b=readChunk(r,index,start);
    need(Buffer.isBuffer(b)&&b.length===r.size&&sha(b)===r.sha256,'RANGE_CHUNK_HASH_OR_SIZE');
    need(ctx.daRangeCheck_(r.status,h.out,h.invalid,b,start,requestEnd,size,etag)==='RANGE_VALID_STRONG_ETAG','RANGE_CONTENT_OR_ETAG');
    chunks.push(Buffer.from(b));offset=end+1;previousAt=r.observedAt;if(firstAt===null)firstAt=r.observedAt-r.elapsedMs;
  }
  need(offset===size,'RANGE_COVERAGE');
  const bytes=Buffer.concat(chunks);
  need(bytes.length===size&&sha(bytes)===sha256,'RANGE_ASSEMBLY_HASH_OR_SIZE');
  need(ctx.daAcqEnvelope_(bytes),'RANGE_PDF_ENVELOPE');
  return {bytes,sha256,size,etag,partCount:records.length,firstAt,lastAt:previousAt,scope:'TRANSPORT_ONLY'};
}
module.exports={verifyRangeSequence,CHUNK,MAX_DOC};
