'use strict';

/**
 * Offline verification test suite for DA-A2-R02-GAS-FIXTURE-R01.
 *
 * Verifies:
 *  - Transitive dependency closure execution in clean GAS V8 sandbox (standalone AND co-loaded with Ma.gs + R02 SangLocThiTruong.gs)
 *  - Independent two-invocation persist -> resume flow (2,269 directory records, 8 simulated OHLC requests, 7 finished/fresh, 2 OHLC_RUN rows, 1 SUMMARY)
 *  - Real Google Sheets Date coercion roundtrip compatibility
 *  - Receipt deduplication and tamper fail-closed
 *  - All 6 mandatory fail-closed scenarios:
 *      1. missing chunk
 *      2. wrong hash
 *      3. wrong day
 *      4. namespace collision (+ scratch range collision + unsafe namespace)
 *      5. insufficient capacity (Properties preflight, dynamic store overflow, 9KB value limit, Sheets capacity / insertRowsAfter blocked)
 *      6. unexpected network (+ SSI auth/property block, Gemini block, MailApp/ScriptApp block)
 *  - Rollback with ownership guard, non-fixture preservation, and mandatory Properties + Sheets readback
 *
 * Usage:
 *   node test_gas_fixture_r01.cjs DA_A2_R02_GasFixture.gs [Ma.gs SangLocThiTruong.gs]
 */

const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');

const [fixturePath, maPath, scanPath] = process.argv.slice(2);
if (!fixturePath) {
  throw new Error('Usage: node test_gas_fixture_r01.cjs DA_A2_R02_GasFixture.gs [Ma.gs SangLocThiTruong.gs]');
}
const fixtureSrc = fs.readFileSync(fixturePath, 'utf8');

function formatDateInTz(date, tz, fmt) {
  // Deterministic UTC+7 formatting for Asia/Ho_Chi_Minh matching GAS Utilities.formatDate
  const offsetMs = tz === 'Asia/Ho_Chi_Minh' ? 7 * 3600 * 1000 : 0;
  const shifted = new Date(date.getTime() + offsetMs);
  const y = shifted.getUTCFullYear();
  const m = String(shifted.getUTCMonth() + 1).padStart(2, '0');
  const d = String(shifted.getUTCDate()).padStart(2, '0');
  if (fmt === 'yyyy-MM-dd') return `${y}-${m}-${d}`;
  if (fmt === 'yyyy/MM/dd') return `${y}/${m}/${d}`;
  throw new Error('Unsupported formatDate pattern in test harness: ' + fmt);
}

function makeHostUtilities() {
  return {
    getUuid: () => 'host-uuid-unused',
    DigestAlgorithm: { SHA_256: 'SHA_256' },
    Charset: { UTF_8: 'UTF_8' },
    computeDigest: (algo, text) => {
      assert.equal(algo, 'SHA_256');
      return [...crypto.createHash('sha256').update(text, 'utf8').digest()].map(b => (b > 127 ? b - 256 : b));
    },
    formatDate: formatDateInTz
  };
}

/**
 * Simulates real GAS Script Properties store shared across independent GAS invocations.
 */
function makeRealPropertiesStore(initial = {}, opts = {}) {
  const store = new Map(Object.entries(initial));
  const ops = [];
  const props = {
    getProperty(k) {
      return store.has(k) ? store.get(k) : null;
    },
    getProperties() {
      const out = {};
      for (const [k, v] of store.entries()) out[k] = v;
      return out;
    },
    setProperty(k, v) {
      if (typeof v !== 'string') throw new Error('REAL_GAS_PROP_TYPE');
      if (Buffer.byteLength(v, 'utf8') > 9000) throw new Error('REAL_GAS_PROP_9KB_LIMIT');
      store.set(k, v);
      ops.push({ op: 'set', key: k });
    },
    setProperties(obj) {
      for (const [k, v] of Object.entries(obj)) this.setProperty(k, v);
    },
    deleteProperty(k) {
      ops.push({ op: 'delete', key: k });
      if (opts.failDeleteKey && opts.failDeleteKey === k) return; // Simulate readback failure
      store.delete(k);
    }
  };
  return { store, ops, props, PropertiesService: { getScriptProperties: () => props } };
}

/**
 * Simulates real GAS Spreadsheet + Sheet with strict physical bounds, optional Date coercion,
 * and mutation counters to prove B03 (zero insertSheet, zero insertRowsAfter, zero OOB writes).
 */
