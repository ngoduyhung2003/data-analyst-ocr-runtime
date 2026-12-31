'use strict';
const {test} = require('./harness');
const {assert, F, IR, DOC_HN, jobId, drain} = require('./util');
const {mockRow} = F;

const G = 'B';
const one = (rows, setup) => { const env = F.makeEnv({rows}); env.serveIr('MOCK01'); if (setup) setup(env); return env; };

test(G, 'B01', 'FOUND -> bounded discovery -> PENDING evidence -> receipt -> NEEDS_REVIEW; no VERIFIED, no financial fields', () => {
  const env = one([mockRow('MOCK01')]);
  const r = env.step();
  assert.equal(r.code, 'FINISHED'); assert.equal(r.status, 'NEEDS_REVIEW'); assert.equal(r.mode, 'JOURNALED_APPLIED'); assert.equal(r.returnedByCore, 'NEEDS_REVIEW');
  assert.equal(env.scanStatus(2), 'NEEDS_REVIEW');
  const d = env.details(2);
  assert.equal(d.discoveryReason, 'LINK_FOUND_DOCUMENT_UNVERIFIED'); assert.equal(d.commitLease, 'LEASE-0001'); assert.ok(!('commit' in d));
  assert.equal(d.leaseId, null); assert.equal(d.attempts, 1);
  const ev = env.evidenceObjects();
  assert.equal(ev.length, 2);
  for (const e of ev) {
    assert.equal(e.verification_status, 'PENDING'); assert.equal(e.symbol, 'MOCK01'); assert.match(e.evidence_id, /^DISC1:[0-9a-f]{64}$/);
    for (const k of ['period_start', 'period_end', 'published_at', 'earnings_vnd', 'weighted_shares', 'share_basis', 'document_id', 'eps_calculated', 'eps_reported', 'parent_profit_vnd']) {
      assert.equal(e[k], '', k + ' must stay blank');
    }
    assert.equal(JSON.parse(e.notes).scopeBasis, 'LINK_LABEL_ONLY');
  }
  assert.deepEqual(ev.map(e => e.scope).sort(), ['CONSOLIDATED', 'SEPARATE']);
  assert.equal(env.receipts().length, 1);
  assert.ok(!env.scanStatus(2).includes('DONE'));
});

test(G, 'B02', 'Authoritative NOT_FOUND -> existing missing path (NEEDS_REVIEW/NO_DOCUMENT) with deterministic receipt, 0 http, no invented document', () => {
  const env = one([mockRow('MOCK01')], e => { e.provider.resolveFn = () => e.provider.notFound(); });
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW'); assert.equal(r.mode, 'JOURNALED_APPLIED');
  const d = env.details(2);
  assert.equal(d.reason, 'NO_DOCUMENT'); assert.equal(d.discoveryReason, 'NO_VERIFIED_IR_SOURCE');
  assert.equal(env.evidenceRows().length, 0); assert.equal(env.http.calls.length, 0);
  const rc = env.receipts();
  assert.equal(rc.length, 1); assert.equal(rc[0].source_url, ''); assert.equal(rc[0].http_attempts, 0);
  const env2 = JSON.parse(rc[0].details); assert.equal(env2.count, 0); assert.deepEqual(env2.observations, []);
});

test(G, 'B03', 'Provider throws after claim: one attempt consumed, QUEUED w/ retry, no journal/evidence/receipt, no COMMIT_PENDING ever written', () => {
  const env = one([mockRow('MOCK01')], e => { e.provider.resolveFn = () => { throw new Error('boom'); }; });
  const r = env.step();
  assert.equal(r.code, 'FINISHED'); assert.equal(r.status, 'QUEUED'); assert.equal(r.mode, 'DIRECT'); assert.equal(r.reason, 'PROVIDER_THROW');
  const d = env.details(2);
  assert.equal(env.scanStatus(2), 'QUEUED'); assert.equal(d.attempts, 1); assert.equal(d.reason, 'TRANSIENT_FAILURE');
  assert.equal(d.retryAt, env.clock.t + env.policy.retryMs); assert.ok(!('commit' in d) && !('commitLease' in d));
  assert.equal(env.book.appliedWrites('Market_Scan').length, 2);
  assert.ok(env.book.log.every(w => !JSON.stringify(w.values).includes('COMMIT_PENDING')));
  assert.equal(env.book.appliedWrites('Finance_Evidence').length, 0); assert.equal(env.book.appliedWrites('Research_Status').length, 0);
  assert.equal(env.step().code, 'IDLE', 'retryAt in the future');
  env.provider.resolveFn = s => env.provider.found(s); env.advance(env.policy.retryMs + 1);
  assert.equal(env.step().status, 'NEEDS_REVIEW'); assert.equal(env.details(2).attempts, 2);
});

