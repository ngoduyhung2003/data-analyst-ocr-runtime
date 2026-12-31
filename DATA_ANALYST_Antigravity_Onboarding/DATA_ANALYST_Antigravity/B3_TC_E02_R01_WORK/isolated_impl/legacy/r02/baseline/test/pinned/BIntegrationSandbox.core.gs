// Isolated dependency-injected addition. No trigger, network client or Sheets writer.
// One scope per invocation. ledger writes run inside B.1's existing finish lock.
function daB2Step_(queueStore, now, uuid, policy, io) {
  // Repair under the very same lock used by claim and finish.
  const recovery = queueStore.locked(() => {
    const pending = queueStore.rows().find(r => r.kind === 'FINANCE_RESEARCH' && r.status === 'COMMIT_PENDING');
    return pending ? daB21Apply_(queueStore, io, pending.id) : 'CLEAR';
  });
  if (recovery !== 'CLEAR') return recovery || 'LOCK_BUSY';
  let staged;
  const store = Object.create(queueStore);
  store.deferAttempt = true;
  store.locked = f => { const result = queueStore.locked(() => ({value:f()}));
    if (!result) throw Error("LOCK_BUSY");
    return result.value;
  };
  store.write = function(row,status,details) {
    if (staged && row.id === staged.job.id && row.status === 'PROCESSING' &&
        JSON.parse(row.details).leaseId === staged.job.leaseId) {
      const intent = {job:staged.job, links:staged.links, reason:staged.reason, status};
      const journal = {...details, discoveryReason:staged.reason, commit:intent};
      if (JSON.stringify(journal).length > 49000) throw Error('COMMIT_TOO_LARGE');
      queueStore.write(row,'COMMIT_PENDING',journal);
      io.flush();
      daB21Apply_(queueStore,io,row.id);
      return;
    }
    queueStore.write(row,status,details);
  };
  return daB1Queue_(store,now,uuid,policy).step(job => {
    staged = {job,links:[],reason:'NO_VERIFIED_IR_SOURCE'};
    const source = io.verifiedSourceFor(job.symbol);
    if (!source || source.symbol !== job.symbol || source.status !== 'VERIFIED' ||
        !source.provenance || !daB2Allowed_(source.url,source.domain)) return {kind:'missing'};
    staged.reason = 'IR_FETCH_FAILED';
    const found = daB4Documents_(source,io);
    if (found.error) {
      staged.reason = found.error;
      return {kind:found.transient ? 'transient' : 'unverified'};
    }
    for (const doc of found.docs) {
      staged.links.push({evidence_id:io.discoveryId(job.symbol,doc.url),symbol:job.symbol,
        report_url:doc.url,verification_status:'PENDING',scope:doc.scope,
        source_location:doc.page,notes:JSON.stringify({ir:source.url,page:doc.page,
          external:doc.external,label:doc.label,scopeBasis:'LINK_LABEL_ONLY'})});
    }
    staged.reason = staged.links.length ? 'LINK_FOUND_DOCUMENT_UNVERIFIED' : 'NO_ELIGIBLE_DOCUMENT_LINK';
    return {kind:staged.links.length ? 'unverified' : 'missing'};
  });
}

function daB2Allowed_(url,domain) {
  if (typeof url !== 'string' || !/^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/.test(domain)) return false;
  if (/[\\\s\x00-\x1f]/.test(url)) return false;
  const host = /^https:\/\/([a-z0-9.-]+)\//i.exec(url);
  if (!host) return false;
  const name = host[1].toLowerCase();
  return name === domain || name.endsWith('.'+domain);
}