function makeRealSpreadsheet(opts = {}) {
  const maxRows = opts.maxRows || 100;
  const maxCols = opts.maxCols || 20;
  const sheetName = opts.sheetName || 'A2_R02_FIXTURE_SCRATCH';
  const coerceIsoDates = Boolean(opts.coerceIsoDates);
  const grid = Array.from({ length: maxRows }, () => Array.from({ length: maxCols }, () => ''));
  const counters = {
    insertSheetCalls: 0,
    insertRowsCalls: 0,
    deleteRowsCalls: 0,
    flushCalls: 0
  };

  if (opts.initialCells) {
    for (const [r, c, val] of opts.initialCells) {
      grid[r - 1][c - 1] = val;
    }
  }

  const sheet = {
    getName: () => sheetName,
    getMaxRows: () => maxRows,
    getMaxColumns: () => maxCols,
    getLastRow: () => {
      let last = 0;
      for (let r = 0; r < maxRows; r++) {
        if (grid[r].some(v => v !== '' && v !== null && v !== undefined)) last = r + 1;
      }
      return last;
    },
    insertRowsAfter() {
      counters.insertRowsCalls++;
      throw new Error('REAL_SHEET_INSERT_ROWS_SHOULD_NEVER_BE_CALLED');
    },
    insertRowsBefore() {
      counters.insertRowsCalls++;
      throw new Error('REAL_SHEET_INSERT_ROWS_SHOULD_NEVER_BE_CALLED');
    },
    deleteRows() {
      counters.deleteRowsCalls++;
      throw new Error('REAL_SHEET_DELETE_ROWS_SHOULD_NEVER_BE_CALLED');
    },
    getRange(r, c, nr = 1, nc = 1) {
      if (r < 1 || c < 1 || nr < 1 || nc < 1 || r + nr - 1 > maxRows || c + nc - 1 > maxCols) {
        throw new Error(`REAL_SHEET_OOB r=${r} c=${c} nr=${nr} nc=${nc}`);
      }
      return {
        getValues() {
          return Array.from({ length: nr }, (_, dr) =>
            Array.from({ length: nc }, (_, dc) => {
              const v = grid[r - 1 + dr][c - 1 + dc];
              return v instanceof Date ? new Date(v.getTime()) : v;
            })
          );
        },
        getDisplayValues() {
          return Array.from({ length: nr }, (_, dr) =>
            Array.from({ length: nc }, (_, dc) => {
              const v = grid[r - 1 + dr][c - 1 + dc];
              if (v instanceof Date) return formatDateInTz(v, 'Asia/Ho_Chi_Minh', 'yyyy-MM-dd');
              return String(v == null ? '' : v);
            })
          );
        },
        setValues(matrix) {
          for (let dr = 0; dr < nr; dr++) {
            for (let dc = 0; dc < nc; dc++) {
              const physR = r + dr;
              const physC = c + dc;
              if (opts.failClearCell && opts.failClearCell[0] === physR && opts.failClearCell[1] === physC && matrix[dr][dc] === '') {
                continue; // Simulate sticky cell for rollback readback failure test
              }
              let val = matrix[dr][dc];
              if (coerceIsoDates && typeof val === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(val)) {
                val = new Date(val + 'T00:00:00+07:00');
              }
              grid[r - 1 + dr][c - 1 + dc] = val;
            }
          }
        }
      };
    }
  };

  const sheets = new Map();
  if (!opts.omitScratchSheet) sheets.set(sheetName, sheet);

  const book = {
    getId: () => opts.spreadsheetId || 'SANDBOX_SPREADSHEET_ID_FIXTURE',
    getSheetByName: (name) => sheets.get(name) || null,
    insertSheet(name) {
      counters.insertSheetCalls++;
      throw new Error('REAL_BOOK_INSERT_SHEET_SHOULD_NEVER_BE_CALLED: ' + name);
    }
  };

  const SpreadsheetApp = {
    getActiveSpreadsheet: () => book,
    flush: () => { counters.flushCalls++; }
  };

  return { grid, sheet, book, counters, SpreadsheetApp };
}

/**
 * Spawns a completely fresh V8 execution context (simulating an independent GAS invocation).
 */
function createFreshGasInvocation(env, extraSources = []) {
  const realNetworkSpy = { calls: 0 };
  const logs = [];
  const ctx = vm.createContext({
    PropertiesService: env.propsEnv.PropertiesService,
    SpreadsheetApp: env.sheetEnv.SpreadsheetApp,
    Utilities: makeHostUtilities(),
    Logger: { log: (m) => logs.push(String(m)) },
    UrlFetchApp: {
      fetch: (url) => {
        realNetworkSpy.calls++;
        throw new Error('HOST_REAL_URLFETCH_CALLED: ' + url);
      }
    },
    MailApp: {
      sendEmail: () => { throw new Error('HOST_REAL_MAILAPP_CALLED'); }
    },
    ScriptApp: {
      newTrigger: () => { throw new Error('HOST_REAL_TRIGGER_CALLED'); }
    }
  });
  for (const src of extraSources) {
    vm.runInContext(src, ctx);
  }
  vm.runInContext(fixtureSrc, ctx);
  const core = vm.runInContext('daA2R02FixtureCore_', ctx);
  return { ctx, core, logs, realNetworkSpy };
}

function makeSandboxEnv(opts = {}) {
  // Pre-seed realistic SANDBOX production-like keys & sentinel cells outside scratch ranges
  const baseProps = Object.assign({
    DA5_SCAN_CHECKPOINT: JSON.stringify({ day: '2026-12-23', runs: 2, used: 8, done: true, sentinel: 'KEEP' }),
    DA5_SSI_SCAN_DAY: '2026-12-23',
    DA5_SCAN_DIRECTORY_R02_META: JSON.stringify({ sentinel: 'PROD_META_UNTOUCHED' }),
    SSI_API_KEY: 'DO_NOT_READ_KEY',
    SSI_API_SECRET: 'DO_NOT_READ_SECRET'
  }, opts.extraProps || {});

  // Sentinel cells strictly outside cacheRange (R1C1:R30C6) and scanRange (R1C8:R60C16)
  const maxRows = opts.maxRows || 100;
  const maxCols = opts.maxCols || 20;
  const sentinels = [
    [1, 7, 'SENTINEL_COL_G'],
    [31, 1, 'SENTINEL_BELOW_CACHE'],
    [61, 8, 'SENTINEL_BELOW_SCAN'],
    [1, 17, 'SENTINEL_RIGHT_OF_SCAN']
  ].filter(([r, c]) => r <= maxRows && c <= maxCols).concat(opts.extraCells || []);

  const propsEnv = makeRealPropertiesStore(baseProps, opts.propsOpts);
  const sheetEnv = makeRealSpreadsheet({
    maxRows,
    maxCols,
    initialCells: sentinels,
    coerceIsoDates: opts.coerceIsoDates,
    omitScratchSheet: opts.omitScratchSheet,
    failClearCell: opts.failClearCell
  });
  return { propsEnv, sheetEnv, baseProps };
}

