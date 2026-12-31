'use strict';
const {test} = require('./harness');
const {assert, F, IR, jobId, canon} = require('./util');
const {mockRow} = F;

const G = 'E';

test(G, 'E01', 'Receipt full 6-column equality and canonical JSON envelope verified', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01')]}); env.serveIr('MOCK01');
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW');
  const rc = env.receipts();
  assert.equal(rc.length, 1);
  assert.equal(rc[0].day, '2026-01-02');
  assert.equal(rc[0].symbol, 'MOCK01');
  assert.equal(rc[0].status, 'NEEDS_REVIEW');
  assert.equal(rc[0].http_attempts, 1);
  assert.equal(rc[0].source_url, IR('MOCK01'));
  const parsed = JSON.parse(rc[0].details);
  assert.equal(rc[0].details, canon(parsed), 'canonical key-sorted JSON');
  assert.equal(parsed.type, 'B1_DISCOVERY_COMMIT');
  assert.equal(parsed.version, 1);
  assert.equal(parsed.jobId, jobId('MOCK01'));
  assert.equal(parsed.leaseId, 'LEASE-0001');
  assert.equal(parsed.reason, 'LINK_FOUND_DOCUMENT_UNVERIFIED');
  assert.equal(parsed.count, 2);
  assert.equal(parsed.observations.length, 2);
});

test(G, 'E02', 'Two leases for same job: older lease receipt is unrelated, new lease writes its own distinct receipt', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01')]});
  // Attempt 1: 503 transient -> QUEUED with receipt for LEASE-0001
  env.http.set(IR('MOCK01'), {status: 503, html: ''});
  const r1 = env.step();
  assert.equal(r1.status, 'QUEUED');
  assert.equal(env.receipts().length, 1);
  assert.equal(JSON.parse(env.receipts()[0].details).leaseId, 'LEASE-0001');

  // Attempt 2: 200 OK -> NEEDS_REVIEW with receipt for LEASE-0002
  env.advance(env.policy.retryMs + 1);
  env.serveIr('MOCK01');
  const r2 = env.step();
  assert.equal(r2.status, 'NEEDS_REVIEW');
  const rc = env.receipts();
  assert.equal(rc.length, 2);
  assert.equal(JSON.parse(rc[0].details).leaseId, 'LEASE-0001');
  assert.equal(JSON.parse(rc[1].details).leaseId, 'LEASE-0002');
  assert.equal(rc[0].status, 'QUEUED');
  assert.equal(rc[1].status, 'NEEDS_REVIEW');
});

test(G, 'E03', 'Unrelated legacy receipts in Research_Status are ignored and preserved untouched', () => {
  const legacyRows = [
    ['2025-11-01', 'MOCK01', 'DONE', 1, 'https://old.example.invalid/', 'plain text legacy note'],
    ['2025-11-02', 'MOCK01', 'NEEDS_REVIEW', 2, 'https://old.example.invalid/', '{"legacyKey":"old","jobId":"' + jobId('MOCK01') + '"}']
  ];
  const env = F.makeEnv({rows: [mockRow('MOCK01')], statusRows: legacyRows}); env.serveIr('MOCK01');
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW');
  const rc = env.receipts();
  assert.equal(rc.length, 3);
  assert.equal(rc[0].details, legacyRows[0][5]);
  assert.equal(rc[1].details, legacyRows[1][5]);
  assert.equal(JSON.parse(rc[2].details).type, 'B1_DISCOVERY_COMMIT');
});

test(G, 'E04', 'Duplicate, conflicting, malformed, or unsupported-version new-type receipt envelopes fail closed during recovery', () => {
  const makePendingAfterReceipt = () => {
    const env = F.makeEnv({rows: [mockRow('MOCK01')]}); env.serveIr('MOCK01');
    // Fault on final Market_Scan write (#3) so evidence + receipt are written, row stays COMMIT_PENDING
    env.book.addFault({sheet: 'Market_Scan', op: 'setValues', nth: 3, mode: 'THROW_BEFORE'});
    const r = env.step();
    env.book.clearFaults();
    assert.equal(r.code, 'WRITE_UNCERTAIN');
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.receipts().length, 1);
    return env;
  };

  // 1) Duplicate matching receipt
  let env = makePendingAfterReceipt();
  env.status.insertRowAt(3, env.status.cells[1].map(c => c.v));
  let r = env.step();
  assert.equal(r.code, 'RECOVERY_BLOCKED'); assert.match(r.reason, /RECEIPT_DUPLICATE/);
  assert.equal(env.scanStatus(2), 'COMMIT_PENDING');

  // 2) Conflicting receipt column (http_attempts altered)
  env = makePendingAfterReceipt();
  env.status.setRaw(2, 4, 99);
  r = env.step();
  assert.equal(r.code, 'RECOVERY_BLOCKED'); assert.match(r.reason, /RECEIPT_MISMATCH:http_attempts/);
  assert.equal(env.scanStatus(2), 'COMMIT_PENDING');

  // 3) Conflicting receipt column (day altered)
  env = makePendingAfterReceipt();
  env.status.setRaw(2, 1, '2026-01-99');
  r = env.step();
  assert.equal(r.code, 'RECOVERY_BLOCKED'); assert.match(r.reason, /RECEIPT_MISMATCH:day/);

  // 4) Malformed new-type JSON envelope (corrupted text mentioning B1_DISCOVERY_COMMIT)
  env = makePendingAfterReceipt();
  env.status.setRaw(2, 6, '{"type":"B1_DISCOVERY_COMMIT", broken');
  r = env.step();
  assert.equal(r.code, 'RECOVERY_BLOCKED'); assert.match(r.reason, /RECEIPT_MALFORMED/);

  // 5) Unsupported version
  env = makePendingAfterReceipt();
  const parsed = JSON.parse(env.status.rawCell(2, 6).v);
  parsed.version = 99;
  env.status.setRaw(2, 6, JSON.stringify(parsed));
  r = env.step();
  assert.equal(r.code, 'RECOVERY_BLOCKED'); assert.match(r.reason, /RECEIPT_VERSION_UNSUPPORTED/);
});

