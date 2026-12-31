// Offline Node.js V8 regression, real Checkpoint-163 continuation & fault-injection suite (V3.2c)
// Run in Node >= 20 from tests/: node test_continuation_v32c.cjs
const fs = require('fs'), path = require('path'), vm = require('vm'), crypto = require('crypto'), assert = require('assert/strict');

const corePath = path.join(__dirname, 'OhlcRecoveryCore.v32.gs');
const adapterPath = path.join(__dirname, '..', 'sandbox', 'OhlcBatchSandbox.gs');
const coreCode = fs.readFileSync(corePath, 'utf8');
const adapterCode = fs.readFileSync(adapterPath, 'utf8');
const sha = s => crypto.createHash('sha256').update(s).digest('hex');
const clone = x => x === undefined ? undefined : JSON.parse(JSON.stringify(x));

const fixtureControl = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'control.json'), 'utf8'));
const fixtureTaskRaw = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'continuation_task_fixture.json'), 'utf8'));
const {_comment, ...fixtureContTask} = fixtureTaskRaw;

function parsePlanTsv(tsvText) {
  const lines = tsvText.replace(/\r\n/g, '\n').split('\n').filter(Boolean);
  const out = [lines[0].split('\t')];
  for (let i = 1; i < lines.length; i++) {
    const c = lines[i].split('\t');
    out.push([c[0], Number(c[1]), c[2], c[3], c[4] ?? '']);
  }
  return out;
}

function parseStagingTsv(tsvText) {
  const lines = tsvText.replace(/\r\n/g, '\n').split('\n').filter(Boolean);
  const out = [lines[0].split('\t')];
  for (let i = 1; i < lines.length; i++) {
    const c = lines[i].split('\t');
    const med = c[9] === '' || c[9] === undefined ? '' : Number(c[9]);
    out.push([c[0], c[1], c[2], c[3], c[4], c[5], c[6], c[7], c[8], med]);
  }
  return out;
}

const fixturePlanData = parsePlanTsv(fs.readFileSync(path.join(__dirname, 'fixtures', 'OHLC_PLAN.tsv'), 'utf8'));
const fixtureStagingData = parseStagingTsv(fs.readFileSync(path.join(__dirname, 'fixtures', 'OHLC_BATCH_STAGING.tsv'), 'utf8'));

class FaultCrash extends Error {
  constructor(step, mode, detail) {
    super('FAULT_CRASH:' + mode + '#' + step + ':' + detail);
    this.step = step;
    this.mode = mode;
    this.detail = detail;
  }
}