function assertProductionStateUntouched(env) {
  for (const [k, v] of Object.entries(env.baseProps)) {
    assert.equal(env.propsEnv.store.get(k), v, `Pre-existing property altered: ${k}`);
  }
  assert.equal(env.sheetEnv.grid[0][6], 'SENTINEL_COL_G');
  assert.equal(env.sheetEnv.grid[30][0], 'SENTINEL_BELOW_CACHE');
  assert.equal(env.sheetEnv.grid[60][7], 'SENTINEL_BELOW_SCAN');
  assert.equal(env.sheetEnv.grid[0][16], 'SENTINEL_RIGHT_OF_SCAN');
  assert.equal(env.sheetEnv.counters.insertSheetCalls, 0);
  assert.equal(env.sheetEnv.counters.insertRowsCalls, 0);
  assert.equal(env.sheetEnv.counters.deleteRowsCalls, 0);
}

let passed = 0;
function test(name, fn) {
  fn();
  console.log('PASS ' + name);
  passed++;
}

// ============================================================================
// 1. GAS CO-EXISTENCE & TRANSITIVE CLOSURE NON-COLLISION
// ============================================================================
if (maPath && scanPath) {
  test('GAS global scope co-existence with Ma.gs and R02 SangLocThiTruong.gs (zero symbol collision)', () => {
    const maSrc = fs.readFileSync(maPath, 'utf8');
    const scanSrc = fs.readFileSync(scanPath, 'utf8');
    const env = makeSandboxEnv();
    const inv = createFreshGasInvocation(env, [maSrc, scanSrc]);
    const pre = inv.ctx.daA2R02FixturePreflight();
    assert.equal(pre.ok, true);
    assert.equal(pre.writesPerformed, 0);
    assert.equal(pre.networkCalls, 0);
    assert.equal(typeof inv.ctx.da5Snapshot_, 'function');
    assert.equal(typeof inv.ctx.daA2R02FixturePersist, 'function');
    assert.equal(typeof inv.ctx.daA2R02FixtureResume, 'function');
    assert.equal(typeof inv.ctx.daA2R02FixtureRollback, 'function');
    assert.equal(inv.realNetworkSpy.calls, 0);
  });
}

// ============================================================================
// 2. FULL TWO-INVOCATION FLOW (2,269 DIRECTORY RECORDS, 8 REQUESTS, ROLLBACK)
// ============================================================================
test('Preflight -> Persist (Inv1) -> Resume (Inv2) across independent VMs: 2,269 records, 8 requests, 7 fresh, 2 OHLC_RUN, 0 network', () => {
  const env = makeSandboxEnv();

  // Independent VM 0: Preflight
  const vm0 = createFreshGasInvocation(env);
  const pre = vm0.ctx.daA2R02FixturePreflight();
  assert.equal(pre.ok, true);
  assert.equal(pre.writesPerformed, 0);
  assert.equal(env.propsEnv.ops.length, 0);

  // Independent VM 1: Persist (Invocation 1)
  const vm1 = createFreshGasInvocation(env);
  const p = vm1.ctx.daA2R02FixturePersist();
  assert.equal(p.ok, true);
  assert.equal(p.phase, 'PERSIST');
  assert.equal(p.directory.covered, 2269);
  assert.equal(p.directory.readbackRecords, 2269);
  assert.equal(p.directory.chunks, 5);
  assert.equal(p.directory.bytes, 29679);
  assert.equal(p.checkpoint.runs, 1);
  assert.equal(p.checkpoint.used, 2);
  assert.equal(p.checkpoint.finished, 1);
  assert.equal(p.checkpoint.planned, 8);
  assert.equal(p.checkpoint.stopReason, 'HTTP_503');
  assert.equal(p.transport.invocationDirCalls, 1);
  assert.equal(p.transport.invocationOhlcCalls, 2);
  assert.equal(p.transport.unexpectedNetworkCalls, 0);
  assert.equal(p.transport.blockedGeminiCalls, 0);
  assert.equal(vm1.realNetworkSpy.calls, 0);
  assertProductionStateUntouched(env);

  // Independent VM 2: Resume (Invocation 2 — fresh memory, persisted state only!)
  const vm2 = createFreshGasInvocation(env);
  const r = vm2.ctx.daA2R02FixtureResume();
  assert.equal(r.ok, true);
  assert.equal(r.phase, 'RESUME');
  assert.equal(r.directory.restoredCount, 2269);
  assert.equal(r.directory.invocationDirCalls, 0);
  assert.equal(r.directory.cumulativeDirCalls, 1);
  assert.equal(r.checkpoint.runs, 2);
  assert.equal(r.checkpoint.used, 8);
  assert.equal(r.checkpoint.finished, 7);
  assert.equal(r.checkpoint.planned, 8);
  assert.equal(r.checkpoint.bytes <= 6000, true);
  assert.equal(r.receipts.ohlcRunRowCount, 2);
  assert.equal(r.receipts.summaryRowCount, 1);
  assert.equal(r.receipts.latestReceipt.fresh, 7);
  assert.equal(r.receipts.latestReceipt.planned, 8);
  assert.equal(r.receipts.latestReceipt.requestAttempts, 8);
  assert.equal(r.receipts.latestReceipt.finished, 7);
  assert.equal(r.sheets.postResumeCreateFlag, false);
  assert.equal(r.transport.invocationOhlcCalls, 6);
  assert.equal(r.transport.cumulativeOhlcCalls, 8);
  assert.equal(r.transport.unexpectedNetworkCalls, 0);
  assert.equal(r.transport.blockedGeminiCalls, 0);
  assert.equal(vm2.realNetworkSpy.calls, 0);
  assertProductionStateUntouched(env);

  console.log(
    `MEASURE directory_records=${p.directory.readbackRecords} chunks=${p.directory.chunks} dir_bytes=${p.directory.bytes} ` +
    `inv1_requests=${p.transport.invocationOhlcCalls} inv2_requests=${r.transport.invocationOhlcCalls} ` +
    `total_requests=${r.transport.cumulativeOhlcCalls} finished=${r.checkpoint.finished} fresh=${r.receipts.latestReceipt.fresh} ` +
    `checkpoint_bytes=${r.checkpoint.bytes} ohlc_run_rows=${r.receipts.ohlcRunRowCount}`
  );

  // Independent VM 3: Rollback with ownership guard + readback
  const vm3 = createFreshGasInvocation(env);
  const rb = vm3.ctx.daA2R02FixtureRollback();
  assert.equal(rb.ok, true);
  assert.equal(rb.readbackConfirmed, true);
  assert.equal(rb.remainingNamespaceKeys, 0);
  assert.equal(rb.remainingNonEmptyScratchCells.cache, 0);
  assert.equal(rb.remainingNonEmptyScratchCells.scan, 0);
  assert.ok(rb.deletedPropertyKeys.length >= 10);
  // Ownership marker must be deleted LAST
  assert.equal(rb.deletedPropertyKeys[rb.deletedPropertyKeys.length - 1], 'DA_A2_R02_FIXTURE_R01_FIXTURE_OWNERSHIP');
  assertProductionStateUntouched(env);
});

