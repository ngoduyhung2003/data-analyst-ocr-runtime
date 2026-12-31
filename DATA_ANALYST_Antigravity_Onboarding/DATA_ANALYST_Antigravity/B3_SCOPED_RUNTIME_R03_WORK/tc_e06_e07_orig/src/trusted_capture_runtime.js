'use strict';
/**
 * Isolated Self-Observing Trusted Capture Authority Runtime (TC-E02).
 *
 * Security properties:
 *  - Sealed Ed25519 signing key inside runtime closure: NO blind-signing API,
 *    NO exportPrivateKey(), NO sign(callerReceipt) or signHash(callerHash).
 *  - Self-observing acquisition: runtime itself fetches HNX/VSDC/profile/(optional 302)/
 *    article/PDF (HTTP 200 or HTTP 206 Range 524,288B with Strong ETag + If-Match)
 *    through a policy-checked transport, hashes actual bytes, runs pinned
 *    compare_exchange_directories.py + HnxChainR02.gs + RangeCoreR01.gs + AcquisitionCoreR01.gs,
 *    writes immutable SQLite Proof Store via proof_store.js + real_archive.js, reads back
 *    the snapshot pin, and ONLY THEN signs the canonical R01 receipt + companion
 *    DA_TRUSTED_CAPTURE_ENVELOPE_R01 attestation.
 *  - Strict lane separation: isolated runtime ONLY emits `SYNTHETIC_TEST` lane receipts
 *    with `custodyClass = 'SYNTHETIC_EPHEMERAL_IN_MEMORY'`. `REAL_ROOT` remains `null`;
 *    real/live lane signing is hard-refused until an independently governed runtime & root exist.
 *  - Zero live network calls in isolated mode (transport must be explicitly injected).
 */

const crypto = require('node:crypto');
const cp = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const { createSnapshot, readSnapshot, sha } = require('../legacy/gate/proof_store');
const { pack } = require('../legacy/gate/real_archive');
const { canonical } = require('../legacy/r02/src/registry');
const { CHUNK, MAX_DOC, verifyRangeSequence } = require('./range_pdf_transport');
const { validateGasCaptureJobRequest } = require('./gas_handoff_boundary');

const SCOPE = 'EXCHANGE_DOCUMENT_ONLY';
const SCHEMA_200 = 'DA_EXCHANGE_DOCUMENT_AUTHORITY_R01';
const SCHEMA_206 = 'DA_EXCHANGE_DOCUMENT_AUTHORITY_R01_RANGE_206';
const ENVELOPE_SCHEMA = 'DA_TRUSTED_CAPTURE_ENVELOPE_R01';
const SYNTHETIC_LANE = 'SYNTHETIC_TEST';
const MAX_HTML = 500000;
const MAX_AGE = 24 * 3600000;

const PINNED_RUNTIME_FILES = Object.freeze([
  'src/trusted_capture_runtime.js',
  'src/gas_handoff_boundary.js',
  'src/exchange_document_authority.js',
  'src/range_pdf_transport.js',
  'src/compare_exchange_directories.py',
  'legacy/hnx/IRRegistryProvider.gs',
  'legacy/hnx/HnxProfileReader.gs',
  'legacy/hnx/HnxDisclosureChain.gs',
  'legacy/hnx/HnxChainR02.gs',
  'legacy/acq/RangeCoreR01.gs',
  'legacy/acq/AcquisitionCoreR01.gs',
  'legacy/gate/proof_store.js',
  'legacy/gate/real_archive.js',
  'src/trusted_capture_verifier.js',
  'src/persistent_replay_ledger.js',
  'legacy/r02/src/registry.js',
  'legacy/r02/baseline/test/pinned/BIntegrationSandbox.core.gs',
  'legacy/r02/baseline/test/pinned/G2B1Adapter.gs',
  'legacy/r02/baseline/test/pinned/IRRegistryProvider.gs',
  'legacy/verifier/authority_verifier.py',
  'legacy/verifier/authority_replay.py',
  'legacy/verifier/certificate_fields.py'
]);

