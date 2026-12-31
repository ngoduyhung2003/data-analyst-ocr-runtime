"""Replay minimal offline-only changes to the pinned adapter; does not edit baseline."""
from pathlib import Path
import difflib
root=Path(__file__).resolve().parents[1]
base=(root/'baseline/test/pinned/G2B1Adapter.gs').read_text()
s=base
def replace(a,b):
 global s
 assert s.count(a)==1,a
 s=s.replace(a,b)
replace("function daG2B1Step_(deps, rawPolicy) {","""function daG2B1Step_(deps, rawPolicy) {
  if (!deps || !deps.irxFence || !rawPolicy || rawPolicy.mode !== 'SANDBOX')
    return daG2B1Result_('CONFIG_REFUSED', {reason:'IRX_OFFLINE_ONLY'});
""")
replace("cur[3] !== row.kind || cur[4] !== row.symbol || cur[6]", "cur[3] !== row.kind || cur[4] !== row.symbol || cur[5] !== row.exchange || cur[6]")
replace("let reason = daG2B1Admit_(r, ctx);","""let reason = daG2B1Admit_(r, ctx);
        if (!reason && ctx.ready && r.kind === 'FINANCE_RESEARCH' && ['QUEUED','PROCESSING'].includes(r.status))
          reason = ctx.irxFence.checkRow(r,ctx.ready);""")
replace("return raw.write(row, status, details);","""if (ctx.ready && row.kind === 'FINANCE_RESEARCH') {
        const hits=raw.rows().filter(x=>x.id===row.id);
        const cur=hits[0];
        if (hits.length!==1 || cur.status!==row.status || cur.details!==row.details ||
            cur.exchange!==row.exchange || ctx.irxFence.checkRow(cur,ctx.ready))
          throw daG2B1Err_('WRITE_REFUSED','IRX_IDENTITY_OR_FRESHNESS');
      }
      return raw.write(row, status, details);""")
replace("const ctx = {policy, now: deps.now, ready: null, firstRefusals: null};", "const ctx = {policy, now: deps.now, ready: null, firstRefusals: null, irxFence:deps.irxFence};")
replace("return pending ? daB21Apply_(guarded, io, pending.id) : 'CLEAR';","""if (pending) throw Error('COMMIT_IRX_RECONCILIATION_REQUIRED');
      return 'CLEAR';""")
replace("const res = daB21Apply_(guarded, io, pending.id);","const res = (()=>{throw Error('COMMIT_IRX_RECONCILIATION_REQUIRED');})();")
replace("try { typed = daG2B1ValidateOutcome_(deps.provider.resolve(job.symbol), job, ready); }","""try {
      const outcome = raw.locked(()=>{
        const rows=raw.rows().filter(r=>r.id===job.id), r=rows[0];
        if (rows.length!==1 || r.status!=='PROCESSING' ||
            JSON.parse(r.details).leaseId!==job.leaseId || JSON.parse(r.details).leaseUntil<=deps.now())
          return {type:'UNAVAILABLE',reason:'IRX_LEASE_INVALID'};
        return deps.irxFence.resolveRow(r,ready);
      });
      typed=daG2B1ValidateOutcome_(outcome,job,ready);
    }""")
# Revalidate the current, in-invocation journal before evidence/status writes.
replace("const io = daG2B1Io_(pctx, guarded);","""const baseIo = daG2B1Io_(pctx, guarded);
  let authorizedCommit = null;
  function checkCommit() {
    if (!authorizedCommit || !ctx.ready) throw Error('COMMIT_IRX_RECONCILIATION_REQUIRED');
    const hits=raw.rows().filter(r=>r.id===authorizedCommit.id), r=hits[0];
    if (hits.length!==1 || r.status!=='COMMIT_PENDING' || r.details!==authorizedCommit.details ||
        ctx.irxFence.checkRow(r,ctx.ready)) throw Error('COMMIT_IRX_BINDING_CHANGED');
  }
  const io=Object.assign({},baseIo,{
    insertEvidenceIfAbsent(item){checkCommit();return baseIo.insertEvidenceIfAbsent(item);},
    putResearchStatus(job,reason,count){checkCommit();return baseIo.putResearchStatus(job,reason,count);}
  });""")
replace("guarded.write(row, 'COMMIT_PENDING', plan.journal);","""guarded.write(row, 'COMMIT_PENDING', plan.journal);
      authorizedCommit={id:row.id,details:JSON.stringify(plan.journal)};""")
replace("    if (found.error) {","""    // Cache failure cannot authorize a success or a negative result.
    if (found.error) { 
      staged = null;
      unavailable = 'IRX_CACHE_UNAVAILABLE';
      return {kind:'transient'};
    }
    if (found.error) {""")
# Avoid dead duplicate branch; preserve only fail-closed handling.
replace("""    if (found.error) { 
      staged = null;
      unavailable = 'IRX_CACHE_UNAVAILABLE';
      return {kind:'transient'};
    }
    if (found.error) {
      staged.reason = found.error;
      return {kind: found.transient ? 'transient' : 'unverified'};
    }""","""    if (found.error) {
      staged = null;
      unavailable = 'IRX_CACHE_UNAVAILABLE';
      return {kind:'transient'};
    }""")
replace("""      if (e && e.g2b1Code === 'RUNTIME_BUDGET_EXCEEDED') {
        staged = null;
        unavailable = 'RUNTIME_BUDGET_EXCEEDED';
      }""","""      staged = null;
      unavailable = e && e.g2b1Code === 'RUNTIME_BUDGET_EXCEEDED' ? 'RUNTIME_BUDGET_EXCEEDED' : 'IRX_CACHE_UNAVAILABLE';""")
s=s.replace('} // baseline semantics retained: journaled transient (except adapter budget cutoff)','} // offline cache failure never stages a journal')
out=root/'src/G2B1Adapter.IRX_R02_ISOLATED.gs'
out.write_text(s)
(root/'docs/adapter.patch').write_text(''.join(difflib.unified_diff(base.splitlines(True),s.splitlines(True),fromfile='G2B1Adapter.gs',tofile=out.name)))
