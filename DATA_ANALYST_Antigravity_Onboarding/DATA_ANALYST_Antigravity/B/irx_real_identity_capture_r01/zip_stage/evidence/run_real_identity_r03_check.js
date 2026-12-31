
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { createSnapshot, readSnapshot, sha } = require('./src/proof_store');
const { openProvider } = require('./src/provider');
const { canonical } = require('./r02/src/registry');

const work = path.resolve('..');
const cap = path.join(work, 'captured_raw');
const hnxBytes = fs.readFileSync(path.join(cap, '05_hnx_profile_ceo.html'));
const vsdcBytes = fs.readFileSync(path.join(cap, '06_vsdc_ad1_196270.html'));
const irBytes = fs.readFileSync(path.join(cap, '04_issuer_ir_ceo.html'));

const out = { contract_checks: {}, b4_check: {}, snapshot_receipt: null };

// A. Check R03 MAX object limit (2,000,000 B) against real Issuer IR HTML (2,174,106 B)
try {
  createSnapshot(path.join(work, 'tmp_oversize.sqlite'), [{ role: 'ARCHIVE_REFERENCE', digest: sha(irBytes), bytes: irBytes }], [], 'HISTORICAL_QUARANTINE');
  out.contract_checks.ir_html_oversize_2mb = 'UNEXPECTED_PASS';
} catch (e) {
  out.contract_checks.ir_html_oversize_2mb = 'REFUSED_AS_EXPECTED:' + e.message;
  try { fs.unlinkSync(path.join(work, 'tmp_oversize.sqlite')); } catch {}
}

// B. Check R03 refusal to promote real CEO with issuerId="0101183550" in HISTORICAL_QUARANTINE
const nowMs = Date.now();
const hnxDigest = sha(hnxBytes);
const vsdcDigest = sha(vsdcBytes);
const irMetaObj = Buffer.from(canonical({
  schema: 'IRX_REAL_CAPTURE_OBSERVATION_R01',
  issuer: { symbol: 'CEO', exchange: 'HNX', issuerId: '0101183550', isin: 'VN000000CEO3', name: 'Công ty cổ phần Tập đoàn C.E.O' },
  ir_portal_capture: {
    url: 'https://ceogroup.com.vn/thong-tin-tai-chinh/',
    http_status: 200,
    content_type: 'text/html; charset=UTF-8',
    bytes: irBytes.length,
    sha256: sha(irBytes),
    exceeds_r03_max_object_bytes: irBytes.length > 2000000
  }
}));
const irMetaDigest = sha(irMetaObj);
const profileRef = 'HNX1:' + hnxDigest;

try {
  createSnapshot(
    path.join(work, 'tmp_promote.sqlite'),
    [
      { role: 'HISTORICAL_PROFILE', digest: hnxDigest, bytes: hnxBytes },
      { role: 'DIRECTORY_OBSERVATION', digest: vsdcDigest, bytes: vsdcBytes },
    ],
    [{ symbol: 'CEO', exchange: 'HNX', name: 'Công ty cổ phần Tập đoàn C.E.O', issuerId: '0101183550', state: 'VERIFIED', directoryRef: vsdcDigest, sourceRef: hnxDigest, profileRef: null, captureAt: nowMs }],
    'HISTORICAL_QUARANTINE'
  );
  out.contract_checks.promote_in_quarantine = 'UNEXPECTED_PASS';
} catch (e) {
  out.contract_checks.promote_in_quarantine = 'REFUSED_AS_EXPECTED:' + e.message;
  try { fs.unlinkSync(path.join(work, 'tmp_promote.sqlite')); } catch {}
}

// C. Check R03 refusal of real objects in SYNTHETIC_OFFLINE mode
try {
  createSnapshot(
    path.join(work, 'tmp_synth.sqlite'),
    [
      { role: 'DIRECTORY_OBSERVATION', digest: vsdcDigest, bytes: vsdcBytes },
      { role: 'ARCHIVE_REFERENCE', digest: hnxDigest, bytes: hnxBytes },
    ],
    [],
    'SYNTHETIC_OFFLINE'
  );
  out.contract_checks.real_in_synthetic_mode = 'UNEXPECTED_PASS';
} catch (e) {
  out.contract_checks.real_in_synthetic_mode = 'REFUSED_AS_EXPECTED:' + e.message;
  try { fs.unlinkSync(path.join(work, 'tmp_synth.sqlite')); } catch {}
}

// D. Valid isolated R03 Proof Store ingestion in HISTORICAL_QUARANTINE (preserving R03 contract untouched!)
const dbPath = path.join(work, 'CEO_REAL_IDENTITY_PROOF_STORE_R03_ISOLATED.sqlite');
const objects = [
  { role: 'HISTORICAL_PROFILE', digest: hnxDigest, bytes: hnxBytes },
  { role: 'DIRECTORY_OBSERVATION', digest: vsdcDigest, bytes: vsdcBytes },
  { role: 'ARCHIVE_REFERENCE', digest: irMetaDigest, bytes: irMetaObj },
];
const records = [{
  symbol: 'CEO',
  exchange: 'HNX',
  name: 'Công ty cổ phần Tập đoàn C.E.O',
  issuerId: null,
  state: 'QUARANTINE',
  directoryRef: null,
  sourceRef: hnxDigest,
  profileRef,
  captureAt: nowMs,
}];
const receipt = createSnapshot(dbPath, objects, records, 'HISTORICAL_QUARANTINE');
out.snapshot_receipt = receipt;

// E. Verify readSnapshot with valid pin, missing pin, wrong pin, and openProvider fail-closed
const snap = readSnapshot(dbPath, receipt.snapshotSha256);
out.contract_checks.readSnapshot_valid_pin = (snap.objects.size === 3 && snap.manifest.records.length === 1 && snap.manifest.records[0].symbol === 'CEO');
try { readSnapshot(dbPath, undefined); out.contract_checks.missing_pin = 'UNEXPECTED_PASS'; } catch (e) { out.contract_checks.missing_pin = 'REFUSED_AS_EXPECTED:' + e.message; }
try { readSnapshot(dbPath, '0'.repeat(64)); out.contract_checks.wrong_pin = 'UNEXPECTED_PASS'; } catch (e) { out.contract_checks.wrong_pin = 'REFUSED_AS_EXPECTED:' + e.message; }
const prov = openProvider({ db: dbPath, pin: receipt.snapshotSha256, mode: 'HISTORICAL_QUARANTINE', now: () => nowMs, ttlMs: 86400000 });
out.contract_checks.openProvider_quarantine = { ok: prov.ok, reason: prov.reason, ready: prov.provider.readiness().ready, resolve_CEO: prov.provider.resolve('CEO') };

// F. Check existing B.4 parser daB4Documents_ on actual captured ceogroup.com.vn HTML (in-memory, 0 network)
const ctx = vm.createContext({});
for (const n of ['BIntegrationSandbox.core.gs', 'G2B1Adapter.gs']) {
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'r02/baseline/test/pinned', n), 'utf8'), ctx, { filename: n });
}
const b4 = ctx.daB4Documents_(
  { symbol: 'CEO', url: 'https://ceogroup.com.vn/thong-tin-tai-chinh/', domain: 'ceogroup.com.vn', status: 'VERIFIED' },
  { readPage: u => ({ status: 200, url: u, html: irBytes.toString('utf8') }) }
);
out.b4_check = { error: b4.error || null, doc_count: (b4.docs || []).length, sample_docs: (b4.docs || []).slice(0, 3) };

console.log(JSON.stringify(out, null, 2));