const BASE_DIR = path.resolve(__dirname, '..');

function need(cond, reason) {
  if (!cond) throw new Error(reason);
}

function originMatch(u, host) {
  try {
    const x = new URL(u);
    return (
      x.protocol === 'https:' &&
      x.host === host &&
      !x.username &&
      !x.password &&
      !x.hash &&
      x.href === u
    );
  } catch {
    return false;
  }
}

/**
 * Computes a deterministic SHA-256 fingerprint over the exact reviewed capture
 * runtime + pinned HNX/Range/Proof-Store modules.
 */
function computeRuntimeCodePin(baseDir = BASE_DIR) {
  const entries = PINNED_RUNTIME_FILES.map((rel) => {
    const full = path.join(baseDir, rel);
    const bytes = fs.readFileSync(full);
    return { file: rel, sha256: sha(bytes), bytes: bytes.length };
  });
  return {
    pin: sha(Buffer.from(canonical({ schema: 'DA_CAPTURE_RUNTIME_CODE_PIN_R02', files: entries }))),
    files: entries
  };
}

function createLegacyVm() {
  const ctx = vm.createContext({}, { codeGeneration: { strings: false, wasm: false } });
  for (const f of ['IRRegistryProvider', 'HnxProfileReader', 'HnxDisclosureChain', 'HnxChainR02']) {
    vm.runInContext(
      fs.readFileSync(path.join(BASE_DIR, 'legacy/hnx', f + '.gs'), 'utf8'),
      ctx,
      { filename: f }
    );
  }
  for (const f of ['RangeCoreR01', 'AcquisitionCoreR01']) {
    vm.runInContext(
      fs.readFileSync(path.join(BASE_DIR, 'legacy/acq', f + '.gs'), 'utf8'),
      ctx,
      { filename: f }
    );
  }
  return ctx;
}

function compareDirectoriesStrict(hnxBody, vsdcBody, identity) {
  const payload = JSON.stringify({
    identity,
    raw: {
      hnx: hnxBody.toString('base64'),
      vsdc: vsdcBody.toString('base64')
    }
  });
  const res = cp.spawnSync(
    'python3',
    ['-I', '-B', path.join(__dirname, 'compare_exchange_directories.py')],
    {
      input: payload,
      encoding: 'utf8',
      timeout: 5000,
      maxBuffer: 16384,
      env: { ...process.env, PYTHONNOUSERSITE: '1' }
    }
  );
  need(!res.error && !res.signal && res.status === 0, 'CAPTURE_DIRECTORY_IDENTITY_CONFLICT');
  const got = JSON.parse(res.stdout);
  need(
    got.matched === true &&
      got.source_pins.hnx === sha(hnxBody) &&
      got.source_pins.vsdc === sha(vsdcBody),
    'CAPTURE_DIRECTORY_BINDING_FAILED'
  );
}

/**
 * Instantiates an isolated, sealed Trusted Capture Authority Runtime.
 * Only supports synthetic ephemeral in-memory keys in this offline task.
 * NEVER exposes its private key or a blind-signing method.
 */
