"""Minimal R02.2 Orchestration Support (`sidecar_session_binding.py`).

Provides:
1. Trusted-root historical-session quiescence verification (preserves terminal historical
   sessions such as `live_r05_1_pilot_01` immutable while rejecting active/duplicate sessions).
2. Atomic backup, operational watcher binding, and verified SHA-256 restoration of
   `C:\\Users\\Asus-FPT\\.gemini\\config\\sidecars\\ab84d-ready-probe-once\\sidecar.json`.
3. Clean `watcher.stop` signaling so Watcher exits its poll loop and releases `watch.lock`
   without killing unrelated OS processes.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

DEFAULT_R05_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')
if str(DEFAULT_R05_1_DIR) not in sys.path:
    sys.path.insert(0, str(DEFAULT_R05_1_DIR))

from plan_protocol import Invalid, need
from provenance_anchor import ProvenanceAnchorError, verify_canonical_path

TERMINAL_HIST_STATUSES = frozenset({'COMPLETE', 'ABANDONED', 'HALT_RECONCILE_REQUIRED', 'HALTED'})


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_trusted_root_and_historical_sessions(
    trusted_root: Path | str,
    target_session_name: str,
) -> dict[str, Any]:
    """Verify `trusted_root` is canonical and non-reparse, `target_session_name` does not exist,
    and every existing historical session directory inside `trusted_root` is terminal with
    inactive leases and no active reservation (preserving historical evidence immutable).
    """
    need(
        isinstance(target_session_name, str)
        and bool(target_session_name.strip())
        and '/' not in target_session_name
        and '\\' not in target_session_name
        and '..' not in target_session_name,
        'TARGET_SESSION_NAME_INVALID',
    )
    root_p = verify_canonical_path(trusted_root, must_exist=True, is_dir=True)
    target = root_p / target_session_name
    if target.exists() or target.is_symlink():
        raise Invalid('SESSION_ALREADY_EXISTS_NO_RETRY')

    historical_sessions: list[dict[str, Any]] = []
    for child in sorted(root_p.iterdir()):
        need(not child.is_symlink(), f'HISTORICAL_ENTRY_SYMLINK_FORBIDDEN:{child.name}')
        need(child.is_dir(), f'UNEXPECTED_FILE_IN_TRUSTED_ROOT:{child.name}')
        auth_db = verify_canonical_path(child / 'authority.db', must_exist=True, is_dir=False)
        conn = sqlite3.connect(f'file:{auth_db.as_posix()}?mode=ro', uri=True, timeout=5.0)
        try:
            conn.execute('PRAGMA query_only = ON;')
            row = conn.execute('SELECT record FROM meta WHERE id = 1;').fetchone()
        finally:
            conn.close()
        need(row is not None and bool(row[0]), f'HISTORICAL_AUTHORITY_MISSING:{child.name}')
        rec = json.loads(row[0].decode('utf-8') if isinstance(row[0], (bytes, bytearray)) else str(row[0]))
        status = rec.get('status')
        need(status in TERMINAL_HIST_STATUSES, f'COMPETING_NON_TERMINAL_SESSION:{child.name}:{status}')
        need(rec.get('active_reservation') is None, f'COMPETING_ACTIVE_RESERVATION:{child.name}')
        leases = rec.get('leases') or {}
        for role in ('controller', 'watcher'):
            rl = leases.get(role)
            if isinstance(rl, dict):
                need(rl.get('active') is not True, f'COMPETING_ACTIVE_LEASE:{child.name}:{role}')
        historical_sessions.append({
            'name': child.name,
            'session_id': rec.get('session_id'),
            'status': status,
        })

    return {
        'trusted_root': str(root_p),
        'target_session_name': target_session_name,
        'target_absent': True,
        'historical_sessions_verified_terminal': historical_sessions,
    }


def bind_sidecar_for_operational_watcher(
    *,
    sidecar_path: Path | str,
    backup_path: Path | str,
    python_exe: str,
    watcher_script: Path | str,
    session_dir: Path | str,
    allow_live_dispatch: bool = True,
) -> dict[str, Any]:
    """Back up existing `sidecar.json` exclusively and atomically bind it to
    `launch_operational_watcher.py <session_dir> [--allow-live-dispatch]` while
    preserving `restart_policy: "never"`, `display_name`, `description`, and `agent_permissions`.
    """
    sp = verify_canonical_path(sidecar_path, must_exist=True, is_dir=False)
    bp = Path(backup_path)
    need(bp.is_absolute() and '..' not in bp.parts and not bp.is_symlink(), 'BACKUP_PATH_INVALID')
    need(not bp.exists(), 'SIDECAR_BACKUP_ALREADY_EXISTS')

    orig_bytes = sp.read_bytes()
    baseline_sha = _sha256_bytes(orig_bytes)
    orig_obj = json.loads(orig_bytes.decode('utf-8'))
    need(isinstance(orig_obj, dict) and orig_obj.get('restart_policy') == 'never', 'SIDECAR_BASELINE_INVALID')

    # Exclusive backup write
    with bp.open('xb') as fh:
        fh.write(orig_bytes)
        fh.flush()
        os.fsync(fh.fileno())

    args = ['-B', str(Path(watcher_script).resolve()), str(Path(session_dir).resolve())]
    if allow_live_dispatch:
        args.append('--allow-live-dispatch')

    updated = dict(orig_obj)
    updated['command'] = str(python_exe)
    updated['args'] = args
    new_bytes = (json.dumps(updated, indent=2) + '\n').encode('utf-8')

    tmp = sp.with_suffix(sp.suffix + '.tmp')
    with tmp.open('wb') as fh:
        fh.write(new_bytes)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, sp)

    return {
        'status': 'SIDECAR_BOUND_FOR_WATCHER',
        'sidecar_path': str(sp),
        'backup_path': str(bp),
        'baseline_sha256': baseline_sha,
        'bound_sha256': _sha256_bytes(new_bytes),
    }


def restore_sidecar_from_backup(
    *,
    sidecar_path: Path | str,
    backup_path: Path | str,
    expected_baseline_sha256: str,
) -> dict[str, Any]:
    sp = verify_canonical_path(sidecar_path, must_exist=True, is_dir=False)
    bp = verify_canonical_path(backup_path, must_exist=True, is_dir=False)
    raw = bp.read_bytes()
    actual_sha = _sha256_bytes(raw)
    need(hmac.compare_digest(actual_sha, expected_baseline_sha256), 'SIDECAR_BACKUP_HASH_MISMATCH')

    tmp = sp.with_suffix(sp.suffix + '.restore.tmp')
    with tmp.open('wb') as fh:
        fh.write(raw)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, sp)

    restored_sha = _sha256_bytes(sp.read_bytes())
    need(hmac.compare_digest(restored_sha, expected_baseline_sha256), 'SIDECAR_RESTORE_HASH_MISMATCH')
    return {
        'status': 'SIDECAR_RESTORED_VERIFIED',
        'sidecar_path': str(sp),
        'restored_sha256': restored_sha,
    }


def signal_watcher_stop(session_dir: Path | str) -> Path:
    sdir = verify_canonical_path(session_dir, must_exist=True, is_dir=True)
    stop_path = sdir / 'watcher.stop'
    if not stop_path.exists():
        stop_path.write_text('STOP\n', encoding='ascii')
    return stop_path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description='R02.2 Trusted-Root & Sidecar Binding Helper.')
    sub = p.add_subparsers(dest='cmd', required=True)

    c1 = sub.add_parser('verify-root')
    c1.add_argument('--trusted-root', required=True)
    c1.add_argument('--target-session-name', required=True)

    c2 = sub.add_parser('bind-sidecar')
    c2.add_argument('--sidecar-path', required=True)
    c2.add_argument('--backup-path', required=True)
    c2.add_argument('--python-exe', required=True)
    c2.add_argument('--watcher-script', required=True)
    c2.add_argument('--session-dir', required=True)

    c3 = sub.add_parser('restore-sidecar')
    c3.add_argument('--sidecar-path', required=True)
    c3.add_argument('--backup-path', required=True)
    c3.add_argument('--expected-baseline-sha256', required=True)

    c4 = sub.add_parser('signal-stop')
    c4.add_argument('--session-dir', required=True)

    args = p.parse_args(argv)
    try:
        if args.cmd == 'verify-root':
            res = verify_trusted_root_and_historical_sessions(args.trusted_root, args.target_session_name)
        elif args.cmd == 'bind-sidecar':
            res = bind_sidecar_for_operational_watcher(
                sidecar_path=args.sidecar_path,
                backup_path=args.backup_path,
                python_exe=args.python_exe,
                watcher_script=args.watcher_script,
                session_dir=args.session_dir,
                allow_live_dispatch=True,
            )
        elif args.cmd == 'restore-sidecar':
            res = restore_sidecar_from_backup(
                sidecar_path=args.sidecar_path,
                backup_path=args.backup_path,
                expected_baseline_sha256=args.expected_baseline_sha256,
            )
        else:
            sp = signal_watcher_stop(args.session_dir)
            res = {'status': 'WATCHER_STOP_SIGNALED', 'stop_path': str(sp)}
    except (Invalid, ProvenanceAnchorError) as exc:
        print(f'ORCH_HELPER_BLOCKED:{exc}', file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