// Build isolated V8 sandbox harness from Checkpoint 163 snapshot (or synthetic initial baseline)
function makeCheckpointHarness(opts = {}) {
  const clock = {t: opts.nowMs ?? Date.UTC(2026, 10, 30, 10, 0, 0)}; // Default: 2026-11-30 17:00 ICT != 2026-11-27 session
  class FakeDate extends Date {
    static now() { return clock.t; }
    constructor(...a) { a.length ? super(...a) : super(clock.t); }
  }

  let writeStep = 0;
  const writeLog = [];
  function gateWrite(detail, fn) {
    const idx = writeStep++;
    writeLog.push({idx, detail});
    if (opts.crashStep === idx && opts.crashMode === 'before') throw new FaultCrash(idx, 'before', detail);
    if (opts.partialPlanRows && detail.startsWith('sheet:OHLC_PLAN:setValues:') && opts.crashStep === idx && opts.crashMode === 'partial') {
      fn(opts.partialPlanRows);
      throw new FaultCrash(idx, 'partial', detail);
    }
    const res = fn(null);
    if (opts.onAfterWrite) opts.onAfterWrite(idx, detail);
    if (opts.crashStep === idx && opts.crashMode === 'after') throw new FaultCrash(idx, 'after', detail);
    return res;
  }

  class Sheet {
    constructor(name, data) { this.name = name; this.data = clone(data); this.max = Math.max(1000, data.length + 50); }
    getDataRange() { return {getValues: () => clone(this.data)}; }
    getLastRow() {
      let last = 0;
      for (let i = 0; i < this.data.length; i++) if (this.data[i] && !this.data[i].every(x => x === '')) last = i + 1;
      return last;
    }
    getMaxRows() { return this.max; }
    insertRowsAfter(_, n) { this.max += n; }
    getRange(row, col, n, m) {
      return {
        setValues: (a) => gateWrite('sheet:' + this.name + ':setValues:r' + row + 'x' + n, (partialN) => {
          const lim = partialN !== null ? Math.min(partialN, n) : n;
          for (let i = 0; i < lim; i++) {
            while (this.data.length < row + i) this.data.push([]);
            const dest = this.data[row + i - 1];
            for (let j = 0; j < m; j++) dest[col + j - 1] = a[i][j];
          }
        }),
        getValues: () => Array.from({length: n}, (_, i) => Array.from({length: m}, (_, j) => this.data[row + i - 1]?.[col + j - 1] ?? '')),
      };
    }
  }

  const sheets = new Map([
    ['OHLC_BATCH_STAGING', new Sheet('OHLC_BATCH_STAGING', opts.stagingData ?? fixtureStagingData)],
    ['OHLC_PLAN', new Sheet('OHLC_PLAN', opts.planData ?? fixturePlanData)],
  ]);
  const props = new Map([
    ['OHLC_V32_ACTIVE', JSON.stringify(opts.initialControl === undefined ? fixtureControl : opts.initialControl)],
    ['SSI_API_KEY', 'fixture'],
    ['SSI_API_SECRET', 'fixture'],
  ]);
  if (props.get('OHLC_V32_ACTIVE') === 'null') props.delete('OHLC_V32_ACTIVE');
  if (opts.extraProps) for (const [k, v] of Object.entries(opts.extraProps)) props.set(k, typeof v === 'string' ? v : JSON.stringify(v));

  const boardBySymbol = new Map();
  for (let i = 1; i < fixturePlanData.length; i++) {
    const it = JSON.parse(fixturePlanData[i][2]);
    boardBySymbol.set(it.symbol, it.board);
  }

  let held = false, cached = opts.initialToken ?? null;
  const requests = [], logs = [];
  const context = vm.createContext({
    console,
    Date: FakeDate,
    Logger: {log: s => logs.push(s)},
    SpreadsheetApp: {
      getActiveSpreadsheet: () => ({
        getId: () => '1awaIB8ksA-qCaTaMO3zOoFFoSlmSLnl23peRPLsdZ24',
        getSheetByName: n => sheets.get(n) || null,
        insertSheet: n => gateWrite('sheet:insert:' + n, () => { const sh = new Sheet(n, []); sheets.set(n, sh); return sh; }),
      }),
      flush: () => {},
    },
    LockService: {
      getScriptLock: () => ({
        waitLock: () => { assert(!held); held = true; },
        hasLock: () => held,
        releaseLock: () => { held = false; },
      }),
    },
    PropertiesService: {
      getScriptProperties: () => ({
        getProperty: k => props.get(k) ?? null,
        setProperty: (k, v) => gateWrite('prop:set:' + k, () => { props.set(k, v); }),
      }),
    },
    CacheService: {
      getScriptCache: () => ({
        get: () => cached,
        put: (_, t) => { cached = t; },
      }),
    },
    Utilities: {
      DigestAlgorithm: {SHA_256: 'sha'},
      Charset: {UTF_8: 'utf8'},
      computeDigest: (_, x) => Array.from(Buffer.from(sha(x), 'hex')),
      newBlob: x => ({getBytes: () => Buffer.from(x)}),
      formatDate: (dt, tz, fmt) => {
        assert.equal(tz, 'Asia/Ho_Chi_Minh');
        assert.equal(fmt, 'yyyy-MM-dd');
        return new Date(dt.getTime() + 7 * 3600000).toISOString().slice(0, 10);
      },
    },
    UrlFetchApp: {
      fetch: (url) => {
        assert(held, 'ScriptLock must be held during HTTP');
        const u = new URL(url);
        const kind = u.pathname.endsWith('/token') ? 'auth' : u.pathname.endsWith('/securitiesByBoard') ? 'directory' : 'ohlc';
        const ctl = JSON.parse(props.get('OHLC_V32_ACTIVE'));
        const dayKey = 'OHLC_V32_DAY_' + new Date(clock.t + 7 * 3600000).toISOString().slice(0, 10);
        const sessKey = 'OHLC_V32_SESSION_' + ctl.targetSession;
        // Verify non-atomic sequential reservation already persisted all active ledgers BEFORE fetch!
        if (props.has(dayKey)) {
          const dl = JSON.parse(props.get(dayKey));
          assert(dl.used[kind] >= 1, 'day ledger reserved before HTTP');
        }
        if (props.has(sessKey)) {
          const sl = JSON.parse(props.get(sessKey));
          assert(sl.used[kind] >= ctl.used[kind], 'session ledger reserved before HTTP');
        }
        requests.push({kind, url, symbol: u.searchParams.get('symbol'), page: Number(u.searchParams.get('pageIndex') || 0)});
        if (opts.httpResponder) return opts.httpResponder(kind, u, requests.length);
        if (kind === 'auth') {
          return {getResponseCode: () => 200, getAllHeaders: () => ({'x-ratelimit-remaining': '19'}), getContentText: () => JSON.stringify({accessToken: 'tok_cont'})};
        }
        const symbol = u.searchParams.get('symbol');
        const page = Number(u.searchParams.get('pageIndex') || 1);
        const board = boardBySymbol.get(symbol) || 'HOSE';
        const pagesForSym = opts.multipageSymbols?.[symbol] || 1;
        if (pagesForSym > 1) {
          const count = page < pagesForSym ? 100 : 5;
          const bars = [];
          for (let b = 0; b < count; b++) {
            const dt = new Date(Date.UTC(2025, 10, 1) + ((page - 1) * 100 + b) * 86400000).toISOString().slice(0, 10).replace(/-/g, '/');
            bars.push({symbol, market: board, tradingDate: b === count - 1 && page === pagesForSym ? '2026/11/27' : dt, open: 10, high: 11, low: 9, close: 10, volume: 60000, value: 600000000});
          }
          return {getResponseCode: () => 200, getAllHeaders: () => ({'x-ratelimit-remaining': '19'}), getContentText: () => JSON.stringify({code: 200, data: bars})};
        }
        const data = {code: 200, data: [{symbol, market: board, tradingDate: '2026/11/27', open: 12.5, high: 13.0, low: 12.0, close: 12.8, volume: 75000, value: 960000000}]};
        return {getResponseCode: () => 200, getAllHeaders: () => ({'x-ratelimit-remaining': '19'}), getContentText: () => JSON.stringify(data)};
      },
    },
  });

  vm.runInContext(coreCode + '\n' + adapterCode, context);
  const run = (t = fixtureContTask) => JSON.parse(vm.runInContext('JSON.stringify(oaRunSandboxTask_(' + JSON.stringify(t) + '))', context));
  const control = () => JSON.parse(props.get('OHLC_V32_ACTIVE') || 'null');
  const setCrash = (step, mode, partialRows = null) => { opts.crashStep = step; opts.crashMode = mode; opts.partialPlanRows = partialRows; };
  const clearCrash = () => { opts.crashStep = -1; opts.crashMode = null; opts.partialPlanRows = null; };
  const resetWriteCounter = () => { writeStep = 0; writeLog.length = 0; };
  return {run, sheets, props, requests, logs, clock, control, writeLog, setCrash, clearCrash, resetWriteCounter, expireToken: () => { cached = null; }};
}

