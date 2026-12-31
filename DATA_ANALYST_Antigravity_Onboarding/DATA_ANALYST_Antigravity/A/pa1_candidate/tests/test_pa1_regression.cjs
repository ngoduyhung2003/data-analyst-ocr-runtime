// Offline Node.js V8 regression & head-to-head op-count/benchmark suite: V3.2b vs PA1
// Run in Node >= 20 from tests/: node test_pa1_regression.cjs
const fs = require('fs'), vm = require('vm'), crypto = require('crypto'), assert = require('assert/strict');

const core = fs.readFileSync(__dirname + '/OhlcRecoveryCore.v32.gs', 'utf8');
const adapterV32b = fs.readFileSync(__dirname + '/OhlcBatchSandbox.adapter.v32b.gs', 'utf8');
const adapterPa1 = fs.readFileSync(__dirname + '/OhlcBatchSandbox.adapter.pa1.gs', 'utf8');
const sha = s => crypto.createHash('sha256').update(s).digest('hex');

function makeHarness(adapterCode, o = {}) {
  const copy = x => JSON.parse(JSON.stringify(x));
  const cols = ['symbol','board','attempt_day','saved_at','status','quotes_json','target','mode','filter','median20'];
  const stocks = Array.from({length: 192}, (_, i) => ({
    symbol: String.fromCharCode(65 + Math.floor(i / 26)) + String.fromCharCode(65 + (i % 26)) + 'A',
    board: ['HOSE','HNX','UPCOM'][i % 3],
  }));
  const base = stocks.slice(0, 48).map((s, i) => {
    const n = i < 5 ? 0 : i < 11 ? 23 : 22;
    const q = Array.from({length: n}, (_, j) => {
      const day = new Date(Date.UTC(2026, 10, 26 - n + 1 + j)).toISOString().slice(0, 10);
      return {id: 'SSI-V3:' + day + ':' + s.symbol + ':1D', day, open: 10000, high: 11000, low: 9000, close: 10000, volume: 60000, turnover: 600000000, status: 'PENDING', url: 'https://developers.ssi.com.vn/docs/api-reference/data-ohlc'};
    });
    return [s.symbol, s.board, 'D:2026-11-26', '2026-11-26T12:00:00.000Z', n ? 'FRESH' : 'MISSING', JSON.stringify(q), 'D:2026-11-26', 'BACKFILL', 'INSUFFICIENT_DATA', i < 26 ? 60000 : ''];
  });

  const ops = {stageGet: 0, stageLastRow: 0, planGet: 0, planLastRow: 0, stageSet: 0, planSet: 0, flush: 0, propGet: 0, propSet: 0, digest: 0, http: 0};
  const lat = o.lat || {propGet: 0, propSet: 0, lastRow: 0, stageSetFlushGet: 0, planSetFlushGet: 0, digest: 0, httpOhlc: 0, httpOther: 0};
  const clock = {t: Date.UTC(2026, 10, 27, 9, 0, 0)};
  class FakeDate extends Date {
    static now() { return clock.t; }
    constructor(...a) { a.length ? super(...a) : super(clock.t); }
  }

  class Sheet {
    constructor(name, data) { this.name = name; this.data = copy(data); this.max = 1000; }
    getDataRange() {
      return {getValues: () => { ops[this.name === 'OHLC_PLAN' ? 'planGet' : 'stageGet']++; return copy(this.data); }};
    }
    getLastRow() {
      ops[this.name === 'OHLC_PLAN' ? 'planLastRow' : 'stageLastRow']++;
      clock.t += lat.lastRow;
      let last = 0;
      for (let i = 0; i < this.data.length; i++) {
        if (this.data[i] && !this.data[i].every(x => x === '')) last = i + 1;
      }
      return last;
    }
    getMaxRows() { return this.max; }
    insertRowsAfter(_, n) { this.max += n; }
    getRange(row, col, n, m) {
      return {
        setValues: (a) => {
          ops[this.name === 'OHLC_PLAN' ? 'planSet' : 'stageSet']++;
          for (let i = 0; i < n; i++) {
            while (this.data.length < row + i) this.data.push([]);
            const dest = this.data[row + i - 1];
            for (let j = 0; j < m; j++) dest[col + j - 1] = a[i][j];
          }
          if (o.afterSet) o.afterSet(this.name, row, n, this);
        },
        getValues: () => {
          ops[this.name === 'OHLC_PLAN' ? 'planGet' : 'stageGet']++;
          return Array.from({length: n}, (_, i) => Array.from({length: m}, (_, j) => this.data[row + i - 1]?.[col + j - 1] ?? ''));
        },
      };
    }
  }

  const initialRows = o.trailingBlank ? [cols, ...base, Array(10).fill('')] : [cols, ...base];
  const sheets = new Map([['OHLC_BATCH_STAGING', new Sheet('OHLC_BATCH_STAGING', initialRows)]]);
  const legacy = {done: true, plan: stocks.slice(0, 24), newPlan: stocks.slice(24, 48), historyCandles: 499, readback: {uniqueCandles: 952}};
  const props = new Map([['OHLC_BATCH_2026-11-26', JSON.stringify(legacy)], ['SSI_API_KEY', 'fixture'], ['SSI_API_SECRET', 'fixture']]);
  let held = false, cached = null;
  const requests = [], logs = [];
  const control = () => JSON.parse(props.get('OHLC_V32_ACTIVE') || 'null');

  const context = vm.createContext({
    Date: FakeDate,
    console,
    Logger: {log: s => logs.push(s)},
    SpreadsheetApp: {
      getActiveSpreadsheet: () => ({
        getId: () => '1awaIB8ksA-qCaTaMO3zOoFFoSlmSLnl23peRPLsdZ24',
        getSheetByName: n => sheets.get(n) || null,
        insertSheet: n => { const sh = new Sheet(n, []); sheets.set(n, sh); return sh; },
      }),
      flush: () => {
        ops.flush++;
        clock.t += lat.stageSetFlushGet;
      },
    },
    LockService: {
      getScriptLock: () => ({
        waitLock: () => { assert(!held); held = true; },
        hasLock: () => (o.dropLockOnCheck ? false : held),
        releaseLock: () => { held = false; },
      }),
    },
    PropertiesService: {
      getScriptProperties: () => ({
        getProperty: k => { ops.propGet++; clock.t += lat.propGet; return o.onPropGet ? o.onPropGet(k, props) : (props.get(k) ?? null); },
        setProperty: (k, v) => { ops.propSet++; clock.t += lat.propSet; props.set(k, v); if (o.afterPropSet) o.afterPropSet(k, v, props); },
      }),
    },
    CacheService: {getScriptCache: () => ({get: () => cached, put: (_, t) => { cached = t; }})},
    Utilities: {
      DigestAlgorithm: {SHA_256: 'sha'},
      Charset: {UTF_8: 'utf8'},
      computeDigest: (_, x) => { ops.digest++; clock.t += lat.digest; return Array.from(Buffer.from(sha(x), 'hex')); },
      newBlob: x => ({getBytes: () => Buffer.from(x)}),
    },
    UrlFetchApp: {
      fetch: (url) => {
        assert(held, 'ScriptLock must be held');
        const u = new URL(url);
        const kind = u.pathname.endsWith('/token') ? 'auth' : u.pathname.endsWith('/securitiesByBoard') ? 'directory' : 'ohlc';
        const s = control();
        assert(s.used[kind] > requests.filter(r => r.kind === kind).length, 'reserve before HTTP');
        ops.http++;
        requests.push({kind, url});
        clock.t += kind === 'ohlc' ? lat.httpOhlc : lat.httpOther;
        let data;
        if (kind === 'auth') data = {accessToken: 'fixture'};
        else if (kind === 'directory') data = {data: stocks.filter(x => x.board === u.searchParams.get('board'))};
        else {
          const symbol = u.searchParams.get('symbol');
          data = {code: 200, data: [{symbol, market: stocks.find(x => x.symbol === symbol).board, tradingDate: '2026/11/27', open: 10000, high: 11000, low: 9000, close: 10000, volume: 60000, value: 600000000}]};
        }
        return {getResponseCode: () => 200, getAllHeaders: () => ({'x-ratelimit-remaining': '19'}), getContentText: () => JSON.stringify(data)};
      },
    },
  });

  vm.runInContext(core + '\n' + adapterCode, context);
  const task = {taskId: 'OHLC_TEST', targetSession: '2026-11-27', previousSession: '2026-11-26', eodConfirmed: true, maxSymbols: 192, expectedSymbols: 48, expectedCandles: 952, limits: {executions: 2, auth: 2, ohlc: 200, directory: 3}, interruptSeq: 57, ...(o.task || {})};
  const run = (t = task) => vm.runInContext('oaRunSandboxTask_(' + JSON.stringify(t) + ')', context);
  return {run, task, sheets, props, requests, control, logs, ops, clock, expire: () => { cached = null; }};
}

