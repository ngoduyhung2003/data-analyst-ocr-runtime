'use strict';
const {test} = require('./harness');
const {assert, F, IR, jobId, noEffects, rowIndex, drain, pendingEnv} = require('./util');
const {mockRow} = F;

const G = 'A';

// ---- A01-A04 binding fail-closed ----
test(G, 'A01', 'Market_Scan header mismatch (swapped columns) fails closed: 0 writes, 0 http, 0 provider calls', () => {
  const h = F.SCAN_HEADER.slice(); [h[4], h[5]] = [h[5], h[4]];
  const env = F.makeEnv({scanHeader: h, rows: [mockRow('MOCK01')]});
  const before = env.snapshotAll();
  const r = env.step();
  assert.equal(r.code, 'BINDING_REFUSED'); assert.match(r.reason, /SCAN_HEADER/);
  noEffects(env, before); assert.equal(env.provider.resolveCalls.length, 0); assert.equal(env.provider.readinessCalls, 0);
});

test(G, 'A02', 'Market_Scan with extra/missing column fails closed', () => {
  for (const hdr of [F.SCAN_HEADER.concat(['extra']), F.SCAN_HEADER.slice(0, 8)]) {
    const env = F.makeEnv({scanHeader: hdr, rows: []});
    const before = env.snapshotAll();
    const r = env.step();
    assert.equal(r.code, 'BINDING_REFUSED'); assert.match(r.reason, /SCAN_COLUMN_COUNT/);
    noEffects(env, before);
  }
});

test(G, 'A03', 'Finance_Evidence duplicate/missing required header and Research_Status missing column fail closed', () => {
  const cases = [
    [{evidenceHeader: F.EVIDENCE_HEADER.map(h => (h === 'document_id' ? 'evidence_id' : h))}, /EVIDENCE_HEADER_evidence_id_DUPLICATE/],
    [{evidenceHeader: F.EVIDENCE_HEADER.map(h => (h === 'report_url' ? 'reportUrl' : h))}, /EVIDENCE_HEADER_report_url_MISSING/],
    [{statusHeader: F.STATUS_HEADER.map(h => (h === 'details' ? 'detail' : h))}, /STATUS_HEADER_details_MISSING/],
    [{statusHeader: F.STATUS_HEADER.concat(['day'])}, /STATUS_HEADER_day_DUPLICATE/]
  ];
  for (const [opts, re] of cases) {
    const env = F.makeEnv(Object.assign({rows: [mockRow('MOCK01')]}, opts));
    const before = env.snapshotAll();
    const r = env.step();
    assert.equal(r.code, 'BINDING_REFUSED'); assert.match(r.reason, re);
    noEffects(env, before);
  }
});

test(G, 'A04', 'Unexpected sheet binding (wrong names, same sheet twice) fails closed', () => {
  let env = F.makeEnv({rows: [mockRow('MOCK01')]});
  let before = env.snapshotAll();
  let r = env.step({evidence: env.status});
  assert.equal(r.code, 'BINDING_REFUSED'); assert.match(r.reason, /SHEET_REUSED/);
  r = env.step({scan: env.evidence, evidence: env.scan});
  assert.equal(r.code, 'BINDING_REFUSED'); assert.match(r.reason, /SCAN_SHEET_NAME/);
  env.scan.name = 'Market_Scan_COPY';
  r = env.step();
  assert.equal(r.code, 'BINDING_REFUSED'); assert.match(r.reason, /SCAN_SHEET_NAME/);
  env.scan.name = 'Market_Scan';
  noEffects(env, before);
});

