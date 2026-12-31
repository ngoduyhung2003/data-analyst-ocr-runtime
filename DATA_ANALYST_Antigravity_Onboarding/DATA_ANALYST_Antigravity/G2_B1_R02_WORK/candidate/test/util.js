'use strict';
const assert = require('node:assert/strict');
const F = require('./fakes');

const IR = s => 'https://ir.' + s.toLowerCase() + '.example.invalid/';
const DOC_HN = s => IR(s) + 'files/' + s.toLowerCase() + '-bctc-q3-hop-nhat.pdf';
const DOC_RG = s => IR(s) + 'files/' + s.toLowerCase() + '-bctc-q3-rieng.pdf';
const jobId = (s, day) => 'SCAN:' + (day || '2026-01-02') + ':FINANCE_RESEARCH:' + s;

// Test-side canonical JSON (independent implementation from the adapter).
function canon(v) {
  if (Array.isArray(v)) return '[' + v.map(canon).join(',') + ']';
  if (v && typeof v === 'object') return '{' + Object.keys(v).sort().map(k => JSON.stringify(k) + ':' + canon(v[k])).join(',') + '}';
  return JSON.stringify(v);
}

function noEffects(env, before, label) {
  assert.equal(env.book.appliedWrites().length, 0, (label || '') + ' expected 0 writes');
  assert.equal(env.http.calls.length, 0, (label || '') + ' expected 0 http');
  assert.equal(env.snapshotAll(), before, (label || '') + ' sheets must be unchanged');
}

function rowIndex(env, symbol, day) { return env.findScanRow(jobId(symbol, day)); }

// Drive steps until IDLE or max; returns all results.
function drain(env, max) {
  const out = [];
  for (let i = 0; i < (max || 8); i++) {
    const r = env.step();
    out.push(r);
    if (r.code === 'IDLE') break;
  }
  return out;
}

// Builds a durable COMMIT_PENDING via an injected fault, returns {env, first}.
function pendingEnv(extra, fault) {
  const env = F.makeEnv(Object.assign({rows: [F.mockRow('MOCK01'), F.mockRow('MOCK02')]}, extra || {}));
  env.serveIr('MOCK01'); env.serveIr('MOCK02');
  env.book.addFault(fault || {sheet: 'Finance_Evidence', op: 'setValues', nth: 1, mode: 'THROW_BEFORE'});
  const first = env.step();
  env.book.clearFaults();
  return {env, first};
}

function evRow(header, obj) { return header.map(h => (obj[h] === undefined ? '' : obj[h])); }

module.exports = {assert, F, IR, DOC_HN, DOC_RG, jobId, canon, noEffects, rowIndex, drain, pendingEnv, evRow};
