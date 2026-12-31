'use strict';
const {test} = require('./harness');
const {assert, F, IR, jobId, pendingEnv} = require('./util');
const {mockRow} = F;

const G = 'F';

// Helper: run step 1 with a specific fault, then clear faults, advance past lease expiry, and run recovery step(s)
// verifying convergence: 1 final NEEDS_REVIEW, 2 distinct evidence rows, 1 receipt, 0 new HTTP on recovery.
function faultAndRecover(fault, expectFirstCodes, extraAssert) {
  const env = F.makeEnv({rows: [mockRow('MOCK01'), mockRow('MOCK02')]});
  env.serveIr('MOCK01'); env.serveIr('MOCK02');
  env.book.addFault(fault);
  const r1 = env.step();
  env.book.clearFaults();
  assert.ok(expectFirstCodes.includes(r1.code), 'expected ' + expectFirstCodes.join('/') + ', got ' + r1.code + ' (' + r1.reason + ')');
  const httpAfterFirst = env.http.calls.length;
  const wasPending = env.scanStatus(2) === 'COMMIT_PENDING';
  const wasDone = env.scanStatus(2) === 'NEEDS_REVIEW';
  if (extraAssert) extraAssert(env, r1);

  // Advance past lease expiry so replay proves expired lease does NOT block durable recovery
  env.advance(env.policy.leaseMs + 5000);
  const r2 = env.step();
  if (wasPending) {
    assert.equal(r2.code, 'RECOVERY_APPLIED');
    assert.equal(r2.status, 'NEEDS_REVIEW');
    assert.equal(env.http.calls.length, httpAfterFirst, 'recovery must perform 0 additional HTTP');
    assert.equal(env.scanStatus(3), 'QUEUED', 'no new claim in same step as recovery');
  } else if (wasDone) {
    // Final write already succeeded before throw/flush fault; next step claims MOCK02!
    assert.equal(r2.code, 'FINISHED');
    assert.equal(r2.jobId, jobId('MOCK02'));
  } else {
    // Journal write did not land (PROCESSING); expired lease reclaims MOCK01 cleanly
    assert.equal(r2.code, 'FINISHED');
    assert.equal(r2.jobId, jobId('MOCK01'));
    assert.equal(r2.status, 'NEEDS_REVIEW');
  }
  assert.equal(env.scanStatus(2), 'NEEDS_REVIEW');
  assert.equal(env.evidenceRows().length, wasDone ? 4 : 2, 'no duplicate logical evidence rows');
  assert.equal(env.receipts().length, wasDone ? 2 : 1, 'no duplicate receipts');
}

test(G, 'F01', 'Faults on journal write (THROW_BEFORE, THROW_AFTER, DROP) and journal flush converge cleanly', () => {
  faultAndRecover({sheet: 'Market_Scan', op: 'setValues', nth: 2, mode: 'THROW_BEFORE'}, ['WRITE_UNCERTAIN'], (env) => {
    assert.equal(env.scanStatus(2), 'PROCESSING');
    assert.equal(env.evidenceRows().length, 0);
  });
  faultAndRecover({sheet: 'Market_Scan', op: 'setValues', nth: 2, mode: 'THROW_AFTER'}, ['WRITE_UNCERTAIN'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.evidenceRows().length, 0);
  });
  faultAndRecover({sheet: 'Market_Scan', op: 'setValues', nth: 2, mode: 'DROP'}, ['WRITE_UNCERTAIN'], (env) => {
    assert.equal(env.scanStatus(2), 'PROCESSING');
  });
  // Flush sequence in normal happy step:
  // 1: recovery lock release flush
  // 2: claim guarded.write flush
  // 3: claim lock release flush
  // 4: journal guarded.write flush -> fault here!
  faultAndRecover({op: 'flush', nth: 4}, ['WRITE_UNCERTAIN'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
  });
});