// ============================================================================
// 3. REAL GOOGLE SHEETS DATE COERCION ROUNDTRIP
// ============================================================================
test('Real Google Sheets Date coercion roundtrip (Persist -> Resume -> Rollback)', () => {
  const env = makeSandboxEnv({ coerceIsoDates: true });
  const vm1 = createFreshGasInvocation(env);
  const p = vm1.ctx.daA2R02FixturePersist();
  assert.equal(p.ok, true);
  // Confirm Date object was actually stored in grid cell (attempt_day col C row 2)
  assert.ok(env.sheetEnv.grid[1][2] instanceof Date);

  const vm2 = createFreshGasInvocation(env);
  const r = vm2.ctx.daA2R02FixtureResume();
  assert.equal(r.ok, true);
  assert.equal(r.directory.restoredCount, 2269);
  assert.equal(r.transport.cumulativeOhlcCalls, 8);
  assert.equal(r.receipts.ohlcRunRowCount, 2);

  const vm3 = createFreshGasInvocation(env);
  const rb = vm3.ctx.daA2R02FixtureRollback();
  assert.equal(rb.ok, true);
  assertProductionStateUntouched(env);
});

// ============================================================================
// 4. RECEIPT DEDUP & TAMPER DETECTION
// ============================================================================
test('Receipt dedup on replay preserves SUMMARY & OHLC_RUN; tampered OHLC_RUN fails closed', () => {
  const env = makeSandboxEnv();
  createFreshGasInvocation(env).ctx.daA2R02FixturePersist();
  createFreshGasInvocation(env).ctx.daA2R02FixtureResume();
  const scanBefore = JSON.stringify(env.sheetEnv.grid);

  // Replay da5StoreScan_ with same receipts -> no duplicate rows
  const vmReplay = createFreshGasInvocation(env);
  const cfg = vmReplay.core._internal.mergeConfig_();
  const telemetry = vmReplay.core._internal.makeTelemetry_();
  const isoProps = vmReplay.core._internal.createIsolatedPropertiesAdapter_(env.propsEnv.props, cfg, telemetry);
  const scanAdapter = vmReplay.core._internal.createBoundedScratchSheetAdapter_(env.sheetEnv.book, cfg.scratchBinding.scan, 'scan', telemetry);
  const cacheAdapter = vmReplay.core._internal.createBoundedScratchSheetAdapter_(env.sheetEnv.book, cfg.scratchBinding.cache, 'cache', telemetry);
  const rt = vmReplay.core._internal.buildIsolatedR02Runtime_({
    cfg, isolatedProps: isoProps, cacheAdapter, scanAdapter,
    hostSpreadsheetApp: env.sheetEnv.SpreadsheetApp, hostUtilities: makeHostUtilities(),
    hostLogger: { log() {} }, telemetry, transportState: { totalOhlcCalls: 8 }
  });
  const state = rt.daScanState_(isoProps, cfg.day);
  rt.da5StoreScan_(scanAdapter, cfg.day, {
    scanOnly: true, coverage: [], watch: [], indices: [], candidates: [],
    collection: { trace: { run: state.run, saved: state.saved }, sessionReceipts: Object.values(state.ohlcReceipts) }
  });
  assert.equal(JSON.stringify(env.sheetEnv.grid), scanBefore);

  // Tamper OHLC_RUN details cell in scanRange -> fail closed with DA5_OHLC_RUN_READBACK_MISMATCH
  const ohlcRowIdx = env.sheetEnv.grid.findIndex(r => r[10] === 'OHLC_RUN');
  assert.ok(ohlcRowIdx >= 1);
  env.sheetEnv.grid[ohlcRowIdx][15] = '{}';
  assert.throws(() => {
    rt.da5StoreScan_(scanAdapter, cfg.day, {
      scanOnly: true, coverage: [], watch: [], indices: [], candidates: [],
      collection: { trace: { run: state.run, saved: [] }, sessionReceipts: Object.values(state.ohlcReceipts) }
    });
  }, /DA5_OHLC_RUN_READBACK_MISMATCH/);
});