test(G, 'A05', 'Missing/invalid policy or deps fails closed before any sheet read', () => {
  const bad = [
    [null, 'POLICY_MISSING'], [{maxAttempts: 0}, 'POLICY_maxAttempts'], [{leaseMs: 1000, runtimeBudgetMs: 1000}, 'POLICY_LEASE_NOT_GREATER_THAN_RUNTIME_BUDGET'],
    [{mode: 'PRODUCTION'}, 'POLICY_PRODUCTION_REQUIRES_TEST_ROW_RULE'], [{lockParticipation: null}, 'LOCK_PARTICIPATION_NOT_ATTESTED'],
    [{lockParticipation: {attested: false, source: 'x', writers: ['a']}}, 'LOCK_PARTICIPATION_NOT_ATTESTED'],
    [{maxHttpCalls: 3}, 'POLICY_maxHttpCalls'], [{mode: 'X'}, 'POLICY_mode'], [{maxExhaustedWrites: undefined}, 'POLICY_maxExhaustedWrites'],
    [{maxJournalChars: 999999}, 'POLICY_maxJournalChars'], [{legacyIdPatterns: ['(']}, 'POLICY_legacyIdPatterns']
  ];
  for (const [over, code] of bad) {
    const env = F.makeEnv({rows: [mockRow('MOCK01')]});
    if (over === null) env.policy = null; else Object.assign(env.policy, over);
    const before = env.snapshotAll();
    const r = env.step();
    assert.equal(r.code, 'CONFIG_REFUSED', code); assert.match(r.reason, new RegExp(code));
    noEffects(env, before); assert.equal(env.book.reads, 0, 'no sheet read before config accepted');
  }
  const env = F.makeEnv({rows: [mockRow('MOCK01')]});
  const r = env.step({http: undefined});
  assert.equal(r.code, 'CONFIG_REFUSED'); assert.match(r.reason, /DEPS_INVALID/);
  assert.equal(env.book.reads, 0);
});

test(G, 'A06', 'Provider missing/empty/unready: 0 claim, 0 writes, 0 HTTP, no exhausted-row maintenance drain', () => {
  const exhausted = mockRow('EXH01', {details: {attempts: 3}});
  const variants = {
    PROVIDER_MISSING: env => ({provider: undefined}),
    PROVIDER_READINESS_THROW: env => { env.provider.readinessValue = () => { throw new Error('x'); }; return {}; },
    PROVIDER_NOT_READY: env => { env.provider.readinessValue = () => ({ready: false}); return {}; },
    REGISTRY_VERSION_MISSING: env => { env.provider.readinessValue = () => ({ready: true, version: '', coverage: {type: 'AUTHORITATIVE_LOOKUP', policy: 'p'}}); return {}; },
    COVERAGE_UNDEFINED: env => { env.provider.readinessValue = () => ({ready: true, version: 'v'}); return {}; },
    REGISTRY_EMPTY: env => { env.provider.readinessValue = () => ({ready: true, version: 'v', coverage: {type: 'SYMBOL_SET', symbols: []}}); return {}; },
    COVERAGE_POLICY_MISSING: env => { env.provider.readinessValue = () => ({ready: true, version: 'v', coverage: {type: 'AUTHORITATIVE_LOOKUP'}}); return {}; }
  };
  for (const [reason, mut] of Object.entries(variants)) {
    const env = F.makeEnv({rows: [mockRow('MOCK01'), exhausted]});
    const over = mut(env);
    const before = env.snapshotAll();
    const r = env.step(over);
    assert.equal(r.code, 'PROVIDER_NOT_READY', reason); assert.equal(r.reason, reason);
    noEffects(env, before, reason); assert.equal(env.provider.resolveCalls.length, 0);
    assert.equal(env.lock.nested, 0);
  }
});

test(G, 'A07', 'Recovery of durable intent first, while provider is unavailable: no discovery, no new claim', () => {
  const {env, first} = pendingEnv({}, {sheet: 'Market_Scan', op: 'setValues', nth: 2, mode: 'THROW_AFTER'});
  assert.equal(first.code, 'WRITE_UNCERTAIN');
  assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
  const httpBefore = env.http.calls.length, resolveBefore = env.provider.resolveCalls.length;
  env.provider.readinessValue = () => ({ready: false});
  env.provider.resolveFn = () => { throw new Error('must not be called'); };
  env.advance(env.policy.leaseMs + 1);
  const r = env.step();
  assert.equal(r.code, 'RECOVERY_APPLIED'); assert.equal(r.status, 'NEEDS_REVIEW');
  assert.equal(env.scanStatus(2), 'NEEDS_REVIEW');
  assert.equal(env.http.calls.length, httpBefore, 'recovery performs no HTTP');
  assert.equal(env.provider.resolveCalls.length, resolveBefore);
  assert.equal(env.scanStatus(3), 'QUEUED', 'no new claim');
  assert.equal(env.evidenceRows().length, 2); assert.equal(env.receipts().length, 1);
  const r2 = env.step();
  assert.equal(r2.code, 'PROVIDER_NOT_READY'); assert.equal(env.scanStatus(3), 'QUEUED');
});