test(G, 'F02', 'Faults on Finance_Evidence insert (THROW_BEFORE, THROW_AFTER, DROP) and flush converge with 0 duplicate evidence', () => {
  // Fault on 1st evidence link
  faultAndRecover({sheet: 'Finance_Evidence', op: 'setValues', nth: 1, mode: 'THROW_BEFORE'}, ['COMMIT_INTERRUPTED'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.evidenceRows().length, 0);
  });
  faultAndRecover({sheet: 'Finance_Evidence', op: 'setValues', nth: 1, mode: 'THROW_AFTER'}, ['COMMIT_INTERRUPTED'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.evidenceRows().length, 1);
  });
  faultAndRecover({sheet: 'Finance_Evidence', op: 'setValues', nth: 1, mode: 'DROP'}, ['COMMIT_INTERRUPTED'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.evidenceRows().length, 0);
  });
  // Fault on 2nd evidence link (partial evidence written)
  faultAndRecover({sheet: 'Finance_Evidence', op: 'setValues', nth: 2, mode: 'THROW_BEFORE'}, ['COMMIT_INTERRUPTED'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.evidenceRows().length, 1);
  });
  // Flush #6 is right after 1st evidence insert (after #5 deps.flush() post-journal)
  faultAndRecover({op: 'flush', nth: 6}, ['COMMIT_INTERRUPTED'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.evidenceRows().length, 1);
  });
});

test(G, 'F03', 'Faults on Research_Status receipt insert (THROW_BEFORE, THROW_AFTER, DROP) and flush converge with 1 receipt', () => {
  faultAndRecover({sheet: 'Research_Status', op: 'setValues', nth: 1, mode: 'THROW_BEFORE'}, ['COMMIT_INTERRUPTED'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.evidenceRows().length, 2);
    assert.equal(env.receipts().length, 0);
  });
  faultAndRecover({sheet: 'Research_Status', op: 'setValues', nth: 1, mode: 'THROW_AFTER'}, ['COMMIT_INTERRUPTED'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.evidenceRows().length, 2);
    assert.equal(env.receipts().length, 1);
  });
  faultAndRecover({sheet: 'Research_Status', op: 'setValues', nth: 1, mode: 'DROP'}, ['COMMIT_INTERRUPTED'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.receipts().length, 0);
  });
  // Flush #8 is right after receipt insert
  faultAndRecover({op: 'flush', nth: 8}, ['COMMIT_INTERRUPTED'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.receipts().length, 1);
  });
});

test(G, 'F04', 'Faults on final Market_Scan status write (THROW_BEFORE, THROW_AFTER, DROP) and flush converge cleanly', () => {
  faultAndRecover({sheet: 'Market_Scan', op: 'setValues', nth: 3, mode: 'THROW_BEFORE'}, ['WRITE_UNCERTAIN'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
    assert.equal(env.evidenceRows().length, 2);
    assert.equal(env.receipts().length, 1);
  });
  faultAndRecover({sheet: 'Market_Scan', op: 'setValues', nth: 3, mode: 'DROP'}, ['WRITE_UNCERTAIN'], (env) => {
    assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
  });
  faultAndRecover({sheet: 'Market_Scan', op: 'setValues', nth: 3, mode: 'THROW_AFTER'}, ['WRITE_UNCERTAIN'], (env) => {
    assert.equal(env.scanStatus(2), 'NEEDS_REVIEW');
    assert.equal(env.details(2).commitLease, 'LEASE-0001');
  });
  // Flush #9 is inside guarded.write for final Market_Scan write
  faultAndRecover({op: 'flush', nth: 9}, ['WRITE_UNCERTAIN'], (env) => {
    assert.equal(env.scanStatus(2), 'NEEDS_REVIEW');
  });
});

test(G, 'F05', 'Blocked recovery fails closed WITHOUT deleting or overwriting COMMIT_PENDING, and blocks claiming other jobs', () => {
  const {env, first} = pendingEnv({}, {sheet: 'Research_Status', op: 'setValues', nth: 1, mode: 'THROW_BEFORE'});
  assert.equal(first.code, 'COMMIT_INTERRUPTED');
  assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
  // Externally corrupt evidence #1's symbol so daB21Apply_ sees COMMIT_EVIDENCE_MISMATCH
  env.evidence.setRaw(2, 2, 'CORRUPTED_SYM');
  const pendingRowBefore = JSON.stringify(env.scan.cells[1]);
  const q2Before = JSON.stringify(env.scan.cells[2]);

  for (let i = 0; i < 3; i++) {
    const r = env.step();
    assert.equal(r.code, 'RECOVERY_BLOCKED');
    assert.equal(r.durable, true);
    assert.match(r.reason, /COMMIT_EVIDENCE_MISMATCH/);
    assert.equal(JSON.stringify(env.scan.cells[1]), pendingRowBefore, 'COMMIT_PENDING row preserved, never deleted');
    assert.equal(JSON.stringify(env.scan.cells[2]), q2Before, 'no new claim ahead of unresolved durable pending');
  }
});

