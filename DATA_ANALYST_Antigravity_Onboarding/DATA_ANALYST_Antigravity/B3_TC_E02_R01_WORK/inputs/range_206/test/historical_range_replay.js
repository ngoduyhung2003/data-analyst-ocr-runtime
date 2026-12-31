'use strict';
// Exact archived material only. Does not generate a signed receipt or grant trust.
const assert=require('node:assert/strict'), fs=require('node:fs'),path=require('node:path'),os=require('node:os'),cp=require('node:child_process');
const {verifyRangeSequence}=require('../src/range_pdf_transport');
const {openExchangeDocumentAuthority}=require('../src/exchange_document_authority');
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'range-historical-'));
try{
 const r=cp.spawnSync('python3',['-I','-B',path.join(__dirname,'read_historical_range.py'),process.argv[2],temp],{encoding:'utf8',timeout:10000,maxBuffer:8192});
 assert.equal(r.status,0,r.stderr);
 const integrity=JSON.parse(r.stdout),s=JSON.parse(fs.readFileSync(path.join(temp,'checkpoint.json')));
 const p=JSON.parse(fs.readFileSync(path.join(temp,'plan.json')));
 const a=verifyRangeSequence({url:p.documentUrl,size:s.total,sha256:s.assembly.sha256,etag:s.etag,chunkSize:s.chunkSize,records:s.records},
   (_r,_i,offset)=>fs.readFileSync(path.join(temp,'chunk-'+offset+'.bin')));
 assert.equal(a.sha256,'d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601');
 assert.equal(a.size,7868701);assert.equal(a.partCount,16);
 assert.ok(a.lastAt-a.firstAt>86400000);
 assert.equal(openExchangeDocumentAuthority({}).reason,'TRUST_ROOT_NOT_CONFIGURED');
 console.log(JSON.stringify({...integrity,scope:'HISTORICAL_REAL_TRANSPORT_ONLY',status:'PASS_ISOLATED_TRANSPORT_REPLAY',
  responseStatus:206,parts:a.partCount,etag:a.etag,bytes:a.size,assemblySha256:a.sha256,
  spanMs:a.lastAt-a.firstAt,exceedsAuthorityWindow:true,liveTrustedCapture:false,independentSignature:false,
  providerReady:false,queueAdmission:'BLOCKED',financialVerification:'PENDING',network:0,productionWrites:0},null,2));
}finally{fs.rmSync(temp,{recursive:true,force:true});}