const UNAVAILABLE = [
  ['UNAVAILABLE type', e => ({type: 'UNAVAILABLE'}), 'PROVIDER_UNAVAILABLE'],
  ['undefined outcome', e => undefined, 'OUTCOME_INVALID'],
  ['string outcome', e => 'FOUND', 'OUTCOME_INVALID'],
  ['unknown type', e => ({type: 'WEIRD'}), 'OUTCOME_TYPE_UNKNOWN'],
  ['wrong issuer', e => e.provider.found('MOCK01', {symbol: 'OTHER'}), 'ISSUER_MISMATCH'],
  ['domain mismatch', e => e.provider.found('MOCK01', {url: 'https://evil.example.org/'}), 'DOMAIN_NOT_ALLOWED'],
  ['non-https url', e => e.provider.found('MOCK01', {url: 'http://ir.mock01.example.invalid/'}), 'DOMAIN_NOT_ALLOWED'],
  ['url with whitespace', e => e.provider.found('MOCK01', {url: 'https://ir.mock01.example.invalid/a b'}), 'DOMAIN_NOT_ALLOWED'],
  ['host not canonical (uppercase)', e => e.provider.found('MOCK01', {url: 'https://IR.MOCK01.example.invalid/'}), 'URL_NOT_CANONICAL'],
  ['source not VERIFIED', e => e.provider.found('MOCK01', {status: 'PENDING'}), 'SOURCE_NOT_VERIFIED'],
  ['provenance missing', e => e.provider.found('MOCK01', {provenance: undefined}), 'PROVENANCE_INVALID'],
  ['provenance wrong registry', e => e.provider.found('MOCK01', {provenance: {registryVersion: 'OLD', ref: 'r'}}), 'PROVENANCE_INVALID'],
  ['NOT_FOUND not authoritative', e => e.provider.notFound({authoritative: false}), 'NOT_FOUND_NOT_AUTHORITATIVE'],
  ['NOT_FOUND registry mismatch', e => e.provider.notFound({registryVersion: 'OTHER'}), 'NOT_FOUND_NOT_AUTHORITATIVE'],
  ['NOT_FOUND policy blank', e => e.provider.notFound({policy: ''}), 'NOT_FOUND_NOT_AUTHORITATIVE']
];
for (const [name, make, reason] of UNAVAILABLE) {
  test(G, 'B04:' + name, 'Invalid/UNAVAILABLE provider outcome (' + reason + ') is not converted to missing: attempt consumed, no journal', () => {
    const env = one([mockRow('MOCK01')]);
    env.provider.resolveFn = () => make(env);
    const r = env.step();
    assert.equal(r.status, 'QUEUED'); assert.equal(r.mode, 'DIRECT'); assert.equal(r.reason, reason);
    assert.equal(env.scanStatus(2), 'QUEUED'); assert.equal(env.details(2).attempts, 1); assert.equal(env.details(2).reason, 'TRANSIENT_FAILURE');
    assert.equal(env.evidenceRows().length, 0); assert.equal(env.receipts().length, 0); assert.equal(env.http.calls.length, 0);
    assert.equal(env.book.appliedWrites('Market_Scan').length, 2);
  });
}

test(G, 'B05', 'UNAVAILABLE until maxAttempts: QUEUED then FAILED, afterwards IDLE with 0 HTTP', () => {
  const env = one([mockRow('MOCK01')], e => { e.policy.maxAttempts = 2; e.provider.resolveFn = () => ({type: 'UNAVAILABLE'}); });
  assert.equal(env.step().status, 'QUEUED');
  env.advance(env.policy.retryMs + 1);
  const r = env.step();
  assert.equal(r.status, 'FAILED'); assert.equal(env.scanStatus(2), 'FAILED');
  assert.equal(env.details(2).attempts, 2); assert.equal(env.details(2).retryAt, 0);
  assert.equal(env.step().code, 'IDLE'); assert.equal(env.http.calls.length, 0);
  assert.equal(env.evidenceRows().length + env.receipts().length, 0);
});