// ============================================================================
// 5. FAIL-CLOSED TESTS (ALL 6 MANDATORY CATEGORIES)
// ============================================================================

test('FAIL-CLOSED [1/6] missing chunk blocks resume with 0 OHLC/auth/dir calls', () => {
  const env = makeSandboxEnv();
  createFreshGasInvocation(env).ctx.daA2R02FixturePersist();
  const chunkKey = 'DA_A2_R02_FIXTURE_R01_DA5_SCAN_DIRECTORY_R02_1';
  assert.ok(env.propsEnv.store.has(chunkKey));
  env.propsEnv.store.delete(chunkKey);

  const vm2 = createFreshGasInvocation(env);
  assert.throws(() => vm2.ctx.daA2R02FixtureResume(), /DA_FIXTURE_RESUME_BLOCKED: DA5_DIRECTORY_SNAPSHOT_CHUNK/);
  // Verify checkpoint state did NOT advance runs or used
  const cp = JSON.parse(env.propsEnv.store.get('DA_A2_R02_FIXTURE_R01_DA5_SCAN_CHECKPOINT'));
  assert.equal(cp.runs, 1);
  assert.equal(cp.used, 2);
  assert.equal(vm2.realNetworkSpy.calls, 0);
});

test('FAIL-CLOSED [2/6] wrong hash (tampered chunk) blocks resume with 0 OHLC/auth/dir calls', () => {
  const env = makeSandboxEnv();
  createFreshGasInvocation(env).ctx.daA2R02FixturePersist();
  const chunkKey = 'DA_A2_R02_FIXTURE_R01_DA5_SCAN_DIRECTORY_R02_0';
  const orig = env.propsEnv.store.get(chunkKey);
  env.propsEnv.store.set(chunkKey, 'T' + orig.slice(1)); // same byte length, wrong SHA-256

  const vm2 = createFreshGasInvocation(env);
  assert.throws(() => vm2.ctx.daA2R02FixtureResume(), /DA_FIXTURE_RESUME_BLOCKED: DA5_DIRECTORY_SNAPSHOT_HASH/);
  const cp = JSON.parse(env.propsEnv.store.get('DA_A2_R02_FIXTURE_R01_DA5_SCAN_CHECKPOINT'));
  assert.equal(cp.runs, 1);
  assert.equal(cp.used, 2);
  assert.equal(vm2.realNetworkSpy.calls, 0);
});

test('FAIL-CLOSED [3/6] wrong day blocks resume AND R02 loader never reuses prior-day snapshot', () => {
  const env = makeSandboxEnv();
  createFreshGasInvocation(env).ctx.daA2R02FixturePersist();

  // Entrypoint fail-closed on wrong day
  const vm2 = createFreshGasInvocation(env);
  assert.throws(() => vm2.ctx.daA2R02FixtureResume({ day: '2026-12-25' }), /DA_FIXTURE_WRONG_DAY/);

  // Direct R02 da5LoadDirectoryR02_ wrong-day returns null (never reuses prior day)
  const cfg = vm2.core._internal.mergeConfig_();
  const telemetry = vm2.core._internal.makeTelemetry_();
  const isoProps = vm2.core._internal.createIsolatedPropertiesAdapter_(env.propsEnv.props, cfg, telemetry);
  const rt = vm2.core._internal.buildIsolatedR02Runtime_({
    cfg, isolatedProps: isoProps, cacheAdapter: null, scanAdapter: null,
    hostSpreadsheetApp: env.sheetEnv.SpreadsheetApp, hostUtilities: makeHostUtilities(),
    hostLogger: { log() {} }, telemetry, transportState: { totalOhlcCalls: 0 }
  });
  assert.equal(rt.da5LoadDirectoryR02_(isoProps, '2026-12-25'), null);

  // Also test META day tamper while ownership day matches -> DA5_DIRECTORY_SNAPSHOT_MISSING
  const metaKey = 'DA_A2_R02_FIXTURE_R01_DA5_SCAN_DIRECTORY_R02_META';
  const meta = JSON.parse(env.propsEnv.store.get(metaKey));
  meta.day = '2026-12-23';
  env.propsEnv.store.set(metaKey, JSON.stringify(meta));
  assert.throws(() => createFreshGasInvocation(env).ctx.daA2R02FixtureResume(), /DA_FIXTURE_RESUME_BLOCKED: DA5_DIRECTORY_SNAPSHOT_MISSING/);
});

