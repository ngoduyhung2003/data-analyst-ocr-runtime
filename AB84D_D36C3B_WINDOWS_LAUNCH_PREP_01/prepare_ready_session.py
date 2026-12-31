"""Prepare a fresh, unused Windows READY-only session for FINAL_RUNTIME_V1_R02."""
import json
import sys
import uuid
from pathlib import Path

R02_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_FINAL_RUNTIME_V1_R02')
sys.path.insert(0, str(R02_DIR))

from https_rehearsal import utc_text
from owner_review import make_plan
import unified_live_candidate as ulc


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit('Usage: prepare_ready_session.py <fresh_session_dir>')
    sdir = Path(sys.argv[1])
    if sdir.exists():
        raise SystemExit('SESSION_ALREADY_EXISTS_NO_RETRY')
    sdir.mkdir(parents=True, exist_ok=False)

    ws = Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A')
    now = utc_text()
    cand_sha = '7f633ebb327bc32a6e918939975fb48017c368d9b529edd0825ed519bcd1d4ed'
    plan = make_plan(now, cand_sha)
    db_path = sdir / 'authority.db'
    anchor_path = sdir / 'anchor.db'
    manifest = ulc.build_session_manifest(
        session_id=str(uuid.uuid4()),
        workspace_path=ws,
        authority_db_path=db_path,
        authority_db_uuid=str(uuid.uuid4()),
        plan=plan,
        candidate_sha256=cand_sha,
        controller_role_id=str(uuid.uuid4()),
        watcher_role_id=str(uuid.uuid4()),
    )
    ulc.IndependentAnchor.create(anchor_path)
    ulc.AuthorityStore.initialize(manifest, plan, now, anchor=ulc.IndependentAnchor(anchor_path))
    (sdir / 'session_bundle_meta.json').write_text(
        json.dumps({'manifest': manifest, 'plan': plan}, indent=2, sort_keys=True),
        encoding='utf-8',
    )
    print('SESSION_PREPARED:', sdir)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