test(G, 'E05', 'Journal at 23:59 VN -> fault after receipt insertion -> replay next day (00:05 VN): 1 receipt, original day preserved, no clock drift', () => {
  // 2026-01-02 23:59:00 +07:00 == 2026-01-02 16:59:00 UTC
  const start = Date.UTC(2026, 0, 2, 16, 59, 0);
  const env = F.makeEnv({rows: [mockRow('MOCK01')], start}); env.serveIr('MOCK01');
  // Fault right after Research_Status setValues (THROW_AFTER simulates uncertain flush/crash after insert)
  env.book.addFault({sheet: 'Research_Status', op: 'setValues', nth: 1, mode: 'THROW_AFTER'});
  const r1 = env.step();
  env.book.clearFaults();
  assert.equal(r1.code, 'COMMIT_INTERRUPTED');
  assert.equal(r1.durable, true);
  assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
  assert.equal(env.receipts().length, 1);
  assert.equal(env.receipts()[0].day, '2026-01-02');
  const receiptBefore = JSON.stringify(env.status.cells[1]);

  // Advance 6 minutes -> 2026-01-03 00:05:00 +07:00 (next VN calendar day!)
  env.advance(6 * 60000);
  assert.equal(globalThis.daG2B1VnDay_(env.clock.t), '2026-01-03');
  const r2 = env.step();
  assert.equal(r2.code, 'RECOVERY_APPLIED');
  assert.equal(r2.status, 'NEEDS_REVIEW');
  assert.equal(env.scanStatus(2), 'NEEDS_REVIEW');
  assert.equal(env.details(2).commitLease, 'LEASE-0001');
  assert.equal(env.receipts().length, 1, 'still exactly one receipt');
  assert.equal(JSON.stringify(env.status.cells[1]), receiptBefore, 'receipt byte-identical, no clock drift');
  assert.equal(env.receipts()[0].day, '2026-01-02');
  assert.equal(env.http.calls.length, 1, 'no additional HTTP during recovery');
});

test(G, 'E06', 'Journal at 23:59 VN -> fault BEFORE receipt insertion -> replay next day still uses journaled day 2026-01-02', () => {
  const start = Date.UTC(2026, 0, 2, 16, 59, 0);
  const env = F.makeEnv({rows: [mockRow('MOCK01')], start}); env.serveIr('MOCK01');
  env.book.addFault({sheet: 'Research_Status', op: 'setValues', nth: 1, mode: 'THROW_BEFORE'});
  const r1 = env.step();
  env.book.clearFaults();
  assert.equal(r1.code, 'COMMIT_INTERRUPTED');
  assert.equal(env.receipts().length, 0);

  env.advance(10 * 60000); // 2026-01-03 00:09 VN
  const r2 = env.step();
  assert.equal(r2.code, 'RECOVERY_APPLIED');
  assert.equal(env.receipts().length, 1);
  assert.equal(env.receipts()[0].day, '2026-01-02', 'day comes from durable intent, never clock');
});

