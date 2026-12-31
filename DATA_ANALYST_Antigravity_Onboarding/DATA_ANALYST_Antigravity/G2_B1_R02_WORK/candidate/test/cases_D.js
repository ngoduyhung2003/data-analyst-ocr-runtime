'use strict';
const {test} = require('./harness');
const {assert, F, IR, DOC_HN, DOC_RG, jobId, evRow} = require('./util');
const {mockRow} = F;

const G = 'D';

test(G, 'D01', 'Finance_Evidence reordered headers + extra columns + legacy rows preserved; no financial fields written', () => {
  const reordered = ['notes', 'verification_status', 'custom_extra_col', 'report_url', 'symbol',
    'evidence_id', 'scope', 'source_location', 'period_end', 'published_at', 'earnings_vnd', 'parent_profit_vnd'];
  const legacy = evRow(reordered, {
    evidence_id: 'LEGACY-0001', symbol: 'OLD01', report_url: 'https://legacy.example.invalid/old.pdf',
    verification_status: 'VERIFIED', scope: 'CONSOLIDATED', source_location: 'https://legacy.example.invalid/',
    period_end: '2025-12-31', published_at: '2026-01-15', earnings_vnd: 123456789, parent_profit_vnd: 987654321,
    notes: 'legacy-note', custom_extra_col: 'keep-me'
  });
  const env = F.makeEnv({rows: [mockRow('MOCK01')], evidenceHeader: reordered, evidenceRows: [legacy]});
  env.serveIr('MOCK01');
  const r = env.step();
  assert.equal(r.code, 'FINISHED'); assert.equal(r.status, 'NEEDS_REVIEW');
  assert.equal(r.newCount, 2); assert.equal(r.reuseCount, 0);
  const ev = env.evidenceObjects();
  assert.equal(ev.length, 3);
  assert.deepEqual(ev[0], Object.fromEntries(reordered.map((k, i) => [k, legacy[i]])), 'legacy row unchanged');
  for (const row of ev.slice(1)) {
    assert.equal(row.symbol, 'MOCK01');
    assert.equal(row.verification_status, 'PENDING');
    assert.equal(row.period_end, ''); assert.equal(row.published_at, '');
    assert.equal(row.earnings_vnd, ''); assert.equal(row.parent_profit_vnd, '');
    assert.equal(row.custom_extra_col, '');
    assert.equal(JSON.parse(row.notes).scopeBasis, 'LINK_LABEL_ONLY');
  }
});

test(G, 'D02', 'S1 discovers U -> external authorized upgrade to VERIFIED -> S2 discovers U: 1 unchanged VERIFIED evidence, 2 exact receipts, S2 stays NEEDS_REVIEW (not DONE)', () => {
  const s1 = mockRow('MOCK01', {day: '2026-01-02'});
  const s2 = mockRow('MOCK01', {day: '2026-01-03', details: {asOf: '2026-01-03'}});
  const env = F.makeEnv({rows: [s1, s2]});
  env.http.set(IR('MOCK01'), {
    status: 200,
    html: '<html><body><a href="/files/mock01-bctc-q3-hop-nhat.pdf">BCTC hop nhat Q3</a></body></html>'
  });
  const r1 = env.step();
  assert.equal(r1.code, 'FINISHED'); assert.equal(r1.status, 'NEEDS_REVIEW');
  assert.equal(r1.newCount, 1); assert.equal(r1.reuseCount, 0);
  assert.equal(env.evidenceRows().length, 1);

  // External authorized fixture upgrades U to VERIFIED with financial fields populated
  const evIdx = env.evidence.cells[0].map(c => c.v);
  const setCol = (name, val) => env.evidence.setRaw(2, evIdx.indexOf(name) + 1, val);
  setCol('verification_status', 'VERIFIED');
  setCol('period_end', '2025-09-30');
  setCol('published_at', '2025-10-20');
  setCol('earnings_vnd', 500000000000);
  setCol('document_id', 'DOC-SYNTH-001');
  const upgradedSnapshot = JSON.stringify(env.evidence.cells[1]);

  // S2 discovers the same URL with a different label/scope hint (non-immutable observation fields)
  env.http.set(IR('MOCK01'), {
    status: 200,
    html: '<html><body><a href="/files/mock01-bctc-q3-hop-nhat.pdf">BCTC rieng Q3 updated label</a></body></html>'
  });
  const r2 = env.step();
  assert.equal(r2.code, 'FINISHED');
  assert.equal(r2.status, 'NEEDS_REVIEW', 'reusing VERIFIED evidence must NOT authorize DONE');
  assert.equal(r2.newCount, 0); assert.equal(r2.reuseCount, 1);
  assert.equal(env.evidenceRows().length, 1, 'exactly one evidence row');
  assert.equal(JSON.stringify(env.evidence.cells[1]), upgradedSnapshot, 'existing VERIFIED evidence untouched, no downgrade');

  const rc = env.receipts();
  assert.equal(rc.length, 2, 'two exact receipts');
  const env1 = JSON.parse(rc[0].details), env2 = JSON.parse(rc[1].details);
  assert.equal(env1.jobId, jobId('MOCK01', '2026-01-02')); assert.equal(env1.count, 1); assert.equal(env1.observations[0].reuse, false);
  assert.equal(env2.jobId, jobId('MOCK01', '2026-01-03')); assert.equal(env2.count, 1); assert.equal(env2.observations[0].reuse, true);
  assert.equal(env2.observations[0].label, 'bctc rieng q3 updated label', 'new observation provenance stored in receipt');
});