// Synthetic V3.2b initial-task harness running against NEW OhlcBatchSandbox.gs
function makeInitialHarness() {
  const cols = ['symbol','board','attempt_day','saved_at','status','quotes_json','target','mode','filter','median20'];
  const stocks = Array.from({length: 192}, (_, i) => ({symbol: String.fromCharCode(65 + Math.floor(i / 26)) + String.fromCharCode(65 + (i % 26)) + 'A', board: ['HOSE','HNX','UPCOM'][i % 3]}));
  const base = stocks.slice(0, 48).map((s, i) => {
    const n = i < 5 ? 0 : i < 11 ? 23 : 22;
    const q = Array.from({length: n}, (_, j) => {
      const day = new Date(Date.UTC(2026, 10, 26 - n + 1 + j)).toISOString().slice(0, 10);
      return {id: 'SSI-V3:' + day + ':' + s.symbol + ':1D', day, open: 10000, high: 11000, low: 9000, close: 10000, volume: 60000, turnover: 600000000, status: 'PENDING', url: 'https://developers.ssi.com.vn/docs/api-reference/data-ohlc'};
    });
    return [s.symbol, s.board, 'D:2026-11-26', '2026-11-26T12:00:00.000Z', n ? 'FRESH' : 'MISSING', JSON.stringify(q), 'D:2026-11-26', 'BACKFILL', 'INSUFFICIENT_DATA', i < 26 ? 60000 : ''];
  });
  class Sheet {
    constructor(data) { this.data = clone(data); this.max = 1000; }
    getDataRange() { return {getValues: () => clone(this.data)}; }
    getLastRow() { return this.data.length; }
    getMaxRows() { return this.max; }
    insertRowsAfter(_, n) { this.max += n; }
    getRange(row, col, n, m) {
      return {
        setValues: (a) => {
          for (let i = 0; i < n; i++) {
            while (this.data.length < row + i) this.data.push([]);
            const dest = this.data[row + i - 1];
            for (let j = 0; j < m; j++) dest[col + j - 1] = a[i][j];
          }
        },
        getValues: () => Array.from({length: n}, (_, i) => Array.from({length: m}, (_, j) => this.data[row + i - 1]?.[col + j - 1] ?? '')),
      };
    }
  }
  const sheets = new Map([['OHLC_BATCH_STAGING', new Sheet([cols, ...base])]]);
  const legacy = {done: true, plan: stocks.slice(0, 24), newPlan: stocks.slice(24, 48), historyCandles: 499, readback: {uniqueCandles: 952}};
  const props = new Map([['OHLC_BATCH_2026-11-26', JSON.stringify(legacy)], ['SSI_API_KEY', 'fixture'], ['SSI_API_SECRET', 'fixture']]);
  let held = false, cached = null;
  const requests = [], logs = [];
  const control = () => JSON.parse(props.get('OHLC_V32_ACTIVE') || 'null');
  const context = vm.createContext({
    console,
    Logger: {log: s => logs.push(s)},
    SpreadsheetApp: {getActiveSpreadsheet: () => ({getId: () => '1awaIB8ksA-qCaTaMO3zOoFFoSlmSLnl23peRPLsdZ24', getSheetByName: n => sheets.get(n) || null, insertSheet: n => { const sh = new Sheet([]); sheets.set(n, sh); return sh; }}), flush: () => {}},
    LockService: {getScriptLock: () => ({waitLock: () => { assert(!held); held = true; }, hasLock: () => held, releaseLock: () => { held = false; }})},
    PropertiesService: {getScriptProperties: () => ({getProperty: k => props.get(k) ?? null, setProperty: (k, v) => props.set(k, v)})},
    CacheService: {getScriptCache: () => ({get: () => cached, put: (_, t) => { cached = t; }})},
    Utilities: {DigestAlgorithm: {SHA_256: 'sha'}, Charset: {UTF_8: 'utf8'}, computeDigest: (_, x) => Array.from(Buffer.from(sha(x), 'hex')), newBlob: x => ({getBytes: () => Buffer.from(x)})},
    UrlFetchApp: {fetch: (url) => {
      assert(held);
      const u = new URL(url);
      const kind = u.pathname.endsWith('/token') ? 'auth' : u.pathname.endsWith('/securitiesByBoard') ? 'directory' : 'ohlc';
      const s = control();
      assert(s.used[kind] > requests.filter(r => r.kind === kind).length, 'reserve before HTTP');
      requests.push({kind, url});
      let data;
      if (kind === 'auth') data = {accessToken: 'fixture'};
      else if (kind === 'directory') data = {data: stocks.filter(x => x.board === u.searchParams.get('board'))};
      else { const symbol = u.searchParams.get('symbol'); data = {code: 200, data: [{symbol, market: stocks.find(x => x.symbol === symbol).board, tradingDate: '2026/11/27', open: 10000, high: 11000, low: 9000, close: 10000, volume: 60000, value: 600000000}]}; }
      return {getResponseCode: () => 200, getAllHeaders: () => ({'x-ratelimit-remaining': '19'}), getContentText: () => JSON.stringify(data)};
    }},
  });
  vm.runInContext(coreCode + '\n' + adapterCode, context);
  const task = {taskId: 'OHLC_TEST', targetSession: '2026-11-27', previousSession: '2026-11-26', eodConfirmed: true, maxSymbols: 192, expectedSymbols: 48, expectedCandles: 952, limits: {executions: 2, auth: 2, ohlc: 200, directory: 3}, interruptSeq: 57};
  const run = (t = task) => JSON.parse(vm.runInContext('JSON.stringify(oaRunSandboxTask_(' + JSON.stringify(t) + '))', context));
  return {run, task, context, base, sheets, props, requests, control, expire: () => { cached = null; }};
}