test(G, 'B06', 'Provider throws after lease expiry: STALE, no stale write', () => {
  const env = one([mockRow('MOCK01')], e => { e.provider.resolveFn = () => { e.advance(e.policy.leaseMs + 1); throw new Error('late'); }; });
  const r = env.step();
  assert.equal(r.code, 'STALE'); assert.equal(env.scanStatus(2), 'PROCESSING'); assert.equal(env.book.appliedWrites('Market_Scan').length, 1);
});

test(G, 'B07a', 'Discovery 503 keeps baseline semantics: journaled transient (QUEUED), receipt status QUEUED, http_attempts=1', () => {
  const env = one([mockRow('MOCK01')], e => { e.http.set(IR('MOCK01'), {status: 503, html: ''}); });
  const r = env.step();
  assert.equal(r.status, 'QUEUED'); assert.equal(r.mode, 'JOURNALED_APPLIED');
  const rc = env.receipts()[0];
  assert.equal(rc.status, 'QUEUED'); assert.equal(rc.http_attempts, 1); assert.equal(rc.source_url, IR('MOCK01'));
  assert.equal(JSON.parse(rc.details).reason, 'IR_RESPONSE_REQUIRES_REVIEW'); assert.equal(JSON.parse(rc.details).count, 0);
  assert.equal(env.details(2).attempts, 1); assert.equal(env.details(2).retryAt, env.clock.t + env.policy.retryMs);
  assert.equal(env.evidenceRows().length, 0);
});

test(G, 'B07b', 'Discovery 404 (non-transient) -> NEEDS_REVIEW with receipt', () => {
  const env = one([mockRow('MOCK01')], e => { e.http.set(IR('MOCK01'), {status: 404, html: ''}); });
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW'); assert.equal(env.receipts()[0].status, 'NEEDS_REVIEW'); assert.equal(env.receipts()[0].http_attempts, 1);
});

test(G, 'B08', 'readPage throws: journaled transient (baseline semantics), http_attempts counts the attempted call', () => {
  const env = one([mockRow('MOCK01')], e => { e.http.set(IR('MOCK01'), new Error('net down')); });
  const r = env.step();
  assert.equal(r.status, 'QUEUED'); assert.equal(r.mode, 'JOURNALED_APPLIED');
  const rc = env.receipts()[0]; assert.equal(rc.http_attempts, 1); assert.equal(JSON.parse(rc.details).reason, 'IR_FETCH_FAILED');
});

test(G, 'B09', 'FOUND but no eligible link -> NEEDS_REVIEW/NO_DOCUMENT, receipt count 0 with IR source_url', () => {
  const env = one([mockRow('MOCK01')], e => { e.http.set(IR('MOCK01'), {status: 200, html: '<a href="/about">About us</a>'}); });
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW'); assert.equal(env.details(2).reason, 'NO_DOCUMENT'); assert.equal(env.details(2).discoveryReason, 'NO_ELIGIBLE_DOCUMENT_LINK');
  const rc = env.receipts()[0]; assert.equal(rc.source_url, IR('MOCK01')); assert.equal(JSON.parse(rc.details).count, 0);
  assert.equal(env.evidenceRows().length, 0);
});

test(G, 'B10', 'No VERIFIED/DONE ever produced; no issuer dependence (arbitrary synthetic symbols)', () => {
  for (const sym of ['ZZA01', 'QQB22', 'K7', 'X-1']) {
    const env = F.makeEnv({rows: [mockRow(sym)]}); env.serveIr(sym);
    const r = env.step();
    assert.equal(r.status, 'NEEDS_REVIEW', sym);
    assert.ok(env.evidenceObjects().every(e => e.verification_status === 'PENDING' && e.symbol === sym));
    assert.notEqual(env.scanStatus(2), 'DONE');
  }
  const src = require('node:fs').readFileSync(require('./loader').ADAPTER_PATH, 'utf8');
  assert.ok(!/MOCK|ZZA01|QQB22/.test(src), 'adapter source contains no fixture issuer');
});

test(G, 'B11', 'HTTP and provider resolve run outside the lock; no nested lock; every write under lock', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01'), mockRow('MOCK02')]}); env.serveIr('MOCK01'); env.serveIr('MOCK02');
  drain(env);
  assert.ok(env.http.calls.length >= 2);
  assert.equal(env.http.lockViolations, 0); assert.equal(env.provider.lockViolations, 0);
  assert.equal(env.lock.nested, 0); assert.equal(env.lock.held, false); assert.equal(env.lock.acquires, env.lock.releases);
  assert.ok(env.book.log.length > 0 && env.book.log.every(w => w.lockHeld === true), 'all sheet writes under lock');
});
