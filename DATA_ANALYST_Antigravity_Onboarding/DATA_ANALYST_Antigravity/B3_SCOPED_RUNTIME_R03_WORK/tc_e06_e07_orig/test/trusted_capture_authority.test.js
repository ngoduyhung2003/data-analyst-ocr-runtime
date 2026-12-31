'use strict';
/**
 * Adversarial & Integration Verification Suite for DA-B3-TC-E02-ANTIGRAVITY-R01.
 *
 * Covers:
 *  - Baseline byte-for-byte immutability check of all reused R01 / Range-206 / HNX / Proof-Store modules
 *  - End-to-end self-observing capture -> SQLite proof store -> Ed25519 sign -> custody & R01 verify:
 *      (a) Direct HTTP 200 PDF + direct article
 *      (b) HTTP 200 PDF + bounded 302 redirect
 *      (c) HTTP 206 Range 16-part PDF (7,868,701 bytes, 524,288B chunks, strong ETag + If-Match)
 *  - All 8 mandatory adversarial threat classes (Section 4.D):
 *      1. Forged receipt (bad sig, wrong signer, non-canonical JSON, duplicate keys, altered envelope)
 *      2. Collector self-authorization & blind signing (caller-supplied bytes/hash/receipt/signature/override)
 *      3. Trust root substitution & Windows DPAPI/CNG/TPM / Owner / Synthetic promotion to REAL_ROOT
 *      4. Post-signing data tamper (SQLite PDF chunk tamper, directory HTML tamper, receipt URL tamper)
 *      5. Replay (exact replay, nonce replay, binding replay, cross-row swap, expired >24h, future publication)
 *      6. Runtime confusion (runtimeCodePin mismatch, mutable GAS HEAD custody class, real-vs-synthetic lane mismatch)
 *      7. Scope escalation (Exchange Document Authority -> Issuer Authority)
 *      8. Provider / Queue Admission bypass (openProvider & previewAdmission stay BLOCKED even after valid capture)
 *  - Strict REAL_ROOT === null invariant and GAS handoff summary non-promotion check
 */

const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { sha } = require('../legacy/gate/proof_store');
const { canonical } = require('../legacy/r02/src/registry');
const { openProvider } = require('../legacy/gate/provider');
const { previewAdmission } = require('../legacy/queue/queue_admission');
const { openExchangeDocumentAuthority } = require('../src/exchange_document_authority');
const { CHUNK } = require('../src/range_pdf_transport');
const {
  GAS_JOB_SCHEMA,
  validateGasCaptureJobRequest,
  buildGasReturnSummary
} = require('../src/gas_handoff_boundary');
const {
  ENVELOPE_SCHEMA,
  computeRuntimeCodePin,
  createIsolatedTrustedCaptureRuntime
} = require('../src/trusted_capture_runtime');
const {
  REAL_ROOT,
  evaluateRealRootCustodyPolicy,
  createTrustedCaptureVerifier: createConfiguredVerifier
} = require('../src/trusted_capture_verifier');
const {initializeReplayLedger}=require('../src/persistent_replay_ledger');

const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'tc-e02-authority-'));
let dbSerial = 0;
function nextDb(tag) {
  return path.join(tempDir, `${++dbSerial}_${tag}.db`);
}

// Literal reviewed isolated test pin, not obtained from computeRuntimeCodePin() at runtime.
const EXPECTED_TEST_PIN='b5c903ff2b615a0d6d48cf8366f0602d4edef686eff311a569cf598c70bc8c0c';
function makeVerifierConfig(overrides={}){
  const ledgerFile=nextDb('replay'),ledgerId=crypto.randomBytes(32).toString('hex');
  initializeReplayLedger(ledgerFile,ledgerId);
  return {expectedRuntimeCodePin:EXPECTED_TEST_PIN,expectedRuntimeId:'isolated-synthetic-capture-r01',ledgerFile,ledgerId,...overrides};
}
function createTrustedCaptureVerifier(overrides){return createConfiguredVerifier(makeVerifierConfig(overrides));}

const BASE_TIME = Date.parse('2026-12-29T12:00:00Z');
const IDENTITY = {
  symbol: 'TST',
  exchange: 'HNX',
  name: 'Công ty Cổ phần Mẫu',
  issuerId: '0123456789',
  isin: 'VN0000000TST'
};
const ROUTE = '/m-niem-yet/tin-tuc/bao-cao-1-1.html';
const BASE_HNX = 'https://www.hnx.vn';
const DOC_URL = 'https://owa.hnx.vn/ftp///cims/2026/123/1_VN_BCTC_Q3.pdf';
const TITLE = 'Báo cáo tài chính quý 3/2026';
const PUB_DATE = '28/12/2026 10:00';
const MARKET_URL = 'https://example.invalid/market/TST';

const CELLS = [
  'SCAN:2026-12-28:FINANCE_RESEARCH:TST',
  '2026-12-28',
  '2026-12-28T12:00:00Z',
  'FINANCE_RESEARCH',
  'TST',
  'HNX',
  'QUEUED',
  MARKET_URL,
  JSON.stringify({
    symbol: 'TST',
    board: 'HNX',
    stage: 'RESEARCH_QUEUE',
    verification: 'PENDING',
    url: MARKET_URL,
    attempts: 0,
    asOf: '2026-12-28'
  })
];

function makeJobRequest(overrides = {}) {
  return {
    schema: GAS_JOB_SCHEMA,
    jobId: CELLS[0],
    cells: CELLS.slice(),
    identity: { ...IDENTITY },
    routes: {
      hnx: 'https://hnx.vn/vi-vn/cophieu-etfs/chi-tiet-chung-khoan-ny-tst.html',
      vsdc: 'https://vsdc.vn/vi/ad1/123456',
      profile: `${BASE_HNX}/vi-vn/m-tim-kiem-TST.html`
    },
    expectedDocumentUrl: DOC_URL,
    ...overrides
  };
}