let passed = 0;
function test(name, fn) {
  try {
    fn();
    passed++;
    console.log('PASS ' + name);
  } catch (e) {
    console.error('FAIL ' + name + '\n' + (e.stack || e));
    process.exitCode = 1;
  }
}

function assertCheckpointPreservation(h) {
  // 1. Verify parent sealed control verbatim in OHLC_TASK_LEDGER
  const ledgerRows = h.sheets.get('OHLC_TASK_LEDGER').data.slice(1).filter(r => r.some(x => x !== ''));
  assert.equal(ledgerRows.length, 1);
  assert.deepEqual(JSON.parse(ledgerRows[0][3]), fixtureControl);
  // 2. Verify all 192 parent rows in OHLC_PLAN verbatim untouched
  const planRows = h.sheets.get('OHLC_PLAN').data;
  assert.deepEqual(planRows.slice(1, 193), fixturePlanData.slice(1, 193));
  // 3. Verify all 163 protected rows in OHLC_BATCH_STAGING verbatim untouched (3,538 candles + 952 baseline candles)
  const stageRows = h.sheets.get('OHLC_BATCH_STAGING').data;
  assert.deepEqual(stageRows.slice(1, 164), fixtureStagingData.slice(1, 164));
}

// --- A. V3.2b Initial-Task Regressions on NEW V3.2c Adapter (6/6) ---
test('REG1 V3.2b P4 actual adapter path on V3.2c code (192 rows, 952 baseline candles)', () => {
  const x = makeInitialHarness();
  assert.throws(() => x.run(), /TEST_P4/);
  assert.equal(x.control().used.ohlc, 58);
  x.expire();
  const out = x.run();
  assert.equal(out.processed, 192);
  assert.equal(out.historyPreserved, 952);
  assert.equal(out.uniqueCandles, 1144);
  assert.equal(x.control().status, 'COMPLETE');
});
test('REG2 EOD flag absent: no network', () => {
  const x = makeInitialHarness();
  assert.throws(() => x.run({...x.task, eodConfirmed: false}), /TASK_CONFIG/);
  assert.equal(x.requests.length, 0);
});
test('REG3 legacy baseline discrepancy: no network', () => {
  const x = makeInitialHarness();
  const p = JSON.parse(x.props.get('OHLC_BATCH_2026-11-26'));
  p.readback.uniqueCandles = 951;
  x.props.set('OHLC_BATCH_2026-11-26', JSON.stringify(p));
  assert.throws(() => x.run(), /LEGACY_BASELINE_COUNT/);
  assert.equal(x.requests.length, 0);
});
test('REG4 legacy entry points disabled', () => {
  const x = makeInitialHarness();
  assert.throws(() => vm.runInContext('checkEod26Sandbox()', x.context), /LEGACY_NETWORK_ENTRY_DISABLED/);
  assert.throws(() => vm.runInContext('nghiemThuOhlcBatch()', x.context), /EXPLICIT_TASK_REQUIRED/);
});
test('REG5 modified task cannot resume', () => {
  const x = makeInitialHarness();
  assert.throws(() => x.run(), /TEST_P4/);
  assert.throws(() => x.run({...x.task, interruptSeq: null}), /ACTIVE_TASK_OR_PLAN_NOT_RECOVERABLE/);
});
test('REG6 baseline tamper blocks resume before network', () => {
  const x = makeInitialHarness();
  assert.throws(() => x.run(), /TEST_P4/);
  const n = x.requests.length;
  const r = x.sheets.get('OHLC_BATCH_STAGING').data[10];
  const q = JSON.parse(r[5]);
  q[0].status = 'VERIFIED';
  r[5] = JSON.stringify(q);
  assert.throws(() => x.run(), /BASELINE_MISMATCH/);
  assert.equal(x.requests.length, n);
});