test(G, 'E07', 'HTTP attempt counts: 0 for NOT_FOUND, 1 for 1-page, 2 for 2-page directory->article; unavailable counter blocks journal', () => {
  // 2-page discovery: directory -> article -> PDF
  const env = F.makeEnv({rows: [mockRow('MOCK01')]});
  const dirUrl = IR('MOCK01');
  const artUrl = IR('MOCK01') + 'bao-cao-tai-chinh-2025';
  env.http.set(dirUrl, {status: 200, html: '<a href="/bao-cao-tai-chinh-2025">Bao cao tai chinh 2025</a>'});
  env.http.set(artUrl, {status: 200, html: '<a href="/files/mock01-bctc-2025.pdf">BCTC hop nhat 2025</a>'});
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW');
  assert.equal(r.httpAttempts, 2);
  assert.equal(env.receipts()[0].http_attempts, 2);
  assert.equal(env.receipts()[0].source_url, dirUrl);

  // Unavailable/mismatched HTTP counter blocks journal pre-journal (no fabricated count)
  const env2 = F.makeEnv({rows: [mockRow('MOCK02')]}); env2.serveIr('MOCK02');
  env2.http.getAttemptCount = () => null;
  const r2 = env2.step();
  assert.equal(r2.mode, 'PRE_JOURNAL_REFUSAL');
  assert.equal(r2.reason, 'HTTP_ATTEMPTS_UNAVAILABLE');
  assert.equal(env2.scanStatus(2), 'QUEUED');
  assert.equal(env2.receipts().length, 0);
  assert.equal(env2.evidenceRows().length, 0);
});

test(G, 'E08', 'Authoritative NOT_FOUND uses explicit blank source_url (never market_scan URL) and http_attempts=0', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01', {url: 'https://market.example.invalid/should-not-leak'})]});
  env.provider.resolveFn = () => env.provider.notFound();
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW');
  assert.equal(env.receipts()[0].source_url, '');
  assert.equal(env.receipts()[0].http_attempts, 0);
  assert.equal(JSON.parse(env.receipts()[0].details).provenance, null);
});

test(G, 'E09', 'DEFECT-03 regression: safe provenance.ref preserved across crash+replay and 0-link discovery; unsafe/oversized ref rejected; no raw provider secrets leaked', () => {
  // 1) Crash after journal -> replay keeps exact provenance.ref without calling provider again
  const ref = 'SAFE_REF_REPLAY_456';
  const env = F.makeEnv({rows: [mockRow('MOCK01')]}); env.serveIr('MOCK01');
  env.provider.resolveFn = s => Object.assign(
    env.provider.found(s, {provenance: {registryVersion: env.provider.registryVersion, ref, apiSecret: 'MUST_NOT_LEAK'}}),
    {rawCredential: 'TOP_SECRET_TOKEN'}
  );
  env.book.addFault({sheet: 'Finance_Evidence', op: 'setValues', nth: 1, mode: 'THROW_BEFORE'});
  const r1 = env.step();
  env.book.clearFaults();
  assert.equal(r1.code, 'COMMIT_INTERRUPTED');
  assert.ok(!env.scan.rawCell(2, 9).v.includes('MUST_NOT_LEAK'));
  assert.ok(!env.scan.rawCell(2, 9).v.includes('TOP_SECRET_TOKEN'));
  assert.ok(env.scan.rawCell(2, 9).v.includes(ref), 'durable journal retains provenance.ref');

  env.provider.resolveFn = () => { throw new Error('must not call provider on replay'); };
  const r2 = env.step();
  assert.equal(r2.code, 'RECOVERY_APPLIED');
  const rcDetails = env.receipts()[0].details;
  assert.ok(rcDetails.includes(ref));
  assert.ok(!rcDetails.includes('MUST_NOT_LEAK') && !rcDetails.includes('TOP_SECRET_TOKEN'));
  const parsed = JSON.parse(rcDetails);
  assert.deepEqual(parsed.provenance, {registry: 'REG-FIXTURE-1', ref});
  assert.ok(parsed.observations.every(o => o.provenanceRef === ref));

  // 2) FOUND with 0 eligible links still preserves provenance.ref in receipt
  const env0 = F.makeEnv({rows: [mockRow('MOCK02')]});
  env0.http.set(IR('MOCK02'), {status: 200, html: '<a href="/about">About</a>'});
  env0.provider.resolveFn = s => env0.provider.found(s, {provenance: {registryVersion: env0.provider.registryVersion, ref: 'REF_ZERO_LINKS'}});
  assert.equal(env0.step().status, 'NEEDS_REVIEW');
  assert.deepEqual(JSON.parse(env0.receipts()[0].details).provenance, {registry: 'REG-FIXTURE-1', ref: 'REF_ZERO_LINKS'});

  // 3) Oversized / control-char / formula-like provenance.ref rejected as PROVENANCE_INVALID
  for (const badRef of ['A'.repeat(161), 'bad\nref', '=HYPERLINK("x")', '+123']) {
    const eb = F.makeEnv({rows: [mockRow('MOCK03')]}); eb.serveIr('MOCK03');
    eb.provider.resolveFn = s => eb.provider.found(s, {provenance: {registryVersion: eb.provider.registryVersion, ref: badRef}});
    const rb = eb.step();
    assert.equal(rb.status, 'QUEUED'); assert.equal(rb.mode, 'DIRECT'); assert.equal(rb.reason, 'PROVENANCE_INVALID');
    assert.equal(eb.receipts().length, 0);
  }
});
