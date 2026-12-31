// G2_B1_ADAPTER_R02 — OFFLINE CANDIDATE. Not production code, no entry point, no trigger.
// Reuses baseline core (BIntegrationSandbox.core.gs, lines 1-246, unmodified):
//   daB1Queue_, daB21Apply_, daB4Documents_, daB2Allowed_.
// All IO (sheets, lock, clock, uuid, http, IR provider) is injected through `deps`.
// This file must not reference UrlFetchApp, SpreadsheetApp, LockService, ScriptApp,
// PropertiesService (enforced by test G07). Only function declarations at top level.
// Replaces daB2Step_ with versioned daG2B1Step_ (baseline daB2Step_ stays untouched).

function daG2B1Const_() {
  return {
    VERSION: 'G2_B1_ADAPTER_R02',
    SCAN_NAME: 'Market_Scan',
    EVIDENCE_NAME: 'Finance_Evidence',
    STATUS_NAME: 'Research_Status',
    SCAN_HEADER: ['scan_id', 'trade_date', 'retrieved_at', 'record_type', 'symbol', 'exchange', 'status', 'source_url', 'details_json'],
    STATUS_HEADER: ['day', 'symbol', 'status', 'http_attempts', 'source_url', 'details'],
    EVIDENCE_REQUIRED: ['evidence_id', 'symbol', 'period_end', 'published_at', 'scope', 'report_url',
      'source_location', 'verification_status', 'notes'],
    EVIDENCE_STATUSES: ['PENDING', 'UNVERIFIED', 'VERIFIED'],
    RECEIPT_TYPE: 'B1_DISCOVERY_COMMIT',
    RECEIPT_VERSION: 1,
    DISCOVERY_ID_PREFIX: 'DISC1:',
    JOURNAL_LIMIT: 49000,
    CELL_LIMIT: 45000,
    MAX_REFUSALS: 20
  };
}

// ---------- small pure helpers ----------
function daG2B1Err_(code, detail) {
  const e = new Error(detail ? code + ':' + detail : code);
  e.g2b1Code = code;
  return e;
}

function daG2B1Refuse_(code) {
  const e = new Error('PLAN_REFUSED:' + code);
  e.g2b1Code = 'PLAN_REFUSED';
  e.g2b1Refusal = code;
  return e;
}

function daG2B1Reason_(e) {
  if (e && e.g2b1Code) return String(e.message).slice(0, 120);
  return 'UNEXPECTED:' + String(e && e.message ? e.message : e).slice(0, 80);
}

function daG2B1Canon_(value) {
  if (value === null || typeof value !== 'object') {
    const s = JSON.stringify(value);
    return s === undefined ? 'null' : s;
  }
  if (Array.isArray(value)) return '[' + value.map(daG2B1Canon_).join(',') + ']';
  return '{' + Object.keys(value).sort().filter(k => value[k] !== undefined)
    .map(k => JSON.stringify(k) + ':' + daG2B1Canon_(value[k])).join(',') + '}';
}

function daG2B1VnDay_(ms) {
  if (!Number.isFinite(ms)) throw daG2B1Err_('CLOCK_INVALID');
  return new Date(ms + 7 * 3600000).toISOString().slice(0, 10);
}