// --- B. Core Byte-Identity & Zero-Hardcode Checks ---
test('TC01 Core V3.2b byte-identical and zero hardcoded tickers/dates/counts in adapter', () => {
  assert.equal(sha(fs.readFileSync(corePath)), '538e1b1931b04f12c7d5bcaf88053b3308464d73c8ca68c5e9ff71034d091c9c');
  assert.equal(sha(fs.readFileSync(path.join(__dirname, '..', 'sandbox', 'OhlcRecoveryCore.v32.gs'))), '538e1b1931b04f12c7d5bcaf88053b3308464d73c8ca68c5e9ff71034d091c9c');
  for (const forbidden of ['APG', 'SMN', '2026-11-27', '2026-11-26', '2026-11-30', '3538', '952', 'OHLC_V32_20261127', 'setProperties(']) {
    assert(!adapterCode.includes(forbidden), 'Adapter must not contain hardcoded token or setProperties: ' + forbidden);
  }
});

// --- C. Full Checkpoint 163 -> 192/192 Continuation & P4 Recovery ---
test('TC02 Real Checkpoint 163 handoff -> 29 remaining symbols -> 192/192 COMPLETE, 3538 + 952 preserved, 36 OHLC cap', () => {
  const h = makeCheckpointHarness({nowMs: Date.UTC(2026, 10, 30, 10, 0, 0)}); // 2026-11-30 ICT
  const out = h.run();
  assert.equal(out.processed, 29);
  assert.equal(out.sessionProcessed, 192);
  assert.equal(out.protectedSymbolsPreserved, 163);
  assert.equal(out.protectedCandlesPreserved, 3538);
  assert.equal(out.historyPreserved, 952);
  assert.equal(out.uniqueCandles, 3538 + 29);
  assert.equal(out.duplicateKeys, 0);
  assert.equal(out.dailyQuota, 'DAILY_QUOTA_UNVERIFIED');
  assert.deepEqual(out.used, {executions: 1, auth: 1, ohlc: 29, directory: 0});
  assert.deepEqual(out.sessionUsed, {executions: 3, auth: 2, ohlc: 193, directory: 3});
  assert.deepEqual(out.executionDayUsed, {executions: 1, auth: 1, ohlc: 29, directory: 0});
  assertCheckpointPreservation(h);
  // Child plan has exact 29 rows starting at SMN (seq 0) .. TT6 (seq 28)
  const childRows = h.sheets.get('OHLC_PLAN').data.slice(193);
  assert.equal(childRows.length, 29);
  assert.equal(JSON.parse(childRows[0][2]).symbol, 'SMN');
  assert.equal(JSON.parse(childRows[0][2]).seq, 0);
  assert.equal(JSON.parse(childRows[28][2]).symbol, 'TT6');
  assert.equal(JSON.parse(childRows[28][2]).seq, 28);
  assert(childRows.every(r => r[3] === 'COMMITTED'));
  // Day ledger is keyed by 2026-11-30 (NOT 2026-11-27!)
  assert(h.props.has('OHLC_V32_DAY_2026-11-30'));
  assert(!h.props.has('OHLC_V32_DAY_2026-11-27'));
  assert(h.props.has('OHLC_V32_SESSION_2026-11-27'));
});

test('TC03 Child P4 interruption (interruptSeq=14) and cross-day resume (2026-11-30 -> 2026-12-01)', () => {
  const h = makeCheckpointHarness({nowMs: Date.UTC(2026, 10, 30, 10, 0, 0)});
  const t = {...fixtureContTask, interruptSeq: 14};
  assert.throws(() => h.run(t), /TEST_P4_AFTER_STAGING_READBACK/);
  assert.equal(h.control().status, 'RUNNING');
  assert.equal(h.control().used.ohlc, 15);
  // Advance execution day to 2026-12-01 ICT, expire cached token
  h.clock.t = Date.UTC(2026, 11, 1, 9, 0, 0);
  h.expireToken();
  const out = h.run(t);
  assert.equal(out.processed, 29);
  assert.equal(out.sessionProcessed, 192);
  assert.equal(out.used.ohlc, 30); // 15 in Exec 1 + 15 in Exec 2 (replay seq 14) <= 36
  assert.equal(out.sessionUsed.ohlc, 164 + 30);
  assert.deepEqual(JSON.parse(h.props.get('OHLC_V32_DAY_2026-11-30')).used, {executions: 1, auth: 1, ohlc: 15, directory: 0});
  assert.deepEqual(JSON.parse(h.props.get('OHLC_V32_DAY_2026-12-01')).used, {executions: 1, auth: 1, ohlc: 15, directory: 0});
  assertCheckpointPreservation(h);
});

// --- D. Protected Region Integrity, Actual Staging Re-Hash & Write-Fence ---
test('TC04a Tampering 1 target-session candle on committed NEW symbol (APG) blocks handoff with 0 HTTP (proves actual rowHash recomputation)', () => {
  const badStaging = clone(fixtureStagingData);
  const apgIdx = badStaging.findIndex((r, idx) => idx > 0 && r[0] === 'APG');
  assert(apgIdx > 0, 'APG must exist in staging fixture');
  const quotes = JSON.parse(badStaging[apgIdx][5]);
  assert(quotes.length > 0, 'APG has target candles');
  quotes[quotes.length - 1].close += 100;
  badStaging[apgIdx][5] = JSON.stringify(quotes);
  const h = makeCheckpointHarness({stagingData: badStaging});
  assert.throws(() => h.run(), /COMMIT_INTEGRITY/);
  assert.equal(h.requests.length, 0);
  assert.deepEqual(h.control(), fixtureControl);
});

