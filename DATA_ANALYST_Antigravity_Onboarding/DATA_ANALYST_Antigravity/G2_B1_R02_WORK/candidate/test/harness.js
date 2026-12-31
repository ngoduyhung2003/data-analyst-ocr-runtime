'use strict';
// Minimal test harness: records every case with PASS/FAIL, no skipping, no invented results.
const cases = [];
function test(group, id, title, fn) { cases.push({group, id, title, fn}); }
async function runAll(filter) {
  const results = [];
  for (const c of cases) {
    if (filter && !filter(c)) continue;
    const t0 = Date.now();
    try { await c.fn(); results.push({group: c.group, id: c.id, title: c.title, result: 'PASS', ms: Date.now() - t0}); }
    catch (e) { results.push({group: c.group, id: c.id, title: c.title, result: 'FAIL', error: String(e && e.stack ? e.stack : e).split('\n').slice(0, 6).join(' | '), ms: Date.now() - t0}); }
  }
  return results;
}
module.exports = {test, runAll, cases};