function createIsolatedTrustedCaptureRuntime({
  transport,
  clock = () => Date.now(),
  lane = SYNTHETIC_LANE,
  custodyClass = 'SYNTHETIC_EPHEMERAL_IN_MEMORY',
  runtimeId = 'isolated-synthetic-capture-r01'
} = {}) {
  need(typeof transport === 'function', 'CAPTURE_TRANSPORT_REQUIRED');
  need(typeof clock === 'function', 'CAPTURE_CLOCK_REQUIRED');
  // Hard refusal to bootstrap real authority from isolated runtime
  need(lane === SYNTHETIC_LANE, 'REAL_LANE_CAPTURE_NOT_AUTHORIZED');
  need(custodyClass === 'SYNTHETIC_EPHEMERAL_IN_MEMORY', 'UNSUPPORTED_ISOLATED_CUSTODY_CLASS');

  // Private key sealed inside closure; never exported, never written to disk.
  const { publicKey, privateKey } = crypto.generateKeyPairSync('ed25519');
  const runtimeCode = computeRuntimeCodePin();
  const legacyCtx = createLegacyVm();

  function fetchChecked(role, url, expectedHost, opts = {}) {
    need(originMatch(url, expectedHost), 'CAPTURE_ORIGIN_POLICY_VIOLATION');
    const reqOpts = Object.freeze({
      method: 'GET',
      followRedirects: false,
      tlsVerified: true,
      headers: Object.freeze({ ...(opts.headers || {}) })
    });
    const startAt = clock();
    need(Number.isSafeInteger(startAt) && startAt > 0, 'CAPTURE_CLOCK_INVALID');
    const resp = transport({ role, url, options: reqOpts });
    const endAt = clock();
    need(
      Number.isSafeInteger(endAt) && endAt >= startAt && endAt - startAt <= 60000,
      'CAPTURE_TIMING_INVALID'
    );
    need(resp && typeof resp === 'object' && Buffer.isBuffer(resp.body), 'CAPTURE_RESPONSE_INVALID');
    need(resp.tlsVerified === true && resp.followRedirects === false, 'CAPTURE_TLS_OR_REDIRECT_POLICY');
    const observedAt = Number.isSafeInteger(resp.observedAt) ? resp.observedAt : endAt;
    const elapsedMs = Number.isSafeInteger(resp.elapsedMs) ? resp.elapsedMs : endAt - startAt;
    need(
      Number.isSafeInteger(observedAt) &&
        observedAt > 0 &&
        Number.isSafeInteger(elapsedMs) &&
        elapsedMs >= 0 &&
        elapsedMs <= 60000 &&
        observedAt - elapsedMs > 0,
      'CAPTURE_OBSERVED_TIME_INVALID'
    );
    return {
      url,
      status: resp.status,
      headers: resp.headers || {},
      contentType: resp.contentType,
      location: resp.location === undefined ? null : resp.location,
      body: Buffer.from(resp.body),
      tlsVerified: true,
      followRedirects: false,
      observedAt,
      elapsedMs
    };
  }

  function packHtmlOr200Source(role, res, expectedStatus, expectedContentTypeRe, maxBytes) {
    need(res.status === expectedStatus, 'CAPTURE_HTTP_STATUS_UNEXPECTED');
    need(expectedContentTypeRe.test(String(res.contentType || '')), 'CAPTURE_CONTENT_TYPE_INVALID');
    need(res.body.length > 0 && res.body.length <= maxBytes, 'CAPTURE_BODY_SIZE_OUT_OF_BOUNDS');
    if (expectedStatus === 302) {
      need(typeof res.location === 'string' && res.location.length > 0, 'CAPTURE_REDIRECT_LOCATION_MISSING');
    } else {
      need(res.location === null, 'CAPTURE_UNEXPECTED_LOCATION');
    }
    const digest = sha(res.body);
    const meta = {
      url: res.url,
      sha256: digest,
      bytes: res.body.length,
      captured_at: new Date(res.observedAt).toISOString(),
      status: res.status,
      contentType: res.contentType,
      location: res.location,
      tlsVerified: true,
      followRedirects: false
    };
    const packed = pack(res.body, meta);
    const sourceEntry = {
      ref: packed.ref,
      url: res.url,
      sha256: digest,
      size: res.body.length,
      observedAt: res.observedAt,
      status: res.status,
      contentType: res.contentType,
      location: res.location,
      tlsVerified: true,
      followRedirects: false
    };
    const chainCapture = {
      ...sourceEntry,
      finalUrl: res.url,
      permission: 'OWNER_ATTESTED',
      redirect: false
    };
    return { packed, sourceEntry, chainCapture, body: res.body, digest };
  }

  /**
   * Executes the full self-observing capture pipeline for ONE validated GAS job request,
   * writes the immutable SQLite Proof Store, verifies directories/disclosure-chain/PDF
   * internally, and signs the canonical R01 receipt + companion custody envelope.
   */
  function executeAuthorizedCapture({ jobRequest, dbPath, pdfTransportMode = 'AUTO' } = {}) {
    // 1. Reject any caller-supplied evidence / blind signing / authority overrides
    const job = validateGasCaptureJobRequest(jobRequest);
    need(typeof dbPath === 'string' && dbPath.length > 0, 'CAPTURE_DB_PATH_REQUIRED');
    need(['AUTO', 'HTTP_200', 'HTTP_206_RANGE'].includes(pdfTransportMode), 'CAPTURE_PDF_MODE_INVALID');

    const objs = new Map();
    const addObjects = (arr) => {
      for (const o of arr) objs.set(o.digest, o);
    };
    const bodiesByHash = new Map();
    const sources = {};

    // 2. Fetch and verify independent official HNX + VSDC directories
    const hnxRes = fetchChecked('hnx', job.routes.hnx, 'hnx.vn');
    const hnxPack = packHtmlOr200Source('hnx', hnxRes, 200, /^text\/html\s*;\s*charset=utf-8$/i, MAX_HTML);
    addObjects(hnxPack.packed.objects);
    bodiesByHash.set(hnxPack.digest, hnxPack.body);
    sources.hnx = hnxPack.sourceEntry;

    const vsdcRes = fetchChecked('vsdc', job.routes.vsdc, 'vsdc.vn');
    const vsdcPack = packHtmlOr200Source('vsdc', vsdcRes, 200, /^text\/html\s*;\s*charset=utf-8$/i, MAX_HTML);
    addObjects(vsdcPack.packed.objects);
    bodiesByHash.set(vsdcPack.digest, vsdcPack.body);
    sources.vsdc = vsdcPack.sourceEntry;

    compareDirectoriesStrict(hnxPack.body, vsdcPack.body, job.identity);

    // 3. Fetch profile -> parse latest article route -> optional bounded 302 redirect -> article
    const profileRes = fetchChecked('profile', job.routes.profile, 'www.hnx.vn');
    const profilePack = packHtmlOr200Source('profile', profileRes, 200, /^text\/html\s*;\s*charset=utf-8$/i, MAX_HTML);
    addObjects(profilePack.packed.objects);
    bodiesByHash.set(profilePack.digest, profilePack.body);
    sources.profile = profilePack.sourceEntry;

    const io = {
      readBytes: (h) => bodiesByHash.get(h),
      shaBytes: sha,
      shaText: sha,
      decodeUtf8: (b) => new TextDecoder('utf8', { fatal: true, ignoreBOM: true }).decode(b)
    };
    const profParsed = legacyCtx.daIRBProfile_(job.identity, profilePack.chainCapture, io);
    need(profParsed.type === 'PROFILE_VERIFIED', 'CAPTURE_PROFILE_INVALID');
    const sortedArticles = profParsed.proof.articles
      .map((a) => ({ a, t: legacyCtx.daIRCDate_(a.publicationDisplay) }))
      .sort((x, y) => y.t - x.t);
    need(sortedArticles.length > 0, 'CAPTURE_NO_ARTICLES');
    need(
      !(sortedArticles.length > 1 && sortedArticles[0].t === sortedArticles[1].t),
      'CAPTURE_LATEST_ARTICLE_AMBIGUOUS'
    );
    const articleUrl = sortedArticles[0].a.url;
    need(originMatch(articleUrl, 'www.hnx.vn'), 'CAPTURE_ARTICLE_ORIGIN_INVALID');

    let redirectPack = null;
    let articlePack = null;
    const firstArticleRes = fetchChecked('article_or_redirect', articleUrl, 'www.hnx.vn');
    if (firstArticleRes.status === 302) {
      redirectPack = packHtmlOr200Source('redirect', firstArticleRes, 302, /^text\/html\s*;\s*charset=utf-8$/i, MAX_HTML);
      addObjects(redirectPack.packed.objects);
      bodiesByHash.set(redirectPack.digest, redirectPack.body);
      sources.redirect = redirectPack.sourceEntry;

      const origPath = new URL(articleUrl).pathname;
      const expectedLoc = '/vi-vn' + origPath;
      const expectedDest = 'https://www.hnx.vn' + expectedLoc;
      need(
        firstArticleRes.location === expectedLoc || firstArticleRes.location === expectedDest,
        'CAPTURE_REDIRECT_TARGET_INVALID'
      );
      const artRes = fetchChecked('article', expectedDest, 'www.hnx.vn');
      articlePack = packHtmlOr200Source('article', artRes, 200, /^text\/html\s*;\s*charset=utf-8$/i, MAX_HTML);
    } else {
      articlePack = packHtmlOr200Source('article', firstArticleRes, 200, /^text\/html\s*;\s*charset=utf-8$/i, MAX_HTML);
    }
    addObjects(articlePack.packed.objects);
    bodiesByHash.set(articlePack.digest, articlePack.body);
    sources.article = articlePack.sourceEntry;

    // 4. Verify HNX disclosure chain BEFORE fetching PDF
    const chain = legacyCtx.daHIR2Chain_(
      job.identity,
      profilePack.chainCapture,
      redirectPack ? redirectPack.chainCapture : null,
      articlePack.chainCapture,
      io
    );
    need(chain.type === 'DISCLOSURE_LINKS_OBSERVED', 'CAPTURE_DISCLOSURE_CHAIN_FAILED');
    // Reject future-dated publication BEFORE fetching PDF or signing anything
    need(
      legacyCtx.daIRCDate_(chain.proof.publication) - 7 * 3600000 <= profilePack.sourceEntry.observedAt,
      'CAPTURE_PUBLICATION_IN_FUTURE'
    );
    const candidates = chain.documents.filter((d) => d.kind === 'BCTC_CANDIDATE');
    need(candidates.length > 0, 'CAPTURE_NO_BCTC_CANDIDATE');

    let documentUrl;
    if (job.expectedDocumentUrl) {
      const matched = candidates.filter((d) => d.url === job.expectedDocumentUrl);
      need(matched.length === 1, 'CAPTURE_EXPECTED_DOC_URL_NOT_IN_CHAIN');
      documentUrl = job.expectedDocumentUrl;
    } else {
      need(candidates.length === 1, 'CAPTURE_MULTIPLE_BCTC_AMBIGUOUS');
      documentUrl = candidates[0].url;
    }
    need(
      /^https:\/\/owa\.hnx\.vn\/ftp\/\/\/cims\/\d{4}\/[A-Za-z0-9_-]+\/\d+_[A-Za-z0-9_.-]+\.pdf$/.test(documentUrl) &&
        !documentUrl.includes('..'),
      'CAPTURE_PDF_URL_INVALID'
    );

    // 5. Fetch PDF via HTTP 200 OR bounded HTTP 206 Range (524,288B chunks, strong ETag + If-Match)
    let schema;
    if (pdfTransportMode === 'HTTP_200') {
      schema = SCHEMA_200;
      const pdfRes = fetchChecked('pdf', documentUrl, 'owa.hnx.vn');
      const pdfPack = packHtmlOr200Source('pdf', pdfRes, 200, /^application\/pdf$/, MAX_DOC);
      need(
        /^%PDF-\d\.\d/.test(pdfPack.body.subarray(0, 8).toString('ascii')) &&
          /%%EOF\s*$/.test(pdfPack.body.subarray(-1024).toString('ascii')),
        'CAPTURE_PDF_ENVELOPE_INVALID'
      );
      addObjects(pdfPack.packed.objects);
      sources.pdf = pdfPack.sourceEntry;
    } else {
      // HTTP 206 Range (or AUTO starting with Range probe 0-524287)
      const firstRange = `bytes=0-${CHUNK - 1}`;
      const probe = fetchChecked('pdf_range', documentUrl, 'owa.hnx.vn', {
        headers: { Range: firstRange, 'Accept-Encoding': 'identity' }
      });

      if (pdfTransportMode === 'AUTO' && probe.status === 200) {
        schema = SCHEMA_200;
        const pdfPack = packHtmlOr200Source('pdf', probe, 200, /^application\/pdf$/, MAX_DOC);
        need(
          /^%PDF-\d\.\d/.test(pdfPack.body.subarray(0, 8).toString('ascii')) &&
            /%%EOF\s*$/.test(pdfPack.body.subarray(-1024).toString('ascii')),
          'CAPTURE_PDF_ENVELOPE_INVALID'
        );
        addObjects(pdfPack.packed.objects);
        sources.pdf = pdfPack.sourceEntry;
      } else {
        schema = SCHEMA_206;
        const maxParts = Math.ceil(MAX_DOC / CHUNK);
        const parts = [];
        const rawChunks = [];

        function acceptPart(res, index, start, requestRange, requestIfMatch, expectedTotal, expectedEtag) {
          need(res.status === 206, 'CAPTURE_RANGE_STATUS_NOT_206');
          need(res.location === null, 'CAPTURE_RANGE_UNEXPECTED_LOCATION');
          const hdrs = legacyCtx.daRangeHeaders_(res.headers);
          need(hdrs.invalid.length === 0, 'CAPTURE_RANGE_INVALID_HEADERS');
          need(hdrs.out['content-type'] === 'application/pdf', 'CAPTURE_RANGE_MIME_INVALID');
          const m = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(hdrs.out['content-range'] || '');
          need(Boolean(m), 'CAPTURE_RANGE_CONTENT_RANGE_INVALID');
          const total = Number(m[3]);
          const etag = hdrs.out.etag;
          need(legacyCtx.daRangeStrong_(etag), 'CAPTURE_RANGE_WEAK_OR_MISSING_ETAG');
          const requestEnd = index === 0 ? CHUNK - 1 : Math.min(start + CHUNK - 1, total - 1);
          const verdict = legacyCtx.daRangeCheck_(
            res.status,
            hdrs.out,
            hdrs.invalid,
            res.body,
            start,
            requestEnd,
            expectedTotal,
            expectedEtag
          );
          need(verdict === 'RANGE_VALID_STRONG_ETAG', 'CAPTURE_RANGE_CHECK_FAILED');

          const capture = {
            url: documentUrl,
            status: 206,
            headers: hdrs.out,
            invalidHeaders: hdrs.invalid,
            requestRange,
            requestIfMatch,
            size: res.body.length,
            sha256: sha(res.body),
            elapsedMs: res.elapsedMs,
            observedAt: res.observedAt
          };
          const transportMeta = {
            tlsVerified: true,
            followRedirects: false,
            location: null,
            requestAcceptEncoding: 'identity'
          };
          const archiveReceipt = {
            ...capture,
            ...transportMeta,
            bytes: capture.size,
            captured_at: new Date(capture.observedAt).toISOString()
          };
          const packed = pack(res.body, archiveReceipt);
          addObjects(packed.objects);
          parts.push({ ref: packed.ref, capture, transport: transportMeta });
          rawChunks.push(res.body);
          return { total, etag, nextOffset: start + res.body.length };
        }

        const p0 = acceptPart(probe, 0, 0, firstRange, null, null, null);
        let offset = p0.nextOffset;
        let idx = 1;
        while (offset < p0.total) {
          need(idx < maxParts, 'CAPTURE_RANGE_MAX_PARTS_EXCEEDED');
          const end = Math.min(offset + CHUNK - 1, p0.total - 1);
          const rangeHdr = `bytes=${offset}-${end}`;
          const nextRes = fetchChecked('pdf_range', documentUrl, 'owa.hnx.vn', {
            headers: {
              Range: rangeHdr,
              'If-Match': p0.etag,
              'Accept-Encoding': 'identity'
            }
          });
          const pi = acceptPart(nextRes, idx, offset, rangeHdr, p0.etag, p0.total, p0.etag);
          offset = pi.nextOffset;
          idx++;
        }

        const assembled = Buffer.concat(rawChunks);
        const assemblySha = sha(assembled);
        // Self-verify full range sequence using exact Range-aware validator BEFORE signing
        const rangeRes = verifyRangeSequence(
          {
            url: documentUrl,
            size: p0.total,
            sha256: assemblySha,
            etag: p0.etag,
            chunkSize: CHUNK,
            records: parts.map((p) => p.capture)
          },
          (_, i) => rawChunks[i]
        );
        need(rangeRes.firstAt >= articlePack.sourceEntry.observedAt, 'CAPTURE_RANGE_PRECEDES_ARTICLE');
        sources.pdf = {
          transport: 'HTTP_206_RANGE',
          url: documentUrl,
          size: p0.total,
          sha256: assemblySha,
          etag: p0.etag,
          chunkSize: CHUNK,
          parts
        };
      }
    }

    // 6. Write immutable SQLite Proof Store and verify post-write readback pin
    const snapMeta = createSnapshot(dbPath, [...objs.values()], [], 'HISTORICAL_QUARANTINE');
    const pin = snapMeta.snapshotSha256;
    const verifiedSnap = readSnapshot(dbPath, pin);
    need(verifiedSnap.manifest.mode === 'HISTORICAL_QUARANTINE', 'CAPTURE_SNAPSHOT_READBACK_MODE');

    // 7. Build exact canonical R01 receipt (100% compatible with unmodified exchange_document_authority.js)
    const now = clock();
    need(Number.isSafeInteger(now) && now > 0, 'CAPTURE_CLOCK_INVALID');
    const receipt = {
      schema,
      scope: SCOPE,
      lane,
      snapshotPin: pin,
      rowHash: job.rowHash,
      identity: { ...job.identity },
      sources,
      documentUrl,
      chainRef: chain.ref
    };
    const receiptBytes = Buffer.from(canonical(receipt), 'utf8');
    const signature = crypto.sign(null, receiptBytes, privateKey);

    // 8. Sign companion Runtime Custody & Anti-Replay Envelope
    const captureNonce = crypto.randomBytes(32).toString('hex');
    const envelope = {
      schema: ENVELOPE_SCHEMA,
      runtimeId,
      runtimeCodePin: runtimeCode.pin,
      custodyClass,
      lane,
      scope: SCOPE,
      receiptSha256: sha(receiptBytes),
      snapshotPin: pin,
      rowHash: job.rowHash,
      captureNonce,
      issuedAt: now
    };
    const envelopeBytes = Buffer.from(canonical(envelope), 'utf8');
    const envelopeSignature = crypto.sign(null, envelopeBytes, privateKey);

    return {
      // Exact input object accepted by unmodified exchange_document_authority.js
      authorityInput: {
        db: dbPath,
        pin,
        receiptBytes,
        signature,
        cells: job.cells.slice(),
        documentUrl
      },
      // Companion custody + runtime-pin + anti-replay attestation
      custodyAttestation: {
        envelopeBytes,
        envelopeSignature
      },
      metadata: Object.freeze({
        schema,
        lane,
        custodyClass,
        runtimeId,
        runtimeCodePin: runtimeCode.pin,
        snapshotPin: pin,
        receiptSha256: sha(receiptBytes),
        captureNonce,
        issuedAt: now,
        maxAgeMs: MAX_AGE
      })
    };
  }

  // Expose ONLY verification public key, code pin, and self-observing capture entrypoint.
  // Explicitly NO privateKey, NO sign(), NO signHash().
  return Object.freeze({
    publicKey,
    runtimeId,
    runtimeCodePin: runtimeCode.pin,
    custodyClass,
    lane,
    executeAuthorizedCapture
  });
}

module.exports = {
  ENVELOPE_SCHEMA,
  PINNED_RUNTIME_FILES,
  computeRuntimeCodePin,
  createIsolatedTrustedCaptureRuntime
};