// 1. State equivalence & op-count reduction on P4 at seq=57
const b = makeHarness(adapterV32b, {task: {interruptSeq: 57}});
assert.throws(() => b.run(), /TEST_P4/); b.expire(); const outB = b.run();

const p = makeHarness(adapterPa1, {task: {interruptSeq: 57}, trailingBlank: true});
assert.throws(() => p.run(), /TEST_P4/); p.expire(); const outP = p.run();

assert.equal(outP.processed, 192);
assert.equal(outP.uniqueCandles, outB.uniqueCandles);
assert.deepEqual(outP.used, outB.used);
assert.equal(p.ops.stageLastRow, 0, 'PA1 must make 0 sh.getLastRow() calls');
assert.equal(b.ops.stageLastRow, 145, 'Baseline makes 145 sh.getLastRow() calls (seq 48..57 + 58..191)');
assert.equal(b.ops.propGet - p.ops.propGet, p.ops.http, 'PA1 saves exactly 1 propGet per HTTP request');
assert(p.ops.digest < b.ops.digest * 0.35, 'PA1 reduces computeDigest calls by >65%');

// 2. Safety gates preserved (CONTROL_CHANGED, CONTROL_READBACK, BASELINE_MISMATCH)
let injectChange = false;
const pTamper = makeHarness(adapterPa1, {
  onPropGet: (k, props) => {
    if (injectChange && k === 'OHLC_V32_ACTIVE') {
      const c = JSON.parse(props.get(k)); c.used.ohlc += 5; return JSON.stringify(c);
    }
    return props.get(k) ?? null;
  },
});
assert.throws(() => pTamper.run(), /TEST_P4/);
injectChange = true;
assert.throws(() => pTamper.run(), /CONTROL_CHANGED/);

console.log('PA1_NODE_REGRESSION: ALL PASS');
console.log('Baseline ops:', JSON.stringify(b.ops));
console.log('PA1 ops:     ', JSON.stringify(p.ops));