test(G, 'A08', 'Valid producer-shaped row is claimed exactly once', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01')]}); env.serveIr('MOCK01');
  const r = env.step();
  assert.equal(r.code, 'FINISHED'); assert.equal(r.status, 'NEEDS_REVIEW'); assert.equal(r.jobId, jobId('MOCK01'));
  const scanWrites = env.book.appliedWrites('Market_Scan').length;
  assert.equal(scanWrites, 3, 'claim + journal + final');
  const r2 = env.step();
  assert.equal(r2.code, 'IDLE'); assert.equal(env.book.appliedWrites('Market_Scan').length, 3);
  assert.deepEqual(env.provider.resolveCalls, ['MOCK01']);
});

test(G, 'A09', 'Non-finance rows are left unchanged', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01', {kind: 'OHLC'}), mockRow('MOCK02', {kind: 'MARKET_SNAPSHOT'}), mockRow('MOCK03', {kind: 'FINANCE_RESEARCH_NOTE'})]});
  const before = env.snapshotAll();
  const r = env.step();
  assert.equal(r.code, 'IDLE'); assert.equal(env.snapshotAll(), before);
  assert.equal(env.book.appliedWrites().length, 0); assert.equal(env.provider.resolveCalls.length, 0);
});

const MALFORMED = [
  ['details missing symbol key', {details: {symbol: undefined}}, 'DETAILS_SYMBOL_MISMATCH'],
  ['details symbol mismatch', {details: {symbol: 'OTHER'}}, 'DETAILS_SYMBOL_MISMATCH'],
  ['details missing board', {details: {board: undefined}}, 'DETAILS_BOARD_MISMATCH'],
  ['board != exchange', {exchange: 'OTHER_BOARD'}, 'DETAILS_BOARD_MISMATCH'],
  ['missing stage', {details: {stage: undefined}}, 'STAGE_INVALID'],
  ['wrong stage', {details: {stage: 'OTHER'}}, 'STAGE_INVALID'],
  ['verification VERIFIED', {details: {verification: 'VERIFIED'}}, 'VERIFICATION_INVALID'],
  ['missing verification', {details: {verification: undefined}}, 'VERIFICATION_INVALID'],
  ['missing asOf', {details: {asOf: undefined}}, 'ASOF_INVALID'],
  ['missing url', {details: {url: undefined}}, 'URL_INVALID'],
  ['http url', {details: {url: 'http://x.example.invalid/'}}, 'URL_INVALID'],
  ['missing attempts', {details: {attempts: undefined}}, 'ATTEMPTS_INVALID'],
  ['negative attempts', {details: {attempts: -1}}, 'ATTEMPTS_INVALID'],
  ['fractional attempts', {details: {attempts: 1.5}}, 'ATTEMPTS_INVALID'],
  ['string attempts', {details: {attempts: '0'}}, 'ATTEMPTS_INVALID'],
  ['negative medianVolume', {details: {medianVolume: -5}}, 'MEDIAN_VOLUME_INVALID'],
  ['blank run', {details: {run: ''}}, 'RUN_INVALID'],
  ['details not JSON', {rawDetails: 'not-json'}, 'DETAILS_NOT_JSON'],
  ['details array', {rawDetails: '[1,2]'}, 'DETAILS_NOT_OBJECT'],
  ['details null', {rawDetails: 'null'}, 'DETAILS_NOT_OBJECT'],
  ['scan_id pattern', {id: 'WRONG:ID'}, 'ID_PATTERN'],
  ['scan_id date mismatch', {id: 'SCAN:2026-01-03:FINANCE_RESEARCH:BAD1'}, 'ID_DATE_MISMATCH'],
  ['scan_id symbol mismatch', {id: 'SCAN:2026-01-02:FINANCE_RESEARCH:OTHER'}, 'ID_SYMBOL_MISMATCH'],
  ['blank exchange', {exchange: ''}, 'EXCHANGE_BLANK'],
  ['blank retrieved_at', {retrievedAt: ''}, 'RETRIEVED_AT_BLANK'],
  ['invalid trade_date', {tradeDate: 'yesterday'}, 'TRADE_DATE_INVALID'],
  ['QUEUED with leaseId', {details: {leaseId: 'X'}}, 'QUEUED_WITH_LEASE'],
  ['QUEUED with leaseUntil', {details: {leaseUntil: 5}}, 'QUEUED_WITH_LEASE'],
  ['negative retryAt', {details: {retryAt: -1}}, 'RETRY_AT_INVALID'],
  ['commit present on QUEUED', {details: {commit: {x: 1}}}, 'COMMIT_STATE_INCONSISTENT'],
  ['PROCESSING without lease', {status: 'PROCESSING'}, 'PROCESSING_STATE_INVALID'],
  ['PROCESSING with zero leaseUntil', {status: 'PROCESSING', details: {leaseId: 'L', leaseUntil: 0}}, 'PROCESSING_STATE_INVALID']
];
for (const [name, opts, expected] of MALFORMED) {
  test(G, 'A10:' + name, 'Malformed producer row refused (' + expected + '): row untouched, other valid row still processed', () => {
    const bad = mockRow('BAD1', opts);
    const env = F.makeEnv({rows: [bad, mockRow('MOCK99')]}); env.serveIr('MOCK99');
    const badBefore = JSON.stringify(env.scan.cells[1]);
    const r = env.step();
    assert.equal(r.code, 'FINISHED'); assert.equal(r.jobId, jobId('MOCK99'));
    assert.equal(JSON.stringify(env.scan.cells[1]), badBefore, 'bad row must not be mutated');
    assert.ok(env.book.appliedWrites('Market_Scan').every(w => w.r !== 2), 'no write targeted the bad row');
    const ref = r.refusals.find(x => x.id === bad[0]);
    assert.ok(ref, 'refusal reported'); assert.equal(ref.reason, expected);
    assert.equal(env.scanStatus(3), 'NEEDS_REVIEW');
  });
}

