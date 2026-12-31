'use strict';
// Reproducible test command (from the candidate root):
//   <path>\node.exe test\run_tests.js            (all groups)
//   <path>\node.exe test\run_tests.js A F        (selected groups)
const fs = require('node:fs');
const path = require('node:path');
const L = require('./loader');
L.load();
const {runAll, cases} = require('./harness');
for (const g of ['A', 'B', 'C', 'D', 'E', 'F', 'G']) {
  const f = path.join(__dirname, 'cases_' + g + '.js');
  if (fs.existsSync(f)) require(f);
}
const groups = process.argv.slice(2);
(async () => {
  const started = new Date().toISOString();
  const results = await runAll(groups.length ? c => groups.includes(c.group) : null);
  const lines = [];
  const log = s => { lines.push(s); console.log(s); };
  log('G2_B1_ADAPTER_R02 offline test run  node=' + process.version + ' platform=' + process.platform + '/' + process.arch);
  log('started=' + started);
  log('baseline_sha256=' + L.sha256(fs.readFileSync(L.BASELINE_PATH)) + ' (pinned ' + L.PINNED_BASELINE_SHA256 + ')');
  log('adapter_sha256=' + L.sha256(fs.readFileSync(L.ADAPTER_PATH)));
  for (const r of results) log((r.result === 'PASS' ? 'PASS ' : 'FAIL ') + r.group + '/' + r.id + ' - ' + r.title + (r.error ? '\n      ' + r.error : ''));
  const by = {};
  for (const r of results) { by[r.group] = by[r.group] || {pass: 0, fail: 0}; by[r.group][r.result === 'PASS' ? 'pass' : 'fail']++; }
  log('--- summary ---');
  for (const g of Object.keys(by).sort()) log('group ' + g + ': ' + by[g].pass + ' pass, ' + by[g].fail + ' fail');
  const pass = results.filter(r => r.result === 'PASS').length, fail = results.length - pass;
  log('TOTAL: ' + results.length + ' cases, ' + pass + ' pass, ' + fail + ' fail');
  if (!groups.length) {
    const out = path.join(L.ROOT, 'results');
    fs.mkdirSync(out, {recursive: true});
    fs.writeFileSync(path.join(out, 'test_results.json'), JSON.stringify({node: process.version, platform: process.platform, arch: process.arch,
      started, total: results.length, pass, fail, groups: by, results}, null, 1));
    fs.writeFileSync(path.join(out, 'test_run.log'), lines.join('\n') + '\n');
  }
  process.exit(fail ? 1 : 0);
})();
