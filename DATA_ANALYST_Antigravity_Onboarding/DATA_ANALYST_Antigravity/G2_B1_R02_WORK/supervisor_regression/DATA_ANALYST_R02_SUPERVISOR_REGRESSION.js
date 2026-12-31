'use strict';
// Run against a separately extracted candidate (normalize Windows ZIP separators).
// node DATA_ANALYST_R02_SUPERVISOR_REGRESSION.js /absolute/path/to/candidate
// Synthetic only. No network, no Apps Script, no production. Exit 1 if any requirement fails.
const path = require('node:path');
const assert = require('node:assert/strict');
if (!process.argv[2]) throw Error('Supply extracted candidate root');
const root = path.resolve(process.argv[2]);
require(path.join(root,'test','loader.js')).load();
const F = require(path.join(root,'test','fakes.js'));
let fail = 0;
function run(id, fn) { try { fn(); console.log('PASS '+id); } catch(e) { fail++; console.log('FAIL '+id+' '+e.message); } }
run('DEFECT-01 recovery/claim interleaving', () => {
  const env=F.makeEnv({rows:[F.mockRow('MOCK01'),F.mockRow('MOCK02')]});
  env.serveIr('MOCK01'); env.serveIr('MOCK02');
  let nested; const orig=env.provider.readinessValue;
  env.provider.readinessValue=()=>{env.provider.readinessValue=orig; env.book.addFault({sheet:'Finance_Evidence',op:'setValues',nth:1,mode:'THROW_BEFORE'}); nested=env.step(); env.book.clearFaults(); return orig();};
  const outer=env.step();
  console.log(JSON.stringify({nested,outer,statuses:[env.scanStatus(2),env.scanStatus(3)],http:env.http.calls.length}));
  assert.equal(nested.status,'COMMIT_PENDING','fixture must create durable pending intent');
  assert.equal(env.scanStatus(3),'QUEUED','second job must not be claimed ahead of unresolved pending');
  assert.equal(env.http.calls.length,1,'no new discovery before recovery');
});
run('DEFECT-02 elapsed budget before claim',()=>{
  const env=F.makeEnv({rows:[F.mockRow('MOCK01')]});env.serveIr('MOCK01');
  const orig=env.provider.readinessValue;env.provider.readinessValue=()=>{env.advance(env.policy.runtimeBudgetMs+1);return orig();};
  const result=env.step();console.log(JSON.stringify({result,status:env.scanStatus(2),http:env.http.calls.length}));
  assert.equal(env.scanStatus(2),'QUEUED');assert.equal(env.http.calls.length,0);assert.equal(env.book.appliedWrites().length,0);
});
run('DEFECT-03 safe provenance reference persistence',()=>{
  const env=F.makeEnv({rows:[F.mockRow('MOCK01')]});env.serveIr('MOCK01');
  const ref='UNIQUE_SAFE_PROVENANCE_REF_123';
  env.provider.resolveFn=s=>env.provider.found(s,{provenance:{registryVersion:env.provider.registryVersion,ref}});
  const result=env.step();console.log(JSON.stringify({result,receipts:env.receipts()}));
  assert.equal(env.receipts().length,1); assert.ok(env.receipts()[0].details.includes(ref),'receipt must retain safe provenance reference');
});
console.log('TOTAL: '+(3-fail)+'/3 PASS');process.exitCode=fail?1:0;
