"""Windows Operational Controller Launcher R05.1 (Independent Trust Configuration).

Task A remediation:
- Expected candidate manifest SHA-256 is independently supplied and verified against the actual
  extracted candidate `SHA256SUMS.txt` and every file on disk (never derived from `manifest['candidate_sha256']`).
- Trusted Authority DB root is independently pinned (`CANONICAL_TRUSTED_AUTHORITY_ROOT`), never derived
  from caller-controlled `sdir.parent`.
- Trusted Anchor Pin JSON (`TRUSTED_ANCHOR_PIN.json`) is verified against its Owner-approved SHA-256
  (`OWNER_APPROVED_TRUSTED_PIN_SHA256`) and canonical non-symlink/reparse path before trusting its
  `accepted_anchor_sha256` and `accepted_database_uuid`.
- Reads GitHub PAT strictly from `AB84D_GITHUB_TOKEN` env var (never hardcoded or logged).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
from pathlib import Path, PurePosixPath
from typing import Any

CANDIDATE_DIR = Path(__file__).resolve().parent
if str(CANDIDATE_DIR) not in sys.path:
    sys.path.insert(0, str(CANDIDATE_DIR))

from final_runtime_entrypoints import run_operational_controller
from operational_authority import RuntimeCutoverEvidence
from plan_protocol import Invalid, need
from platform_host_attestation import (
    IndependentPlatformPins,
    PINNED_ANTIGRAVITY_HOST_NAME,
    PINNED_ANTIGRAVITY_HOST_SHA256,
)
from provenance_anchor import HEX64_RE, verify_anchor_file, verify_canonical_path
from r05_provenance_launch_gate import (
    FORBIDDEN_R04_CANDIDATE_SHA256,
    R05ProvenanceLaunchGateConfig,
)

# Independently pinned Owner-approved trust configuration (never derived from session inputs)
CANONICAL_TRUSTED_AUTHORITY_ROOT = Path(r'D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS')
CANONICAL_TRUSTED_PIN_PATH = Path(r'D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL\TRUSTED_ANCHOR_PIN.json')
OWNER_APPROVED_TRUSTED_PIN_SHA256 = 'f0693c7a10b3e424d27231a26200a3a9ec4590ec6a11f2c76fbda9f491b3ef9e'


def verify_extracted_candidate_manifest(candidate_dir: Path, expected_manifest_sha256: str) -> str:
    """Verify `SHA256SUMS.txt` against an independently pinned SHA-256 and verify every
    extracted file on disk matches its manifest entry (no symlinks, no path traversal).
    Avoids circular archive-hash dependency because `candidate_sha256 == SHA-256(SHA256SUMS.txt)`.
    """
    need(
        isinstance(expected_manifest_sha256, str) and bool(HEX64_RE.fullmatch(expected_manifest_sha256)),
        'EXPECTED_CANDIDATE_MANIFEST_SHA256_INVALID',
    )
    need(expected_manifest_sha256 != FORBIDDEN_R04_CANDIDATE_SHA256, 'R04_CANDIDATE_HASH_FORBIDDEN_FOR_R05')
    root = verify_canonical_path(candidate_dir, must_exist=True, is_dir=True)
    mf = verify_canonical_path(root / 'SHA256SUMS.txt', must_exist=True, is_dir=False)
    actual_mf_sha = hashlib.sha256(mf.read_bytes()).hexdigest()
    need(hmac.compare_digest(actual_mf_sha, expected_manifest_sha256), 'CANDIDATE_MANIFEST_SHA256_MISMATCH')

    seen: set[str] = set()
    for line in mf.read_text(encoding='ascii').splitlines():
        m = re.fullmatch(r'([a-f0-9]{64})  ([A-Za-z0-9_.\-/]+)', line)
        need(m is not None, 'CANDIDATE_MANIFEST_SYNTAX_INVALID')
        exp_h, rel = m.group(1), m.group(2)
        p = PurePosixPath(rel)
        need(
            not p.is_absolute() and str(p) == rel and '..' not in p.parts and rel not in seen and rel != 'SHA256SUMS.txt',
            'CANDIDATE_MANIFEST_PATH_INVALID',
        )
        seen.add(rel)
        target = verify_canonical_path(root.joinpath(*p.parts), must_exist=True, is_dir=False)
        need(target.is_relative_to(root), 'CANDIDATE_MANIFEST_ESCAPE')
        act_h = hashlib.sha256(target.read_bytes()).hexdigest()
        need(hmac.compare_digest(act_h, exp_h), f'CANDIDATE_FILE_HASH_MISMATCH:{rel}')
    return actual_mf_sha


def load_and_verify_trusted_anchor_pin(
    *,
    pin_path: Path = CANONICAL_TRUSTED_PIN_PATH,
    expected_pin_sha256: str = OWNER_APPROVED_TRUSTED_PIN_SHA256,
) -> dict[str, Any]:
    """Verify `TRUSTED_ANCHOR_PIN.json` against its Owner-approved SHA-256 and canonical path,
    then cross-verify `PROVENANCE_ANCHOR.json` matches the pinned SHA-256 and DB UUID.
    """
    need(
        isinstance(expected_pin_sha256, str) and bool(HEX64_RE.fullmatch(expected_pin_sha256)),
        'EXPECTED_TRUSTED_PIN_SHA256_INVALID',
    )
    pp = verify_canonical_path(pin_path, must_exist=True, is_dir=False)
    raw = pp.read_bytes()
    actual_pin_sha = hashlib.sha256(raw).hexdigest()
    need(hmac.compare_digest(actual_pin_sha, expected_pin_sha256), 'TRUSTED_PIN_SHA256_MISMATCH')
    pin = json.loads(raw.decode('utf-8'))
    need(isinstance(pin, dict), 'TRUSTED_PIN_INVALID_JSON')
    for k in ('accepted_anchor_sha256', 'accepted_database_uuid', 'canonical_anchor_path', 'canonical_db_path'):
        need(isinstance(pin.get(k), str) and bool(pin[k].strip()), f'TRUSTED_PIN_FIELD_MISSING:{k}')

    anchor_info = verify_anchor_file(
        pin['canonical_anchor_path'],
        expected_anchor_sha256=pin['accepted_anchor_sha256'],
        expected_canonical_db_path=pin['canonical_db_path'],
    )
    need(
        anchor_info['provenance_db_uuid'] == pin['accepted_database_uuid'],
        'TRUSTED_PIN_DATABASE_UUID_MISMATCH',
    )
    return pin


def build_launch_config(
    *,
    candidate_dir: Path,
    expected_candidate_manifest_sha256: str,
    proposal_task_id: str,
    manifest: dict[str, Any],
    trusted_authority_root: Path = CANONICAL_TRUSTED_AUTHORITY_ROOT,
    trusted_pin_path: Path = CANONICAL_TRUSTED_PIN_PATH,
    expected_pin_sha256: str = OWNER_APPROVED_TRUSTED_PIN_SHA256,
) -> R05ProvenanceLaunchGateConfig:
    """Construct `R05ProvenanceLaunchGateConfig` strictly from independently verified trust
    configuration (never deriving candidate hash or trusted root from caller session inputs).
    """
    verified_cand_sha = verify_extracted_candidate_manifest(candidate_dir, expected_candidate_manifest_sha256)
    need(
        manifest.get('candidate_sha256') == verified_cand_sha,
        'SESSION_MANIFEST_CANDIDATE_SHA256_MISMATCH',
    )
    pin = load_and_verify_trusted_anchor_pin(
        pin_path=trusted_pin_path,
        expected_pin_sha256=expected_pin_sha256,
    )
    root_p = verify_canonical_path(trusted_authority_root, must_exist=True, is_dir=True)
    return R05ProvenanceLaunchGateConfig(
        proposal_task_id=proposal_task_id,
        provenance_anchor_path=Path(pin['canonical_anchor_path']),
        expected_anchor_sha256=str(pin['accepted_anchor_sha256']),
        expected_canonical_db_path=Path(pin['canonical_db_path']),
        trusted_authority_db_root=root_p,
        expected_r05_candidate_sha256=verified_cand_sha,
    )


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 6:
        raise SystemExit(
            'Usage: launch_operational_controller.py <session_dir> <cutover_evidence_json> '
            '<owner_account> <permit_id> <proposal_task_id> <expected_candidate_manifest_sha256>'
        )
    sdir = Path(args[0]).resolve()
    cutover_path = Path(args[1])
    expected_owner_account = args[2]
    permit_id = args[3]
    proposal_task_id = args[4]
    expected_candidate_manifest_sha256 = args[5]

    token = os.environ.get('AB84D_GITHUB_TOKEN', '').strip()
    if not token:
        raise SystemExit('MISSING_AB84D_GITHUB_TOKEN')

    meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))
    manifest = meta['manifest']
    ws = Path(manifest['workspace_path'])
    project_dir = Path(os.environ['USERPROFILE']) / '.gemini' / 'config' / 'projects'
    entry_path = CANDIDATE_DIR / 'final_runtime_entrypoints.py'

    gate_cfg = build_launch_config(
        candidate_dir=CANDIDATE_DIR,
        expected_candidate_manifest_sha256=expected_candidate_manifest_sha256,
        proposal_task_id=proposal_task_id,
        manifest=manifest,
        trusted_authority_root=CANONICAL_TRUSTED_AUTHORITY_ROOT,
        trusted_pin_path=CANONICAL_TRUSTED_PIN_PATH,
        expected_pin_sha256=OWNER_APPROVED_TRUSTED_PIN_SHA256,
    )

    pins = IndependentPlatformPins(
        expected_host_sha256=PINNED_ANTIGRAVITY_HOST_NAME and PINNED_ANTIGRAVITY_HOST_SHA256,
        expected_host_name=PINNED_ANTIGRAVITY_HOST_NAME,
        expected_sidecar_id='ab84d-ready-probe-once',
        expected_project_uuid='7b27e1a8-2658-4eb5-906d-ea03721fb327',
        expected_entrypoint_path=str(entry_path),
        expected_entrypoint_sha256=hashlib.sha256(entry_path.read_bytes()).hexdigest(),
        expected_grants=(
            f'read_file({ws}/AB7_SLOT_RULES.md)',
            f'read_file({ws}/inbox/AB7-SLOT.task.json)',
            f'write_file({ws}/outbox/AB7-SLOT.result.json)',
        ),
        expected_candidate_sha256=gate_cfg.expected_r05_candidate_sha256,
    )
    ce_raw = json.loads(cutover_path.read_text(encoding='utf-8'))
    cutover_evidence = RuntimeCutoverEvidence(**ce_raw)

    res = run_operational_controller(
        session_dir=sdir,
        manifest=manifest,
        plan=meta['plan'],
        anchor_path=sdir / 'anchor.db',
        journal_path=sdir / 'journal.db',
        project_dir=project_dir,
        token=token,
        expected_owner_account=expected_owner_account,
        platform_pins=pins,
        cutover_evidence=cutover_evidence,
        permit_id=permit_id,
        provenance_gate_config=gate_cfg,
        ready_timeout_seconds=15.0,
        session_timeout_seconds=300.0,
    )
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