test('TC04b Tampering 1 protected staging cell AFTER P4 blocks child resume with 0 extra HTTP', () => {
  const h = makeCheckpointHarness();
  const t = {...fixtureContTask, interruptSeq: 5};
  assert.throws(() => h.run(t), /TEST_P4/);
  const reqBefore = h.requests.length;
  const apgIdx = h.sheets.get('OHLC_BATCH_STAGING').data.findIndex((r, idx) => idx > 0 && r[0] === 'APG');
  const quotes = JSON.parse(h.sheets.get('OHLC_BATCH_STAGING').data[apgIdx][5]);
  quotes[0].close += 100;
  h.sheets.get('OHLC_BATCH_STAGING').data[apgIdx][5] = JSON.stringify(quotes);
  assert.throws(() => h.run(t), /COMMIT_INTEGRITY/);
  assert.equal(h.requests.length, reqBefore);
});

test('TC04c Unplanned 193rd symbol in staging throws STAGING_UNPLANNED_SYMBOL', () => {
  const extraStaging = clone(fixtureStagingData);
  extraStaging.push(['ZZZ', 'HOSE', 'D:2026-11-26', '2026-11-26T12:00:00.000Z', 'MISSING', '[]', 'D:2026-11-26', 'BACKFILL', 'INSUFFICIENT_DATA', '']);
  const h = makeCheckpointHarness({stagingData: extraStaging});
  assert.throws(() => h.run(), /STAGING_UNPLANNED_SYMBOL/);
  assert.equal(h.requests.length, 0);
});

test('TC04d Protected symbol overlap in child plan fails closed before any write or HTTP', () => {
  const h = makeCheckpointHarness();
  const t = {...fixtureContTask, interruptSeq: 2};
  assert.throws(() => h.run(t), /TEST_P4/);
  const reqBefore = h.requests.length;
  // Corrupt child plan row 3 on sheet to point to protected symbol APG (even if planHash were bypassed, overlap guard catches it)
  const childRowIdx = 193 + 3;
  const fakeItem = {...JSON.parse(h.sheets.get('OHLC_PLAN').data[childRowIdx][2]), symbol: 'APG'};
  h.sheets.get('OHLC_PLAN').data[childRowIdx][2] = JSON.stringify(fakeItem);
  assert.throws(() => h.run(t), /PROTECTED_SYMBOL_OVERLAP|PLAN_INTEGRITY/);
  assert.equal(h.requests.length, reqBefore);
});

// --- E. Safe-Boundary Enforcement & No Attempt Reset ---
test('TC05a Uncommitted inflight on parent (e.g. SMN attempt=2) rejected with HANDOFF_UNSAFE_INFLIGHT', () => {
  const unsafeCtl = {...clone(fixtureControl), inflight: {seq: 163, symbol: 'SMN', attempt: 2, page: 1}, used: {...fixtureControl.used, ohlc: 166}};
  const h = makeCheckpointHarness({initialControl: unsafeCtl});
  // Recompute taskHash match by passing unsafeCtl's taskHash (unchanged)
  assert.throws(() => h.run(), /HANDOFF_UNSAFE_INFLIGHT/);
  assert.equal(h.requests.length, 0);
  assert.equal(h.writeLog.length, 0);
});

test('TC05b Partial staging row on uncommitted NEW symbol rejected with HANDOFF_UNSAFE_PARTIAL_STAGING', () => {
  const dirtyStaging = clone(fixtureStagingData);
  dirtyStaging.push(['SMN', 'HNX', 'D:2026-11-27', '2026-11-30T10:15:00.000Z', 'MISSING', '[]', 'D:2026-11-27', 'BACKFILL', 'INSUFFICIENT_DATA', '']);
  const h = makeCheckpointHarness({stagingData: dirtyStaging});
  assert.throws(() => h.run(), /HANDOFF_UNSAFE_PARTIAL_STAGING/);
  assert.equal(h.requests.length, 0);
  assert.equal(h.writeLog.length, 0);
});

test('TC05c Unexhausted parent task rejected with HANDOFF_PARENT_NOT_EXHAUSTED', () => {
  const unexhaustedCtl = {...clone(fixtureControl), used: {...fixtureControl.used, executions: 1}};
  const h = makeCheckpointHarness({initialControl: unexhaustedCtl});
  assert.throws(() => h.run(), /HANDOFF_PARENT_NOT_EXHAUSTED/);
  assert.equal(h.requests.length, 0);
});