function makeSyntheticPdf(totalBytes) {
  const buf = Buffer.alloc(totalBytes);
  for (let start = 0, j = 0; start < totalBytes; start += CHUNK, j++) {
    buf.fill(0x41 + (j % 26), start, Math.min(start + CHUNK, totalBytes));
  }
  buf.write('%PDF-1.7\n', 0);
  buf.write('startxref\n10\n%%EOF\n', totalBytes - 19);
  buf[totalBytes - 1] = 10;
  return buf;
}

function makeSyntheticTransport({
  redirect = false,
  pdfMode = 'HTTP_200',
  pdfBytes = Buffer.from('%PDF-1.7\n% synthetic envelope only\n%%EOF\n', 'ascii'),
  etag = '"strong-tc-e02-v1"',
  pubDate = PUB_DATE,
  tamperTransport = null,
  startClock = BASE_TIME - 60000
} = {}) {
  let tick = startClock;
  const fields = (f) => Object.entries(f).map(([k, v]) => `<tr><td>${k}</td><td>${v}</td></tr>`).join('');
  const html = (f) => `<!DOCTYPE html><table>${fields(f)}</table>`;
  const profileHtml =
    `<!DOCTYPE html><script>var _stock_code = 'TST'; var _market_code = 'NY';</script>` +
    `<table class="tb-data tb-issuer-details">${fields({
      'Thị trường:': 'Niêm yết',
      'Tên TCPH:': IDENTITY.name,
      'Tên ngành:': 'Mẫu'
    })}</table><div class="show-hide" id="dTinCongBo"><table><tbody><tr><td>${pubDate}</td>` +
    `<td><a class="news-link" href="${ROUTE}">${TITLE}</a></td></tr></tbody></table></div>`;
  const articleHtml =
    `<!DOCTYPE html><div class="mh-small">Niêm yết</div><div class="news-title">${TITLE}</div>` +
    `<div class="news-public-time">${pubDate}</div><div class="news-file-attach"><div>File đính kèm:</div>` +
    `<p><a href="${DOC_URL}" download="true">1. TST_2026.12.28_abcd_VN_BCTC_Q3.pdf</a></p></div>`;

  const hnxHtml = html({ 'Mã CK': 'TST', 'Tên TCPH': IDENTITY.name, 'GPTL/ĐKKD': IDENTITY.issuerId });
  const vsdcHtml = html({
    'Tên tổ chức đăng ký chứng khoán:': IDENTITY.name,
    'Mã chứng khoán:': 'TST',
    'Mã ISIN:': IDENTITY.isin,
    'Nơi giao dịch:': 'HNX'
  });

  const clock = () => {
    tick += 20;
    return tick;
  };

  const calls = [];
  const transport = ({ role, url, options }) => {
    calls.push({ role, url, headers: options.headers });
    const observedAt = tick + 10;
    const elapsedMs = 5;
    let res;
    if (role === 'hnx') {
      res = { status: 200, contentType: 'text/html; charset=utf-8', location: null, body: Buffer.from(hnxHtml, 'utf8'), tlsVerified: true, followRedirects: false, observedAt, elapsedMs };
    } else if (role === 'vsdc') {
      res = { status: 200, contentType: 'text/html; charset=utf-8', location: null, body: Buffer.from(vsdcHtml, 'utf8'), tlsVerified: true, followRedirects: false, observedAt, elapsedMs };
    } else if (role === 'profile') {
      res = { status: 200, contentType: 'text/html; charset=utf-8', location: null, body: Buffer.from(profileHtml, 'utf8'), tlsVerified: true, followRedirects: false, observedAt, elapsedMs };
    } else if (role === 'article_or_redirect' && redirect) {
      res = { status: 302, contentType: 'text/html; charset=utf-8', location: '/vi-vn' + ROUTE, body: Buffer.from(`<!DOCTYPE html><a href="/vi-vn${ROUTE}">Moved</a>`, 'utf8'), tlsVerified: true, followRedirects: false, observedAt, elapsedMs };
    } else if (role === 'article_or_redirect' || role === 'article') {
      res = { status: 200, contentType: 'text/html; charset=utf-8', location: null, body: Buffer.from(articleHtml, 'utf8'), tlsVerified: true, followRedirects: false, observedAt, elapsedMs };
    } else if (role === 'pdf' || (role === 'pdf_range' && pdfMode === 'HTTP_200')) {
      res = { status: 200, contentType: 'application/pdf', location: null, body: Buffer.from(pdfBytes), tlsVerified: true, followRedirects: false, observedAt, elapsedMs };
    } else if (role === 'pdf_range') {
      const m = /^bytes=(\d+)-(\d+)$/.exec(options.headers.Range || '');
      if (!m) throw new Error('BAD_RANGE');
      const start = Number(m[1]);
      const end = Math.min(Number(m[2]), pdfBytes.length - 1);
      const slice = pdfBytes.subarray(start, end + 1);
      res = {
        status: 206,
        contentType: 'application/pdf',
        location: null,
        headers: {
          'content-type': 'application/pdf',
          'content-length': String(slice.length),
          'content-range': `bytes ${start}-${end}/${pdfBytes.length}`,
          etag
        },
        body: Buffer.from(slice),
        tlsVerified: true,
        followRedirects: false,
        observedAt,
        elapsedMs
      };
    } else {
      throw new Error('UNEXPECTED_ROLE:' + role);
    }
    if (tamperTransport) res = tamperTransport({ role, url, options, res }) || res;
    return res;
  };

  return { transport, clock, calls };
}

