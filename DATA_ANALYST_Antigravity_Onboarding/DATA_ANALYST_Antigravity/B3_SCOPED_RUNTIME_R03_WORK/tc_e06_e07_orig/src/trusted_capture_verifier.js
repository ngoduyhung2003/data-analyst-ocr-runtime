'use strict';
/**
 * Custody-Gated & Replay-Protected Trusted Capture Authority Verifier (TC-E02).
 *
 * Wraps unmodified `src/exchange_document_authority.js` without weakening any
 * existing check. Adds:
 *  - Explicit `REAL_ROOT = null` lock (real lane ALWAYS fails closed).
 *  - Custody independence policy gate: rejects Windows single-user DPAPI/CNG/TPM,
 *    mutable GAS HEAD, Owner-asserted keys, caller-supplied roots, and blind signers
 *    from ever promoting to REAL_ROOT.
 *  - Runtime code fingerprint pinning (`expectedRuntimeCodePin`).
 *  - Single-use anti-replay consumption ledger (blocks duplicate `receiptSha256`,
 *    `captureNonce`, or `rowHash+snapshotPin` replay).
 *  - Strict non-promotion invariants (`provider_ready: false`,
 *    `issuer_authority: 'UNVERIFIED'`, `queue_admission: 'BLOCKED'`,
 *    `financial_verification: 'PENDING'`, `valuationAllowed: false`).
 */

const crypto = require('node:crypto');
const { sha } = require('../legacy/gate/proof_store');
const { canonical } = require('../legacy/r02/src/registry');
const {
  openExchangeDocumentAuthority,
  verifySyntheticExchangeDocument
} = require('./exchange_document_authority');
const { ENVELOPE_SCHEMA, computeRuntimeCodePin } = require('./trusted_capture_runtime');
const {openPersistentReplayLedger}=require('./persistent_replay_ledger');

// Deliberately null. No independent real custody/runtime principal is provisioned.
const REAL_ROOT = null;
const SCOPE = 'EXCHANGE_DOCUMENT_ONLY';
const MAX_AGE = 24 * 3600000;

const NON_INDEPENDENT_CUSTODY_CLASSES = Object.freeze([
  'UNTRUSTED_CALLER_SUPPLIED',
  'MUTABLE_GAS_HEAD',
  'SAME_USER_WINDOWS_DPAPI',
  'SAME_USER_WINDOWS_CNG',
  'SAME_USER_WINDOWS_TPM',
  'OWNER_ASSERTED_ONLY',
  'BLIND_SIGNING_ORACLE',
  'SYNTHETIC_EPHEMERAL_IN_MEMORY'
]);

const hex = (x) => typeof x === 'string' && /^[a-f0-9]{64}$/.test(x);
const exact = (o, keys) =>
  Boolean(o) &&
  typeof o === 'object' &&
  !Array.isArray(o) &&
  Object.keys(o).length === keys.length &&
  keys.every((k) => Object.hasOwn(o, k));

function need(cond, reason) {
  if (!cond) throw new Error(reason);
}

function denied(reason) {
  return {
    ok: false,
    reason,
    scope: SCOPE,
    provider_ready: false,
    issuer_authority: 'UNVERIFIED',
    queue_admission: 'BLOCKED',
    financial_verification: 'PENDING',
    valuationAllowed: false
  };
}

/**
 * Evaluates whether a custody posture qualifies for REAL_ROOT promotion.
 * Per TC-E02 threat model: valid Ed25519 signature, Windows key store, or Owner role
 * alone NEVER establishes independent authority.
 */
function evaluateRealRootCustodyPolicy(posture) {
  if (!posture || typeof posture !== 'object') {
    return { eligible: false, reason: 'CUSTODY_POSTURE_MISSING', realRootAllowed: false };
  }
  if (NON_INDEPENDENT_CUSTODY_CLASSES.includes(posture.custodyClass)) {
    return {
      eligible: false,
      reason:
        posture.custodyClass === 'SYNTHETIC_EPHEMERAL_IN_MEMORY'
          ? 'SYNTHETIC_KEY_CANNOT_PROMOTE_TO_REAL_ROOT'
          : 'CUSTODY_INDEPENDENCE_UNVERIFIED',
      realRootAllowed: false
    };
  }
  const checks = [
    [posture.independentPrincipalVerified === true, 'INDEPENDENT_PRINCIPAL_REQUIRED'],
    [posture.separateFromEditorAndQueueOwner === true, 'EDITOR_QUEUE_SEPARATION_REQUIRED'],
    [posture.immutableReviewedVersionPinned === true, 'IMMUTABLE_CODE_PIN_REQUIRED'],
    [posture.selfObservingNoBlindSignApi === true, 'NO_BLIND_SIGNING_REQUIRED'],
    [posture.publicKeyProvisionedOutOfBand === true, 'OUT_OF_BAND_KEY_PROVISIONING_REQUIRED'],
    [posture.ownerExplicitApprovalRecorded === true, 'OWNER_APPROVAL_REQUIRED'],
    [REAL_ROOT !== null, 'REAL_ROOT_NOT_PROVISIONED']
  ];
  for (const [ok, reason] of checks) {
    if (!ok) return { eligible: false, reason, realRootAllowed: false };
  }
  return { eligible: true, reason: null, realRootAllowed: true };
}

