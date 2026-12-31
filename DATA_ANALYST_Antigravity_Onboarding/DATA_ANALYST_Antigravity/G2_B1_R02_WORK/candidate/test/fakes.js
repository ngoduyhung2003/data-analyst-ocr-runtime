'use strict';
// Fake dependencies for the offline G2_B1_ADAPTER_R02 candidate. Nothing here touches the network,
// Apps Script, Sheets, or the filesystem. Writes apply immediately (see LIMITATIONS in docs).

class FakeSheet {
  constructor(book, name, rows) {
    this.book = book; this.name = name; this.cells = [];
    for (const r of rows || []) this.cells.push(r.map(v => FakeSheet.cell(v)));
  }
  static cell(v) {
    if (typeof v === 'string' && v.charAt(0) === '=') return {v: FakeSheet.evalFormula(v), f: v};
    return {v: v === undefined || v === null ? '' : v, f: ''};
  }
  static evalFormula(f) {
    const m = /^=HYPERLINK\("([^"]*)","([^"]*)"\)$/.exec(f);
    return m ? m[2] : '#NAME?';
  }
  getName() { return this.name; }
  getLastRow() {
    let last = 0;
    this.cells.forEach((r, i) => { if (r.some(c => c.v !== '' || c.f !== '')) last = i + 1; });
    return last;
  }
  getLastColumn() {
    let last = 0;
    for (const r of this.cells) r.forEach((c, j) => { if (c.v !== '' || c.f !== '') last = Math.max(last, j + 1); });
    return last;
  }
  getRange(r, c, nr, nc) { return new FakeRange(this, r, c, nr, nc); }
  rawCell(r, c) { return (this.cells[r - 1] && this.cells[r - 1][c - 1]) || {v: '', f: ''}; }
  snapshot() { return JSON.stringify(this.cells); }
  insertRowAt(rowNumber, values) { this.cells.splice(rowNumber - 1, 0, values.map(v => FakeSheet.cell(v))); }
  deleteRowAt(rowNumber) { this.cells.splice(rowNumber - 1, 1); }
  setRaw(r, c, v) {
    while (this.cells.length < r) this.cells.push([]);
    while (this.cells[r - 1].length < c) this.cells[r - 1].push({v: '', f: ''});
    this.cells[r - 1][c - 1] = FakeSheet.cell(v);
  }
}

class FakeRange {
  constructor(sheet, r, c, nr, nc) { Object.assign(this, {sheet, r, c, nr, nc}); }
  _map(fn) {
    const out = [];
    for (let i = 0; i < this.nr; i++) {
      const row = [];
      for (let j = 0; j < this.nc; j++) row.push(fn(this.sheet.rawCell(this.r + i, this.c + j)));
      out.push(row);
    }
    return out;
  }
  getValues() { this.sheet.book.reads++; return this._map(x => x.v); }
  getDisplayValues() { this.sheet.book.reads++; return this._map(x => String(x.v)); }
  getFormulas() { this.sheet.book.reads++; return this._map(x => x.f); }
  setValues(vals) {
    const b = this.sheet.book;
    if (vals.length !== this.nr || vals.some(r => r.length !== this.nc)) throw new Error('FAKE_DIM_MISMATCH');
    const key = this.sheet.name + ':setValues';
    const n = (b.counters[key] = (b.counters[key] || 0) + 1);
    const fault = b.faults.find(f => !f.used && f.sheet === this.sheet.name && f.op === 'setValues' && f.nth === n);
    const entry = {sheet: this.sheet.name, op: 'setValues', r: this.r, c: this.c, nr: this.nr, nc: this.nc,
      n, fault: fault ? fault.mode : null, applied: false, lockHeld: b.lock ? b.lock.held : null,
      values: JSON.parse(JSON.stringify(vals))};
    b.log.push(entry);
    if (fault) fault.used = true;
    if (fault && fault.mode === 'THROW_BEFORE') throw new Error('FAKE_FAULT_THROW_BEFORE');
    if (fault && fault.mode === 'PARTIAL') {
      this.sheet.setRaw(this.r, this.c, vals[0][0]);
      entry.applied = true; entry.partial = true;
      throw new Error('FAKE_FAULT_PARTIAL');
    }
    if (!(fault && fault.mode === 'DROP')) {
      for (let i = 0; i < this.nr; i++) for (let j = 0; j < this.nc; j++) this.sheet.setRaw(this.r + i, this.c + j, vals[i][j]);
      entry.applied = true;
    }
    if (fault && fault.mode === 'THROW_AFTER') throw new Error('FAKE_FAULT_THROW_AFTER');
  }
}