// --- F. Exhaustive Handoff & Sequential Reserve Fault-Injection Sweep ---
test('TC06 Fault injection before/after EVERY handoff & early reserve write boundary + partial OHLC_PLAN write', () => {
  // Discover handoff + first 2 symbols' write boundaries (covers H1a, H1b, H2 insert/header/row, H3 plan, H4 active, auth & ohlc sequential reserves)
  const probe = makeCheckpointHarness();
  probe.run();
  const boundaryCount = 16; // Handoff uses steps 0..6, auth uses 7..9, first symbol uses 10..14
  assert(probe.writeLog.length > boundaryCount);

  for (let step = 0; step <= boundaryCount; step++) {
    for (const mode of ['before', 'after']) {
      const h = makeCheckpointHarness({crashStep: step, crashMode: mode});
      assert.throws(() => h.run(), FaultCrash, 'Expected FaultCrash at ' + mode + '#' + step);
      h.clearCrash();
      h.expireToken();
      const out = h.run();
      assert.equal(out.processed, 29, 'Recovered processed at ' + mode + '#' + step);
      assert.equal(out.sessionProcessed, 192);
      assert.equal(out.uniqueCandles, 3538 + 29);
      assert.equal(h.sheets.get('OHLC_PLAN').data.length, 1 + 192 + 29, 'No duplicate child plan rows at ' + mode + '#' + step);
      assertCheckpointPreservation(h);
      // Verify zero under-counting and monotonic bounds
      const sess = JSON.parse(h.props.get('OHLC_V32_SESSION_2026-11-27'));
      const day = JSON.parse(h.props.get('OHLC_V32_DAY_2026-11-30'));
      const actualOhlcHttp = h.requests.filter(r => r.kind === 'ohlc').length;
      const actualAuthHttp = h.requests.filter(r => r.kind === 'auth').length;
      assert(day.used.ohlc >= actualOhlcHttp && day.used.auth >= actualAuthHttp, 'No under-count on day ledger');
      assert(sess.used.ohlc >= 164 + actualOhlcHttp && sess.used.auth >= 1 + actualAuthHttp, 'No under-count on session ledger');
      assert(h.control().used.ohlc >= actualOhlcHttp, 'No under-count on child control');
    }
  }

  // Partial OHLC_PLAN range write (only 12 of 29 child rows written before crash!)
  const hp = makeCheckpointHarness();
  const planSetStep = probe.writeLog.find(w => w.detail.startsWith('sheet:OHLC_PLAN:setValues:')).idx;
  hp.setCrash(planSetStep, 'partial', 12);
  assert.throws(() => hp.run(), FaultCrash);
  assert.equal(hp.sheets.get('OHLC_PLAN').data.length, 1 + 192 + 12);
  hp.clearCrash();
  const outP = hp.run();
  assert.equal(outP.processed, 29);
  assert.equal(hp.sheets.get('OHLC_PLAN').data.length, 1 + 192 + 29);
  assertCheckpointPreservation(hp);
});

// --- G. Duplicate Child Rejection, Parent Overwrite Guard & LEDGER_ROLLBACK ---
test('TC07 Competing child task rejected (PARENT_ALREADY_SUPERSEDED) & LEDGER_ROLLBACK preserved', () => {
  const h = makeCheckpointHarness();
  // Crash right after session manifest H1b (step 1 after) -> parent still in OHLC_V32_ACTIVE, but superseded!
  h.setCrash(1, 'after');
  assert.throws(() => h.run(), FaultCrash);
  h.clearCrash();
  const competing = {...fixtureContTask, taskId: 'OHLC_V32_20261127_C02'};
  assert.throws(() => h.run(competing), /PARENT_ALREADY_SUPERSEDED/);
  assert.equal(h.requests.length, 0);
  // Finish C01
  h.run();
  // Competing C02 after C01 completed still throws PARENT_ALREADY_SUPERSEDED
  assert.throws(() => h.run(competing), /PARENT_ALREADY_SUPERSEDED/);
  // Re-running C01 after COMPLETE throws CHECKPOINT_STATE
  assert.throws(() => h.run(), /CHECKPOINT_STATE/);

  // Verify LEDGER_ROLLBACK is never disabled inside task or scoped ledger
  const h2 = makeCheckpointHarness({
    onAfterWrite: (idx, detail) => {
      if (detail === 'prop:set:OHLC_V32_ACTIVE') {
        const cur = JSON.parse(h2.props.get('OHLC_V32_ACTIVE'));
        if (cur.taskId === fixtureContTask.taskId && cur.used.ohlc === 3) {
          // Simulate external concurrent advance so in-memory next would be a rollback/stale write
          h2.props.set('OHLC_V32_ACTIVE', JSON.stringify({...cur, used: {...cur.used, ohlc: 5}}));
        }
      }
    },
  });
  assert.throws(() => h2.run(), /CONTROL_CHANGED|LEDGER_ROLLBACK/);
});

// --- H. Budget Caps Across All 3 Scopes, Multipage, Retry & Safe Stop ---
test('TC08a Insufficient task ohlc budget (20 < 29) stops safely in RUNNING (not COMPLETE), then C02 finishes 192/192', () => {
  const h = makeCheckpointHarness();
  const t1 = {...fixtureContTask, limits: {...fixtureContTask.limits, executions: 1, ohlc: 20}};
  assert.throws(() => h.run(t1), /BUDGET_ohlc/);
  const c1 = h.control();
  assert.equal(c1.status, 'RUNNING');
  assert.equal(c1.used.ohlc, 20);
  const c1PlanRows = h.sheets.get('OHLC_PLAN').data.slice(193);
  assert.equal(c1PlanRows.filter(r => r[3] === 'COMMITTED').length, 20);
  assert.equal(c1PlanRows.filter(r => r[3] === 'PENDING').length, 9);

  // Chain C02 from C01 for the remaining 9 symbols!
  const t2 = {
    taskId: 'OHLC_V32_20261127_C02',
    targetSession: '2026-11-27',
    previousSession: '2026-11-26',
    eodConfirmed: true,
    maxSymbols: 9,
    expectedSymbols: 0,
    expectedCandles: 0,
    interruptSeq: null,
    limits: {executions: 2, auth: 2, ohlc: 16, directory: 0},
    sessionLimits: {executions: 4, auth: 3, ohlc: 200, directory: 3},
    executionDayLimits: {executions: 3, auth: 2, ohlc: 36, directory: 0},
    continuation: {
      parentTaskId: c1.taskId,
      parentTaskHash: c1.taskHash,
      parentPlanHash: c1.planHash,
      expectedParentCommitted: 20,
      expectedProtectedSymbols: 183,
      expectedProtectedCandles: 3538 + 20,
      expectedBaselineCandles: 952,
    },
  };
  const out2 = h.run(t2);
  assert.equal(out2.processed, 9);
  assert.equal(out2.sessionProcessed, 192);
  assert.equal(out2.protectedSymbolsPreserved, 183);
  assert.equal(out2.uniqueCandles, 3538 + 29);
  assert.equal(h.control().status, 'COMPLETE');
});

