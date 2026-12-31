'use strict';
/**
 * Strict handoff boundary between Apps Script SANDBOX (untrusted/mutable HEAD)
 * and a Trusted Capture Authority Runtime.
 *
 * Rules:
 *  - Apps Script may ONLY send a minimal job request (queue row cells, issuer identity,
 *    and official route URLs). It may NEVER send raw HTML/PDF bytes, SHA-256 hashes,
 *    HTTP headers/statuses, receipts, signatures, trust roots, or authority overrides.
 *  - Capture Authority returns ONLY a scoped readback summary (`EXCHANGE_DOCUMENT_ONLY`);
 *    it NEVER grants provider_ready, issuer_authority, queue_admission, or valuationAllowed.
 */

const { sha } = require('../legacy/gate/proof_store');

const GAS_JOB_SCHEMA = 'DA_GAS_CAPTURE_JOB_REQUEST_R01';
const GAS_RETURN_SCHEMA = 'DA_GAS_CAPTURE_SUMMARY_R01';

const EXACT_JOB_KEYS = Object.freeze([
  'schema',
  'jobId',
  'cells',
  'identity',
  'routes',
  'expectedDocumentUrl'
]);

const EXACT_ROUTE_KEYS = Object.freeze(['hnx', 'vsdc', 'profile']);

const FORBIDDEN_CALLER_FIELDS = Object.freeze([
  'body',
  'bytes',
  'raw',
  'pdf',
  'html',
  'sha256',
  'digest',
  'hash',
  'headers',
  'status',
  'observedAt',
  'captured_at',
  'receipt',
  'receiptBytes',
  'signature',
  'sources',
  'parts',
  'etag',
  'publicKey',
  'privateKey',
  'trustRoot',
  'root',
  'realRoot',
  'lane',
  'scope',
  'provider_ready',
  'issuer_authority',
  'queue_admission',
  'financial_verification',
  'valuationAllowed',
  'trusted',
  'override'
]);

function exact(obj, keys) {
  return (
    Boolean(obj) &&
    typeof obj === 'object' &&
    !Array.isArray(obj) &&
    Object.keys(obj).length === keys.length &&
    keys.every((k) => Object.hasOwn(obj, k))
  );
}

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

function scanForForbiddenKeys(value, depth = 0) {
  if (depth > 6 || !value || typeof value !== 'object') return;
  if (Array.isArray(value)) {
    for (const item of value) scanForForbiddenKeys(item, depth + 1);
    return;
  }
  for (const key of Object.keys(value)) {
    if (FORBIDDEN_CALLER_FIELDS.includes(key)) {
      throw new Error('BLIND_SIGNING_FORBIDDEN');
    }
    scanForForbiddenKeys(value[key], depth + 1);
  }
}

/**
 * Validates an inbound capture job request coming from Apps Script / queue coordinator.
 * Fails closed on any caller-supplied evidence, trust root, or authority override.
 */