test('FAIL-CLOSED [4/6] namespace collision, unsafe namespace, and scratch range collision block with 0 writes', () => {
  // 4a. Existing key in target namespace
  const envNs = makeSandboxEnv({ extraProps: { DA_A2_R02_FIXTURE_R01_LEFTOVER: '1' } });
  const vmNs = createFreshGasInvocation(envNs);
  const preNs = vmNs.ctx.daA2R02FixturePreflight();
  assert.equal(preNs.ok, false);
  assert.ok(preNs.blockers.includes('DA_FIXTURE_NAMESPACE_COLLISION'));
  assert.throws(() => vmNs.ctx.daA2R02FixturePersist(), /DA_FIXTURE_NAMESPACE_COLLISION/);
  assert.equal(envNs.propsEnv.ops.length, 0);

  // 4b. Production / unsafe namespace prefix rejected
  const envBadNs = makeSandboxEnv();
  const vmBadNs = createFreshGasInvocation(envBadNs);
  assert.throws(() => vmBadNs.ctx.daA2R02FixturePersist({ namespace: 'DA5_' }), /DA_FIXTURE_INVALID_NAMESPACE/);
  assert.throws(() => vmBadNs.ctx.daA2R02FixturePersist({ namespace: '' }), /DA_FIXTURE_INVALID_NAMESPACE/);
  assert.equal(envBadNs.propsEnv.ops.length, 0);

  // 4c. Non-empty cell inside authorized scratch range rejected before any write
  const envCell = makeSandboxEnv({ extraCells: [[5, 2, 'OCCUPIED_CELL']] });
  const vmCell = createFreshGasInvocation(envCell);
  const preCell = vmCell.ctx.daA2R02FixturePreflight();
  assert.equal(preCell.ok, false);
  assert.ok(preCell.blockers.includes('DA_FIXTURE_SCRATCH_RANGE_COLLISION:cache'));
  assert.throws(() => vmCell.ctx.daA2R02FixturePersist(), /DA_FIXTURE_SCRATCH_RANGE_COLLISION/);
  assert.equal(envCell.propsEnv.ops.length, 0);

  // 4d. Overlapping cache & scan ranges rejected
  assert.throws(() => vmBadNs.ctx.daA2R02FixturePersist({
    scratchBinding: {
      cache: { sheetName: 'A2_R02_FIXTURE_SCRATCH', startRow: 1, startCol: 1, maxRows: 30, numCols: 6 },
      scan: { sheetName: 'A2_R02_FIXTURE_SCRATCH', startRow: 1, startCol: 5, maxRows: 60, numCols: 9 }
    }
  }), /DA_FIXTURE_SCRATCH_RANGES_OVERLAP/);
});

test('FAIL-CLOSED [5/6] insufficient capacity (Properties preflight, dynamic overflow, 9KB limit, Sheets bounds & no insertSheet/insertRows)', () => {
  // 5a. Script Properties preflight capacity check (fill existing store to ~430KB)
  const filler = {};
  const chunk8k = 'A'.repeat(8000);
  for (let i = 0; i < 54; i++) filler['OTHER_PROP_' + i] = chunk8k; // ~432KB
  const envFull = makeSandboxEnv({ extraProps: filler });
  const vmFull = createFreshGasInvocation(envFull);
  const preFull = vmFull.ctx.daA2R02FixturePreflight();
  assert.equal(preFull.ok, false);
  assert.ok(preFull.blockers.includes('DA_FIXTURE_INSUFFICIENT_CAPACITY'));
  assert.throws(() => vmFull.ctx.daA2R02FixturePersist(), /DA_FIXTURE_INSUFFICIENT_CAPACITY/);
  assert.equal(envFull.propsEnv.ops.length, 0);

  // 5b. Dynamic store capacity overflow during setProperties (atomic: zero partial writes)
  const envDyn = makeSandboxEnv();
  const vmDyn = createFreshGasInvocation(envDyn);
  const cfgDyn = vmDyn.core._internal.mergeConfig_({
    propertiesBudget: { maxStoreBytes: 4000, maxValueBytes: 9000, safetyMarginBytes: 0, projectedFixtureBytes: 100 }
  });
  const telDyn = vmDyn.core._internal.makeTelemetry_();
  const isoDyn = vmDyn.core._internal.createIsolatedPropertiesAdapter_(envDyn.propsEnv.props, cfgDyn, telDyn);
  assert.throws(() => isoDyn.setProperties({
    DA5_SCAN_DIRECTORY_R02_0: 'X'.repeat(2500),
    DA5_SCAN_DIRECTORY_R02_1: 'Y'.repeat(2500)
  }), /DA_FIXTURE_INSUFFICIENT_CAPACITY/);
  assert.equal(envDyn.propsEnv.ops.length, 0);

  // 5c. Per-value 9KB limit
  assert.throws(() => isoDyn.setProperty('DA5_SCAN_CHECKPOINT', 'Z'.repeat(9001)), /DA_FIXTURE_INSUFFICIENT_CAPACITY/);

  // 5d. Missing scratch sheet -> fail closed, 0 insertSheet calls
  const envMissingSheet = makeSandboxEnv({ omitScratchSheet: true });
  const vmMs = createFreshGasInvocation(envMissingSheet);
  assert.throws(() => vmMs.ctx.daA2R02FixturePersist(), /DA_FIXTURE_SCRATCH_SHEET_MISSING/);
  assert.equal(envMissingSheet.sheetEnv.counters.insertSheetCalls, 0);

  // 5e. Scratch range exceeds physical sheet dimensions -> fail closed
  const envSmallSheet = makeSandboxEnv({ maxRows: 20, maxCols: 20 });
  const vmSs = createFreshGasInvocation(envSmallSheet);
  assert.throws(() => vmSs.ctx.daA2R02FixturePersist(), /DA_FIXTURE_INSUFFICIENT_SHEET_CAPACITY/);
  assert.equal(envSmallSheet.sheetEnv.counters.insertRowsCalls, 0);

  // 5f. Scan scratch range too small for rows -> da5StoreScan_ hits insertRowsAfter which FAILS CLOSED (B03)
  const envTightScan = makeSandboxEnv();
  const vmTs = createFreshGasInvocation(envTightScan);
  assert.throws(() => vmTs.ctx.daA2R02FixturePersist({
    scratchBinding: {
      cache: { sheetName: 'A2_R02_FIXTURE_SCRATCH', startRow: 1, startCol: 1, maxRows: 30, numCols: 6 },
      scan: { sheetName: 'A2_R02_FIXTURE_SCRATCH', startRow: 1, startCol: 8, maxRows: 3, numCols: 9 }
    }
  }), /DA_FIXTURE_SHEET_MUTATION_FORBIDDEN: insertRowsAfter/);
  assert.equal(envTightScan.sheetEnv.counters.insertRowsCalls, 0);
});

