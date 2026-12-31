'use strict';
const {test} = require('./harness');
const {assert, F, jobId} = require('./util');
const {mockRow} = F;

const G = 'C';
const HF = '=HYPERLINK("https://market.example.invalid/ohlc","OHLC")';
const mk = (rows, setup) => { const env = F.makeEnv({rows}); env.serveIr('MOCK01'); if (setup) setup(env); return env; };
const AF = row => JSON.stringify(row.slice(0, 6));
const store = env => globalThis.daG2B1ScanStore_(env.scan, {lock: env.lock, flush: () => env.book.flush()});

test(G, 'C01', 'H changed by an authorized writer between claim and finish: new literal preserved, A:F unchanged', () => {
  const env = mk([mockRow('MOCK01')], e => { e.provider.resolveFn = s => { e.scan.setRaw(2, 8, 'https://market.example.invalid/changed'); return e.provider.found(s); }; });
  const a0 = AF(env.scanRow(2));
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW');
  assert.equal(env.scan.rawCell(2, 8).v, 'https://market.example.invalid/changed'); assert.equal(env.scan.rawCell(2, 8).f, '');
  assert.equal(AF(env.scanRow(2)), a0);
});

test(G, 'C02', 'H formula preserved exactly (getFormula text) through claim and finish; formula swapped mid-flight is preserved too', () => {
  let env = mk([mockRow('MOCK01', {url: HF})]);
  assert.equal(env.scan.rawCell(2, 8).f, HF);
  env.step();
  assert.equal(env.scan.rawCell(2, 8).f, HF); assert.equal(env.scan.rawCell(2, 8).v, 'OHLC');
  const HF2 = '=HYPERLINK("https://market.example.invalid/other","OTHER")';
  env = mk([mockRow('MOCK01', {url: HF})], e => { e.provider.resolveFn = s => { e.scan.setRaw(2, 8, HF2); return e.provider.found(s); }; });
  env.step();
  assert.equal(env.scan.rawCell(2, 8).f, HF2);
});

test(G, 'C03', 'H numeric literal keeps its type; H blank stays blank', () => {
  let env = mk([mockRow('MOCK01', {url: 12345})]);
  env.step();
  assert.strictEqual(env.scan.rawCell(2, 8).v, 12345);
  env = mk([mockRow('MOCK01', {url: ''})]);
  env.step();
  assert.strictEqual(env.scan.rawCell(2, 8).v, ''); assert.equal(env.scanStatus(2), 'NEEDS_REVIEW');
});

test(G, 'C04a', 'Row moved between claim and finish: exact ID re-found, moved row updated, neighbour untouched', () => {
  const neighbour = mockRow('NEIGH', {status: 'DONE'});
  const env = mk([mockRow('MOCK01')], e => { e.provider.resolveFn = s => { e.scan.insertRowAt(2, neighbour); return e.provider.found(s); }; });
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW');
  assert.equal(env.scanStatus(3), 'NEEDS_REVIEW'); assert.equal(env.scanRow(3)[0], jobId('MOCK01'));
  assert.deepEqual(env.scanRow(2), neighbour);
  assert.ok(env.book.appliedWrites('Market_Scan').slice(1).every(w => w.r === 3), 'finish writes target the fresh index');
});

test(G, 'C04b', 'Stale row object (index carried across lock release) writes to the fresh physical row, never the old index', () => {
  const env = mk([mockRow('MOCK01'), mockRow('MOCK02')]);
  const s = store(env);
  const stale = s.rows()[0];
  const neighbour = mockRow('NEIGH', {status: 'DONE'});
  env.scan.insertRowAt(2, neighbour);
  const d = JSON.parse(stale.details);
  s.write(stale, 'PROCESSING', Object.assign({}, d, {leaseId: 'X', leaseUntil: 99}));
  assert.deepEqual(env.scanRow(2), neighbour, 'old index row untouched');
  assert.equal(env.scanStatus(3), 'PROCESSING'); assert.equal(env.scanRow(3)[0], jobId('MOCK01'));
});