test(G, 'D03', 'S3 incompatible identity pre-journal -> 0 journal/evidence/receipt writes, transient policy applied, S4 can still claim when eligible', () => {
  const s3Url = DOC_HN('MOCK03');
  const s3Id = globalThis.daG2B1DiscoveryId_('MOCK03', s3Url);
  // Pre-seed incompatible collision: same evidence_id but different symbol
  const badEv = evRow(F.EVIDENCE_HEADER, {
    evidence_id: s3Id, symbol: 'OTHER_SYM', report_url: s3Url,
    verification_status: 'PENDING', scope: 'CONSOLIDATED', source_location: IR('OTHER_SYM'), notes: '{}'
  });
  const env = F.makeEnv({rows: [mockRow('MOCK03'), mockRow('MOCK04')], evidenceRows: [badEv]});
  env.serveIr('MOCK03'); env.serveIr('MOCK04');

  const r3 = env.step();
  assert.equal(r3.code, 'FINISHED');
  assert.equal(r3.status, 'QUEUED', 'actual committed status reported (not core NEEDS_REVIEW)');
  assert.equal(r3.mode, 'PRE_JOURNAL_REFUSAL');
  assert.equal(r3.reason, 'EVIDENCE_ID_COLLISION');
  assert.equal(r3.durable, false);
  assert.equal(env.scanStatus(2), 'QUEUED');
  assert.equal(env.details(2).attempts, 1);
  assert.match(env.details(2).reason, /COMMIT_PLAN_REFUSED:EVIDENCE_ID_COLLISION/);
  assert.ok(!('commit' in env.details(2)));
  assert.ok(env.book.log.every(w => !JSON.stringify(w.values).includes('COMMIT_PENDING')), 'no COMMIT_PENDING written');
  assert.equal(env.evidenceRows().length, 1, 'no evidence written');
  assert.equal(env.receipts().length, 0, 'no receipt written');

  // S4 is NOT globally blocked by S3's pre-journal refusal
  const r4 = env.step();
  assert.equal(r4.code, 'FINISHED');
  assert.equal(r4.jobId, jobId('MOCK04'));
  assert.equal(r4.status, 'NEEDS_REVIEW');
  assert.equal(env.scanStatus(3), 'NEEDS_REVIEW');
  assert.equal(env.evidenceRows().length, 3);
  assert.equal(env.receipts().length, 1);
});

test(G, 'D04', 'Pre-journal refusal reaches maxAttempts -> FAILED with 0 journal/evidence/receipt', () => {
  const u = DOC_HN('MOCK03');
  const badEv = evRow(F.EVIDENCE_HEADER, {
    evidence_id: 'UNMAPPED-ID-99', symbol: 'MOCK03', report_url: u,
    verification_status: 'PENDING', scope: 'CONSOLIDATED', source_location: IR('MOCK03'), notes: '{}'
  });
  const env = F.makeEnv({rows: [mockRow('MOCK03', {details: {attempts: 2}})], evidenceRows: [badEv], policy: {maxAttempts: 3}});
  env.serveIr('MOCK03');
  const r = env.step();
  assert.equal(r.code, 'FINISHED'); assert.equal(r.status, 'FAILED'); assert.equal(r.mode, 'PRE_JOURNAL_REFUSAL');
  assert.equal(r.reason, 'EVIDENCE_LEGACY_ID_UNMAPPED');
  assert.equal(env.scanStatus(2), 'FAILED'); assert.equal(env.details(2).attempts, 3); assert.equal(env.details(2).retryAt, 0);
  assert.equal(env.receipts().length, 0); assert.equal(env.evidenceRows().length, 1);
});

test(G, 'D05', 'Legacy ID with documented mapping pattern is reused unambiguously; unmapped legacy ID fails pre-journal', () => {
  const u = DOC_HN('MOCK01');
  const leg = evRow(F.EVIDENCE_HEADER, {
    evidence_id: 'LEG_2025_001', symbol: 'MOCK01', report_url: u,
    verification_status: 'UNVERIFIED', scope: 'CONSOLIDATED', source_location: IR('MOCK01'), notes: '{"legacy":true}'
  });
  const env = F.makeEnv({
    rows: [mockRow('MOCK01')],
    evidenceRows: [leg],
    policy: {legacyIdPatterns: ['^LEG_\\d{4}_\\d+$']}
  });
  env.serveIr('MOCK01');
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW');
  assert.equal(r.reuseCount, 1); assert.equal(r.newCount, 1);
  assert.equal(env.evidenceRows().length, 2, '1 reused legacy + 1 new');
  const rcEnv = JSON.parse(env.receipts()[0].details);
  assert.equal(rcEnv.count, 2, 'count includes reused + new');
  assert.ok(rcEnv.observations.some(o => o.evidence_id === 'LEG_2025_001' && o.reuse === true));
  assert.equal(env.evidenceObjects()[0].verification_status, 'UNVERIFIED', 'legacy status unchanged');
});