test('FAIL-CLOSED [6/6] unexpected network, SSI auth/secret access, Gemini, MailApp, ScriptApp all hard-blocked', () => {
  // 6a. Unexpected network call inside synthetic transport fails closed, 0 real UrlFetchApp calls
  const envNet = makeSandboxEnv();
  const vmNet = createFreshGasInvocation(envNet);
  assert.throws(
    () => vmNet.ctx.daA2R02FixturePersist({ simulateUnexpectedNetwork: true }),
    /DA_FIXTURE_UNEXPECTED_NETWORK/
  );
  assert.equal(vmNet.realNetworkSpy.calls, 0);

  // 6b. Forbidden property keys (SSI_API_KEY, SSI_API_SECRET, DA5_GEMINI_FREE_RPD, DA5_DIGEST_DELIVERY)
  const cfg = vmNet.core._internal.mergeConfig_();
  const tel = vmNet.core._internal.makeTelemetry_();
  const iso = vmNet.core._internal.createIsolatedPropertiesAdapter_(envNet.propsEnv.props, cfg, tel);
  for (const forbidden of ['SSI_API_KEY', 'SSI_API_SECRET', 'DA5_GEMINI_FREE_RPD', 'DA5_DIGEST_DELIVERY']) {
    assert.throws(() => iso.getProperty(forbidden), /DA_FIXTURE_FORBIDDEN_PROPERTY_KEY/);
  }

  // 6c. Direct runtime blockers: UrlFetchApp, Gemini, MailApp, ScriptApp, Drive
  const rt = vmNet.core._internal.buildIsolatedR02Runtime_({
    cfg, isolatedProps: iso, cacheAdapter: null, scanAdapter: null,
    hostSpreadsheetApp: envNet.sheetEnv.SpreadsheetApp, hostUtilities: makeHostUtilities(),
    hostLogger: { log() {} }, telemetry: tel, transportState: { totalOhlcCalls: 0 }
  });
  assert.throws(() => rt._blocked.UrlFetchApp.fetch('https://api.ssi.com.vn'), /DA_FIXTURE_UNEXPECTED_NETWORK/);
  assert.throws(() => rt._blocked.UrlFetchApp.fetchAll([]), /DA_FIXTURE_UNEXPECTED_NETWORK/);
  assert.throws(() => rt._blocked.da5GeminiReview_(), /DA_FIXTURE_GEMINI_BLOCKED/);
  assert.throws(() => rt._blocked.daAiRequest_(), /DA_FIXTURE_GEMINI_BLOCKED/);
  assert.throws(() => rt._blocked.MailApp.sendEmail(), /DA_FIXTURE_EXTERNAL_SERVICE_BLOCKED/);
  assert.throws(() => rt._blocked.ScriptApp.newTrigger(), /DA_FIXTURE_EXTERNAL_SERVICE_BLOCKED/);
  assert.throws(() => rt._blocked.Drive.Files.create(), /DA_FIXTURE_EXTERNAL_SERVICE_BLOCKED/);
  assert.equal(vmNet.realNetworkSpy.calls, 0);
});

// ============================================================================
// 6. ROLLBACK OWNERSHIP GUARD & READBACK FAILURE DETECTION
// ============================================================================
test('Rollback ownership guard blocks missing/mismatched ownership without deleting or clearing anything', () => {
  // Missing ownership marker
  const envNoOwner = makeSandboxEnv({
    extraProps: { DA_A2_R02_FIXTURE_R01_DA5_SCAN_CHECKPOINT: '{"foreign":true}' },
    extraCells: [[2, 2, 'FOREIGN_CELL']]
  });
  assert.throws(
    () => createFreshGasInvocation(envNoOwner).ctx.daA2R02FixtureRollback(),
    /DA_FIXTURE_ROLLBACK_OWNERSHIP_DENIED/
  );
  assert.equal(envNoOwner.propsEnv.store.get('DA_A2_R02_FIXTURE_R01_DA5_SCAN_CHECKPOINT'), '{"foreign":true}');
  assert.equal(envNoOwner.sheetEnv.grid[1][1], 'FOREIGN_CELL');

  // Mismatched scratchBinding in ownership marker
  const envMismatch = makeSandboxEnv();
  createFreshGasInvocation(envMismatch).ctx.daA2R02FixturePersist();
  assert.throws(() => createFreshGasInvocation(envMismatch).ctx.daA2R02FixtureRollback({
    scratchBinding: {
      cache: { sheetName: 'A2_R02_FIXTURE_SCRATCH', startRow: 2, startCol: 1, maxRows: 30, numCols: 6 },
      scan: { sheetName: 'A2_R02_FIXTURE_SCRATCH', startRow: 1, startCol: 8, maxRows: 60, numCols: 9 }
    }
  }), /DA_FIXTURE_ROLLBACK_OWNERSHIP_DENIED/);
  // Still persisted intact!
  assert.ok(envMismatch.propsEnv.store.has('DA_A2_R02_FIXTURE_R01_FIXTURE_OWNERSHIP'));

  // Foreign key injected inside fixture namespace blocks rollback
  envMismatch.propsEnv.store.set('DA_A2_R02_FIXTURE_R01_UNKNOWN_FOREIGN_KEY', '1');
  assert.throws(
    () => createFreshGasInvocation(envMismatch).ctx.daA2R02FixtureRollback(),
    /DA_FIXTURE_ROLLBACK_FOREIGN_KEY_IN_NAMESPACE/
  );
});