test('TC08b Session ohlc cap & Execution-day ohlc cap stop safely without forcing COMPLETE', () => {
  // Session cap: 164 parent + 10 child = 174
  const hs = makeCheckpointHarness();
  const ts = {...fixtureContTask, sessionLimits: {...fixtureContTask.sessionLimits, ohlc: 174}};
  assert.throws(() => hs.run(ts), /BUDGET_SESSION_ohlc/);
  assert.equal(hs.control().status, 'RUNNING');
  assert.equal(hs.control().used.ohlc, 10);

  // Execution-day cap: 12 OHLC on 2026-11-30, then finish remaining 17 on 2026-12-01!
  const hd = makeCheckpointHarness({nowMs: Date.UTC(2026, 10, 30, 10, 0, 0)});
  const td = {...fixtureContTask, executionDayLimits: {executions: 2, auth: 2, ohlc: 12, directory: 0}};
  assert.throws(() => hd.run(td), /BUDGET_EXECUTION_DAY_ohlc/);
  assert.equal(hd.control().status, 'RUNNING');
  assert.equal(hd.control().used.ohlc, 12);
  // Next calendar day 2026-12-01 has fresh execution-day budget (17 <= 20)
  hd.clock.t = Date.UTC(2026, 11, 1, 10, 0, 0);
  // Note: taskHash includes executionDayLimits, so td keeps executionDayLimits=12; do 12 more on Dec 1 -> 24, or use executionDayLimits=20 from start:
  const hd2 = makeCheckpointHarness({nowMs: Date.UTC(2026, 10, 30, 10, 0, 0)});
  const td2 = {...fixtureContTask, executionDayLimits: {executions: 2, auth: 2, ohlc: 18, directory: 0}};
  assert.throws(() => hd2.run(td2), /BUDGET_EXECUTION_DAY_ohlc/);
  assert.equal(hd2.control().used.ohlc, 18);
  hd2.clock.t = Date.UTC(2026, 11, 1, 10, 0, 0);
  hd2.expireToken();
  const outD = hd2.run(td2);
  assert.equal(outD.processed, 29);
  assert.equal(outD.used.ohlc, 29);
  assert.equal(JSON.parse(hd2.props.get('OHLC_V32_DAY_2026-11-30')).used.ohlc, 18);
  assert.equal(JSON.parse(hd2.props.get('OHLC_V32_DAY_2026-12-01')).used.ohlc, 11);
});

test('TC08c Multipage (4 pages) + retry exhaustion (ATTEMPTS_ROW) charges all 3 ledgers accurately', () => {
  // Multipage: SMN takes 4 pages -> total OHLC = 4 + 28 = 32 <= 36!
  const hm = makeCheckpointHarness({multipageSymbols: {SMN: 4}});
  const outM = hm.run();
  assert.equal(outM.processed, 29);
  assert.equal(outM.used.ohlc, 32);
  assert.equal(outM.sessionUsed.ohlc, 164 + 32);
  assert.equal(outM.executionDayUsed.ohlc, 32);

  // Retry exhaustion: SMN fails HTTP 500 across 3 executions -> 4th attempt blocked by ATTEMPTS_ROW:SMN
  const hr = makeCheckpointHarness({
    httpResponder: (kind) => kind === 'auth'
      ? {getResponseCode: () => 200, getAllHeaders: () => ({'x-ratelimit-remaining': '19'}), getContentText: () => JSON.stringify({accessToken: 'tok'})}
      : {getResponseCode: () => 500, getAllHeaders: () => ({'x-ratelimit-remaining': '19'}), getContentText: () => '{}'},
  });
  const tr = {...fixtureContTask, limits: {executions: 4, auth: 2, ohlc: 36, directory: 0}, sessionLimits: {executions: 6, auth: 3, ohlc: 200, directory: 3}, executionDayLimits: {executions: 4, auth: 2, ohlc: 36, directory: 0}};
  for (let a = 1; a <= 3; a++) {
    assert.throws(() => hr.run(tr), /HTTP_OR_QUOTA_500/);
    assert.equal(hr.control().inflight.attempt, a);
    assert.equal(hr.control().used.ohlc, a);
  }
  assert.throws(() => hr.run(tr), /ATTEMPTS_ROW:SMN/);
  assert.equal(hr.control().status, 'RUNNING');
  assert.equal(hr.requests.filter(r => r.kind === 'ohlc').length, 3);
});

console.log(`PASS count ${passed}/20; real Checkpoint-163 TSV/JSON + synthetic regressions, 0 real SSI/Sheets`);
if (passed !== 20) process.exitCode = 1;
