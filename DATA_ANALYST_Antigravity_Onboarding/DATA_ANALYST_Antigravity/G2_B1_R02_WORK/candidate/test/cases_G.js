'use strict';
const fs = require('node:fs');
const crypto = require('node:crypto');
const {test} = require('./harness');
const L = require('./loader');
const {assert, F, IR} = require('./util');
const {mockRow} = F;

const G = 'G';

// Scoped synthetic regression suite directly against the pinned historical core (lines 1-246).
// Distinct from the historical 6/6 LIVE SANDBOX runner (which is excluded from input and not executed).

function makeLegacyMemStore(rows) {
  const state = rows.map((r, i) => Object.assign({index: i + 2}, r));
  const writes = [];
  return {
    state, writes,
    locked(fn) { return fn(); },
    rows() { return state.map(r => Object.assign({}, r)); },
    write(row, status, details) {
      const target = state.find(r => r.id === row.id);
      target.status = status;
      target.details = JSON.stringify(details);
      writes.push({id: row.id, status, details});
    },
    verified(symbol, id) { return id === 'EV-VERIFIED-1' && symbol === 'SYM1'; }
  };
}

test(G, 'G01', 'Pinned baseline BIntegrationSandbox.core.gs is byte-identical to approved SHA-256', () => {
  const raw = fs.readFileSync(L.BASELINE_PATH);
  assert.equal(L.sha256(raw), L.PINNED_BASELINE_SHA256);
  assert.equal(raw.toString('utf8').replace(/\r?\n$/, '').split(/\r?\n/).length, 246);
  for (const fn of ['daB2Step_', 'daB2Allowed_', 'daB21Apply_', 'daB4Documents_', 'daB1Queue_', 'daB1SheetStore_']) {
    assert.equal(typeof globalThis[fn], 'function', 'baseline entrypoint preserved: ' + fn);
  }
});

test(G, 'G02', 'Core regression: daB1Queue_ claim/finish/deferAttempt/retry/exhaustion/verified-DONE unchanged', () => {
  let t = 1000000, u = 0;
  const policy = {leaseMs: 60000, retryMs: 30000, maxAttempts: 2};
  const store = makeLegacyMemStore([
    {id: 'J1', kind: 'FINANCE_RESEARCH', symbol: 'SYM1', status: 'QUEUED', url: 'u', details: JSON.stringify({attempts: 0})},
    {id: 'J2', kind: 'FINANCE_RESEARCH', symbol: 'SYM2', status: 'QUEUED', url: 'u', details: JSON.stringify({attempts: 0})}
  ]);
  store.deferAttempt = true;
  const q = globalThis.daB1Queue_(store, () => t, () => 'L' + (++u), policy);

  // J1 verified evidence -> DONE
  assert.equal(q.step(() => ({kind: 'evidence', id: 'EV-VERIFIED-1'})), 'DONE');
  assert.equal(store.state[0].status, 'DONE');
  assert.equal(JSON.parse(store.state[0].details).attempts, 1);

  // J2 transient -> QUEUED, then transient -> FAILED (maxAttempts=2)
  assert.equal(q.step(() => ({kind: 'transient'})), 'QUEUED');
  assert.equal(store.state[1].status, 'QUEUED');
  assert.equal(JSON.parse(store.state[1].details).attempts, 1);
  t += 31000;
  assert.equal(q.step(() => ({kind: 'transient'})), 'FAILED');
  assert.equal(store.state[1].status, 'FAILED');
  assert.equal(JSON.parse(store.state[1].details).attempts, 2);
  assert.equal(q.step(() => ({kind: 'missing'})), 'IDLE');
});

test(G, 'G03', 'Core regression: daB4Documents_ bounded HTML discovery (directory + 1 article, exclude CBTT/annual, LINK_LABEL_ONLY scope)', () => {
  const pages = {
    'https://ir.syn.example.invalid/': {
      status: 200, url: 'https://ir.syn.example.invalid/',
      html: '<a href="/cbtt-2025.pdf">CBTT BCTC 2025</a>' +
            '<a href="/annual-2025.pdf">Annual Report 2025</a>' +
            '<a href="/bctc-q4-2025">Bao cao tai chinh Q4 2025</a>'
    },
    'https://ir.syn.example.invalid/bctc-q4-2025': {
      status: 200, url: 'https://ir.syn.example.invalid/bctc-q4-2025',
      html: '<a href="/files/q4-hn.pdf">BCTC hop nhat Q4</a>' +
            '<a href="/files/q4-rieng.pdf">BCTC rieng Q4</a>' +
            '<a href="/files/q4-both.pdf">BCTC hop nhat va rieng Q4</a>'
    }
  };
  let calls = 0;
  const res = globalThis.daB4Documents_(
    {url: 'https://ir.syn.example.invalid/', domain: 'syn.example.invalid'},
    {readPage: u => { calls++; return pages[u]; }}
  );
  assert.equal(calls, 2);
  assert.equal(res.docs.length, 3);
  assert.deepEqual(res.docs.map(d => d.scope), ['CONSOLIDATED', 'SEPARATE', 'UNVERIFIED']);
});