test('Rollback readback detects failed property delete and failed sheet cell clear', () => {
  // Failed property delete readback
  const envStickyProp = makeSandboxEnv({
    propsOpts: { failDeleteKey: 'DA_A2_R02_FIXTURE_R01_DA5_SCAN_CHECKPOINT' }
  });
  createFreshGasInvocation(envStickyProp).ctx.daA2R02FixturePersist();
  assert.throws(
    () => createFreshGasInvocation(envStickyProp).ctx.daA2R02FixtureRollback(),
    /DA_FIXTURE_ROLLBACK_PROPS_READBACK_FAILED/
  );

  // Failed sheet clear readback
  const envStickyCell = makeSandboxEnv({ failClearCell: [1, 1] });
  createFreshGasInvocation(envStickyCell).ctx.daA2R02FixturePersist();
  assert.throws(
    () => createFreshGasInvocation(envStickyCell).ctx.daA2R02FixtureRollback(),
    /DA_FIXTURE_ROLLBACK_SHEET_READBACK_FAILED/
  );
});

test('Rollback recovers cleanly after interrupted persist (PERSIST_STARTED) with readback', () => {
  const env = makeSandboxEnv();
  // Simulate an interrupted persist after unexpected network failure mid-run
  assert.throws(
    () => createFreshGasInvocation(env).ctx.daA2R02FixturePersist({ simulateUnexpectedNetwork: true }),
    /DA_FIXTURE_UNEXPECTED_NETWORK/
  );
  // Ownership marker exists with PERSIST_STARTED
  const owner = JSON.parse(env.propsEnv.store.get('DA_A2_R02_FIXTURE_R01_FIXTURE_OWNERSHIP'));
  assert.equal(owner.stage, 'PERSIST_STARTED');

  const rb = createFreshGasInvocation(env).ctx.daA2R02FixtureRollback();
  assert.equal(rb.ok, true);
  assert.equal(rb.readbackConfirmed, true);
  assert.equal(rb.remainingNamespaceKeys, 0);
  assert.equal(rb.remainingNonEmptyScratchCells.cache, 0);
  assert.equal(rb.remainingNonEmptyScratchCells.scan, 0);
  assertProductionStateUntouched(env);
});

test('R02 serialization/classification preserved: stale, empty NO_DATA, invalid reset header, dailyQuotaStatus', () => {
  const env = makeSandboxEnv();
  const p = createFreshGasInvocation(env).ctx.daA2R02FixturePersist({
    failAtCall: null,
    staleAtCall: 1,
    emptyAtCall: 2,
    badReset: true
  });
  assert.equal(p.ok, true);
  assert.equal(p.checkpoint.used, 8);
  assert.equal(p.checkpoint.finished, 8);
  const cp = JSON.parse(env.propsEnv.store.get('DA_A2_R02_FIXTURE_R01_DA5_SCAN_CHECKPOINT'));
  const r1 = cp.ohlcReceipts['1'];
  assert.equal(r1.fresh, 6);
  assert.equal(r1.stale, 1);
  assert.equal(r1.missing, 1);
  assert.equal(r1.dailyQuotaStatus, 'DAILY_QUOTA_UNVERIFIED');
  assert.equal(r1.invocation.rateLimitObservations[0].quotaResetRaw, null);
  assert.equal(r1.invocation.rateLimitObservations[0].quotaLimit, 120);
  assert.equal(r1.invocation.rateLimitObservations[0].quotaRemaining, 100);
  const rb = createFreshGasInvocation(env).ctx.daA2R02FixtureRollback();
  assert.equal(rb.ok, true);
  assertProductionStateUntouched(env);
});

test('B03 scratch adapter hard-blocks out-of-bounds getRange, appendRow overflow, deleteRows, and clear', () => {
  const env = makeSandboxEnv();
  const inv = createFreshGasInvocation(env);
  const cfg = inv.core._internal.mergeConfig_({
    scratchBinding: {
      cache: { sheetName: 'A2_R02_FIXTURE_SCRATCH', startRow: 1, startCol: 1, maxRows: 2, numCols: 6 },
      scan: { sheetName: 'A2_R02_FIXTURE_SCRATCH', startRow: 1, startCol: 8, maxRows: 5, numCols: 9 }
    }
  });
  const tel = inv.core._internal.makeTelemetry_();
  const cache = inv.core._internal.createBoundedScratchSheetAdapter_(env.sheetEnv.book, cfg.scratchBinding.cache, 'cache', tel);
  assert.throws(() => cache.getRange(3, 1, 1, 1), /DA_FIXTURE_RANGE_OUT_OF_BOUNDS/);
  assert.throws(() => cache.getRange(1, 7, 1, 1), /DA_FIXTURE_RANGE_OUT_OF_BOUNDS/);
  assert.throws(() => cache.insertRowsAfter(2, 1), /DA_FIXTURE_SHEET_MUTATION_FORBIDDEN/);
  assert.throws(() => cache.deleteRows(1, 1), /DA_FIXTURE_SHEET_MUTATION_FORBIDDEN/);
  assert.throws(() => cache.clear(), /DA_FIXTURE_SHEET_MUTATION_FORBIDDEN/);
  cache.appendRow(['h1', 'h2', 'h3', 'h4', 'h5', 'h6']);
  cache.appendRow(['a', 'b', 'c', 'd', 'e', 'f']);
  assert.throws(() => cache.appendRow(['x', 'y', 'z', '1', '2', '3']), /DA_FIXTURE_INSUFFICIENT_SHEET_CAPACITY/);
  assertProductionStateUntouched(env);
});

console.log('TOTAL ' + passed + '/' + passed);