function validateGasCaptureJobRequest(request) {
  need(Boolean(request) && typeof request === 'object' && !Array.isArray(request), 'GAS_HANDOFF_INVALID_SHAPE');
  // Check forbidden blind-signing / self-attestation keys FIRST before exact-key check
  for (const k of Object.keys(request)) {
    if (FORBIDDEN_CALLER_FIELDS.includes(k)) {
      throw new Error('BLIND_SIGNING_FORBIDDEN');
    }
  }
  need(exact(request, EXACT_JOB_KEYS), 'GAS_HANDOFF_UNEXPECTED_FIELDS');
  need(request.schema === GAS_JOB_SCHEMA, 'GAS_HANDOFF_SCHEMA_INVALID');
  scanForForbiddenKeys(request.identity);
  scanForForbiddenKeys(request.routes);

  const cells = request.cells;
  need(
    Array.isArray(cells) &&
      cells.length === 9 &&
      cells.every((x) => typeof x === 'string') &&
      cells[8].length <= 50000,
    'GAS_HANDOFF_ROW_SHAPE'
  );
  const [id, date, retrieved, kind, symbol, exchange, status, url, details] = cells;
  need(
    request.jobId === id &&
      /^[A-Z0-9]{3,12}$/.test(symbol) &&
      exchange === 'HNX' &&
      kind === 'FINANCE_RESEARCH' &&
      status === 'QUEUED' &&
      /^\d{4}-\d{2}-\d{2}$/.test(date) &&
      id === `SCAN:${date}:FINANCE_RESEARCH:${symbol}` &&
      Number.isFinite(Date.parse(retrieved)) &&
      /^https:\/\//.test(url),
    'GAS_HANDOFF_ROW_IDENTITY'
  );

  let d;
  try {
    d = JSON.parse(details);
  } catch {
    throw new Error('GAS_HANDOFF_ROW_DETAILS_JSON');
  }
  need(
    d &&
      typeof d === 'object' &&
      !Array.isArray(d) &&
      d.symbol === symbol &&
      d.board === exchange &&
      d.stage === 'RESEARCH_QUEUE' &&
      d.verification === 'PENDING' &&
      d.url === url &&
      d.attempts === 0 &&
      typeof d.asOf === 'string' &&
      /^\d{4}-\d{2}-\d{2}$/.test(d.asOf) &&
      !Object.hasOwn(d, 'retryAt') &&
      !Object.hasOwn(d, 'commit') &&
      (!Object.hasOwn(d, 'leaseId') || d.leaseId === null) &&
      (!Object.hasOwn(d, 'leaseUntil') || d.leaseUntil === 0) &&
      !Object.hasOwn(d, 'irx') &&
      !Object.hasOwn(d, 'trustRoot') &&
      !Object.hasOwn(d, 'publicKey') &&
      !Object.hasOwn(d, 'realRoot'),
    'GAS_HANDOFF_ROW_NOT_FRESH_UNBOUND'
  );

  const i = request.identity;
  need(
    exact(i, ['symbol', 'exchange', 'name', 'issuerId', 'isin']) &&
      i.symbol === symbol &&
      i.exchange === exchange &&
      /^\d{10}$/.test(i.issuerId) &&
      /^[A-Z0-9]{12}$/.test(i.isin) &&
      typeof i.name === 'string' &&
      i.name.trim() === i.name &&
      i.name.length > 0 &&
      i.name.length <= 300 &&
      i.name === i.name.normalize('NFC') &&
      !/[<>\x00-\x1f\x7f]/.test(i.name),
    'GAS_HANDOFF_IDENTITY_CONFLICT'
  );

  const routes = request.routes;
  need(exact(routes, EXACT_ROUTE_KEYS), 'GAS_HANDOFF_ROUTES_INVALID');
  need(
    originMatch(routes.hnx, 'hnx.vn') &&
      new URL(routes.hnx).pathname === `/vi-vn/cophieu-etfs/chi-tiet-chung-khoan-ny-${i.symbol.toLowerCase()}.html` &&
      !new URL(routes.hnx).search,
    'GAS_HANDOFF_HNX_ROUTE_INVALID'
  );
  need(
    originMatch(routes.vsdc, 'vsdc.vn') &&
      /^\/vi\/ad1\/\d+$/.test(new URL(routes.vsdc).pathname) &&
      !new URL(routes.vsdc).search,
    'GAS_HANDOFF_VSDC_ROUTE_INVALID'
  );
  need(originMatch(routes.profile, 'www.hnx.vn'), 'GAS_HANDOFF_PROFILE_ROUTE_INVALID');

  if (request.expectedDocumentUrl !== null) {
    need(
      typeof request.expectedDocumentUrl === 'string' &&
        /^https:\/\/owa\.hnx\.vn\/ftp\/\/\/cims\/\d{4}\/[A-Za-z0-9_-]+\/\d+_[A-Za-z0-9_.-]+\.pdf$/.test(
          request.expectedDocumentUrl
        ) &&
        !request.expectedDocumentUrl.includes('..') &&
        request.expectedDocumentUrl !== url,
      'GAS_HANDOFF_DOC_URL_INVALID'
    );
  }

  return Object.freeze({
    jobId: id,
    rowHash: sha(JSON.stringify(cells)),
    cells: cells.slice(),
    identity: Object.freeze({ ...i }),
    routes: Object.freeze({ ...routes }),
    expectedDocumentUrl: request.expectedDocumentUrl
  });
}

/**
 * Projects a verified Exchange Document Authority result into a strict read-only
 * return summary suitable for Apps Script logging/tracking without exposing keys
 * or granting any provider/issuer/queue/financial authority.
 */
function buildGasReturnSummary(verifiedResult) {
  if (!verifiedResult || verifiedResult.ok !== true) {
    return Object.freeze({
      schema: GAS_RETURN_SCHEMA,
      ok: false,
      reason: verifiedResult ? verifiedResult.reason || 'VERIFICATION_FAILED' : 'VERIFICATION_FAILED',
      scope: 'EXCHANGE_DOCUMENT_ONLY',
      provider_ready: false,
      issuer_authority: 'UNVERIFIED',
      queue_admission: 'BLOCKED',
      financial_verification: 'PENDING',
      valuationAllowed: false
    });
  }
  return Object.freeze({
    schema: GAS_RETURN_SCHEMA,
    ok: true,
    scope: 'EXCHANGE_DOCUMENT_ONLY',
    document_scope: verifiedResult.document_scope,
    lane: verifiedResult.lane,
    jobId: verifiedResult.jobId,
    documentId: verifiedResult.documentId,
    documentUrl: verifiedResult.documentUrl,
    chainRef: verifiedResult.chainRef,
    snapshotPin: verifiedResult.snapshotPin,
    receiptSha256: verifiedResult.receiptSha256,
    runtimeCodePin: verifiedResult.runtimeCodePin || null,
    custodyClass: verifiedResult.custodyClass || null,
    expiresAt: verifiedResult.expiresAt,
    transport: verifiedResult.transport ? Object.freeze({ ...verifiedResult.transport }) : null,
    // Hard-locked non-promotion invariants
    provider_ready: false,
    issuer_authority: 'UNVERIFIED',
    queue_admission: 'BLOCKED',
    financial_verification: 'PENDING',
    valuationAllowed: false
  });
}

module.exports = {
  GAS_JOB_SCHEMA,
  GAS_RETURN_SCHEMA,
  FORBIDDEN_CALLER_FIELDS,
  validateGasCaptureJobRequest,
  buildGasReturnSummary
};