test(G, 'A11', 'TEST rows excluded only via explicit environment rule in PRODUCTION mode', () => {
  const rows = () => [mockRow('TST01', {details: {environment: 'TEST'}}), mockRow('MOCK02')];
  let env = F.makeEnv({rows: rows(), policy: {mode: 'PRODUCTION', excludeTestRows: {key: 'environment', value: 'TEST'}}});
  env.serveIr('MOCK02'); env.serveIr('TST01');
  const testBefore = JSON.stringify(env.scan.cells[1]);
  let r = env.step();
  assert.equal(r.jobId, jobId('MOCK02')); assert.equal(JSON.stringify(env.scan.cells[1]), testBefore);
  assert.equal(r.refusals.find(x => x.id === jobId('TST01')).reason, 'TEST_ROW_EXCLUDED');
  assert.equal(env.step().code, 'IDLE');
  env = F.makeEnv({rows: rows()}); env.serveIr('TST01'); env.serveIr('MOCK02');
  r = env.step();
  assert.equal(r.jobId, jobId('TST01'), 'SANDBOX mode has no implicit exclusion');
});

test(G, 'A12a', 'Duplicate scan_id among QUEUED rows: no claim of either, valid row proceeds', () => {
  const env = F.makeEnv({rows: [mockRow('DUP1'), mockRow('DUP1'), mockRow('MOCK02')]}); env.serveIr('MOCK02');
  const before = [env.scan.cells[1], env.scan.cells[2]].map(r => JSON.stringify(r));
  const r = env.step();
  assert.equal(r.jobId, jobId('MOCK02'));
  assert.deepEqual([env.scan.cells[1], env.scan.cells[2]].map(r => JSON.stringify(r)), before);
});

test(G, 'A12b', 'Duplicate id against non-eligible rows (DONE finance row, non-finance row) still blocks the QUEUED row', () => {
  const env = F.makeEnv({rows: [mockRow('DUP1'), mockRow('DUP1', {status: 'DONE'}), mockRow('DUP2'), mockRow('DUP2', {kind: 'OHLC'})]});
  const before = env.snapshotAll();
  const r = env.step();
  assert.equal(r.code, 'IDLE'); assert.equal(env.snapshotAll(), before); assert.equal(env.provider.resolveCalls.length, 0);
});

test(G, 'A12c', 'Duplicate id of a COMMIT_PENDING row blocks recovery fail-closed; nothing else is claimed', () => {
  const {env, first} = pendingEnv();
  assert.equal(first.code, 'COMMIT_INTERRUPTED');
  assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
  env.scan.insertRowAt(env.scan.getLastRow() + 1, mockRow('MOCK01', {status: 'DONE'}));
  env.advance(env.policy.leaseMs + 1);
  const before = env.snapshotAll(), writes = env.book.appliedWrites().length;
  const r = env.step();
  assert.equal(r.code, 'RECOVERY_BLOCKED'); assert.match(r.reason, /COMMIT_JOB_KEY_CONFLICT/);
  assert.equal(env.snapshotAll(), before); assert.equal(env.book.appliedWrites().length, writes);
  assert.equal(env.scanStatus(3), 'QUEUED');
});

