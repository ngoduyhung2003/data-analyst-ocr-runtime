'use strict';
// Offline real evidence storage only; no authority promotion or network.
const {createSnapshot,readSnapshot,sha}=require('./proof_store');
const {canonical}=require('../r02/src/registry');
const CHUNK=512000, MAX=16000000;
function pack(body,receipt){
 if(!Buffer.isBuffer(body)||!body.length||body.length>MAX||sha(body)!==receipt.sha256||body.length!==receipt.bytes)throw Error('BODY_RECEIPT_MISMATCH');
 if(!Number.isFinite(Date.parse(receipt.captured_at))||!/^https:\/\//.test(receipt.url))throw Error('RECEIPT_INVALID');
 const objects=new Map(),chunks=[];
 for(let i=0;i<body.length;i+=CHUNK){const bytes=body.subarray(i,i+CHUNK),digest=sha(bytes);chunks.push(digest);objects.set(digest,{role:'ARCHIVE_REFERENCE',digest,bytes});}
 const bytes=Buffer.from(canonical({schema:'IRX_REAL_ARCHIVE_R01',receipt,chunks})),digest=sha(bytes);
 objects.set(digest,{role:'ARCHIVE_REFERENCE',digest,bytes});return {objects:[...objects.values()],ref:digest};
}
function restore(db,pin,ref){
 const s=readSnapshot(db,pin);if(s.manifest.mode!=='HISTORICAL_QUARANTINE')throw Error('MODE_REFUSED');
 const o=s.objects.get(ref);if(!o||o.role!=='ARCHIVE_REFERENCE')throw Error('ARCHIVE_REF_MISSING');
 const m=JSON.parse(o.bytes.toString('utf8'));if(m.schema!=='IRX_REAL_ARCHIVE_R01'||canonical(m)!==o.bytes.toString('utf8')||!Array.isArray(m.chunks)||!m.chunks.length||m.chunks.length>Math.ceil(MAX/CHUNK))throw Error('ARCHIVE_FORMAT');
 const body=Buffer.concat(m.chunks.map((h,i)=>{const c=s.objects.get(h);if(!c||c.role!=='ARCHIVE_REFERENCE'||c.bytes.length>CHUNK||(i<m.chunks.length-1&&c.bytes.length!==CHUNK))throw Error('CHUNK_INVALID');return c.bytes;}));
 if(body.length!==m.receipt.bytes||body.length>MAX||sha(body)!==m.receipt.sha256)throw Error('BODY_RECEIPT_MISMATCH');return {body,receipt:m.receipt,status:'QUARANTINE'};
}
module.exports={pack,restore};