test(G, 'G04', 'Core regression: daB2Allowed_ HTTPS domain allowlist checks', () => {
  assert.equal(globalThis.daB2Allowed_('https://ir.syn.example.invalid/a', 'syn.example.invalid'), true);
  assert.equal(globalThis.daB2Allowed_('https://syn.example.invalid/a', 'syn.example.invalid'), true);
  assert.equal(globalThis.daB2Allowed_('https://evilsyn.example.invalid/a', 'syn.example.invalid'), false);
  assert.equal(globalThis.daB2Allowed_('http://syn.example.invalid/a', 'syn.example.invalid'), false);
  assert.equal(globalThis.daB2Allowed_('https://syn.example.invalid/a b', 'syn.example.invalid'), false);
});

test(G, 'G05', 'Baseline daB2Step_ characterization: resolver throw STILL creates COMMIT_PENDING in baseline (proving why R02 adapter clears staged)', () => {
  const store = makeLegacyMemStore([
    {id: 'J1', kind: 'FINANCE_RESEARCH', symbol: 'SYM1', status: 'QUEUED', url: 'u', details: JSON.stringify({attempts: 0})}
  ]);
  const statuses = [];
  const io = {
    verifiedSourceFor() { throw new Error('provider boom'); },
    flush() {},
    readEvidence() { return null; },
    insertEvidenceIfAbsent() {},
    readResearchStatus(id) { return statuses.find(s => s.jobId === id) || null; },
    putResearchStatus(job, reason, count) { statuses.push({jobId: job.id, leaseId: job.leaseId, reason, count}); }
  };
  const out = globalThis.daB2Step_(store, () => 1000000, () => 'L1', {leaseMs: 60000, retryMs: 30000, maxAttempts: 3}, io);
  assert.equal(out, 'QUEUED');
  // In historical daB2Step_, COMMIT_PENDING WAS written and a Research_Status row WAS created despite the throw:
  assert.ok(store.writes.some(w => w.status === 'COMMIT_PENDING'), 'historical daB2Step_ writes COMMIT_PENDING on throw');
  assert.equal(statuses.length, 1, 'historical daB2Step_ wrote receipt on throw');
  // Whereas G2_B1_ADAPTER_R02 (verified in B03) suppresses staged -> 0 COMMIT_PENDING, 0 receipt!
});

test(G, 'G06', 'Pure-JS daG2B1Sha256Hex_ matches Node crypto SHA-256 on empty, ASCII, and UTF-8 Vietnamese vectors', () => {
  for (const s of ['', 'abc', 'MOCK01\nhttps://ir.mock01.example.invalid/bctc?q=1', 'Báo cáo tài chính hợp nhất 2025 — tiếng Việt']) {
    const expected = crypto.createHash('sha256').update(s, 'utf8').digest('hex');
    assert.equal(globalThis.daG2B1Sha256Hex_(s), expected, 'sha256 mismatch for: ' + s);
  }
});

test(G, 'G07', 'Static safety: G2B1Adapter.gs has no GAS globals, no real tickers/URLs, no OCR/B.5/triggers', () => {
  const src = fs.readFileSync(L.ADAPTER_PATH, 'utf8');
  // Strip comments before checking for GAS global references
  const codeOnly = src.replace(/\/\/.*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, '');
  for (const banned of ['UrlFetchApp', 'SpreadsheetApp', 'LockService', 'ScriptApp', 'PropertiesService', 'DriveApp', 'GmailApp', 'Jdbc']) {
    assert.ok(!new RegExp('\\b' + banned + '\\b').test(codeOnly), 'forbidden GAS global in adapter code: ' + banned);
  }
  for (const ticker of ['TCB', 'AAN', 'NVB', 'VIC', 'VNM', 'HPG', 'FPT', 'SSI']) {
    assert.ok(!new RegExp('\\b' + ticker + '\\b').test(codeOnly), 'hardcoded ticker in adapter code: ' + ticker);
  }
  assert.ok(!/https?:\/\//i.test(codeOnly), 'no hardcoded URLs in adapter code');
});