test(G, 'A13', 'Producer provenance and unknown JSON keys preserved through claim and finish', () => {
  let mid = null;
  const env = F.makeEnv({rows: [mockRow('MOCK01', {details: {extraKeyA: {n: [1, 2]}, extraKeyB: 'z'}})]}); env.serveIr('MOCK01');
  const orig = env.details(2);
  env.provider.resolveFn = s => { mid = env.details(2); return env.provider.found(s); };
  env.step();
  const fin = env.details(2);
  for (const k of ['symbol', 'board', 'stage', 'asOf', 'medianVolume', 'verification', 'url', 'run', 'unknownKeep', 'extraKeyA', 'extraKeyB']) {
    assert.deepEqual(mid[k], orig[k], 'claim kept ' + k); assert.deepEqual(fin[k], orig[k], 'finish kept ' + k);
  }
  assert.equal(mid.attempts, 0, 'attempt consumed only at finish (deferAttempt)'); assert.equal(fin.attempts, 1);
});

test(G, 'A14a', 'QUEUED retry timing: future retryAt not claimed, claimed once due', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01', {details: {retryAt: Date.UTC(2026, 0, 2, 12, 20, 0), reason: 'TRANSIENT_FAILURE'}})]}); env.serveIr('MOCK01');
  const before = env.snapshotAll();
  assert.equal(env.step().code, 'IDLE'); assert.equal(env.snapshotAll(), before);
  env.advance(6 * 60000);
  assert.equal(env.step().code, 'FINISHED');
});

test(G, 'A14b', 'PROCESSING: active lease not claimed; expired lease reclaimed with new lease', () => {
  const lease = Date.UTC(2026, 0, 2, 12, 20, 0);
  const env = F.makeEnv({rows: [mockRow('MOCK01', {status: 'PROCESSING', details: {leaseId: 'OLD', leaseUntil: lease}})]}); env.serveIr('MOCK01');
  const before = env.snapshotAll();
  assert.equal(env.step().code, 'IDLE'); assert.equal(env.snapshotAll(), before);
  env.advance(6 * 60000);
  const r = env.step();
  assert.equal(r.code, 'FINISHED'); assert.equal(r.status, 'NEEDS_REVIEW');
  assert.equal(env.details(2).commitLease, 'LEASE-0001'); assert.equal(env.details(2).attempts, 1);
});

test(G, 'A14c', 'NEEDS_REVIEW / DONE / FAILED rows are never claimed', () => {
  const env = F.makeEnv({rows: ['NEEDS_REVIEW', 'DONE', 'FAILED'].map((s, i) => mockRow('ST' + i, {status: s}))});
  const before = env.snapshotAll();
  assert.equal(env.step().code, 'IDLE'); assert.equal(env.snapshotAll(), before);
});

test(G, 'A14d', 'Exhausted row (attempts>=max) -> FAILED ATTEMPTS_EXHAUSTED via core claim, no HTTP', () => {
  const env = F.makeEnv({rows: [mockRow('EXH01', {details: {attempts: 3}})]});
  const r = env.step();
  assert.equal(r.code, 'IDLE'); assert.equal(env.scanStatus(2), 'FAILED'); assert.equal(env.details(2).reason, 'ATTEMPTS_EXHAUSTED');
  assert.equal(env.book.appliedWrites('Market_Scan').length, 1); assert.equal(env.http.calls.length, 0);
});

test(G, 'A14e', 'Exhausted-row maintenance writes are bounded per step by explicit policy', () => {
  const rows = [1, 2, 3, 4, 5].map(i => mockRow('EXH0' + i, {details: {attempts: 3}})).concat([mockRow('MOCK99')]);
  const env = F.makeEnv({rows}); env.serveIr('MOCK99');
  const r1 = env.step();
  const st = () => [2, 3, 4, 5, 6].map(i => env.scanStatus(i));
  assert.deepEqual(st(), ['FAILED', 'FAILED', 'QUEUED', 'QUEUED', 'QUEUED']);
  assert.equal(r1.jobId, jobId('MOCK99')); assert.equal(env.scanStatus(7), 'NEEDS_REVIEW');
  assert.ok(r1.refusals.some(x => x.reason === 'EXHAUSTED_WRITE_BOUND'));
  env.step(); assert.deepEqual(st(), ['FAILED', 'FAILED', 'FAILED', 'FAILED', 'QUEUED']);
  env.step(); assert.deepEqual(st(), ['FAILED', 'FAILED', 'FAILED', 'FAILED', 'FAILED']);
  assert.equal(env.step().code, 'IDLE');
});