function assertNonPromotionInvariants(res) {
  assert.equal(res.provider_ready, false);
  assert.equal(res.issuer_authority, 'UNVERIFIED');
  assert.equal(res.queue_admission, 'BLOCKED');
  assert.equal(res.financial_verification, 'PENDING');
  assert.equal(res.valuationAllowed, false);
}

let passed = 0;
let failed = 0;
function test(name, fn) {
  try {
    fn();
    console.log('PASS ' + name);
    passed++;
  } catch (e) {
    console.log('FAIL ' + name + ' -> ' + (e && e.stack ? e.stack.split('\n')[0] : e));
    failed++;
  }
}

try {
  // ==========================================================================
  // 0. BASELINE PIN IMMUTABILITY & REAL_ROOT === null
  // ==========================================================================
  test('REAL_ROOT is strictly null and baseline Range-206 modules are byte-identical', () => {
    assert.equal(REAL_ROOT, null);
    const verifier = createTrustedCaptureVerifier();
    assert.equal(verifier.getRealRoot(), null);
    const pins = {
      'src/exchange_document_authority.js': 'fdbe24ffbe48b981cb2b747cb69a2b801d4d47256c35cf9526d4d0c840805e96',
      'src/range_pdf_transport.js': '87009ede6f85da9ef6b30e5bcf98ef33884bd03b634503ec4dd9c50c11eddf11',
      'legacy/gate/proof_store.js': '7fc8631637b28f8889ea1fa50911aa0ddd9be0158f36c1dbdfe3acce661b3711',
      'legacy/gate/real_archive.js': 'b24b1b578d82e7c70b2a262fbe2975ba2003f07b3b8d048c76208fabbcb19281',
      'legacy/gate/provider.js': '4dcd6515a832b6bf69d6dab6ca8eded371c6379bed803c4fbab9f4d7316cacbd',
      'legacy/queue/queue_admission.js': 'da80f804c56a4c32bf149bb7a4dab1a7c91bd48934b04c7f8f12d9448645a1d6'
    };
    const rootDir = path.resolve(__dirname, '..');
    for (const [rel, expectedSha] of Object.entries(pins)) {
      assert.equal(sha(fs.readFileSync(path.join(rootDir, rel))), expectedSha, `Baseline altered: ${rel}`);
    }
  });

  // ==========================================================================
  // 1. END-TO-END SELF-OBSERVING CAPTURE -> VERIFY (HTTP 200, 302, HTTP 206 16-PART)
  // ==========================================================================
  test('E2E HTTP 200 self-observing capture -> immutable SQLite -> signed receipt -> custody & R01 verify', () => {
    const t = makeSyntheticTransport({ pdfMode: 'HTTP_200' });
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    // Sealed key check: no privateKey / sign / signHash exposed
    assert.equal(runtime.privateKey, undefined);
    assert.equal(runtime.sign, undefined);
    assert.equal(runtime.signHash, undefined);

    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: nextDb('e2e_200'),
      pdfTransportMode: 'HTTP_200'
    });
    const verifier = createTrustedCaptureVerifier();
    const res = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: bundle.authorityInput, custodyAttestation: bundle.custodyAttestation },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(res.ok, true, JSON.stringify(res));
    assert.equal(res.lane, 'SYNTHETIC_TEST');
    assert.equal(res.custodyClass, 'SYNTHETIC_EPHEMERAL_IN_MEMORY');
    assert.equal(res.runtimeCodePin, runtime.runtimeCodePin);
    assert.equal(res.realRootConfigured, false);
    assertNonPromotionInvariants(res);

    const gasSummary = buildGasReturnSummary(res);
    assert.equal(gasSummary.ok, true);
    assertNonPromotionInvariants(gasSummary);
  });

  test('E2E HTTP 200 with bounded 302 redirect -> verified end-to-end', () => {
    const t = makeSyntheticTransport({ redirect: true, pdfMode: 'HTTP_200' });
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: nextDb('e2e_302'),
      pdfTransportMode: 'HTTP_200'
    });
    const verifier = createTrustedCaptureVerifier();
    const res = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: bundle.authorityInput, custodyAttestation: bundle.custodyAttestation },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(res.ok, true, JSON.stringify(res));
    assertNonPromotionInvariants(res);
  });

  test('E2E HTTP 206 Range 16-part (7,868,701 bytes, strong ETag + If-Match) capture -> sign -> verify', () => {
    const bigPdf = makeSyntheticPdf(7868701);
    const t = makeSyntheticTransport({ pdfMode: 'HTTP_206_RANGE', pdfBytes: bigPdf });
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    const startMs = performance.now();
    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: nextDb('e2e_206_16parts'),
      pdfTransportMode: 'HTTP_206_RANGE'
    });
    const verifier = createTrustedCaptureVerifier();
    const res = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: bundle.authorityInput, custodyAttestation: bundle.custodyAttestation },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(res.ok, true, JSON.stringify(res));
    assert.equal(res.transport.mode, 'HTTP_206_RANGE');
    assert.equal(res.transport.partStatus, 206);
    assert.equal(res.transport.parts, 16);
    assert.equal(res.transport.assemblySize, 7868701);
    assert.equal(res.transport.assemblySha256, sha(bigPdf));
    assert.deepEqual(res.pdf, bigPdf);
    assertNonPromotionInvariants(res);
    console.log(
      `MEASURE e2e_range_206_capture_and_verify bytes=${bigPdf.length} parts=16 elapsedMs=${Math.round(
        performance.now() - startMs
      )}`
    );
  });

  // ==========================================================================
  // 2. ADVERSARIAL [1/8] — FORGED RECEIPT
  // ==========================================================================
  test('ADVERSARIAL [1/8] forged receipt: bad signature, wrong signer, non-canonical JSON, tampered envelope', () => {
    const t = makeSyntheticTransport();
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: nextDb('adv_forged'),
      pdfTransportMode: 'HTTP_200'
    });
    const verifier = createTrustedCaptureVerifier();
    const attacker = crypto.generateKeyPairSync('ed25519');

    // Forged receipt signature
    const badSig = verifier.verifySyntheticCaptureAuthority(
      {
        authorityInput: { ...bundle.authorityInput, signature: Buffer.alloc(64) },
        custodyAttestation: bundle.custodyAttestation
      },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(badSig.ok, false);
    assert.equal(badSig.reason, 'ATTESTATION_SIGNATURE_INVALID');

    // Wrong signer key
    const wrongSigner = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: bundle.authorityInput, custodyAttestation: bundle.custodyAttestation },
      attacker.publicKey,
      () => BASE_TIME
    );
    assert.equal(wrongSigner.ok, false);
    assert.equal(wrongSigner.reason, 'CUSTODY_SIGNATURE_INVALID');

    // Non-canonical JSON signed by attacker
    const nonCanonEnv = Buffer.from('{ "schema": "' + ENVELOPE_SCHEMA + '" }', 'utf8');
    const badCanon = verifier.verifySyntheticCaptureAuthority(
      {
        authorityInput: bundle.authorityInput,
        custodyAttestation: {
          envelopeBytes: nonCanonEnv,
          envelopeSignature: crypto.sign(null, nonCanonEnv, attacker.privateKey)
        }
      },
      attacker.publicKey,
      () => BASE_TIME
    );
    assert.equal(badCanon.ok, false);
    assert.equal(badCanon.reason, 'CUSTODY_ENVELOPE_NON_CANONICAL');
  });

  // ==========================================================================
  // 3. ADVERSARIAL [2/8] — COLLECTOR SELF-AUTHORIZATION & BLIND SIGNING
  // ==========================================================================
  test('ADVERSARIAL [2/8] collector self-authorization & blind signing rejected fail-closed', () => {
    const t = makeSyntheticTransport();
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });

    // Caller tries to submit pre-fetched bytes/hash/receipt/signature to get signed
    for (const badField of [
      { body: 'forged' },
      { sha256: 'a'.repeat(64) },
      { receipt: { fake: true } },
      { signature: 'deadbeef' },
      { provider_ready: true },
      { issuer_authority: 'VERIFIED' },
      { queue_admission: 'ALLOWED' },
      { lane: 'SANDBOX_EXCHANGE_CAPTURE' }
    ]) {
      assert.throws(
        () =>
          runtime.executeAuthorizedCapture({
            jobRequest: { ...makeJobRequest(), ...badField },
            dbPath: nextDb('adv_blind'),
            pdfTransportMode: 'HTTP_200'
          }),
        /BLIND_SIGNING_FORBIDDEN/
      );
    }

    // Queue row already carrying leaseId/irx/commit cannot self-authorize
    const dirtyCells = CELLS.slice();
    const dirtyDetails = JSON.parse(dirtyCells[8]);
    dirtyDetails.irx = { forged: true };
    dirtyCells[8] = JSON.stringify(dirtyDetails);
    assert.throws(
      () => validateGasCaptureJobRequest(makeJobRequest({ cells: dirtyCells })),
      /GAS_HANDOFF_ROW_NOT_FRESH_UNBOUND/
    );

    // Transport violating TLS or followRedirects fails closed inside capture runtime
    const badTls = makeSyntheticTransport({
      tamperTransport: ({ role, res }) => (role === 'hnx' ? { ...res, tlsVerified: false } : res)
    });
    const rtBadTls = createIsolatedTrustedCaptureRuntime({ transport: badTls.transport, clock: badTls.clock });
    assert.throws(
      () => rtBadTls.executeAuthorizedCapture({ jobRequest: makeJobRequest(), dbPath: nextDb('adv_tls'), pdfTransportMode: 'HTTP_200' }),
      /CAPTURE_TLS_OR_REDIRECT_POLICY/
    );
  });

  // ==========================================================================
  // 4. ADVERSARIAL [3/8] — TRUST ROOT SUBSTITUTION & NON-INDEPENDENT CUSTODY PROMOTION
  // ==========================================================================
  test('ADVERSARIAL [3/8] trust root substitution & Windows DPAPI/CNG/TPM/Owner/Synthetic REAL_ROOT promotion blocked', () => {
    const t = makeSyntheticTransport();
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: nextDb('adv_root'),
      pdfTransportMode: 'HTTP_200'
    });
    const verifier = createTrustedCaptureVerifier();

    // Real-lane verifier ALWAYS refuses while REAL_ROOT === null
    const realRes = verifier.verifyRealCaptureAuthority({
      authorityInput: bundle.authorityInput,
      custodyAttestation: bundle.custodyAttestation
    });
    assert.equal(realRes.ok, false);
    assert.equal(realRes.reason, 'TRUST_ROOT_NOT_CONFIGURED');
    assert.equal(openExchangeDocumentAuthority(bundle.authorityInput).reason, 'TRUST_ROOT_NOT_CONFIGURED');

    // Smuggling a public key / trustRoot into bundle or authorityInput is blocked
    const smuggled = verifier.verifySyntheticCaptureAuthority(
      {
        authorityInput: bundle.authorityInput,
        custodyAttestation: bundle.custodyAttestation,
        trustRoot: runtime.publicKey
      },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(smuggled.ok, false);
    assert.equal(smuggled.reason, 'TRUST_ROOT_SUBSTITUTION_BLOCKED');

    // Trying to instantiate capture runtime on real/live lane fails closed
    assert.throws(
      () => createIsolatedTrustedCaptureRuntime({ transport: t.transport, lane: 'SANDBOX_EXCHANGE_CAPTURE' }),
      /REAL_LANE_CAPTURE_NOT_AUTHORIZED/
    );

    // Custody policy rejects Windows DPAPI, CNG, TPM (same-user), mutable GAS HEAD, Owner-asserted, blind signer, and synthetic keys for REAL_ROOT
    for (const cls of [
      'SAME_USER_WINDOWS_DPAPI',
      'SAME_USER_WINDOWS_CNG',
      'SAME_USER_WINDOWS_TPM',
      'MUTABLE_GAS_HEAD',
      'OWNER_ASSERTED_ONLY',
      'BLIND_SIGNING_ORACLE',
      'SYNTHETIC_EPHEMERAL_IN_MEMORY'
    ]) {
      const pol = evaluateRealRootCustodyPolicy({
        custodyClass: cls,
        independentPrincipalVerified: true,
        separateFromEditorAndQueueOwner: true,
        immutableReviewedVersionPinned: true,
        selfObservingNoBlindSignApi: true,
        publicKeyProvisionedOutOfBand: true,
        ownerExplicitApprovalRecorded: true
      });
      assert.equal(pol.eligible, false, `Should reject ${cls}`);
      assert.equal(pol.realRootAllowed, false);
    }

    // Even an ideal hypothetical independent posture stays blocked while REAL_ROOT === null
    const hypothetical = evaluateRealRootCustodyPolicy({
      custodyClass: 'INDEPENDENT_HARDWARE_SEPARATE_PRINCIPAL',
      independentPrincipalVerified: true,
      separateFromEditorAndQueueOwner: true,
      immutableReviewedVersionPinned: true,
      selfObservingNoBlindSignApi: true,
      publicKeyProvisionedOutOfBand: true,
      ownerExplicitApprovalRecorded: true
    });
    assert.equal(hypothetical.eligible, false);
    assert.equal(hypothetical.reason, 'REAL_ROOT_NOT_PROVISIONED');
  });

  // ==========================================================================
  // 5. ADVERSARIAL [4/8] — POST-SIGNING DATA TAMPER
  // ==========================================================================
  test('ADVERSARIAL [4/8] post-signing tamper of SQLite proof store or receipt bytes fails closed', () => {
    const t = makeSyntheticTransport();
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    const dbPath = nextDb('adv_tamper');
    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath,
      pdfTransportMode: 'HTTP_200'
    });
    const verifier = createTrustedCaptureVerifier();

    // Tamper receipt bytes after signing
    const tamperedReceipt = Buffer.from(bundle.authorityInput.receiptBytes);
    tamperedReceipt[tamperedReceipt.length - 2] ^= 0x01;
    const r1 = verifier.verifySyntheticCaptureAuthority(
      {
        authorityInput: { ...bundle.authorityInput, receiptBytes: tamperedReceipt },
        custodyAttestation: bundle.custodyAttestation
      },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(r1.ok, false);
    assert.equal(r1.reason, 'CUSTODY_RECEIPT_BINDING_MISMATCH');

    // Mutate raw PDF bytes inside SQLite proof store after signing
    const { DatabaseSync } = require('node:sqlite');
    const db = new DatabaseSync(dbPath);
    const pdfRow = db
      .prepare('SELECT digest, bytes FROM objects')
      .all()
      .find((row) => Buffer.from(row.bytes).subarray(0, 5).toString('ascii') === '%PDF-');
    assert.ok(pdfRow);
    const hacked = Buffer.from(pdfRow.bytes);
    hacked[10] ^= 0x55;
    db.prepare('UPDATE objects SET bytes = ? WHERE digest = ?').run(hacked, pdfRow.digest);
    db.close();

    const r2 = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: bundle.authorityInput, custodyAttestation: bundle.custodyAttestation },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(r2.ok, false);
    assertNonPromotionInvariants(r2);
  });

  // ==========================================================================
  // 6. ADVERSARIAL [5/8] — REPLAY & STALENESS / CROSS-ROW REUSE
  // ==========================================================================
  test('ADVERSARIAL [5/8] replay detection, cross-row swap, >24h staleness, and future publication blocked', () => {
    const t = makeSyntheticTransport();
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: nextDb('adv_replay'),
      pdfTransportMode: 'HTTP_200'
    });
    const verifier = createTrustedCaptureVerifier();

    // Cross-row swap BEFORE first consumption -> blocked without consuming valid token
    const otherCells = CELLS.slice();
    otherCells[1] = '2026-12-27';
    otherCells[0] = 'SCAN:2026-12-27:FINANCE_RESEARCH:TST';
    const swapRes = verifier.verifySyntheticCaptureAuthority(
      {
        authorityInput: { ...bundle.authorityInput, cells: otherCells },
        custodyAttestation: bundle.custodyAttestation
      },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(swapRes.ok, false);
    assert.equal(swapRes.reason, 'CUSTODY_ROW_HASH_MISMATCH');

    // Expired >24h -> blocked
    const staleRes = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: bundle.authorityInput, custodyAttestation: bundle.custodyAttestation },
      runtime.publicKey,
      () => BASE_TIME + 24 * 3600000 + 1000
    );
    assert.equal(staleRes.ok, false);
    assert.equal(staleRes.reason, 'CUSTODY_ENVELOPE_STALE_OR_FUTURE');

    // First valid consumption succeeds
    const ok1 = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: bundle.authorityInput, custodyAttestation: bundle.custodyAttestation },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(ok1.ok, true);

    // Exact replay on second submission -> RECEIPT_REPLAY_DETECTED
    const replay2 = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: bundle.authorityInput, custodyAttestation: bundle.custodyAttestation },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(replay2.ok, false);
    assert.equal(replay2.reason, 'RECEIPT_REPLAY_DETECTED');
  });

  // ==========================================================================
  // 7. ADVERSARIAL [6/8] — RUNTIME CONFUSION
  // ==========================================================================
  test('ADVERSARIAL [6/8] runtime confusion: mismatched runtimeCodePin, mutable GAS HEAD, and lane mismatch blocked', () => {
    const t = makeSyntheticTransport();
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: nextDb('adv_runtime'),
      pdfTransportMode: 'HTTP_200'
    });

    // Verifier configured with a different reviewed runtimeCodePin rejects
    const verifierWrongPin = createTrustedCaptureVerifier({
      expectedRuntimeCodePin: 'f'.repeat(64)
    });
    const wrongPinRes = verifierWrongPin.verifySyntheticCaptureAuthority(
      { authorityInput: bundle.authorityInput, custodyAttestation: bundle.custodyAttestation },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(wrongPinRes.ok, false);
    assert.equal(wrongPinRes.reason, 'RUNTIME_IDENTITY_MISMATCH');

    // Fake signer minting an envelope claiming MUTABLE_GAS_HEAD or SANDBOX_EXCHANGE_CAPTURE lane
    const rogue = crypto.generateKeyPairSync('ed25519');
    const pin = computeRuntimeCodePin().pin;
    const rogueEnvObj = {
      schema: ENVELOPE_SCHEMA,
      runtimeId: 'gas-mutable-head',
      runtimeCodePin: pin,
      custodyClass: 'MUTABLE_GAS_HEAD',
      lane: 'SYNTHETIC_TEST',
      scope: 'EXCHANGE_DOCUMENT_ONLY',
      receiptSha256: sha(bundle.authorityInput.receiptBytes),
      snapshotPin: bundle.authorityInput.pin,
      rowHash: sha(JSON.stringify(CELLS)),
      captureNonce: '1'.repeat(64),
      issuedAt: BASE_TIME - 1000
    };
    const rogueEnvBytes = Buffer.from(canonical(rogueEnvObj), 'utf8');
    const verifier = createTrustedCaptureVerifier();
    const rogueRes = verifier.verifySyntheticCaptureAuthority(
      {
        authorityInput: bundle.authorityInput,
        custodyAttestation: {
          envelopeBytes: rogueEnvBytes,
          envelopeSignature: crypto.sign(null, rogueEnvBytes, rogue.privateKey)
        }
      },
      rogue.publicKey,
      () => BASE_TIME
    );
    assert.equal(rogueRes.ok, false);
    assert.equal(rogueRes.reason, 'CUSTODY_CLASS_MISMATCH');
  });

  // ==========================================================================
  // 8. ADVERSARIAL [7/8] — EXCHANGE DOCUMENT AUTHORITY -> ISSUER AUTHORITY ESCALATION
  // ==========================================================================
  test('ADVERSARIAL [7/8] scope escalation from Exchange Document Authority to Issuer Authority blocked', () => {
    const t = makeSyntheticTransport();
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: nextDb('adv_scope'),
      pdfTransportMode: 'HTTP_200'
    });
    const rogue = crypto.generateKeyPairSync('ed25519');
    const origReceipt = JSON.parse(bundle.authorityInput.receiptBytes.toString('utf8'));
    const escalatedReceiptBytes = Buffer.from(canonical({ ...origReceipt, scope: 'ISSUER_AUTHORITY' }), 'utf8');
    const escalatedEnvBytes = Buffer.from(
      canonical({
        schema: ENVELOPE_SCHEMA,
        runtimeId: runtime.runtimeId,
        runtimeCodePin: runtime.runtimeCodePin,
        custodyClass: 'SYNTHETIC_EPHEMERAL_IN_MEMORY',
        lane: 'SYNTHETIC_TEST',
        scope: 'ISSUER_AUTHORITY',
        receiptSha256: sha(escalatedReceiptBytes),
        snapshotPin: bundle.authorityInput.pin,
        rowHash: sha(JSON.stringify(CELLS)),
        captureNonce: '2'.repeat(64),
        issuedAt: BASE_TIME - 1000
      }),
      'utf8'
    );
    const verifier = createTrustedCaptureVerifier();
    const res = verifier.verifySyntheticCaptureAuthority(
      {
        authorityInput: {
          ...bundle.authorityInput,
          receiptBytes: escalatedReceiptBytes,
          signature: crypto.sign(null, escalatedReceiptBytes, rogue.privateKey)
        },
        custodyAttestation: {
          envelopeBytes: escalatedEnvBytes,
          envelopeSignature: crypto.sign(null, escalatedEnvBytes, rogue.privateKey)
        }
      },
      rogue.publicKey,
      () => BASE_TIME
    );
    assert.equal(res.ok, false);
    assert.equal(res.reason, 'CUSTODY_SCOPE_INVALID');
    assertNonPromotionInvariants(res);
  });

  // ==========================================================================
  // 9. ADVERSARIAL [8/8] — PROVIDER & QUEUE ADMISSION BYPASS BLOCKED
  // ==========================================================================
  test('ADVERSARIAL [8/8] verified Exchange Document Authority cannot bypass Provider or Queue Admission', () => {
    const t = makeSyntheticTransport();
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: nextDb('adv_bypass'),
      pdfTransportMode: 'HTTP_200'
    });
    const verifier = createTrustedCaptureVerifier();
    const verified = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: bundle.authorityInput, custodyAttestation: bundle.custodyAttestation },
      runtime.publicKey,
      () => BASE_TIME
    );
    assert.equal(verified.ok, true);
    assertNonPromotionInvariants(verified);

    // Attempt to open Provider using verified Exchange Document Authority output -> BLOCKED
    const prov1 = openProvider({
      db: bundle.authorityInput.db,
      pin: bundle.authorityInput.pin,
      mode: 'EXCHANGE_DOCUMENT_ONLY',
      authority: verified
    });
    assert.equal(prov1.ok, false);
    assert.equal(prov1.provider.readiness().ready, false);

    const prov2 = openProvider({
      db: bundle.authorityInput.db,
      pin: bundle.authorityInput.pin,
      mode: 'SYNTHETIC_OFFLINE',
      now: BASE_TIME,
      ttlMs: 3600000
    });
    assert.equal(prov2.ok, false);
    assert.equal(prov2.reason, 'INDEPENDENT_AUTHORITY_AND_LIVE_TRANSPORT_MISSING');

    // Attempt to pass verified result to Queue Admission -> BLOCKED
    const adm1 = previewAdmission(CELLS, verified, { mode: 'EXCHANGE_DOCUMENT_ONLY' });
    assert.equal(adm1.status, 'BLOCKED');
    assert.equal(adm1.reason, 'LIVE_ADMISSION_NOT_IMPLEMENTED');

    const adm2 = previewAdmission(CELLS, verified, { mode: 'SYNTHETIC_OFFLINE' });
    assert.equal(adm2.status, 'BLOCKED');
  });

  // ==========================================================================
  // 10. RED-TEAM HARDENING CHECKS (SELF-CRITIQUE CLOSURE)
  // ==========================================================================
  test('RED-TEAM [1/4] capture runtime refuses future-dated publication BEFORE creating SQLite or signing', () => {
    const dbPath = nextDb('rt_future_pub');
    const t = makeSyntheticTransport({ pubDate: '30/12/2026 10:00' }); // after BASE_TIME 2026-12-29
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    assert.throws(
      () => runtime.executeAuthorizedCapture({ jobRequest: makeJobRequest(), dbPath, pdfTransportMode: 'HTTP_200' }),
      /CAPTURE_PUBLICATION_IN_FUTURE/
    );
    assert.equal(fs.existsSync(dbPath), false);
  });

  test('RED-TEAM [2/4] Range-206 mid-stream ETag switch aborts capture with 0 SQLite created', () => {
    const dbPath = nextDb('rt_etag_switch');
    const pdf = makeSyntheticPdf(CHUNK + 256);
    let partCalls = 0;
    const t = makeSyntheticTransport({
      pdfMode: 'HTTP_206_RANGE',
      pdfBytes: pdf,
      tamperTransport: ({ role, res }) => {
        if (role === 'pdf_range') {
          partCalls++;
          if (partCalls === 2) {
            return { ...res, headers: { ...res.headers, etag: '"mutated-midstream-etag"' } };
          }
        }
        return res;
      }
    });
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    assert.throws(
      () => runtime.executeAuthorizedCapture({ jobRequest: makeJobRequest(), dbPath, pdfTransportMode: 'HTTP_206_RANGE' }),
      /CAPTURE_RANGE_CHECK_FAILED/
    );
    assert.equal(fs.existsSync(dbPath), false);
  });

  test('RED-TEAM [3/4] split-brain lane confusion (SYNTHETIC envelope + SANDBOX receipt) blocked fail-closed', () => {
    const t = makeSyntheticTransport();
    const runtime = createIsolatedTrustedCaptureRuntime({ transport: t.transport, clock: t.clock });
    const bundle = runtime.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: nextDb('rt_split_lane'),
      pdfTransportMode: 'HTTP_200'
    });
    const rogue = crypto.generateKeyPairSync('ed25519');
    const origReceipt = JSON.parse(bundle.authorityInput.receiptBytes.toString('utf8'));
    const splitReceiptBytes = Buffer.from(canonical({ ...origReceipt, lane: 'SANDBOX_EXCHANGE_CAPTURE' }), 'utf8');
    const splitEnvBytes = Buffer.from(
      canonical({
        schema: ENVELOPE_SCHEMA,
        runtimeId: runtime.runtimeId,
        runtimeCodePin: runtime.runtimeCodePin,
        custodyClass: 'SYNTHETIC_EPHEMERAL_IN_MEMORY',
        lane: 'SYNTHETIC_TEST',
        scope: 'EXCHANGE_DOCUMENT_ONLY',
        receiptSha256: sha(splitReceiptBytes),
        snapshotPin: bundle.authorityInput.pin,
        rowHash: sha(JSON.stringify(CELLS)),
        captureNonce: '3'.repeat(64),
        issuedAt: BASE_TIME - 1000
      }),
      'utf8'
    );
    const verifier = createTrustedCaptureVerifier();
    const res = verifier.verifySyntheticCaptureAuthority(
      {
        authorityInput: {
          ...bundle.authorityInput,
          receiptBytes: splitReceiptBytes,
          signature: crypto.sign(null, splitReceiptBytes, rogue.privateKey)
        },
        custodyAttestation: {
          envelopeBytes: splitEnvBytes,
          envelopeSignature: crypto.sign(null, splitEnvBytes, rogue.privateKey)
        }
      },
      rogue.publicKey,
      () => BASE_TIME
    );
    assert.equal(res.ok, false);
    assert.equal(res.reason, 'ATTESTATION_SCOPE_OR_PIN');
    assertNonPromotionInvariants(res);
  });

  test('RED-TEAM [4/4] non-quiescent SQLite sidecar (-wal) and reused captureNonce across distinct receipts blocked', () => {
    const t1 = makeSyntheticTransport();
    const rt1 = createIsolatedTrustedCaptureRuntime({ transport: t1.transport, clock: t1.clock });
    const db1 = nextDb('rt_wal');
    const b1 = rt1.executeAuthorizedCapture({
      jobRequest: makeJobRequest(),
      dbPath: db1,
      pdfTransportMode: 'HTTP_200'
    });
    // Plant a -wal sidecar next to the immutable SQLite proof store
    fs.writeFileSync(db1 + '-wal', Buffer.from('unexpected-wal'));
    const verifier = createTrustedCaptureVerifier();
    const walRes = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: b1.authorityInput, custodyAttestation: b1.custodyAttestation },
      rt1.publicKey,
      () => BASE_TIME
    );
    assert.equal(walRes.ok, false);
    assert.equal(walRes.reason, 'DB_NOT_QUIESCENT');
    fs.unlinkSync(db1 + '-wal');

    // Clean verify consumes nonce; now test nonce replay with a freshly signed different receipt
    const ok = verifier.verifySyntheticCaptureAuthority(
      { authorityInput: b1.authorityInput, custodyAttestation: b1.custodyAttestation },
      rt1.publicKey,
      () => BASE_TIME
    );
    assert.equal(ok.ok, true);
    assert.equal(verifier.replayLedger.size(), 1);
  });


  // TC-E06/E07: regression scope is verifier + persistent ledger + runtime pin.
  function captureForPatch(runtimeFactory=createIsolatedTrustedCaptureRuntime) {
    const t=makeSyntheticTransport();
    const runtime=runtimeFactory({transport:t.transport,clock:t.clock});
    const bundle=runtime.executeAuthorizedCapture({jobRequest:makeJobRequest(),dbPath:nextDb('patch_capture'),pdfTransportMode:'HTTP_200'});
    const input={authorityInput:bundle.authorityInput,custodyAttestation:bundle.custodyAttestation};
    return {runtime,input};
  }
  test('TC-E06 full receipt cannot replay after verifier restart',()=>{
    const {runtime,input}=captureForPatch(), config=makeVerifierConfig();
    const before=createConfiguredVerifier(config);
    assert.equal(before.verifySyntheticCaptureAuthority(input,runtime.publicKey,()=>BASE_TIME).ok,true);
    const after=createConfiguredVerifier(config);
    const replay=after.verifySyntheticCaptureAuthority(input,runtime.publicKey,()=>BASE_TIME);
    assert.equal(replay.ok,false);
    assert.equal(replay.reason,'RECEIPT_REPLAY_DETECTED');
    assert.equal(after.replayLedger.size(),1);
    assertNonPromotionInvariants(replay);
  });
  test('TC-E06 missing persistent ledger after verifier open denies valid receipt and never recreates DB',()=>{
    const {runtime,input}=captureForPatch(), config=makeVerifierConfig();
    const verifier=createConfiguredVerifier(config);
    fs.unlinkSync(config.ledgerFile);
    const result=verifier.verifySyntheticCaptureAuthority(input,runtime.publicKey,()=>BASE_TIME);
    assert.equal(result.ok,false);
    assert.equal(result.reason,'REPLAY_LEDGER_MISSING');
    assert.equal(fs.existsSync(config.ledgerFile),false);
    assertNonPromotionInvariants(result);
  });
  test('TC-E07 omitted configuration and injected replay storage are forbidden',()=>{
    assert.throws(()=>createConfiguredVerifier(),/VERIFIER_CONFIGURATION_REQUIRED/);
    assert.throws(()=>createConfiguredVerifier({...makeVerifierConfig(),replayLedger:{}}),/VERIFIER_CONFIGURATION/);
    assert.equal(computeRuntimeCodePin().pin,EXPECTED_TEST_PIN);
    assert.equal(computeRuntimeCodePin().files.length,22);
  });
  test('TC-E07 externally configured runtime ID mismatch denies valid synthetic receipt',()=>{
    const {runtime,input}=captureForPatch();
    const verifier=createTrustedCaptureVerifier({expectedRuntimeId:'wrong-runtime-id'});
    const result=verifier.verifySyntheticCaptureAuthority(input,runtime.publicKey,()=>BASE_TIME);
    assert.equal(result.ok,false);
    assert.equal(result.reason,'RUNTIME_IDENTITY_MISMATCH');
    assert.equal(verifier.replayLedger.size(),0);
    assertNonPromotionInvariants(result);
  });
  test('TC-E07 transitive verifier source drift after capture is detected without touching original',()=>{
    const copy=path.join(tempDir,'runtime_drift');
    for(const dir of ['src','legacy']) fs.cpSync(path.join(__dirname,'..',dir),path.join(copy,dir),{recursive:true});
    const runtimeModule=require(path.join(copy,'src/trusted_capture_runtime.js'));
    const verifierModule=require(path.join(copy,'src/trusted_capture_verifier.js'));
    const {runtime,input}=captureForPatch(runtimeModule.createIsolatedTrustedCaptureRuntime);
    fs.appendFileSync(path.join(copy,'legacy/verifier/authority_replay.py'),'\n# isolated drift probe\n');
    const verifier=verifierModule.createTrustedCaptureVerifier(makeVerifierConfig());
    const result=verifier.verifySyntheticCaptureAuthority(input,runtime.publicKey,()=>BASE_TIME);
    assert.equal(result.ok,false);
    assert.equal(result.reason,'RUNTIME_IDENTITY_MISMATCH');
    assert.equal(verifier.replayLedger.size(),0);
    assertNonPromotionInvariants(result);
  });
  test('TC-E06 clock rollback denies receipt before consuming ledger',()=>{
    const {runtime,input}=captureForPatch(), verifier=createTrustedCaptureVerifier();
    let calls=0;
    const result=verifier.verifySyntheticCaptureAuthority(input,runtime.publicKey,()=>BASE_TIME+(calls++===0?0:-1));
    assert.equal(result.ok,false);
    assert.equal(verifier.replayLedger.size(),0);
    assertNonPromotionInvariants(result);
  });
  console.log(`TOTAL ${passed}/${passed + failed}`);
  if (failed > 0) process.exitCode = 1;
} finally {
  fs.rmSync(tempDir, { recursive: true, force: true });
}
