"""Windows Operational Controller launcher (self-contained).
Reads GitHub PAT strictly from AB84D_GITHUB_TOKEN env var (never hardcoded or logged).
Preserves 15s READY timeout and bounded 300s session window within 10-minute plan TTL.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

CANDIDATE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CANDIDATE_DIR))

from final_runtime_entrypoints import run_operational_controller
from operational_authority import RuntimeCutoverEvidence
from platform_host_attestation import (
    IndependentPlatformPins,
    PINNED_ANTIGRAVITY_HOST_NAME,
    PINNED_ANTIGRAVITY_HOST_SHA256,
)


def main() -> int:
    if len(sys.argv) != 5:
        raise SystemExit(
            'Usage: launch_operational_controller.py <session_dir> <cutover_evidence_json> <owner_account> <permit_id>'
        )
    sdir = Path(sys.argv[1])
    cutover_path = Path(sys.argv[2])
    expected_owner_account = sys.argv[3]
    permit_id = sys.argv[4]

    token = os.environ.get('AB84D_GITHUB_TOKEN', '').strip()
    if not token:
        raise SystemExit('MISSING_AB84D_GITHUB_TOKEN')

    meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))
    manifest = meta['manifest']
    ws = Path(manifest['workspace_path'])
    project_dir = Path(os.environ['USERPROFILE']) / '.gemini' / 'config' / 'projects'
    entry_path = CANDIDATE_DIR / 'final_runtime_entrypoints.py'
    pins = IndependentPlatformPins(
        expected_host_sha256=PINNED_ANTIGRAVITY_HOST_SHA256,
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
        expected_candidate_sha256=manifest['candidate_sha256'],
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
        ready_timeout_seconds=15.0,
        session_timeout_seconds=300.0,
    )
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