test(G, 'F06', 'Corrupted evidence verification_status during recovery fails closed with COMMIT_EVIDENCE_STATUS_UNSUPPORTED', () => {
  const {env} = pendingEnv({}, {sheet: 'Research_Status', op: 'setValues', nth: 1, mode: 'THROW_BEFORE'});
  const evHdr = env.evidence.cells[0].map(c => c.v);
  env.evidence.setRaw(2, evHdr.indexOf('verification_status') + 1, 'INVALID_STATE');
  const r = env.step();
  assert.equal(r.code, 'RECOVERY_BLOCKED');
  assert.match(r.reason, /COMMIT_EVIDENCE_STATUS_UNSUPPORTED/);
  assert.equal(env.scanStatus(2), 'COMMIT_PENDING');
});

test(G, 'F07', 'Returned status always matches actual committed readback for pre-journal conflict, lock busy, and normal finish', () => {
  // 1) Pre-journal conflict: core finish returns NEEDS_REVIEW, adapter reports actual QUEUED matching readback
  const env1 = F.makeEnv({rows: [mockRow('MOCK01')], policy: {maxJournalChars: 1000}});
  env1.serveIr('MOCK01');
  const r1 = env1.step();
  assert.equal(r1.code, 'FINISHED');
  assert.equal(r1.mode, 'PRE_JOURNAL_REFUSAL');
  assert.equal(r1.status, env1.scanStatus(2), 'returned status must match readback');
  assert.equal(r1.status, 'QUEUED');
  assert.equal(r1.returnedByCore, 'NEEDS_REVIEW', 'core returned NEEDS_REVIEW but adapter reports actual committed state');

  // 2) Finish lock busy: returned status is null, readback is PROCESSING
  const env2 = F.makeEnv({rows: [mockRow('MOCK01')]});
  env2.serveIr('MOCK01');
  env2.provider.resolveFn = s => { env2.lock.externalHolder = true; return env2.provider.found(s); };
  const r2 = env2.step();
  assert.equal(r2.code, 'FINISH_LOCK_BUSY');
  assert.equal(r2.status, null);
  assert.equal(env2.scanStatus(2), 'PROCESSING');
});

test(G, 'F08', 'No stale commit after recovery: replay uses exact durable plan, never re-runs discovery even if IR page changes', () => {
  const {env} = pendingEnv({}, {sheet: 'Finance_Evidence', op: 'setValues', nth: 1, mode: 'THROW_BEFORE'});
  // Change IR page to return completely different link or error
  env.http.set(IR('MOCK01'), {status: 500, html: ''});
  env.provider.resolveFn = () => { throw new Error('must not call provider'); };
  env.advance(env.policy.leaseMs + 1000);
  const r = env.step();
  assert.equal(r.code, 'RECOVERY_APPLIED');
  assert.equal(r.status, 'NEEDS_REVIEW');
  assert.equal(env.evidenceRows().length, 2);
  assert.equal(env.receipts().length, 1);
  assert.equal(env.http.calls.length, 1, 'still only the original discovery call');
});