function daG2B1CanonUrl_(url) {
  if (typeof url !== 'string' || url.length > 1500 || /[\\\s\x00-\x1f#]/.test(url)) return null;
  const m = /^https:\/\/([a-z0-9.-]+)(\/[^?#]*)?(\?[^#]*)?$/i.exec(url);
  if (!m) return null;
  return 'https://' + m[1].toLowerCase() + (m[2] || '') + (m[3] || '');
}

function daG2B1UnsafeCell_(v) {
  return typeof v === 'string' && (/^[=+\-@\t\r]/.test(v) || v.length > daG2B1Const_().CELL_LIMIT);
}

function daG2B1Utf8_(s) {
  const out = [];
  for (const ch of s) {
    const c = ch.codePointAt(0);
    if (c < 0x80) out.push(c);
    else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 63));
    else if (c < 0x10000) out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    else out.push(0xf0 | (c >> 18), 0x80 | ((c >> 12) & 63), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
  }
  return out;
}

// Pure-JS SHA-256 so the discovery id does not depend on any platform service.
function daG2B1Sha256Hex_(text) {
  const K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2];
  const h = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
  const bytes = daG2B1Utf8_(text);
  const bitLen = bytes.length * 8;
  bytes.push(0x80);
  while (bytes.length % 64 !== 56) bytes.push(0);
  const hi = Math.floor(bitLen / 0x100000000), lo = bitLen >>> 0;
  for (const w of [hi, lo]) bytes.push((w >>> 24) & 255, (w >>> 16) & 255, (w >>> 8) & 255, w & 255);
  const rotr = (x, n) => (x >>> n) | (x << (32 - n));
  const w = new Array(64);
  for (let off = 0; off < bytes.length; off += 64) {
    for (let i = 0; i < 16; i++) {
      w[i] = ((bytes[off + 4 * i] << 24) | (bytes[off + 4 * i + 1] << 16) | (bytes[off + 4 * i + 2] << 8) | bytes[off + 4 * i + 3]) | 0;
    }
    for (let i = 16; i < 64; i++) {
      const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
      const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) | 0;
    }
    let [a, b, c, d, e, f, g, hh] = h;
    for (let i = 0; i < 64; i++) {
      const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const ch = (e & f) ^ (~e & g);
      const t1 = (hh + S1 + ch + K[i] + w[i]) | 0;
      const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const t2 = (S0 + maj) | 0;
      hh = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
    }
    h[0] = (h[0] + a) | 0; h[1] = (h[1] + b) | 0; h[2] = (h[2] + c) | 0; h[3] = (h[3] + d) | 0;
    h[4] = (h[4] + e) | 0; h[5] = (h[5] + f) | 0; h[6] = (h[6] + g) | 0; h[7] = (h[7] + hh) | 0;
  }
  return h.map(x => ('00000000' + (x >>> 0).toString(16)).slice(-8)).join('');
}

// Versioned discovery identity: issuer + exact validated canonical URL.
function daG2B1DiscoveryId_(symbol, canonicalUrl) {
  return daG2B1Const_().DISCOVERY_ID_PREFIX + daG2B1Sha256Hex_(symbol + '\n' + canonicalUrl);
}

// ---------- policy / provider ----------
function daG2B1ValidatePolicy_(policy) {
  const bad = r => daG2B1Err_('CONFIG_REFUSED', r);
  if (!policy || typeof policy !== 'object') throw bad('POLICY_MISSING');
  for (const k of ['leaseMs', 'retryMs', 'maxAttempts', 'runtimeBudgetMs']) {
    if (!Number.isSafeInteger(policy[k]) || policy[k] <= 0) throw bad('POLICY_' + k);
  }
  if (!Number.isSafeInteger(policy.maxExhaustedWrites) || policy.maxExhaustedWrites < 0) throw bad('POLICY_maxExhaustedWrites');
  if (!Number.isSafeInteger(policy.maxHttpCalls) || policy.maxHttpCalls < 1 || policy.maxHttpCalls > 2) throw bad('POLICY_maxHttpCalls');
  if (policy.runtimeBudgetMs >= policy.leaseMs) throw bad('POLICY_LEASE_NOT_GREATER_THAN_RUNTIME_BUDGET');
  if (policy.mode !== 'SANDBOX' && policy.mode !== 'PRODUCTION') throw bad('POLICY_mode');
  const t = policy.excludeTestRows;
  if (policy.mode === 'PRODUCTION' && (!t || typeof t.key !== 'string' || !t.key || typeof t.value !== 'string' || !t.value)) {
    throw bad('POLICY_PRODUCTION_REQUIRES_TEST_ROW_RULE');
  }
  const lp = policy.lockParticipation;
  if (!lp || lp.attested !== true || typeof lp.source !== 'string' || !lp.source ||
      !Array.isArray(lp.writers) || !lp.writers.length || !lp.writers.every(x => typeof x === 'string' && x)) {
    throw bad('LOCK_PARTICIPATION_NOT_ATTESTED');
  }
  let maxJournal = daG2B1Const_().JOURNAL_LIMIT;
  if (policy.maxJournalChars !== undefined) {
    if (!Number.isSafeInteger(policy.maxJournalChars) || policy.maxJournalChars < 1000 || policy.maxJournalChars > maxJournal) throw bad('POLICY_maxJournalChars');
    maxJournal = policy.maxJournalChars;
  }
  const legacy = [];
  for (const p of (policy.legacyIdPatterns || [])) {
    try { legacy.push(new RegExp(p)); } catch (_) { throw bad('POLICY_legacyIdPatterns'); }
  }
  return {
    leaseMs: policy.leaseMs, retryMs: policy.retryMs, maxAttempts: policy.maxAttempts,
    runtimeBudgetMs: policy.runtimeBudgetMs, maxExhaustedWrites: policy.maxExhaustedWrites,
    maxHttpCalls: policy.maxHttpCalls, mode: policy.mode,
    excludeTestRows: t ? {key: t.key, value: t.value} : null,
    maxJournalChars: maxJournal, legacyIdPatterns: legacy
  };
}

function daG2B1Readiness_(provider) {
  const no = r => ({ready: false, reason: r});
  if (!provider || typeof provider.readiness !== 'function' || typeof provider.resolve !== 'function') return no('PROVIDER_MISSING');
  let r;
  try { r = provider.readiness(); } catch (_) { return no('PROVIDER_READINESS_THROW'); }
  if (!r || typeof r !== 'object' || r.ready !== true) return no('PROVIDER_NOT_READY');
  if (typeof r.version !== 'string' || !r.version) return no('REGISTRY_VERSION_MISSING');
  const c = r.coverage;
  if (!c || typeof c !== 'object') return no('COVERAGE_UNDEFINED');
  if (c.type === 'SYMBOL_SET') {
    if (!Array.isArray(c.symbols) || !c.symbols.length || !c.symbols.every(s => typeof s === 'string' && s)) return no('REGISTRY_EMPTY');
    return {ready: true, version: r.version, coverage: {type: 'SYMBOL_SET', symbols: new Set(c.symbols)}};
  }
  if (c.type === 'AUTHORITATIVE_LOOKUP') {
    if (typeof c.policy !== 'string' || !c.policy) return no('COVERAGE_POLICY_MISSING');
    return {ready: true, version: r.version, coverage: {type: 'AUTHORITATIVE_LOOKUP', policy: c.policy, symbols: null}};
  }
  return no('COVERAGE_UNDEFINED');
}

function daG2B1ValidateOutcome_(out, job, ready) {
  const un = r => ({type: 'UNAVAILABLE', reason: r});
  if (!out || typeof out !== 'object') return un('OUTCOME_INVALID');
  if (out.type === 'UNAVAILABLE') return un('PROVIDER_UNAVAILABLE');
  if (out.type === 'NOT_FOUND') {
    if (out.authoritative !== true || out.registryVersion !== ready.version ||
        typeof out.policy !== 'string' || !out.policy) return un('NOT_FOUND_NOT_AUTHORITATIVE');
    if (ready.coverage.type === 'SYMBOL_SET' && !ready.coverage.symbols.has(job.symbol)) return un('NO_COVERAGE');
    return {type: 'NOT_FOUND'};
  }
  if (out.type === 'FOUND') {
    const s = out.source;
    if (!s || typeof s !== 'object' || s.symbol !== job.symbol) return un('ISSUER_MISMATCH');
    if (s.status !== 'VERIFIED') return un('SOURCE_NOT_VERIFIED');
    const p = s.provenance;
    if (!p || typeof p !== 'object' || p.registryVersion !== ready.version ||
        typeof p.ref !== 'string' || !p.ref || p.ref.length > 160 ||
        /[\x00-\x1f\x7f]/.test(p.ref) || daG2B1UnsafeCell_(p.ref)) return un('PROVENANCE_INVALID');
    if (!daB2Allowed_(s.url, s.domain)) return un('DOMAIN_NOT_ALLOWED');
    if (daG2B1CanonUrl_(s.url) !== s.url) return un('URL_NOT_CANONICAL');
    return {type: 'FOUND', source: {symbol: s.symbol, url: s.url, domain: s.domain, status: 'VERIFIED', provenance: {registryVersion: p.registryVersion, ref: p.ref}}};
  }
  return un('OUTCOME_TYPE_UNKNOWN');
}

// ---------- Market_Scan store (fresh lookup, single G:I write, formula-preserving) ----------
function daG2B1ScanStore_(scan, env) {
  const C = daG2B1Const_();
  if (!scan || typeof scan.getName !== 'function' || scan.getName() !== C.SCAN_NAME) throw daG2B1Err_('BINDING_REFUSED', 'SCAN_SHEET_NAME');
  if (scan.getLastColumn() !== 9) throw daG2B1Err_('BINDING_REFUSED', 'SCAN_COLUMN_COUNT');
  const hdr = scan.getRange(1, 1, 1, 9).getDisplayValues()[0];
  if (JSON.stringify(hdr) !== JSON.stringify(C.SCAN_HEADER)) throw daG2B1Err_('BINDING_REFUSED', 'SCAN_HEADER');

  function snapshot() {
    const n = scan.getLastRow() - 1;
    if (n <= 0) return {disp: [], hf: [], hv: []};
    return {
      disp: scan.getRange(2, 1, n, 9).getDisplayValues(),
      hf: scan.getRange(2, 8, n, 1).getFormulas(),
      hv: scan.getRange(2, 8, n, 1).getValues()
    };
  }
  return {
    locked(action) {
      if (!env.lock.tryLock(1000)) return null;
      try { return action(); } finally {
        try { env.flush(); } finally { env.lock.releaseLock(); }
      }
    },
    rows() {
      const s = snapshot();
      return s.disp.map((v, i) => ({
        index: i + 2, id: v[0], tradeDate: v[1], retrievedAt: v[2], kind: v[3], symbol: v[4],
        exchange: v[5], status: v[6], url: v[7], details: v[8], urlFormula: s.hf[i][0], urlValue: s.hv[i][0]
      }));
    },
    write(row, status, details) {
      const s = snapshot();
      const hits = [];
      s.disp.forEach((v, i) => { if (v[0] === row.id) hits.push(i); });
      if (hits.length !== 1) throw daG2B1Err_('WRITE_REFUSED', 'ID_NOT_UNIQUE');
      const i = hits[0], cur = s.disp[i];
      if (cur[3] !== row.kind || cur[4] !== row.symbol || cur[5] !== row.exchange || cur[6] !== row.status || cur[8] !== row.details) {
        throw daG2B1Err_('WRITE_REFUSED', 'PRECONDITION_CHANGED');
      }
      const formula = s.hf[i][0], value = s.hv[i][0];
      let hOut;
      if (formula) hOut = formula;
      else {
        if (typeof value === 'string' && value.charAt(0) === '=') throw daG2B1Err_('WRITE_REFUSED', 'H_FORMULA_LIKE_LITERAL');
        hOut = value;
      }
      const text = JSON.stringify(details);
      if (typeof status !== 'string' || !status || text.length > C.JOURNAL_LIMIT) throw daG2B1Err_('WRITE_REFUSED', 'PAYLOAD_INVALID');
      const idx = i + 2;
      try {
        scan.getRange(idx, 7, 1, 3).setValues([[status, hOut, text]]);
        env.flush();
      } catch (_) { throw daG2B1Err_('WRITE_UNCERTAIN', 'SETVALUES_OR_FLUSH'); }
      let ok = false;
      try {
        const after = scan.getRange(idx, 1, 1, 9).getDisplayValues()[0];
        const af = scan.getRange(idx, 8, 1, 1).getFormulas()[0][0];
        const av = scan.getRange(idx, 8, 1, 1).getValues()[0][0];
        ok = JSON.stringify(after.slice(0, 6)) === JSON.stringify(cur.slice(0, 6)) &&
          after[6] === status && after[8] === text && af === formula && av === value;
      } catch (_) { ok = false; }
      if (!ok) throw daG2B1Err_('WRITE_UNCERTAIN', 'READBACK_MISMATCH');
    },
    verified(symbol, id) { return false; }
  };
}

// ---------- producer-row admission (never mutates) ----------
function daG2B1Admit_(r, ctx) {
  if (r.kind !== 'FINANCE_RESEARCH' || (r.status !== 'QUEUED' && r.status !== 'PROCESSING')) return null;
  let d;
  try { d = JSON.parse(r.details); } catch (_) { return 'DETAILS_NOT_JSON'; }
  if (!d || typeof d !== 'object' || Array.isArray(d)) return 'DETAILS_NOT_OBJECT';
  if (!r.id) return 'ID_BLANK';
  if (!r.symbol) return 'SYMBOL_BLANK';
  if (!r.exchange) return 'EXCHANGE_BLANK';
  if (!r.retrievedAt) return 'RETRIEVED_AT_BLANK';
  if (!/^\d{4}-\d{2}-\d{2}$/.test(r.tradeDate)) return 'TRADE_DATE_INVALID';
  const m = /^SCAN:(\d{4}-\d{2}-\d{2}):FINANCE_RESEARCH:(.+)$/.exec(r.id);
  if (!m) return 'ID_PATTERN';
  if (m[1] !== r.tradeDate) return 'ID_DATE_MISMATCH';
  if (m[2] !== r.symbol) return 'ID_SYMBOL_MISMATCH';
  if (!Number.isSafeInteger(d.attempts) || d.attempts < 0) return 'ATTEMPTS_INVALID';
  if (d.symbol !== r.symbol) return 'DETAILS_SYMBOL_MISMATCH';
  if (d.board !== r.exchange) return 'DETAILS_BOARD_MISMATCH';
  if (d.stage !== 'RESEARCH_QUEUE') return 'STAGE_INVALID';
  if (d.verification !== 'PENDING') return 'VERIFICATION_INVALID';
  if (typeof d.asOf !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(d.asOf)) return 'ASOF_INVALID';
  if (typeof d.url !== 'string' || !/^https:\/\//.test(d.url)) return 'URL_INVALID';
  if (d.medianVolume !== undefined && !(Number.isFinite(d.medianVolume) && d.medianVolume >= 0)) return 'MEDIAN_VOLUME_INVALID';
  if (d.run !== undefined && (typeof d.run !== 'string' || !d.run)) return 'RUN_INVALID';
  if (d.leaseId !== undefined && d.leaseId !== null && (typeof d.leaseId !== 'string' || !d.leaseId)) return 'LEASE_ID_INVALID';
  if (d.leaseUntil !== undefined && !(Number.isFinite(d.leaseUntil) && d.leaseUntil >= 0)) return 'LEASE_UNTIL_INVALID';
  if (d.retryAt !== undefined && !(Number.isFinite(d.retryAt) && d.retryAt >= 0)) return 'RETRY_AT_INVALID';
  if (d.commit !== undefined) return 'COMMIT_STATE_INCONSISTENT';
  if (r.status === 'QUEUED' && ((d.leaseId !== undefined && d.leaseId !== null) || (d.leaseUntil !== undefined && d.leaseUntil !== 0))) return 'QUEUED_WITH_LEASE';
  if (r.status === 'PROCESSING' && (typeof d.leaseId !== 'string' || !(d.leaseUntil > 0))) return 'PROCESSING_STATE_INVALID';
  if (!r.urlFormula && typeof r.urlValue === 'string' && r.urlValue.charAt(0) === '=') return 'H_FORMULA_LIKE_LITERAL';
  const t = ctx.policy.excludeTestRows;
  if (ctx.policy.mode === 'PRODUCTION' && t && d[t.key] === t.value) return 'TEST_ROW_EXCLUDED';
  if (ctx.ready && ctx.ready.coverage.type === 'SYMBOL_SET' && !ctx.ready.coverage.symbols.has(r.symbol)) return 'NO_COVERAGE';
  return null;
}

// View over the raw store: rows that must not be claimed are masked (status changed in the VIEW only).
// All rows stay visible so the core's duplicate detection spans the whole queue.
function daG2B1GuardedStore_(raw, ctx) {
  return {
    locked: a => raw.locked(a),
    rows() {
      const all = raw.rows(), time = ctx.now(), list = [];
      let budget = ctx.policy.maxExhaustedWrites;
      const out = all.map(r => {
        let reason = daG2B1Admit_(r, ctx);
        if (!reason && ctx.ready && r.kind === 'FINANCE_RESEARCH' && ['QUEUED','PROCESSING'].includes(r.status))
          reason = ctx.irxFence.checkRow(r,ctx.ready);
        if (!reason && r.kind === 'FINANCE_RESEARCH' && (r.status === 'QUEUED' || r.status === 'PROCESSING')) {
          const d = JSON.parse(r.details);
          const due = r.status === 'QUEUED' ? !((d.retryAt || 0) > time) : (Number.isFinite(d.leaseUntil) && d.leaseUntil <= time);
          if (due && d.attempts >= ctx.policy.maxAttempts) {
            if (budget > 0) budget--; else reason = 'EXHAUSTED_WRITE_BOUND';
          }
        }
        if (reason) {
          if (list.length < daG2B1Const_().MAX_REFUSALS) list.push({id: r.id, reason});
          return Object.assign({}, r, {status: 'NO_CLAIM:' + reason, trueStatus: r.status});
        }
        return r;
      });
      if (!ctx.firstRefusals) ctx.firstRefusals = list;
      return out;
    },
    write(row, status, details) {
      if (row.trueStatus) throw daG2B1Err_('WRITE_REFUSED', 'MASKED_ROW');
      if (ctx.ready && row.kind === 'FINANCE_RESEARCH') {
        const hits=raw.rows().filter(x=>x.id===row.id);
        const cur=hits[0];
        if (hits.length!==1 || cur.status!==row.status || cur.details!==row.details ||
            cur.exchange!==row.exchange || ctx.irxFence.checkRow(cur,ctx.ready))
          throw daG2B1Err_('WRITE_REFUSED','IRX_IDENTITY_OR_FRESHNESS');
      }
      return raw.write(row, status, details);
    },
    verified(symbol, id) { return raw.verified(symbol, id); }
  };
}

// ---------- Finance_Evidence / Research_Status mapping ----------
function daG2B1EvidenceMap_(sheet) {
  const C = daG2B1Const_();
  if (!sheet || typeof sheet.getName !== 'function' || sheet.getName() !== C.EVIDENCE_NAME) throw daG2B1Err_('BINDING_REFUSED', 'EVIDENCE_SHEET_NAME');
  const width = sheet.getLastColumn();
  if (width < 1) throw daG2B1Err_('BINDING_REFUSED', 'EVIDENCE_HEADER_EMPTY');
  const header = sheet.getRange(1, 1, 1, width).getDisplayValues()[0];
  const idx = {};
  for (const name of C.EVIDENCE_REQUIRED) {
    const hits = [];
    header.forEach((h, i) => { if (h === name) hits.push(i); });
    if (hits.length !== 1) throw daG2B1Err_('BINDING_REFUSED', 'EVIDENCE_HEADER_' + name + (hits.length ? '_DUPLICATE' : '_MISSING'));
    idx[name] = hits[0];
  }
  return {idx, width, header};
}

function daG2B1StatusMap_(sheet) {
  const C = daG2B1Const_();
  if (!sheet || typeof sheet.getName !== 'function' || sheet.getName() !== C.STATUS_NAME) throw daG2B1Err_('BINDING_REFUSED', 'STATUS_SHEET_NAME');
  const width = sheet.getLastColumn();
  if (width < 1) throw daG2B1Err_('BINDING_REFUSED', 'STATUS_HEADER_EMPTY');
  const header = sheet.getRange(1, 1, 1, width).getDisplayValues()[0];
  const idx = {};
  for (const name of C.STATUS_HEADER) {
    const hits = [];
    header.forEach((h, i) => { if (h === name) hits.push(i); });
    if (hits.length !== 1) throw daG2B1Err_('BINDING_REFUSED', 'STATUS_HEADER_' + name + (hits.length ? '_DUPLICATE' : '_MISSING'));
    idx[name] = hits[0];
  }
  return {idx, width, header};
}

function daG2B1EvidenceRows_(sheet, map) {
  const n = sheet.getLastRow() - 1;
  if (n <= 0) return [];
  return sheet.getRange(2, 1, n, map.width).getValues().map((v, i) => ({
    index: i + 2, raw: v, id: v[map.idx.evidence_id], symbol: v[map.idx.symbol],
    url: v[map.idx.report_url], status: v[map.idx.verification_status]
  }));
}

// Returns {kind:'NEW'} or {kind:'REUSE', id, status}; throws a plan refusal on any conflict.
function daG2B1EvidenceLookup_(rows, symbol, url, wantedId, legacyPatterns) {
  const C = daG2B1Const_();
  const trimmedEq = (a, b) => typeof a === 'string' && a !== b && a.trim() === b;
  for (const r of rows) {
    if (trimmedEq(r.id, wantedId) || trimmedEq(r.symbol, symbol) || trimmedEq(r.url, url)) throw daG2B1Refuse_('EVIDENCE_ENCODING_AMBIGUOUS');
  }
  const byId = rows.filter(r => r.id === wantedId);
  const byIdent = rows.filter(r => r.symbol === symbol && r.url === url);
  if (byId.length > 1) throw daG2B1Refuse_('EVIDENCE_ID_DUPLICATE');
  if (byIdent.length > 1) throw daG2B1Refuse_('EVIDENCE_IDENTITY_DUPLICATE');
  let hit = null;
  if (byId.length === 1) {
    hit = byId[0];
    if (hit.symbol !== symbol || hit.url !== url) throw daG2B1Refuse_('EVIDENCE_ID_COLLISION');
  } else if (byIdent.length === 1) {
    hit = byIdent[0];
    const legacy = typeof hit.id === 'string' && hit.id && (legacyPatterns || []).some(re => re.test(hit.id));
    if (!legacy) throw daG2B1Refuse_('EVIDENCE_LEGACY_ID_UNMAPPED');
  }
  if (!hit) return {kind: 'NEW'};
  if (C.EVIDENCE_STATUSES.indexOf(hit.status) < 0) throw daG2B1Refuse_('EVIDENCE_STATUS_UNSUPPORTED');
  return {kind: 'REUSE', id: hit.id, status: hit.status};
}

function daG2B1ReceiptRow_(receipt, map) {
  const row = new Array(map.width).fill('');
  row[map.idx.day] = receipt.day;
  row[map.idx.symbol] = receipt.symbol;
  row[map.idx.status] = receipt.status;
  row[map.idx.http_attempts] = receipt.http_attempts;
  row[map.idx.source_url] = receipt.source_url;
  row[map.idx.details] = receipt.details;
  return row;
}

// Exact type/version/jobId/leaseId lookup; fail closed on malformed/duplicate/mismatch.
function daG2B1ReceiptFind_(sheet, map, job, receipt) {
  const C = daG2B1Const_();
  const n = sheet.getLastRow() - 1;
  const matches = [];
  if (n > 0) {
    const vals = sheet.getRange(2, 1, n, map.width).getDisplayValues();
    vals.forEach((row, i) => {
      const details = row[map.idx.details];
      if (typeof details !== 'string' || details.indexOf(C.RECEIPT_TYPE) < 0) return;
      let env;
      try { env = JSON.parse(details); } catch (_) { throw daG2B1Err_('RECEIPT_MALFORMED', 'ROW' + (i + 2)); }
      if (!env || typeof env !== 'object' || Array.isArray(env) || env.type !== C.RECEIPT_TYPE ||
          typeof env.jobId !== 'string' || !env.jobId || typeof env.leaseId !== 'string' || !env.leaseId) {
        throw daG2B1Err_('RECEIPT_MALFORMED', 'ROW' + (i + 2));
      }
      if (env.jobId !== job.id || env.leaseId !== job.leaseId) return;
      if (env.version !== C.RECEIPT_VERSION) throw daG2B1Err_('RECEIPT_VERSION_UNSUPPORTED');
      matches.push({index: i + 2, row});
    });
  }
  if (matches.length > 1) throw daG2B1Err_('RECEIPT_DUPLICATE');
  if (!matches.length) return null;
  for (const name of C.STATUS_HEADER) {
    if (String(matches[0].row[map.idx[name]]) !== String(receipt[name])) throw daG2B1Err_('RECEIPT_MISMATCH', name);
  }
  return {index: matches[0].index};
}

// ---------- pre-journal commit plan ----------
function daG2B1BuildPlan_(p, staged, status, details, httpAttempts) {
  const C = daG2B1Const_();
  if (['NEEDS_REVIEW', 'QUEUED', 'FAILED'].indexOf(status) < 0) throw daG2B1Refuse_('STATUS_UNEXPECTED');
  if (!Number.isSafeInteger(httpAttempts) || httpAttempts < 0) throw daG2B1Refuse_('HTTP_ATTEMPTS_UNAVAILABLE');
  if (staged.links.length > 0 && !staged.sourceUrl) throw daG2B1Refuse_('SOURCE_URL_MISSING');
  const rows = daG2B1EvidenceRows_(p.evidence, p.evMap);
  const links = [], obs = [], seen = new Set();
  let newCount = 0, reuseCount = 0;
  for (const link of staged.links) {
    const url = daG2B1CanonUrl_(link.report_url);
    if (!url || url !== link.report_url) throw daG2B1Refuse_('URL_INVALID');
    if (link.evidence_id !== daG2B1DiscoveryId_(link.symbol, url)) throw daG2B1Refuse_('ID_SCHEME_MISMATCH');
    if (link.symbol !== staged.job.symbol) throw daG2B1Refuse_('ISSUER_MISMATCH');
    const res = daG2B1EvidenceLookup_(rows, link.symbol, url, link.evidence_id, p.policy.legacyIdPatterns);
    const id = res.kind === 'REUSE' ? res.id : link.evidence_id;
    if (seen.has(id)) throw daG2B1Refuse_('PLAN_DUPLICATE_IDENTITY');
    seen.add(id);
    if (res.kind === 'REUSE') {
      reuseCount++;
      links.push({evidence_id: id, symbol: link.symbol, report_url: url, verification_status: res.status, reuse: true});
    } else {
      newCount++;
      for (const k of ['evidence_id', 'symbol', 'report_url', 'scope', 'source_location', 'notes']) {
        if (typeof link[k] !== 'string' || daG2B1UnsafeCell_(link[k])) throw daG2B1Refuse_('CELL_UNSAFE');
      }
      links.push({evidence_id: id, symbol: link.symbol, report_url: url, verification_status: 'PENDING',
        scope: link.scope, source_location: link.source_location, notes: link.notes, reuse: false});
    }
    const meta = JSON.parse(link.notes);
    obs.push({evidence_id: id, report_url: url, page: link.source_location, label: meta.label, scope: link.scope,
      reuse: res.kind === 'REUSE', ir: meta.ir, registry: staged.registry || null, provenanceRef: staged.provenanceRef || null});
  }
  const envelope = {type: C.RECEIPT_TYPE, version: C.RECEIPT_VERSION, jobId: staged.job.id, leaseId: staged.job.leaseId,
    reason: staged.reason, count: links.length,
    provenance: staged.registry ? {registry: staged.registry, ref: staged.provenanceRef || null} : null,
    observations: obs};
  const receipt = {day: daG2B1VnDay_(p.now()), symbol: staged.job.symbol, status, http_attempts: httpAttempts,
    source_url: staged.sourceUrl || '', details: daG2B1Canon_(envelope)};
  for (const k of ['day', 'symbol', 'status', 'source_url', 'details']) {
    if (daG2B1UnsafeCell_(receipt[k])) throw daG2B1Refuse_('CELL_UNSAFE');
  }
  const intent = {job: staged.job, links, reason: staged.reason, status, receipt, diag: {newCount, reuseCount}};
  const journal = Object.assign({}, details, {discoveryReason: staged.reason, commit: intent});
  if (JSON.stringify(journal).length > p.policy.maxJournalChars) throw daG2B1Refuse_('COMMIT_TOO_LARGE');
  try {
    daG2B1ReceiptFind_(p.status, p.stMap, staged.job, receipt);
  } catch (e) {
    if (e.g2b1Code && e.g2b1Code.indexOf('RECEIPT_') === 0) throw daG2B1Refuse_('RECEIPT_CONFLICT');
    throw e;
  }
  return {intent, journal, newCount, reuseCount};
}

// ---------- io handed to daB21Apply_ (evidence + receipt, bound to the validated durable intent) ----------
function daG2B1Io_(p, queueStore) {
  const C = daG2B1Const_();
  function intentFor(id) {
    const m = queueStore.rows().filter(r => r.id === id);
    if (m.length !== 1) throw daG2B1Err_('COMMIT_JOB_KEY_CONFLICT');
    if (m[0].status !== 'COMMIT_PENDING') throw daG2B1Err_('COMMIT_NOT_PENDING');
    let it;
    try { it = JSON.parse(m[0].details).commit; } catch (_) { throw daG2B1Err_('COMMIT_INVALID'); }
    const r = it && it.receipt;
    if (!it || !it.job || !r || typeof r.details !== 'string' || !Array.isArray(it.links)) throw daG2B1Err_('RECEIPT_INTENT_MISSING');
    if (!/^\d{4}-\d{2}-\d{2}$/.test(r.day) || r.symbol !== it.job.symbol || r.status !== it.status ||
        !Number.isSafeInteger(r.http_attempts) || r.http_attempts < 0 || typeof r.source_url !== 'string') {
      throw daG2B1Err_('RECEIPT_INTENT_INVALID');
    }
    let env;
    try { env = JSON.parse(r.details); } catch (_) { throw daG2B1Err_('RECEIPT_INTENT_INVALID'); }
    if (daG2B1Canon_(env) !== r.details || env.type !== C.RECEIPT_TYPE || env.version !== C.RECEIPT_VERSION ||
        env.jobId !== it.job.id || env.leaseId !== it.job.leaseId || env.reason !== it.reason || env.count !== it.links.length) {
      throw daG2B1Err_('RECEIPT_INTENT_INVALID');
    }
    return it;
  }
  return {
    flush() { p.flush(); },
    readEvidence(id) {
      const hits = daG2B1EvidenceRows_(p.evidence, p.evMap).filter(r => r.id === id);
      if (hits.length > 1) throw daG2B1Err_('COMMIT_EVIDENCE_AMBIGUOUS');
      if (!hits.length) return null;
      if (C.EVIDENCE_STATUSES.indexOf(hits[0].status) < 0) throw daG2B1Err_('COMMIT_EVIDENCE_STATUS_UNSUPPORTED');
      return {evidence_id: hits[0].id, symbol: hits[0].symbol, report_url: hits[0].url, verification_status: hits[0].status};
    },
    insertEvidenceIfAbsent(item) {
      if (item.reuse) throw daG2B1Err_('COMMIT_REUSED_EVIDENCE_MISSING');
      if (item.verification_status !== 'PENDING') throw daG2B1Err_('COMMIT_EVIDENCE_STATUS_INVALID');
      const rows = daG2B1EvidenceRows_(p.evidence, p.evMap);
      if (rows.some(r => r.id === item.evidence_id)) return;
      let res;
      try { res = daG2B1EvidenceLookup_(rows, item.symbol, item.report_url, item.evidence_id, p.policy.legacyIdPatterns); }
      catch (e) { throw daG2B1Err_('COMMIT_IDENTITY_CONFLICT', e.g2b1Refusal || 'LOOKUP'); }
      if (res.kind !== 'NEW') throw daG2B1Err_('COMMIT_IDENTITY_CONFLICT', 'NOT_NEW');
      const map = p.evMap, row = new Array(map.width).fill('');
      row[map.idx.evidence_id] = item.evidence_id;
      row[map.idx.symbol] = item.symbol;
      row[map.idx.scope] = item.scope;
      row[map.idx.report_url] = item.report_url;
      row[map.idx.source_location] = item.source_location;
      row[map.idx.verification_status] = 'PENDING';
      row[map.idx.notes] = item.notes;
      p.evidence.getRange(p.evidence.getLastRow() + 1, 1, 1, map.width).setValues([row]);
    },
    readResearchStatus(id) {
      const it = intentFor(id);
      const found = daG2B1ReceiptFind_(p.status, p.stMap, it.job, it.receipt);
      return found ? {jobId: id, leaseId: it.job.leaseId, reason: it.reason, count: it.links.length} : null;
    },
    putResearchStatus(job, reason, count) {
      const it = intentFor(job.id);
      if (job.leaseId !== it.job.leaseId || reason !== it.reason || count !== it.links.length) throw daG2B1Err_('RECEIPT_ARGS_MISMATCH');
      if (daG2B1ReceiptFind_(p.status, p.stMap, it.job, it.receipt)) return;
      const row = daG2B1ReceiptRow_(it.receipt, p.stMap);
      p.status.getRange(p.status.getLastRow() + 1, 1, 1, p.stMap.width).setValues([row]);
    }
  };
}

// ---------- result helpers ----------
function daG2B1Result_(code, extra) {
  return Object.assign({code, status: null, mode: null, reason: null, durable: false, jobId: null,
    httpAttempts: null, newCount: null, reuseCount: null, refusals: []}, extra || {});
}

// ---------- the step ----------
// deps: {scan, evidence, status, lock, flush, now, uuid, http:{readPage}, provider:{readiness, resolve}}
function daG2B1Step_(deps, rawPolicy) {
  if (!deps || !deps.irxFence || !rawPolicy || rawPolicy.mode !== 'SANDBOX')
    return daG2B1Result_('CONFIG_REFUSED', {reason:'IRX_OFFLINE_ONLY'});

  let policy;
  try { policy = daG2B1ValidatePolicy_(rawPolicy); } catch (e) { return daG2B1Result_('CONFIG_REFUSED', {reason: daG2B1Reason_(e)}); }
  if (!deps || typeof deps.now !== 'function' || typeof deps.uuid !== 'function' || typeof deps.flush !== 'function' ||
      !deps.lock || typeof deps.lock.tryLock !== 'function' || typeof deps.lock.releaseLock !== 'function' ||
      !deps.http || typeof deps.http.readPage !== 'function') {
    return daG2B1Result_('CONFIG_REFUSED', {reason: 'CONFIG_REFUSED:DEPS_INVALID'});
  }
  const startedAt = deps.now();
  if (!Number.isFinite(startedAt)) return daG2B1Result_('CONFIG_REFUSED', {reason: 'CONFIG_REFUSED:CLOCK_INVALID'});
  const deadline = startedAt + policy.runtimeBudgetMs;
  const budgetExceeded = () => deps.now() >= deadline;

  let raw, evMap, stMap;
  try {
    if (deps.scan === deps.evidence || deps.scan === deps.status || deps.evidence === deps.status) throw daG2B1Err_('BINDING_REFUSED', 'SHEET_REUSED');
    raw = daG2B1ScanStore_(deps.scan, {lock: deps.lock, flush: deps.flush});
    evMap = daG2B1EvidenceMap_(deps.evidence);
    stMap = daG2B1StatusMap_(deps.status);
  } catch (e) { return daG2B1Result_('BINDING_REFUSED', {reason: daG2B1Reason_(e)}); }

  const ctx = {policy, now: deps.now, ready: null, firstRefusals: null, irxFence:deps.irxFence};
  const guarded = daG2B1GuardedStore_(raw, ctx);
  const pctx = {policy, now: deps.now, flush: deps.flush, evidence: deps.evidence, evMap, status: deps.status, stMap};
  const baseIo = daG2B1Io_(pctx, guarded);
  let authorizedCommit = null;
  function checkCommit() {
    if (!authorizedCommit || !ctx.ready) throw Error('COMMIT_IRX_RECONCILIATION_REQUIRED');
    const hits=raw.rows().filter(r=>r.id===authorizedCommit.id), r=hits[0];
    if (hits.length!==1 || r.status!=='COMMIT_PENDING' || r.details!==authorizedCommit.details ||
        ctx.irxFence.checkRow(r,ctx.ready)) throw Error('COMMIT_IRX_BINDING_CHANGED');
  }
  const io=Object.assign({},baseIo,{
    insertEvidenceIfAbsent(item){checkCommit();return baseIo.insertEvidenceIfAbsent(item);},
    putResearchStatus(job,reason,count){checkCommit();return baseIo.putResearchStatus(job,reason,count);}
  });

  // 1. Recovery of a durable intent first, under the shared lock, before any provider check or claim.
  let recovery;
  try {
    recovery = guarded.locked(() => {
      const pending = guarded.rows().find(r => r.kind === 'FINANCE_RESEARCH' && r.status === 'COMMIT_PENDING');
      if (pending) throw Error('COMMIT_IRX_RECONCILIATION_REQUIRED');
      return 'CLEAR';
    });
  } catch (e) {
    if (e.g2b1Code === 'WRITE_UNCERTAIN') return daG2B1Result_('WRITE_UNCERTAIN', {reason: daG2B1Reason_(e), mode: 'RECOVERY'});
    if (/^(COMMIT_|RECEIPT_)/.test(String(e && e.message))) return daG2B1Result_('RECOVERY_BLOCKED', {reason: daG2B1Reason_(e), durable: true});
    return daG2B1Result_('ERROR', {reason: daG2B1Reason_(e), mode: 'RECOVERY'});
  }
  if (recovery === null) return daG2B1Result_('LOCK_BUSY');
  if (recovery !== 'CLEAR') return daG2B1Result_('RECOVERY_APPLIED', {status: recovery, durable: true});

  // 2. Provider readiness gate & runtime budget admission: 0 claim, 0 writes, 0 HTTP when unready or budget elapsed.
  const ready = daG2B1Readiness_(deps.provider);
  if (!ready.ready) return daG2B1Result_('PROVIDER_NOT_READY', {reason: ready.reason});
  if (budgetExceeded()) return daG2B1Result_('BUDGET_EXCEEDED', {reason: 'RUNTIME_BUDGET_EXCEEDED'});
  ctx.ready = ready;
  ctx.firstRefusals = null;

  // 3. Claim -> resolve (outside lock) -> finish (under lock, with pre-journal plan validation).
  let staged = null, actual = null, claimedJob = null, unavailable = null, inFence = false;
  const counter = {n: 0};
  const httpIo = {
    readPage(url, opts) {
      if (budgetExceeded()) throw daG2B1Err_('RUNTIME_BUDGET_EXCEEDED');
      if (counter.n >= policy.maxHttpCalls) throw daG2B1Err_('HTTP_BUDGET_EXCEEDED');
      counter.n++;
      return deps.http.readPage(url, opts);
    }
  };
  const store = Object.create(guarded);
  store.deferAttempt = true;
  store.rows = function () {
    const rows = guarded.rows();
    if (!claimedJob && !inFence) {
      // Recovery fence inside claim's critical section (no nested lock, before any mutation).
      const pending = rows.find(r => r.kind === 'FINANCE_RESEARCH' && r.status === 'COMMIT_PENDING');
      if (pending) {
        inFence = true;
        try {
          const res = (()=>{throw Error('COMMIT_IRX_RECONCILIATION_REQUIRED');})();
          const e = daG2B1Err_('RECOVERY_FENCE_APPLIED');
          e.g2b1Recovery = res;
          throw e;
        } catch (e) {
          if (e && e.g2b1Code === 'RECOVERY_FENCE_APPLIED') throw e;
          if (e && typeof e === 'object') e.g2b1InFence = true;
          throw e;
        } finally { inFence = false; }
      }
      if (budgetExceeded()) throw daG2B1Err_('BUDGET_EXCEEDED', 'BEFORE_CLAIM');
    }
    return rows;
  };
  store.locked = f => {
    const result = guarded.locked(() => ({value: f()}));
    if (!result) throw daG2B1Err_('LOCK_BUSY');
    return result.value;
  };
  store.write = function (row, status, details) {
    const isJob = claimedJob && row.id === claimedJob.id;
    if (staged && isJob && row.status === 'PROCESSING' && JSON.parse(row.details).leaseId === staged.job.leaseId) {
      let plan;
      let measuredHttp = counter.n;
      if (typeof deps.http.getAttemptCount === 'function') {
        try {
          const ext = deps.http.getAttemptCount();
          measuredHttp = (Number.isSafeInteger(ext) && ext === counter.n) ? ext : null;
        } catch (_) { measuredHttp = null; }
      }
      try { plan = daG2B1BuildPlan_(pctx, staged, status, details, measuredHttp); }
      catch (e) {
        if (!e.g2b1Refusal) throw e;
        // Deterministic pre-journal refusal: existing transient policy, no journal/evidence/receipt.
        const st = details.attempts < policy.maxAttempts ? 'QUEUED' : 'FAILED';
        guarded.write(row, st, Object.assign({}, details, {
          reason: 'COMMIT_PLAN_REFUSED:' + e.g2b1Refusal,
          retryAt: st === 'QUEUED' ? deps.now() + policy.retryMs : 0, evidenceId: null}));
        actual = {status: st, mode: 'PRE_JOURNAL_REFUSAL', reason: e.g2b1Refusal};
        return;
      }
      actual = {status: 'UNKNOWN_UNCERTAIN', mode: 'JOURNAL_WRITE', newCount: plan.newCount, reuseCount: plan.reuseCount};
      guarded.write(row, 'COMMIT_PENDING', plan.journal);
      authorizedCommit={id:row.id,details:JSON.stringify(plan.journal)};
      actual.status = 'COMMIT_PENDING';
      actual.mode = 'JOURNALED';
      deps.flush();
      daB21Apply_(guarded, io, row.id);
      actual.status = plan.intent.status;
      actual.mode = 'JOURNALED_APPLIED';
      return;
    }
    guarded.write(row, status, details);
    if (isJob) actual = {status, mode: 'DIRECT'};
  };

  function resolver(job) {
    claimedJob = job;
    if (budgetExceeded()) {
      staged = null;
      unavailable = 'RUNTIME_BUDGET_EXCEEDED';
      return {kind: 'transient'};
    }
    staged = {job, links: [], reason: 'NO_VERIFIED_IR_SOURCE', sourceUrl: '', registry: null, provenanceRef: null};
    let typed;
    try {
      const outcome = raw.locked(()=>{
        const rows=raw.rows().filter(r=>r.id===job.id), r=rows[0];
        if (rows.length!==1 || r.status!=='PROCESSING' ||
            JSON.parse(r.details).leaseId!==job.leaseId || JSON.parse(r.details).leaseUntil<=deps.now())
          return {type:'UNAVAILABLE',reason:'IRX_LEASE_INVALID'};
        return deps.irxFence.resolveRow(r,ready);
      });
      typed=daG2B1ValidateOutcome_(outcome,job,ready);
    }
    catch (_) { typed = {type: 'UNAVAILABLE', reason: 'PROVIDER_THROW'}; }
    if (typed.type === 'UNAVAILABLE') {
      staged = null; // a throw alone would NOT stop the baseline journal; clear the plan explicitly
      unavailable = typed.reason;
      return {kind: 'transient'};
    }
    if (typed.type === 'NOT_FOUND') return {kind: 'missing'};
    const source = typed.source;
    staged.sourceUrl = source.url;
    staged.registry = source.provenance.registryVersion;
    staged.provenanceRef = source.provenance.ref;
    staged.reason = 'IR_FETCH_FAILED';
    let found;
    try { found = daB4Documents_(source, httpIo); }
    catch (e) {
      staged = null;
      unavailable = e && e.g2b1Code === 'RUNTIME_BUDGET_EXCEEDED' ? 'RUNTIME_BUDGET_EXCEEDED' : 'IRX_CACHE_UNAVAILABLE';
      return {kind: 'transient'};
    } // offline cache failure never stages a journal
    // Cache failure cannot authorize a success or a negative result.
    if (found.error) {
      staged = null;
      unavailable = 'IRX_CACHE_UNAVAILABLE';
      return {kind:'transient'};
    }
    const seen = new Set();
    for (const doc of found.docs) {
      const url = daG2B1CanonUrl_(doc.url);
      if (!url || seen.has(url)) continue;
      seen.add(url);
      staged.links.push({evidence_id: daG2B1DiscoveryId_(job.symbol, url), symbol: job.symbol, report_url: url,
        verification_status: 'PENDING', scope: doc.scope, source_location: doc.page,
        notes: JSON.stringify({ir: source.url, page: doc.page, external: doc.external, label: doc.label, scopeBasis: 'LINK_LABEL_ONLY'})});
    }
    staged.reason = staged.links.length ? 'LINK_FOUND_DOCUMENT_UNVERIFIED' : 'NO_ELIGIBLE_DOCUMENT_LINK';
    return {kind: staged.links.length ? 'unverified' : 'missing'};
  }

  let out;
  try {
    out = daB1Queue_(store, deps.now, deps.uuid, policy).step(resolver);
  } catch (e) {
    if (e && e.g2b1Code === 'RECOVERY_FENCE_APPLIED') return daG2B1Result_('RECOVERY_APPLIED', {status: e.g2b1Recovery, durable: true});
    if (e && e.g2b1InFence) {
      if (e.g2b1Code === 'WRITE_UNCERTAIN') return daG2B1Result_('WRITE_UNCERTAIN', {reason: daG2B1Reason_(e), mode: 'RECOVERY'});
      if (/^(COMMIT_|RECEIPT_)/.test(String(e && e.message))) return daG2B1Result_('RECOVERY_BLOCKED', {reason: daG2B1Reason_(e), durable: true});
      return daG2B1Result_('ERROR', {reason: daG2B1Reason_(e), mode: 'RECOVERY'});
    }
    if (e && e.g2b1Code === 'BUDGET_EXCEEDED') return daG2B1Result_('BUDGET_EXCEEDED', {reason: 'RUNTIME_BUDGET_EXCEEDED'});
    const extra = {jobId: claimedJob ? claimedJob.id : null, httpAttempts: counter.n, refusals: ctx.firstRefusals || [],
      status: actual ? actual.status : null, mode: actual ? actual.mode : null, durable: !!(actual && actual.status === 'COMMIT_PENDING'),
      reason: daG2B1Reason_(e)};
    if (e.g2b1Code === 'LOCK_BUSY') return daG2B1Result_(claimedJob ? 'FINISH_LOCK_BUSY' : 'LOCK_BUSY', extra);
    if (e.g2b1Code === 'WRITE_UNCERTAIN') return daG2B1Result_('WRITE_UNCERTAIN', extra);
    if (e.g2b1Code === 'WRITE_REFUSED') return daG2B1Result_('WRITE_REFUSED', extra);
    if (actual && (actual.mode === 'JOURNALED' || actual.mode === 'JOURNAL_WRITE')) return daG2B1Result_('COMMIT_INTERRUPTED', extra);
    return daG2B1Result_('ERROR', extra);
  }
  const base = {jobId: claimedJob ? claimedJob.id : null, httpAttempts: counter.n, refusals: ctx.firstRefusals || []};
  if (out === 'IDLE') return daG2B1Result_('IDLE', base);
  if (out === 'STALE') return daG2B1Result_('STALE', Object.assign(base, {reason: unavailable}));
  return daG2B1Result_('FINISHED', Object.assign(base, {
    status: actual ? actual.status : out, mode: actual ? actual.mode : 'DIRECT',
    reason: actual && actual.reason ? actual.reason : unavailable, returnedByCore: out,
    newCount: actual && actual.newCount !== undefined ? actual.newCount : null,
    reuseCount: actual && actual.reuseCount !== undefined ? actual.reuseCount : null,
    durable: false}));
}