class FakeBook {
  constructor() { this.sheets = {}; this.faults = []; this.counters = {}; this.log = []; this.reads = 0; this.flushes = 0; this.lock = null; }
  add(name, rows) { this.sheets[name] = new FakeSheet(this, name, rows); return this.sheets[name]; }
  flush() {
    const n = (this.counters.flush = (this.counters.flush || 0) + 1);
    this.flushes++;
    const fault = this.faults.find(f => !f.used && f.op === 'flush' && f.nth === n);
    if (fault) { fault.used = true; throw new Error('FAKE_FAULT_FLUSH'); }
  }
  addFault(f) { this.faults.push(Object.assign({used: false}, f)); }
  clearFaults() { this.faults = []; }
  appliedWrites(sheetName) { return this.log.filter(e => e.applied && (!sheetName || e.sheet === sheetName)); }
  allWrites(sheetName) { return this.log.filter(e => !sheetName || e.sheet === sheetName); }
}

class FakeLock {
  constructor() { this.held = false; this.externalHolder = false; this.nested = 0; this.acquires = 0; this.releases = 0; }
  tryLock() {
    if (this.held) { this.nested++; return false; }
    if (this.externalHolder) return false;
    this.held = true; this.acquires++; return true;
  }
  releaseLock() { this.held = false; this.releases++; }
}

class FakeHttp {
  constructor(lock) { this.lock = lock; this.pages = new Map(); this.calls = []; this.lockViolations = 0; }
  set(url, response) { this.pages.set(url, response); }
  readPage(url, opts) {
    this.calls.push({url, opts});
    if (this.lock.held) this.lockViolations++;
    const r = this.pages.get(url);
    if (r instanceof Error) throw r;
    if (typeof r === 'function') return r(url);
    if (!r) return {status: 404, url, html: ''};
    return Object.assign({url}, r);
  }
}

class FakeProvider {
  constructor(lock) {
    this.lock = lock;
    this.registryVersion = 'REG-FIXTURE-1';
    this.readinessValue = () => ({ready: true, version: this.registryVersion, coverage: {type: 'AUTHORITATIVE_LOOKUP', policy: 'FIXTURE_POLICY_1'}});
    this.resolveFn = symbol => this.found(symbol);
    this.readinessCalls = 0; this.resolveCalls = []; this.lockViolations = 0;
  }
  sourceUrl(symbol) { return 'https://ir.' + symbol.toLowerCase() + '.example.invalid/'; }
  found(symbol, over) {
    return {type: 'FOUND', source: Object.assign({symbol, url: this.sourceUrl(symbol), domain: 'example.invalid', status: 'VERIFIED',
      provenance: {registryVersion: this.registryVersion, ref: 'FIXTURE_REF_' + symbol}}, over || {})};
  }
  notFound(over) {
    return Object.assign({type: 'NOT_FOUND', authoritative: true, registryVersion: this.registryVersion, policy: 'FIXTURE_POLICY_1'}, over || {});
  }
  readiness() { this.readinessCalls++; return this.readinessValue(); }
  resolve(symbol) {
    this.resolveCalls.push(symbol);
    if (this.lock.held) this.lockViolations++;
    return this.resolveFn(symbol);
  }
}

const SCAN_HEADER = ['scan_id', 'trade_date', 'retrieved_at', 'record_type', 'symbol', 'exchange', 'status', 'source_url', 'details_json'];
const EVIDENCE_HEADER = ['evidence_id', 'symbol', 'period_start', 'period_end', 'published_at', 'scope', 'earnings_vnd', 'weighted_shares',
  'share_basis', 'report_url', 'source_location', 'verification_status', 'notes', 'document_id', 'eps_calculated', 'eps_reported', 'parent_profit_vnd'];
const STATUS_HEADER = ['day', 'symbol', 'status', 'http_attempts', 'source_url', 'details'];

function mockDetails(symbol, over) {
  return Object.assign({symbol, board: 'MOCK_BOARD', stage: 'RESEARCH_QUEUE', asOf: '2026-01-02', medianVolume: 60000,
    verification: 'PENDING', url: 'https://market.example.invalid/ohlc', attempts: 0, run: 'fixture-run-001', unknownKeep: 'preserve'}, over || {});
}