test(G, 'C05', 'Only G and I of the target row change; every other cell (incl. H) is identical', () => {
  const env = mk([mockRow('MOCK00', {status: 'DONE'}), mockRow('MOCK01', {url: HF}), mockRow('MOCK02')]);
  const before = JSON.parse(env.scan.snapshot());
  env.step();
  const after = JSON.parse(env.scan.snapshot());
  for (let r = 0; r < before.length; r++) for (let c = 0; c < before[r].length; c++) {
    const changed = JSON.stringify(before[r][c]) !== JSON.stringify(after[r][c]);
    if (r === 2 && (c === 6 || c === 8)) assert.ok(changed, 'G/I of target must change');
    else assert.ok(!changed, 'cell r' + (r + 1) + 'c' + (c + 1) + ' must be unchanged');
  }
});

test(G, 'C06', 'Every Market_Scan write is exactly one G:I setValues call (1x3 at column 7)', () => {
  const env = mk([mockRow('MOCK01')]);
  env.step();
  const w = env.book.allWrites('Market_Scan');
  assert.equal(w.length, 3);
  assert.ok(w.every(x => x.c === 7 && x.nc === 3 && x.nr === 1 && x.r === 2));
});

test(G, 'C07', 'Formula-like literal in H: row masked (no claim) and direct write refused before mutation', () => {
  const env = mk([mockRow('MOCK01'), mockRow('MOCK02')]); env.serveIr('MOCK02');
  env.scan.cells[1][7] = {v: '=1+1', f: ''};
  const bad = JSON.stringify(env.scan.cells[1]);
  const r = env.step();
  assert.equal(r.jobId, jobId('MOCK02')); assert.equal(r.refusals.find(x => x.id === jobId('MOCK01')).reason, 'H_FORMULA_LIKE_LITERAL');
  assert.equal(JSON.stringify(env.scan.cells[1]), bad);
  const s = store(env), n = env.book.appliedWrites().length;
  const row = s.rows()[0];
  assert.throws(() => s.write(row, 'PROCESSING', JSON.parse(row.details)), /WRITE_REFUSED:H_FORMULA_LIKE_LITERAL/);
  assert.equal(env.book.appliedWrites().length, n); assert.equal(JSON.stringify(env.scan.cells[1]), bad);
});

test(G, 'C08', 'Uncertain write/flush on claim: typed WRITE_UNCERTAIN, no blind retry, next steps converge', () => {
  const modes = {
    DROP: {landed: false}, THROW_BEFORE: {landed: false}, THROW_AFTER: {landed: true}, PARTIAL: {landed: 'partial'}
  };
  for (const [mode, exp] of Object.entries(modes)) {
    const env = mk([mockRow('MOCK01')]);
    env.book.addFault({sheet: 'Market_Scan', op: 'setValues', nth: 1, mode});
    const r = env.step();
    assert.equal(r.code, 'ERROR' === r.code ? 'ERROR' : 'WRITE_UNCERTAIN', mode);
    assert.equal(r.code, 'WRITE_UNCERTAIN', mode);
    assert.equal(env.book.allWrites('Market_Scan').length, 1, mode + ': exactly one attempt, no blind retry');
    if (exp.landed === false) assert.equal(env.scanStatus(2), 'QUEUED', mode);
    if (exp.landed === true) { assert.equal(env.scanStatus(2), 'PROCESSING'); assert.equal(env.details(2).leaseId, 'LEASE-0001'); }
    if (exp.landed === 'partial') { assert.equal(env.scanStatus(2), 'PROCESSING'); assert.equal(env.details(2).leaseId, undefined); }
    env.advance(env.policy.leaseMs + 1);
    const guard = env.step();
    if (exp.landed === 'partial') {
      assert.equal(guard.code, 'IDLE', 'torn row stays masked (needs reconciliation), never claimed');
      assert.equal(guard.refusals[0].reason, 'PROCESSING_STATE_INVALID');
    } else {
      assert.equal(guard.code, 'FINISHED', mode); assert.equal(env.scanStatus(2), 'NEEDS_REVIEW');
    }
  }
});