test(G, 'F09', 'DEFECT-01 regression: claim recovery fence prevents claiming ahead of interleaved COMMIT_PENDING (both valid and blocked), zero nested lock', () => {
  // 1) Interleaved valid COMMIT_PENDING -> recovered inside claim lock, MOCK02 untouched, 0 nested locks
  const env1 = F.makeEnv({rows: [mockRow('MOCK01'), mockRow('MOCK02')]});
  env1.serveIr('MOCK01'); env1.serveIr('MOCK02');
  const orig1 = env1.provider.readinessValue;
  env1.provider.readinessValue = () => {
    env1.provider.readinessValue = orig1;
    env1.book.addFault({sheet: 'Finance_Evidence', op: 'setValues', nth: 1, mode: 'THROW_BEFORE'});
    env1.step();
    env1.book.clearFaults();
    return orig1();
  };
  const r1 = env1.step();
  assert.equal(r1.code, 'RECOVERY_APPLIED');
  assert.equal(env1.scanStatus(2), 'NEEDS_REVIEW');
  assert.equal(env1.scanStatus(3), 'QUEUED');
  assert.equal(env1.http.calls.length, 1);
  assert.equal(env1.lock.nested, 0);

  // 2) Interleaved corrupted COMMIT_PENDING -> RECOVERY_BLOCKED, pending row NOT deleted, MOCK02 NOT claimed
  const env2 = F.makeEnv({rows: [mockRow('MOCK01'), mockRow('MOCK02')]});
  env2.serveIr('MOCK01'); env2.serveIr('MOCK02');
  const orig2 = env2.provider.readinessValue;
  env2.provider.readinessValue = () => {
    env2.provider.readinessValue = orig2;
    env2.book.addFault({sheet: 'Research_Status', op: 'setValues', nth: 1, mode: 'THROW_BEFORE'});
    env2.step();
    env2.book.clearFaults();
    env2.evidence.setRaw(2, 2, 'CORRUPTED_SYM');
    return orig2();
  };
  const r2 = env2.step();
  assert.equal(r2.code, 'RECOVERY_BLOCKED');
  assert.equal(r2.durable, true);
  assert.equal(env2.scanStatus(2), 'COMMIT_PENDING', 'pending intent never deleted');
  assert.equal(env2.scanStatus(3), 'QUEUED', 'second job not claimed');
  assert.equal(env2.lock.nested, 0);
});

test(G, 'F10', 'DEFECT-02 regression: runtimeBudgetMs enforced before claim, before HTTP calls, and never aborts an in-flight commit', () => {
  // 1) Elapsed before 1st HTTP call (during provider resolve, still within leaseMs) -> 0 HTTP, QUEUED cleanly
  const env1 = F.makeEnv({rows: [mockRow('MOCK01')]}); env1.serveIr('MOCK01');
  env1.provider.resolveFn = s => { env1.advance(env1.policy.runtimeBudgetMs + 1); return env1.provider.found(s); };
  const r1 = env1.step();
  assert.equal(r1.code, 'FINISHED'); assert.equal(r1.status, 'QUEUED'); assert.equal(r1.mode, 'DIRECT');
  assert.equal(r1.reason, 'RUNTIME_BUDGET_EXCEEDED');
  assert.equal(env1.http.calls.length, 0);
  assert.equal(env1.scanStatus(2), 'QUEUED');
  assert.equal(env1.details(2).attempts, 1);

  // 2) Elapsed between 1st and 2nd HTTP call -> stops before 2nd HTTP call, finishes QUEUED cleanly
  const env2 = F.makeEnv({rows: [mockRow('MOCK01')]});
  const dirUrl = IR('MOCK01');
  const artUrl = IR('MOCK01') + 'bao-cao-tai-chinh-2025';
  env2.http.set(dirUrl, () => { env2.advance(env2.policy.runtimeBudgetMs + 1); return {status: 200, url: dirUrl, html: '<a href="/bao-cao-tai-chinh-2025">Bao cao tai chinh 2025</a>'}; });
  env2.http.set(artUrl, {status: 200, html: '<a href="/files/mock01-bctc-2025.pdf">BCTC hop nhat 2025</a>'});
  const r2 = env2.step();
  assert.equal(r2.status, 'QUEUED'); assert.equal(r2.reason, 'RUNTIME_BUDGET_EXCEEDED');
  assert.equal(env2.http.calls.length, 1, '2nd HTTP call prevented by runtime budget');
  assert.equal(env2.evidenceRows().length, 0); assert.equal(env2.receipts().length, 0);

  // 3) Elapsed after discovery finishes (still within leaseMs > runtimeBudgetMs) -> commit completes cleanly (not aborted mid-commit)
  const env3 = F.makeEnv({rows: [mockRow('MOCK01')]});
  env3.http.set(IR('MOCK01'), () => { env3.advance(env3.policy.runtimeBudgetMs + 1); return Object.assign({url: IR('MOCK01')}, F.irPage('MOCK01')); });
  const r3 = env3.step();
  assert.equal(r3.code, 'FINISHED'); assert.equal(r3.status, 'NEEDS_REVIEW'); assert.equal(r3.mode, 'JOURNALED_APPLIED');
  assert.equal(env3.scanStatus(2), 'NEEDS_REVIEW');
  assert.equal(env3.evidenceRows().length, 2); assert.equal(env3.receipts().length, 1);
});