// Configuration is supplied out-of-band by the deployment operator, never by a bundle.
// No local-derived default pin, no in-memory ledger, and no caller-injected ledger object.
function createTrustedCaptureVerifier(config) {
  need(exact(config,['expectedRuntimeCodePin','expectedRuntimeId','ledgerFile','ledgerId']),'VERIFIER_CONFIGURATION_REQUIRED');
  const {expectedRuntimeCodePin,expectedRuntimeId,ledgerFile,ledgerId}=config;
  need(hex(expectedRuntimeCodePin)&&typeof expectedRuntimeId==='string'&&/^[A-Za-z0-9_.-]{1,100}$/.test(expectedRuntimeId),'VERIFIER_RUNTIME_PIN_INVALID');
  const replayLedger=openPersistentReplayLedger(ledgerFile,ledgerId);

  function verifyEnvelope(bundle, root, clock, expectedLane, expectedCustodyClass) {
    need(Boolean(bundle) && typeof bundle === 'object' && !Array.isArray(bundle), 'TRUSTED_BUNDLE_SHAPE_INVALID');
    // Reject caller attempts to smuggle a trust root or public key FIRST before shape check
    for (const badKey of ['root', 'realRoot', 'trustRoot', 'publicKey']) {
      need(
        !Object.hasOwn(bundle, badKey) &&
          !(bundle.authorityInput && typeof bundle.authorityInput === 'object' && Object.hasOwn(bundle.authorityInput, badKey)),
        'TRUST_ROOT_SUBSTITUTION_BLOCKED'
      );
    }
    need(
      exact(bundle, ['authorityInput', 'custodyAttestation']),
      'TRUSTED_BUNDLE_SHAPE_INVALID'
    );
    const { authorityInput, custodyAttestation } = bundle;
    need(
      exact(custodyAttestation, ['envelopeBytes', 'envelopeSignature']),
      'CUSTODY_ATTESTATION_SHAPE'
    );

    const { envelopeBytes, envelopeSignature } = custodyAttestation;
    need(
      Buffer.isBuffer(envelopeBytes) &&
        envelopeBytes.length > 0 &&
        envelopeBytes.length <= 10000 &&
        Buffer.isBuffer(envelopeSignature) &&
        envelopeSignature.length === 64,
      'CUSTODY_ENVELOPE_FORMAT'
    );
    need(crypto.verify(null, envelopeBytes, root, envelopeSignature), 'CUSTODY_SIGNATURE_INVALID');

    const text = new TextDecoder('utf-8', { fatal: true }).decode(envelopeBytes);
    const env = JSON.parse(text);
    need(canonical(env) === text, 'CUSTODY_ENVELOPE_NON_CANONICAL');
    need(
      exact(env, [
        'schema',
        'runtimeId',
        'runtimeCodePin',
        'custodyClass',
        'lane',
        'scope',
        'receiptSha256',
        'snapshotPin',
        'rowHash',
        'captureNonce',
        'issuedAt'
      ]),
      'CUSTODY_ENVELOPE_FIELDS'
    );
    need(env.schema === ENVELOPE_SCHEMA, 'CUSTODY_ENVELOPE_SCHEMA');
    need(env.scope === SCOPE, 'CUSTODY_SCOPE_INVALID');
    need(env.lane === expectedLane, 'CUSTODY_LANE_MISMATCH');
    need(env.custodyClass === expectedCustodyClass, 'CUSTODY_CLASS_MISMATCH');
    need(env.runtimeCodePin === expectedRuntimeCodePin && env.runtimeId === expectedRuntimeId && computeRuntimeCodePin().pin === expectedRuntimeCodePin, 'RUNTIME_IDENTITY_MISMATCH');
    need(hex(env.receiptSha256) && hex(env.snapshotPin) && hex(env.rowHash) && hex(env.captureNonce), 'CUSTODY_HASH_FORMAT');

    const now = clock();
    need(
      Number.isSafeInteger(now) &&
        Number.isSafeInteger(env.issuedAt) &&
        env.issuedAt > 0 &&
        env.issuedAt <= now &&
        now - env.issuedAt < MAX_AGE,
      'CUSTODY_ENVELOPE_STALE_OR_FUTURE'
    );

    // Cross-bind envelope pins to exact authorityInput bytes & queue row
    need(
      Buffer.isBuffer(authorityInput.receiptBytes) && sha(authorityInput.receiptBytes) === env.receiptSha256,
      'CUSTODY_RECEIPT_BINDING_MISMATCH'
    );
    need(authorityInput.pin === env.snapshotPin, 'CUSTODY_SNAPSHOT_PIN_MISMATCH');
    need(
      Array.isArray(authorityInput.cells) && sha(JSON.stringify(authorityInput.cells)) === env.rowHash,
      'CUSTODY_ROW_HASH_MISMATCH'
    );

    return env;
  }

  /**
   * Real-lane verifier: ALWAYS fails closed while REAL_ROOT === null.
   * Delegates to unmodified openExchangeDocumentAuthority as defense-in-depth.
   */
  function verifyRealCaptureAuthority(bundle) {
    try {
      if (REAL_ROOT === null) {
        // Also confirm underlying unmodified R01 real verifier refuses
        const underlying = openExchangeDocumentAuthority(bundle && bundle.authorityInput ? bundle.authorityInput : {});
        return denied(underlying.reason || 'TRUST_ROOT_NOT_CONFIGURED');
      }
      return denied('TRUST_ROOT_NOT_CONFIGURED');
    } catch {
      return denied('TRUST_ROOT_NOT_CONFIGURED');
    }
  }

  /**
   * Isolated synthetic-lane verifier: verifies custody envelope, runtime code pin,
   * delegates full R01 + Range-206 verification to unmodified exchange_document_authority.js,
   * and consumes the single-use anti-replay token ONLY on full PASS.
   */
  function verifySyntheticCaptureAuthority(bundle, trustedSyntheticPublicKey, clock = () => Date.now()) {
    try {
      need(
        trustedSyntheticPublicKey &&
          trustedSyntheticPublicKey.type === 'public' &&
          trustedSyntheticPublicKey.asymmetricKeyType === 'ed25519',
        'TRUST_ROOT_NOT_CONFIGURED'
      );
      let lastNow=0;
      const guardedClock=()=>{
        const value=clock();
        need(Number.isSafeInteger(value)&&value>0&&value>=lastNow,'CUSTODY_CLOCK_ROLLBACK');
        lastNow=value;return value;
      };
      const env = verifyEnvelope(
        bundle,
        trustedSyntheticPublicKey,
        guardedClock,
        'SYNTHETIC_TEST',
        'SYNTHETIC_EPHEMERAL_IN_MEMORY'
      );

      // Delegate complete cryptographic, proof-store, HNX/VSDC directory, disclosure-chain,
      // Range-206, PDF envelope, and 24h freshness checks to UNMODIFIED R01 verifier.
      const baseResult = verifySyntheticExchangeDocument(
        bundle.authorityInput,
        trustedSyntheticPublicKey,
        guardedClock
      );
      if (!baseResult.ok) return denied(baseResult.reason);

      // Verify exact post-verification cross-binding
      need(baseResult.receiptSha256 === env.receiptSha256, 'CUSTODY_RECEIPT_BINDING_MISMATCH');
      need(baseResult.snapshotPin === env.snapshotPin, 'CUSTODY_SNAPSHOT_PIN_MISMATCH');

      // Single-use anti-replay check (only consumes after full cryptographic + content PASS)
      const bindingKey = `${env.rowHash}:${env.snapshotPin}`;
      // Check pin and freshness again after content verification, before consuming.
      need(computeRuntimeCodePin().pin === expectedRuntimeCodePin,'RUNTIME_IDENTITY_MISMATCH');
      const consumedAt=guardedClock();
      need(Number.isSafeInteger(consumedAt)&&consumedAt>=env.issuedAt&&consumedAt<baseResult.expiresAt&&consumedAt-env.issuedAt<MAX_AGE,'CUSTODY_ENVELOPE_STALE_OR_FUTURE');
      replayLedger.checkAndConsume(env.receiptSha256, env.captureNonce, bindingKey, consumedAt);

      return {
        ...baseResult,
        runtimeId: env.runtimeId,
        runtimeCodePin: env.runtimeCodePin,
        custodyClass: env.custodyClass,
        captureNonce: env.captureNonce,
        realRootConfigured: false,
        // Enforce non-promotion invariants explicitly
        provider_ready: false,
        issuer_authority: 'UNVERIFIED',
        queue_admission: 'BLOCKED',
        financial_verification: 'PENDING',
        valuationAllowed: false
      };
    } catch (e) {
      const msg = String((e && e.message) || e);
      return denied(/^[A-Z0-9_]{1,100}$/.test(msg) ? msg : 'VERIFICATION_FAILED');
    }
  }

  return Object.freeze({
    getRealRoot: () => REAL_ROOT,
    expectedRuntimeCodePin,
    replayLedger:Object.freeze({size:()=>replayLedger.size()}),
    verifyRealCaptureAuthority,
    verifySyntheticCaptureAuthority
  });
}

module.exports = {
  REAL_ROOT,
  NON_INDEPENDENT_CUSTODY_CLASSES,
  evaluateRealRootCustodyPolicy,
  createTrustedCaptureVerifier
};
