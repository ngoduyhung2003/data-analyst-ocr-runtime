"""Prepare a fresh, unused Windows Operational LIVE_BOUNDED session (echo_ping A->B).
Self-contained in AB84D_D36C3B_OPERATIONAL_LAUNCH_CLOSURE_R01.
Does NOT issue a LIVE permit or perform any network/AgentAPI operations.
"""
import hashlib
import json
import sys
import uuid
from pathlib import Path

CANDIDATE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CANDIDATE_DIR))

from https_rehearsal import utc_text
from owner_review import make_plan
import unified_live_candidate as ulc


def main() -> int:
    if len(sys.argv) not in (2, 3):
        raise SystemExit('Usage: prepare_operational_session.py <fresh_session_dir> [workspace_dir]')
    sdir = Path(sys.argv[1])
    if sdir.exists():
        raise SystemExit('SESSION_ALREADY_EXISTS_NO_RETRY')
    sdir.mkdir(parents=True, exist_ok=False)

    ws = Path(sys.argv[2]) if len(sys.argv) == 3 else Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A')
    now = utc_text()
    mf_path = CANDIDATE_DIR / 'SHA256SUMS.txt'
    cand_sha = hashlib.sha256(mf_path.read_bytes()).hexdigest() if mf_path.is_file() else '0' * 64
    plan = make_plan(now, cand_sha)
    db_path = sdir / 'authority.db'
    anchor_path = sdir / 'anchor.db'
    journal_path = sdir / 'journal.db'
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
    ulc.AttemptJournal(journal_path, manifest['plan_sha256'], plan['expires_at'], create=True)
    (sdir / 'session_bundle_meta.json').write_text(
        json.dumps({'manifest': manifest, 'plan': plan}, indent=2, sort_keys=True),
        encoding='utf-8',
    )
    print('OPERATIONAL_SESSION_PREPARED:', sdir)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