// Producer-shaped Market_Scan row (all synthetic).
function mockRow(symbol, o) {
  o = o || {};
  const day = o.day || '2026-01-02';
  const details = o.rawDetails !== undefined ? o.rawDetails : JSON.stringify(mockDetails(symbol, o.details));
  return [
    o.id !== undefined ? o.id : 'SCAN:' + day + ':FINANCE_RESEARCH:' + symbol,
    o.tradeDate !== undefined ? o.tradeDate : day,
    o.retrievedAt !== undefined ? o.retrievedAt : day + ' 19:15:00 +07:00',
    o.kind || 'FINANCE_RESEARCH', o.symbolCell !== undefined ? o.symbolCell : symbol,
    o.exchange !== undefined ? o.exchange : 'MOCK_BOARD', o.status || 'QUEUED',
    o.url !== undefined ? o.url : 'https://market.example.invalid/ohlc', details];
}

const IR_HTML = '<html><body><ul>' +
  '<li><a href="/files/{s}-bctc-q3-hop-nhat.pdf">BCTC hợp nhất Q3</a></li>' +
  '<li><a href="/files/{s}-bctc-q3-rieng.pdf">BCTC riêng Q3</a></li>' +
  '</ul></body></html>';

function irPage(symbol, html) { return {status: 200, html: (html || IR_HTML).replace(/\{s\}/g, symbol.toLowerCase())}; }

function makeEnv(o) {
  o = o || {};
  const book = new FakeBook();
  const lock = new FakeLock();
  book.lock = lock;
  const scanRows = [o.scanHeader || SCAN_HEADER].concat(o.rows || []);
  const scan = book.add('Market_Scan', scanRows);
  const evHeader = o.evidenceHeader || EVIDENCE_HEADER;
  const evidence = book.add('Finance_Evidence', [evHeader].concat(o.evidenceRows || []));
  const status = book.add('Research_Status', [o.statusHeader || STATUS_HEADER].concat(o.statusRows || []));
  const clock = {t: o.start !== undefined ? o.start : Date.UTC(2026, 0, 2, 12, 15, 0)};
  let u = 0;
  const http = new FakeHttp(lock);
  const provider = new FakeProvider(lock);
  const policy = Object.assign({leaseMs: 600000, retryMs: 300000, maxAttempts: 3, runtimeBudgetMs: 300000,
    maxExhaustedWrites: 2, maxHttpCalls: 2, mode: 'SANDBOX',
    lockParticipation: {attested: true, source: 'SYNTHETIC_OFFLINE', writers: ['producer', 'consumer', 'replay']}}, o.policy || {});
  const deps = {scan, evidence, status, lock, flush: () => book.flush(), now: () => clock.t,
    uuid: () => 'LEASE-' + String(++u).padStart(4, '0'), http, provider};
  const env = {book, lock, scan, evidence, status, clock, http, provider, policy, deps,
    advance(ms) { clock.t += ms; },
    step(over) { return globalThis.daG2B1Step_(Object.assign({}, deps, over || {}), env.policy); },
    serveIr(symbol) { http.set(provider.sourceUrl(symbol), irPage(symbol)); },
    scanRow(i) { return scan.cells[i - 1].map(c => c.v); },
    details(i) { return JSON.parse(scan.rawCell(i, 9).v); },
    scanStatus(i) { return scan.rawCell(i, 7).v; },
    findScanRow(id) { for (let r = 2; r <= scan.getLastRow(); r++) if (scan.rawCell(r, 1).v === id) return r; return -1; },
    evidenceRows() { return evidence.cells.slice(1).filter(r => r.some(c => c.v !== '')).map(r => r.map(c => c.v)); },
    evidenceObjects() {
      const h = evidence.cells[0].map(c => c.v);
      return env.evidenceRows().map(r => Object.fromEntries(h.map((k, i) => [k, r[i]])));
    },
    receipts() {
      const h = status.cells[0].map(c => c.v);
      return status.cells.slice(1).filter(r => r.some(c => c.v !== '')).map(r => Object.fromEntries(h.map((k, i) => [k, r[i].v])));
    },
    snapshotAll() { return JSON.stringify([scan.snapshot(), evidence.snapshot(), status.snapshot()]); }
  };
  return env;
}

module.exports = {FakeBook, FakeSheet, FakeLock, FakeHttp, FakeProvider, makeEnv, mockRow, mockDetails, irPage, IR_HTML,
  SCAN_HEADER, EVIDENCE_HEADER, STATUS_HEADER};