// Called only while holding the script lock. A prepared result remains valid
// after its lease expires: B.1 cannot claim a COMMIT_PENDING row.
function daB21Apply_(store,io,id) {
  const matches = store.rows().filter(r => r.id === id);
  if (matches.length !== 1) throw Error('COMMIT_JOB_KEY_CONFLICT');
  const row = matches[0], details = JSON.parse(row.details), intent = details.commit;
  if (row.status !== 'COMMIT_PENDING' || !intent || intent.job.id !== id ||
      intent.job.symbol !== row.symbol || !intent.job.leaseId ||
      !['NEEDS_REVIEW','QUEUED','FAILED'].includes(intent.status)) throw Error('COMMIT_INVALID');
  for (const item of intent.links) {
    let saved = io.readEvidence(item.evidence_id);
    if (!saved) {
      io.insertEvidenceIfAbsent(item);
      io.flush();
      saved = io.readEvidence(item.evidence_id);
    }
    if (!saved || saved.symbol !== row.symbol || saved.report_url !== item.report_url)
      throw Error('COMMIT_EVIDENCE_MISMATCH');
  }
  const expected = {jobId:id,leaseId:intent.job.leaseId,reason:intent.reason,count:intent.links.length};
  const same = value => value && Object.keys(expected).every(k=>value[k]===expected[k]);
  if (!same(io.readResearchStatus(id))) {
    io.putResearchStatus(intent.job,intent.reason,intent.links.length);
    io.flush();
    if (!same(io.readResearchStatus(id))) throw Error('COMMIT_STATUS_MISMATCH');
  }
  delete details.commit;
  details.commitLease = intent.job.leaseId;
  store.write(row,intent.status,details);
  io.flush();
  const saved = store.rows().filter(r=>r.id===id);
  if (saved.length!==1 || saved[0].status!==intent.status ||
      JSON.parse(saved[0].details).commitLease!==intent.job.leaseId) throw Error('COMMIT_FINAL_MISMATCH');
  return intent.status;
}
// Bounded HTML discovery: directory plus at most one same-domain article.
// readPage must enforce HTML-only bounded reads, no redirects and no retries.
function daB4Documents_(source,io) {
  const docs = new Map();
  let pageUrl=source.url;
  const report=/\b(?:bctc|bao cao tai chinh|financial (?:reports?|statements?))\b/;
  const exclude=/\b(?:giai trinh|gtcl|cong van|cv|cong bo thong tin|cbtt|bao cao thuong nien|annual report|explanation|information disclosure)\b/;
  function words(s) {
    return s.replace(/<[^>]*>/g,' ').normalize('NFD').replace(/[\u0300-\u036f]/g,'')
      .toLowerCase().replace(/đ/g,'d').replace(/[^a-z0-9]+/g,' ').trim();
  }
  for (let depth=0;depth<2;depth++) {
    const page=io.readPage(pageUrl,{followRedirects:false,htmlOnly:true,maxBytes:500000});
    if (page.status!==200 || page.url!==pageUrl || typeof page.html!=='string' || page.html.length>500000)
      return {error:'IR_RESPONSE_REQUIRES_REVIEW',transient:page.status===429 || page.status>=500};
    let next=null;
    const html=page.html.replace(/<!--[\s\S]*?-->|<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi,'');
    for (const m of html.matchAll(/<a\b[^>]*?\shref\s*=\s*(["'])(.*?)\1[^>]*>([\s\S]*?)<\/a>/gi)) {
      let url=m[2].replace(/&amp;/g,'&').split('#')[0];
      if (/^\/(?!\/)/.test(url)) url=pageUrl.split('/').slice(0,3).join('/')+url;
      if (!/^https:\/\/[a-z0-9.-]+\//i.test(url) || /[\\\s\x00-\x1f]/.test(url) || url.length>1500) continue;
      const same=daB2Allowed_(url,source.domain);
      const label=words(m[3]);
      const name=words(url.split('?')[0].split('/').filter(Boolean).pop()||'');
      const file=/\.(pdf|xlsx?|xbrl)(?:\?|$)/i.test(url);
      const viewer=/^https:\/\/drive\.google\.com\/(?:file\/d\/|open\?id=)/.test(url);
      const prefix=html.slice(Math.max(0,m.index-350),m.index).split(/<\/?(?:li|p|div|tr|br)\b[^>]*>|<\/a>/i).pop();
      const context=words(prefix);
      if (exclude.test(label+' '+name) || (/^(tieng viet|english|download|tai ve)$/.test(label)&&exclude.test(context))) continue;
      if (file || viewer) {
        if (!report.test(label+' '+name) && !(/^(tieng viet|english|download|tai ve)$/.test(label)&&report.test(context))) continue;
        const cons=/\b(hop nhat|consolidated)\b/.test(label), sep=/\b(rieng|separate)\b/.test(label);
        if (!docs.has(url) && docs.size<5) docs.set(url,{url,page:pageUrl,external:!same,
          label:label.slice(0,160),scope:cons===sep?'UNVERIFIED':cons?'CONSOLIDATED':'SEPARATE'});
      } else if (same && url!==pageUrl && report.test(label) && /\b(quy|quarter|q[1-4]|202[0-9]|ban nien)\b/.test(label)
          && !/\.[a-z0-9]{1,6}(?:\?|$)/i.test(url.split('/').pop()) && !next) next=url;
    }
    if (docs.size || !next) break;
    pageUrl=next;
  }
  return {docs:Array.from(docs.values())};
}
// Isolated patch. No entry point, trigger, fetch, or financial-data writer.
// All queue writers participating in B.1 must share the same script lock.
function daB1Queue_(store, now, uuid, policy) {
  const {leaseMs, retryMs, maxAttempts} = policy;
  if (![leaseMs, retryMs, maxAttempts].every(n => Number.isSafeInteger(n) && n > 0))
    throw Error('Invalid queue policy');

  function claim() {
    return store.locked(() => {
      const rows = store.rows();
      const keys = new Set();
      const duplicate = new Set();
      for (const row of rows) {
        if (keys.has(row.id)) duplicate.add(row.id);
        keys.add(row.id);
      }
      const time = now();
      for (const row of rows) {
        if (row.kind !== 'FINANCE_RESEARCH' || duplicate.has(row.id) ||
            !row.id || !row.symbol || !['PROCESSING','QUEUED'].includes(row.status)) continue;
        let d;
        try { d = JSON.parse(row.details); } catch (_) { continue; }
        if (!d || !Number.isSafeInteger(d.attempts) || d.attempts < 0) continue;
        if (row.status === 'PROCESSING' && !(Number.isFinite(d.leaseUntil) && d.leaseUntil <= time)) continue;
        if (row.status === 'QUEUED' && (d.retryAt || 0) > time) continue;
        if (d.attempts >= maxAttempts) {
          store.write(row,'FAILED',{...d, leaseId:null, leaseUntil:0, reason:'ATTEMPTS_EXHAUSTED'});
          continue;
        }
        const leaseId = uuid();
        store.write(row,'PROCESSING',{...d, attempts:d.attempts+(store.deferAttempt ? 0 : 1), leaseId, leaseUntil:time+leaseMs, retryAt:0});
        return {id:row.id,symbol:row.symbol,leaseId};
      }
      return null;
    });
  }

  function finish(job, outcome) {
    return store.locked(() => {
      const matches = store.rows().filter(r => r.id === job.id);
      if (matches.length !== 1) return 'STALE';
      const row = matches[0];
      if (row.kind !== 'FINANCE_RESEARCH' || row.status !== 'PROCESSING' || row.symbol !== job.symbol) return 'STALE';
      const d = JSON.parse(row.details);
      const time = now();
      if (d.leaseId !== job.leaseId || !(d.leaseUntil > time)) return 'STALE';
      if (store.deferAttempt) d.attempts++;
      let status, reason, evidenceId = null;
      if (outcome.kind === 'evidence' && typeof outcome.id === 'string' && outcome.id &&
          store.verified(row.symbol,outcome.id)) {
        status = 'DONE'; reason = 'EXISTING_VERIFIED_EVIDENCE'; evidenceId = outcome.id;
      } else if (outcome.kind === 'transient') {
        status = d.attempts < maxAttempts ? 'QUEUED' : 'FAILED';
        reason = 'TRANSIENT_FAILURE';
      } else {
        status = 'NEEDS_REVIEW';
        reason = outcome.kind === 'missing' ? 'NO_DOCUMENT' : 'UNVERIFIED_EVIDENCE';
      }
      store.write(row,status,{...d,leaseId:null,leaseUntil:0,
        retryAt:status === 'QUEUED' ? time+retryMs : 0,reason,evidenceId});
      return status;
    });
  }

  // Each invocation handles at most one job. Resolver must be read-only.
  function step(resolve) {
    const job = claim();
    if (!job) return 'IDLE';
    let result;
    try { result = resolve(job); } catch (_) { result = {kind:'transient'}; }
    return finish(job,result || {kind:'missing'});
  }
  return {claim,finish,step};
}

function daB1SheetStore_(scan, evidence) {
  const header = ['scan_id','trade_date','retrieved_at','record_type','symbol','exchange','status','source_url','details_json'];
  if (JSON.stringify(scan.getRange(1,1,1,9).getDisplayValues()[0]) !== JSON.stringify(header))
    throw Error('Unexpected Market_Scan schema');
  return {
    locked(action) {
      const lock = LockService.getScriptLock();
      if (!lock.tryLock(1000)) return null;
      try { return action(); } finally {
        try { SpreadsheetApp.flush(); } finally { lock.releaseLock(); }
      }
    },
    rows() {
      const count = scan.getLastRow()-1;
      if (!count) return [];
      return scan.getRange(2,1,count,9).getDisplayValues().map((v,i) => ({
        index:i+2,id:v[0],kind:v[3],symbol:v[4],status:v[6],url:v[7],details:v[8]
      }));
    },
    write(row,status,details) {
      scan.getRange(row.index,7,1,3).setValues([[status,row.url,JSON.stringify(details)]]);
    },
    verified(symbol,id) {
      const [h,...rows] = evidence.getDataRange().getDisplayValues();
      const cols = ['evidence_id','symbol','verification_status','report_url','source_location','period_end','published_at','scope'].map(k=>h.indexOf(k));
      if (cols.includes(-1)) return false;
      const hits = rows.filter(r=>r[cols[0]]===id);
      if (hits.length!==1) return false;
      const [,s,status,url,location,period,published,scope] = cols.map(i=>hits[0][i]);
      return s===symbol && status==='VERIFIED' && /^https:\/\//.test(url) &&
        Boolean(location && period && published && scope==='CONSOLIDATED');
    }
  };
}