test(G, 'C08b', 'Flush fault: during recovery lock = ERROR with 0 writes; right after claim write = WRITE_UNCERTAIN, lease expires, row reclaimed', () => {
  const e0 = mk([mockRow('MOCK01')]);
  e0.book.addFault({op: 'flush', nth: 1});
  const r0 = e0.step();
  assert.equal(r0.code, 'ERROR'); assert.equal(r0.mode, 'RECOVERY'); assert.equal(e0.book.appliedWrites().length, 0); assert.equal(e0.scanStatus(2), 'QUEUED');
  const env = mk([mockRow('MOCK01')]);
  env.book.addFault({op: 'flush', nth: 2});
  const r = env.step();
  assert.equal(r.code, 'WRITE_UNCERTAIN'); assert.equal(env.scanStatus(2), 'PROCESSING');
  assert.equal(env.step().code, 'IDLE', 'active lease respected');
  env.advance(env.policy.leaseMs + 1);
  assert.equal(env.step().status, 'NEEDS_REVIEW');
});

test(G, 'C09', 'Write precondition: state changed since read -> refused, zero mutation', () => {
  const env = mk([mockRow('MOCK01')]);
  const s = store(env), row = s.rows()[0];
  env.scan.setRaw(2, 9, JSON.stringify(Object.assign(JSON.parse(row.details), {attempts: 2})));
  const n = env.book.appliedWrites().length;
  assert.throws(() => s.write(row, 'PROCESSING', JSON.parse(row.details)), /WRITE_REFUSED:PRECONDITION_CHANGED/);
  env.scan.setRaw(2, 7, 'DONE');
  assert.throws(() => s.write(row, 'PROCESSING', JSON.parse(row.details)), /WRITE_REFUSED:PRECONDITION_CHANGED/);
  assert.equal(env.book.appliedWrites().length, n);
});

test(G, 'C10', 'Write refuses non-unique scan_id', () => {
  const env = mk([mockRow('MOCK01'), mockRow('MOCK01')]);
  const s = store(env), row = s.rows()[0];
  assert.throws(() => s.write(row, 'PROCESSING', JSON.parse(row.details)), /WRITE_REFUSED:ID_NOT_UNIQUE/);
  assert.equal(env.book.appliedWrites().length, 0);
});

test(G, 'C11a', 'Lock participation must be attested (synthetic offline attestation is NOT live evidence)', () => {
  const env = mk([mockRow('MOCK01')]);
  env.policy.lockParticipation = {attested: true, source: '', writers: ['a']};
  assert.equal(env.step().code, 'CONFIG_REFUSED');
  env.policy.lockParticipation = {attested: true, source: 'SYNTHETIC_OFFLINE', writers: []};
  assert.equal(env.step().code, 'CONFIG_REFUSED');
  assert.equal(env.book.appliedWrites().length, 0);
});

test(G, 'C11b', 'Unlocked external writer changing the row mid-flight is detected at finish (status/lease changed -> STALE, no overwrite)', () => {
  let env = mk([mockRow('MOCK01')], e => { e.provider.resolveFn = s => { e.scan.setRaw(2, 7, 'NEEDS_REVIEW'); return e.provider.found(s); }; });
  let r = env.step();
  assert.equal(r.code, 'STALE'); assert.equal(env.scanStatus(2), 'NEEDS_REVIEW'); assert.equal(env.evidenceRows().length, 0);
  env = mk([mockRow('MOCK01')], e => { e.provider.resolveFn = s => { const d = e.details(2); d.leaseId = 'FOREIGN'; e.scan.setRaw(2, 9, JSON.stringify(d)); return e.provider.found(s); }; });
  r = env.step();
  assert.equal(r.code, 'STALE'); assert.equal(env.details(2).leaseId, 'FOREIGN'); assert.equal(env.receipts().length, 0);
});
