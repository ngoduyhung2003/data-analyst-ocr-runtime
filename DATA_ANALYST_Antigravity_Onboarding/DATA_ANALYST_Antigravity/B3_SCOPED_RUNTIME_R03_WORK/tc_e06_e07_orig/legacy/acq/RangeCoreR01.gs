// Isolated range acquisition core. No claim, registry, OCR or production write.
function daRangeHeaders_(h){
 const rules={'content-type':/^[\w.+-]+\/[\w.+-]+(?:[ ;][\x20-\x7e]{0,100})?$/,'content-length':/^\d{1,15}$/,'content-range':/^bytes (?:\d{1,15}-\d{1,15}|\*)\/(?:\d{1,15}|\*)$/,'content-encoding':/^[A-Za-z0-9 ,_-]{1,80}$/,'transfer-encoding':/^[A-Za-z0-9 ,_-]{1,80}$/,'accept-ranges':/^(bytes|none)$/i,'etag':/^(?:W\/)?"[\x21\x23-\x7e]{0,256}"$/,'last-modified':/^[A-Za-z0-9 ,:]{1,80}$/};
 const out={},invalid=[]; for(const k of Object.keys(rules)){const a=Object.keys(h||{}).filter(x=>x.toLowerCase()===k).flatMap(x=>Array.isArray(h[x])?h[x]:[h[x]]);if(a.length===0)continue;if(a.length===1&&['string','number'].includes(typeof a[0])&&rules[k].test(String(a[0])))out[k]=String(a[0]);else invalid.push(k);}return {out,invalid};
}
function daRangeStrong_(e){return typeof e==='string'&&/^"[\x21\x23-\x7e]{0,256}"$/.test(e);}
function daRangeCheck_(status,h,invalid,bytes,start,end,expectedTotal,expectedETag){
 if(status!==206)return 'RANGE_STATUS_NOT_206';
 if(invalid.length)return 'AMBIGUOUS_HEADERS';
 if(h['content-encoding']&&h['content-encoding'].toLowerCase()!=='identity')return 'ENCODED_RANGE';
 if(!/^application\/(pdf|octet-stream)(?:\s*;|$)/i.test(h['content-type']||''))return 'UNSUPPORTED_MIME';
 const m=/^bytes (\d+)-(\d+)\/(\d+)$/.exec(h['content-range']||'');if(!m)return 'CONTENT_RANGE_INVALID';
 const [a,b,total]=m.slice(1).map(Number);if(![a,b,total].every(Number.isSafeInteger)||total<1||total>8000000||a!==start||b!==Math.min(end,total-1)||a>b||bytes.length!==b-a+1)return 'RANGE_LENGTH_OR_BOUNDS_INVALID';
 if(h['content-length']!==undefined&&Number(h['content-length'])!==bytes.length)return 'CONTENT_LENGTH_MISMATCH';
 if(expectedTotal!==null&&total!==expectedTotal)return 'REPRESENTATION_LENGTH_CHANGED';
 if(expectedETag!==null&&h.etag!==expectedETag)return 'REPRESENTATION_VALIDATOR_CHANGED';
 if(start===0&&!/^%PDF-\d\.\d/.test(Array.from(bytes.slice(0,8),v=>String.fromCharCode(v&255)).join('')))return 'PDF_HEADER_INVALID';
 return daRangeStrong_(h.etag)?'RANGE_VALID_STRONG_ETAG':'RANGE_VALID_NO_STRONG_ETAG';
}
function daRangeProbe_(planText,pin,io,approved){
 const r={schema:'HNX_PDF_RANGE_PROBE_R01',planSha256:pin,state:'BLOCKED',calls:0,reason:null,capture:null,bodyRetained:false,providerReady:false,documentAccess:'NOT_TESTED',financialVerification:'NOT_TESTED'};let body=null;const done=x=>{r.reason=x;return {report:r,body};};
 try{if(approved!==true||io.shaText(planText)!==pin) return done('APPROVAL_OR_PLAN_PIN_INVALID');const p=JSON.parse(planText),t=io.now();r.startedAt=t;
 if(p.schema!=='HNX_PDF_RECOVERY_PLAN_R01'||!/^https:\/\/owa\.hnx\.vn\/ftp\/\/\/cims\/\d{4}\/[A-Za-z0-9_-]+\/\d+_[A-Za-z0-9_.-]+\.pdf$/.test(p.documentUrl)||p.documentUrl.includes('..')||!Number.isSafeInteger(p.previousObservedAt)||!Number.isSafeInteger(t)||t<p.previousObservedAt||t-p.previousObservedAt>86400000)return done('PLAN_INVALID_OR_EXPIRED');
 const opt={method:'get',timeoutSeconds:60,followRedirects:false,muteHttpExceptions:true,validateHttpsCertificates:true,headers:{Range:'bytes=0-524287','Accept-Encoding':'identity'}};
 io.preflight(p.documentUrl,opt);r.calls=1;r.state='PARTIAL';const x=io.fetch(p.documentUrl,opt),end=io.now();if(!x||!x.bytes||!Number.isSafeInteger(end)||end<t)return done('RESPONSE_INVALID');const {out:h,invalid}=daRangeHeaders_(x.headers);const n=x.bytes.length,sha=io.shaBytes(x.bytes);r.capture={url:p.documentUrl,status:x.status,headers:h,invalidHeaders:invalid,requestRange:opt.headers.Range,size:n,sha256:sha,elapsedMs:end-t,observedAt:end};
 const magic=/^%PDF-\d\.\d/.test(Array.from(x.bytes.slice(0,8),v=>String.fromCharCode(v&255)).join(''));if(n>0&&n<=8000000&&(magic||/^application\/(pdf|octet-stream)(?:\s*;|$)/i.test(h['content-type']||''))){body=x.bytes;r.bodyRetained=true;}
 if(!Number.isSafeInteger(n)||n<1||n>8000000||! /^[a-f0-9]{64}$/.test(sha))return done('BODY_SIZE_OR_HASH_UNSUPPORTED');
 if(end-t>60000)return done('TRANSPORT_BUDGET_EXCEEDED');
 const verdict=daRangeCheck_(x.status,h,invalid,x.bytes,0,524287,null,null);if(verdict==='RANGE_VALID_STRONG_ETAG'){r.state='RANGE_CAPABILITY_CAPTURED';return done(verdict);}if(verdict==='RANGE_VALID_NO_STRONG_ETAG'){r.state='RANGE_CAPABILITY_CAPTURED_NO_VERSION_BINDING';return done(verdict);}return done(verdict);
 }catch(e){return done('TRANSPORT_OR_PREFLIGHT_FAILED');}
}
