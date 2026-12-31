"""AB84D Live Callback Transport Pilot R01 — OneDrive Synced Folder Callback Publisher.

Reuses unmodified SupervisorCallbackAdapter R01.1 (`supervisor_callback_adapter.py`).
- Default `--mode dry-run`: runs 100% offline in a local scratch dir; NEVER touches OneDrive.
- `--mode publish-onedrive`: requires `--confirm-owner-approved` and writes ONE atomic,
  non-overwriting (`xb`) synthetic callback envelope + `.sha256` file into the designated
  OneDrive pilot folder (`C:\\Users\\Asus-FPT\\OneDrive\\AB84D_CALLBACK_PILOT_R01`).
- Zero GitHub requests, zero AgentAPI dispatch, zero Runtime R04 modification, zero retries.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sqlite3
import sys
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
for _p in (str(BASE_DIR / 'offline_test_guard'), str(BASE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(BASE_DIR)

import admission_gate as ag
import proposal_handoff_adapter as pha
import proposal_registry as pr
import supervisor_callback_adapter as sca

DEFAULT_ONEDRIVE_OUTBOX = Path(r"C:\Users\Asus-FPT\OneDrive\AB84D_CALLBACK_PILOT_R01")
DEFAULT_TASK_ID = "SYNTH-LIVE-CBK-PILOT-R01-001"


class UtcClock:
    def __init__(self, fixed: str | None = None):
        self._fixed = fixed

    def now_utc(self) -> str:
        if self._fixed is not None:
            return self._fixed
        return dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _write_synthetic_authority(path: Path, session_id: str, plan_sha: str, complete: bool) -> dict[str, str]:
    archives = {
        'archive_a_sha256': hashlib.sha256(f'{session_id}:A:archive'.encode()).hexdigest(),
        'lifecycle_a_sha256': hashlib.sha256(f'{session_id}:A:lifecycle'.encode()).hexdigest(),
        'archive_b_sha256': hashlib.sha256(f'{session_id}:B:archive'.encode()).hexdigest(),
        'lifecycle_b_sha256': hashlib.sha256(f'{session_id}:B:lifecycle'.encode()).hexdigest(),
    }
    rec = {
        'session_id': session_id,
        'plan_sha256': plan_sha,
        'status': 'COMPLETE' if complete else 'READY_NO_DISPATCH',
        'active_reservation': None,
        'steps': [
            {'step': 'A', 'phase': 'RELEASED' if complete else 'NEW',
             'archive_sha256': archives['archive_a_sha256'],
             'lifecycle_archive_sha256': archives['lifecycle_a_sha256']},
            {'step': 'B', 'phase': 'RELEASED' if complete else 'NEW',
             'archive_sha256': archives['archive_b_sha256'],
             'lifecycle_archive_sha256': archives['lifecycle_b_sha256']},
        ],
        'history': [
            {'step': 'A', 'to': 'RELEASED'},
            {'step': 'B', 'to': 'ISSUE_RESERVED'},
            {'step': 'B', 'to': 'RELEASED'},
        ] if complete else [],
    }
    c = sqlite3.connect(str(path))
    try:
        c.execute('CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1), record BLOB NOT NULL)')
        c.execute('INSERT OR REPLACE INTO meta (id, record) VALUES (1, ?)', (json.dumps(rec).encode('utf-8'),))
        c.commit()
    finally:
        c.close()
    return archives



def _publish_callback_pair(outbox_dir: Path, task_id: str, env_bytes: bytes) -> tuple[Path, Path, str]:
    """Write the Owner-approved callback + checksum pair without overwriting.

    Exception rollback is provided. Two filesystem directory entries cannot be made
    crash-atomic here; after abrupt power loss, any partial pair is a blocker, not a retry.
    """
    allowed = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_'
    if not task_id or any(ch not in allowed for ch in task_id):
        raise ValueError('TASK_ID_UNSAFE_FOR_FILENAME')
    outbox_dir.mkdir(parents=True, exist_ok=True)
    out_file = outbox_dir / f'{task_id}.callback.json'
    sha_file = outbox_dir / f'{task_id}.sha256'
    env_sha = hashlib.sha256(env_bytes).hexdigest()
    sha_bytes = f'{env_sha}  {out_file.name}\\n'.encode('ascii')
    created: list[tuple[Path, bytes]] = []
    try:
        with out_file.open('xb') as fh:
            created.append((out_file, env_bytes))
            fh.write(env_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        with sha_file.open('xb') as fh:
            created.append((sha_file, sha_bytes))
            fh.write(sha_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        if hashlib.sha256(out_file.read_bytes()).hexdigest() != env_sha:
            raise RuntimeError('CALLBACK_ENVELOPE_READBACK_MISMATCH')
        if sha_file.read_bytes() != sha_bytes:
            raise RuntimeError('CALLBACK_SHA256_FILE_READBACK_MISMATCH')
        return out_file, sha_file, env_sha
    except BaseException:
        for path, expected in reversed(created):
            try:
                if path.is_file() and path.read_bytes() == expected:
                    path.unlink()
            except OSError:
                pass
        raise

def execute_pilot(
    *,
    run_dir: Path,
    transport_outbox_dir: Path,
    task_id: str,
    fixed_now: str | None = None,
) -> dict:
    """Execute one synthetic bounded callback transaction and publish one atomic callback file."""
    if run_dir.exists():
        raise RuntimeError(f'RUN_DIR_ALREADY_EXISTS:{run_dir}')
    run_dir.mkdir(parents=True, exist_ok=False)

    clock = UtcClock(fixed_now)
    now = clock.now_utc()
    exp = (dt.datetime.strptime(now, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt.timezone.utc)
           + dt.timedelta(minutes=30)).strftime('%Y-%m-%dT%H:%M:%SZ')

    db_path = run_dir / 'callback_pilot.db'
    auth_db = run_dir / 'synthetic_authority.db'
    verifier = ag.SyntheticMockOwnerVerifier(b'SYNTHETIC_PILOT_R01_KEY_32BYTES!')
    gate = ag.ProposalAdmissionGate(db_path, authority_verifier=verifier, trusted_clock=clock)
    handoff = pha.ProposalHandoffAdapter(gate, trusted_clock=clock)
    cbk = sca.SupervisorCallbackAdapter(handoff, trusted_clock=clock)

    body = json.dumps({
        'task_id': task_id,
        'operation': 'echo_ping',
        'synthetic': True,
        'live_authorized': False,
        'dispatch_authorized': False,
        'expires_at': exp,
    }, separators=(',', ':')).encode('utf-8')
    rec = gate.registry.register(
        repository_id=pr.PROPOSAL_REPO_ID,
        issue_id=992001,
        issue_number=201,
        body_bytes=body,
        now_utc=now,
    )
    permit = verifier.issue_synthetic_receipt(
        permit_id='PRM-PILOTCBKR01001',
        repository_id=rec['repository_id'],
        issue_id=rec['issue_id'],
        task_id=rec['task_id'],
        payload_sha256=rec['payload_sha256'],
        canonical_digest=rec['canonical_digest'],
        expires_at=exp,
    )
    gate.admit(task_id=task_id, permit_evidence=permit)

    session_id = str(uuid.uuid4())
    plan_sha = hashlib.sha256(f'synthetic-plan:{task_id}:{session_id}'.encode()).hexdigest()
    archives = _write_synthetic_authority(auth_db, session_id, plan_sha, complete=False)

    exec_count = {'n': 0}

    def _bounded_synthetic_worker(_binding):
        exec_count['n'] += 1
        _write_synthetic_authority(auth_db, session_id, plan_sha, complete=True)
        return {'synthetic_worker_completed': True}

    handoff.execute_sandbox_handoff(
        task_id=task_id,
        session_id=session_id,
        plan_sha256=plan_sha,
        authority_db_path=auth_db,
        runner_fn=_bounded_synthetic_worker,
        verify_archives_fn=lambda _o, _a: archives,
    )

    result_payload = {
        'task_id': task_id,
        'session_id': session_id,
        'operation': 'echo_ping',
        'status': 'completed',
        'synthetic': True,
        'live_authorized': False,
        'dispatch_authorized': False,
        'worker_output': {'echo': 'pilot_r01_ok'},
    }
    result_sha = sca.compute_result_sha256(result_payload)

    cbk.submit_callback(
        task_id=task_id,
        session_id=session_id,
        result_payload=result_payload,
        expected_result_sha256=result_sha,
    )
    rb = cbk.readback_and_verify(task_id)
    ack = cbk.acknowledge(task_id)
    ack_replay = cbk.acknowledge(task_id)
    assert ack_replay['ack_id'] == ack['ack_id'] and ack_replay['idempotent_replay'] is True

    envelope = {
        'schema': 'AB84D_CALLBACK_ENVELOPE_V1',
        'task_id': task_id,
        'session_id': session_id,
        'plan_sha256': plan_sha,
        'callback_id': rb['callback_id'],
        'ack_id': ack['ack_id'],
        'acknowledged_at': ack['acknowledged_at'],
        'result_sha256': result_sha,
        'archive_bundle_sha256': rb['archive_bundle_sha256'],
        'live_authorized': False,
        'dispatch_authorized': False,
        'result_payload': result_payload,
    }
    env_bytes = (json.dumps(envelope, sort_keys=True, separators=(',', ':'), ensure_ascii=True) + '\n').encode('utf-8')
    env_sha = hashlib.sha256(env_bytes).hexdigest()

    # Publish the exact Owner-approved pair with exception rollback.
    out_file, sha_file, actual_sha = _publish_callback_pair(
        transport_outbox_dir, task_id, env_bytes
    )
    actual_bytes = out_file.read_bytes()

    summary = {
        'task_id': task_id,
        'session_id': session_id,
        'callback_id': rb['callback_id'],
        'ack_id': ack['ack_id'],
        'result_sha256': result_sha,
        'envelope_path': str(out_file),
        'sha256_path': str(sha_file),
        'envelope_bytes': len(actual_bytes),
        'envelope_sha256': actual_sha,
        'worker_execution_count': exec_count['n'],
        'idempotent_ack_verified': True,
        'live_authorized': False,
        'dispatch_authorized': False,
    }
    (run_dir / 'PILOT_SUMMARY.json').write_text(json.dumps(summary, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return summary


def main(argv: list[str] | None = None) -> int:
    verify_and_activate_offline_guard(BASE_DIR)
    parser = argparse.ArgumentParser(description='AB84D Live Callback Transport Pilot R01 (OneDrive Synced Folder)')
    parser.add_argument('--mode', choices=('dry-run', 'publish-onedrive'), default='dry-run')
    parser.add_argument('--run-dir', required=True, help='Fresh non-existent local run directory.')
    parser.add_argument('--outbox-dir', default=None, help='Transport outbox directory (required for dry-run).')
    parser.add_argument('--task-id', default=DEFAULT_TASK_ID)
    parser.add_argument('--confirm-owner-approved', action='store_true',
                        help='Required safety flag for --mode publish-onedrive.')
    args = parser.parse_args(argv)

    if args.mode == 'publish-onedrive':
        if not args.confirm_owner_approved:
            print('BLOCKED: --confirm-owner-approved is mandatory for --mode publish-onedrive.', file=sys.stderr)
            return 2
        outbox = Path(args.outbox_dir) if args.outbox_dir else DEFAULT_ONEDRIVE_OUTBOX
    else:
        if not args.outbox_dir:
            print('BLOCKED: --outbox-dir is required for --mode dry-run.', file=sys.stderr)
            return 2
        outbox = Path(args.outbox_dir)

    summary = execute_pilot(run_dir=Path(args.run_dir), transport_outbox_dir=outbox, task_id=args.task_id)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