test(G, 'D06', 'Multiple/ambiguous identities, unsupported status, and whitespace-ambiguous encoding fail closed pre-journal', () => {
  const u = DOC_HN('MOCK01');
  const id = globalThis.daG2B1DiscoveryId_('MOCK01', u);
  const cases = [
    ['duplicate physical rows for same identity', [
      evRow(F.EVIDENCE_HEADER, {evidence_id: 'LEG_1', symbol: 'MOCK01', report_url: u, verification_status: 'PENDING'}),
      evRow(F.EVIDENCE_HEADER, {evidence_id: 'LEG_2', symbol: 'MOCK01', report_url: u, verification_status: 'PENDING'})
    ], 'EVIDENCE_IDENTITY_DUPLICATE'],
    ['duplicate physical rows for same evidence_id', [
      evRow(F.EVIDENCE_HEADER, {evidence_id: id, symbol: 'MOCK01', report_url: u, verification_status: 'PENDING'}),
      evRow(F.EVIDENCE_HEADER, {evidence_id: id, symbol: 'MOCK01', report_url: u, verification_status: 'PENDING'})
    ], 'EVIDENCE_ID_DUPLICATE'],
    ['unsupported verification_status', [
      evRow(F.EVIDENCE_HEADER, {evidence_id: id, symbol: 'MOCK01', report_url: u, verification_status: 'REJECTED_LEGACY'})
    ], 'EVIDENCE_STATUS_UNSUPPORTED'],
    ['whitespace-ambiguous encoding on URL', [
      evRow(F.EVIDENCE_HEADER, {evidence_id: id, symbol: 'MOCK01', report_url: ' ' + u + ' ', verification_status: 'PENDING'})
    ], 'EVIDENCE_ENCODING_AMBIGUOUS'],
    ['whitespace-ambiguous encoding on symbol', [
      evRow(F.EVIDENCE_HEADER, {evidence_id: id, symbol: ' MOCK01', report_url: u, verification_status: 'PENDING'})
    ], 'EVIDENCE_ENCODING_AMBIGUOUS']
  ];
  for (const [name, evRows, expected] of cases) {
    const env = F.makeEnv({rows: [mockRow('MOCK01')], evidenceRows: evRows});
    env.serveIr('MOCK01');
    const r = env.step();
    assert.equal(r.mode, 'PRE_JOURNAL_REFUSAL', name);
    assert.equal(r.reason, expected, name);
    assert.equal(env.scanStatus(2), 'QUEUED', name);
    assert.equal(env.receipts().length, 0, name);
    assert.equal(env.evidenceRows().length, evRows.length, name + ': no evidence added');
  }
});

test(G, 'D07', 'Canonical URL preserves meaningful query parameters (distinct query params = distinct discovery_id, no broad equivalence)', () => {
  const u1 = 'https://ir.mock01.example.invalid/download?doc=bctc&q=1&file=a.pdf';
  const u2 = 'https://ir.mock01.example.invalid/download?doc=bctc&q=2&file=a.pdf';
  const id1 = globalThis.daG2B1DiscoveryId_('MOCK01', u1);
  const id2 = globalThis.daG2B1DiscoveryId_('MOCK01', u2);
  assert.notEqual(id1, id2);
  assert.equal(id1, globalThis.daG2B1DiscoveryId_('MOCK01', u1), 'deterministic');
  const env = F.makeEnv({rows: [mockRow('MOCK01')]});
  env.http.set(IR('MOCK01'), {
    status: 200,
    html: '<a href="/download?doc=bctc&amp;q=1&amp;file=a.pdf">BCTC hop nhat Q1</a>' +
          '<a href="/download?doc=bctc&amp;q=2&amp;file=a.pdf">BCTC hop nhat Q2</a>'
  });
  const r = env.step();
  assert.equal(r.status, 'NEEDS_REVIEW'); assert.equal(r.newCount, 2);
  assert.deepEqual(env.evidenceObjects().map(e => e.report_url), [u1, u2]);
});

test(G, 'D08', 'Journal size exceeding maxJournalChars is refused pre-journal (no COMMIT_PENDING written)', () => {
  const env = F.makeEnv({rows: [mockRow('MOCK01')], policy: {maxJournalChars: 1000}});
  env.serveIr('MOCK01');
  const r = env.step();
  assert.equal(r.mode, 'PRE_JOURNAL_REFUSAL'); assert.equal(r.reason, 'COMMIT_TOO_LARGE');
  assert.equal(env.scanStatus(2), 'QUEUED');
  assert.equal(env.evidenceRows().length, 0); assert.equal(env.receipts().length, 0);
});