test(G, 'A15a', 'Stale finish: lease expires during resolve -> STALE, row stays PROCESSING, no journal/evidence/receipt', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01')]}); env.serveIr('MOCK01');
  env.provider.resolveFn = s => { env.advance(env.policy.leaseMs + 1); return env.provider.found(s); };
  const r = env.step();
  assert.equal(r.code, 'STALE'); assert.equal(env.scanStatus(2), 'PROCESSING');
  assert.equal(env.book.appliedWrites('Market_Scan').length, 1);
  assert.equal(env.evidenceRows().length, 0); assert.equal(env.receipts().length, 0);
  env.provider.resolveFn = s => env.provider.found(s);
  const r2 = env.step();
  assert.equal(r2.code, 'FINISHED'); assert.equal(r2.status, 'NEEDS_REVIEW');
});

test(G, 'A15b', 'Stale finish: another worker reclaimed and completed during resolve -> first finish is STALE, no overwrite', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01')]}); env.serveIr('MOCK01');
  let depth = 0, inner = null;
  env.provider.resolveFn = s => {
    if (depth++ === 0) { env.advance(env.policy.leaseMs + 1); inner = env.step(); }
    return env.provider.found(s);
  };
  const r = env.step();
  assert.equal(inner.code, 'FINISHED'); assert.equal(inner.status, 'NEEDS_REVIEW');
  assert.equal(r.code, 'STALE');
  assert.equal(env.scanStatus(2), 'NEEDS_REVIEW'); assert.equal(env.details(2).commitLease, 'LEASE-0002');
  assert.equal(env.receipts().length, 1); assert.match(env.receipts()[0].details, /LEASE-0002/);
  assert.equal(env.evidenceRows().length, 2);
});

test(G, 'A16a', 'Lock busy at start: LOCK_BUSY, 0 writes/http/provider calls', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01')]});
  env.lock.externalHolder = true;
  const before = env.snapshotAll();
  const r = env.step();
  assert.equal(r.code, 'LOCK_BUSY'); noEffects(env, before); assert.equal(env.provider.resolveCalls.length, 0);
});

test(G, 'A16b', 'Lock lost between claim and finish: FINISH_LOCK_BUSY, returned status null equals readback PROCESSING, later reclaimed', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01')]}); env.serveIr('MOCK01');
  env.provider.resolveFn = s => { env.lock.externalHolder = true; return env.provider.found(s); };
  const r = env.step();
  assert.equal(r.code, 'FINISH_LOCK_BUSY'); assert.equal(r.status, null);
  assert.equal(env.scanStatus(2), 'PROCESSING'); assert.equal(env.book.appliedWrites('Market_Scan').length, 1);
  assert.equal(env.evidenceRows().length, 0); assert.equal(env.receipts().length, 0);
  env.lock.externalHolder = false; env.provider.resolveFn = s => env.provider.found(s);
  env.advance(env.policy.leaseMs + 1);
  assert.equal(env.step().status, 'NEEDS_REVIEW');
});

test(G, 'A17', 'Explicit coverage policy (SYMBOL_SET): uncovered rows skipped without attempt consumption or drain', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01'), mockRow('MOCK02')]}); env.serveIr('MOCK02');
  env.provider.readinessValue = () => ({ready: true, version: env.provider.registryVersion, coverage: {type: 'SYMBOL_SET', symbols: ['MOCK02']}});
  const uncovered = JSON.stringify(env.scan.cells[1]);
  const r = env.step();
  assert.equal(r.jobId, jobId('MOCK02')); assert.equal(r.refusals.find(x => x.id === jobId('MOCK01')).reason, 'NO_COVERAGE');
  for (let i = 0; i < 3; i++) assert.equal(env.step().code, 'IDLE');
  assert.equal(JSON.stringify(env.scan.cells[1]), uncovered); assert.deepEqual(env.provider.resolveCalls, ['MOCK02']);
});
