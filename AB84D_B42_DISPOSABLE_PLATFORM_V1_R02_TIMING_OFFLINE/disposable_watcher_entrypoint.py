"""AB84D B4.2b — Disposable Sidecar Watcher Entrypoint (Task C, R03/Legacy Verifier Unmodified).

Dedicated context & Sidecar identity verification for an isolated disposable
READY-only Sidecar without modifying R03 core (`unified_live_candidate.py`)
or relaxing `legacy/AB21_WATCH_ONCE_V3.py` (`ab7-slot-once`):
- Requires an independently pinned `expected_sidecar_id` (forbids legacy
  `'ab7-slot-once'` in disposable mode; never assumes display name == ID).
- Verifies `ANTIGRAVITY_PROJECT_ID` (strict UUID) and runtime metadata file
  under `project_dir` (canonical, non-symlink, bounded size, no path escape).
- Verifies exact `sidecar.sidecarId == expected_sidecar_id`.
- Verifies `projectResources.resources` matches the canonical fixture workspace.
- Verifies exact 3 minimal `access_grants` on the fixture workspace (no missing,
  extra, wildcard, or ambiguous top-level `allow` grants).
- Verifies `ANTIGRAVITY_LS_ADDRESS` & `ANTIGRAVITY_CSRF_TOKEN` presence without
  reading or printing token values, `agentapi` availability without invoking it,
  and `AB7_SLOT_RULES.md` integrity.
- Records canonical `entrypoint_path` and `entrypoint_sha256` alongside OS
  `executable_path`, `pid`, and `creation_time_100ns` in `watcher.ready.json`.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
import uuid
from pathlib import Path

from external_watcher_entrypoint import (
    MAX_WATCHER_HOLD_SECONDS,
    MIN_WATCHER_HOLD_SECONDS,
    POLL_INTERVAL,
    _read_json_strict,
    _validate_stop_file,
    _verify_live_admission_under_fence,
    admission_fence_lock,
    get_current_process_identity,
)
from https_rehearsal import utc_text
from metered_legacy_slot import slot
from plan_protocol import Invalid, canonical, load, need
from ready_only_coordinator import REAL_LEGACY_WORKSPACE
from unified_live_candidate import (
    AuthorityStore,
    LiveRoleLease,
    canonical_role_lock_path,
    redact_text,
    validate_session_manifest,
)

SIDECAR_ID_RE = re.compile(r'^[a-z0-9][a-z0-9\-_]{2,63}$')
LEGACY_SIDECAR_ID = 'ab7-slot-once'


def _norm_grant(value):
    need(isinstance(value, str) and '*' not in value and '?' not in value, 'UNSUPPORTED_DISPOSABLE_GRANT')
    return value.replace('\\', '/').casefold()


def _norm_uri(uri):
    need(isinstance(uri, str) and uri.startswith('file://'), 'UNSUPPORTED_RESOURCE_URI')
    return uri.rstrip('/').casefold() if os.name == 'nt' else uri.rstrip('/')


def _canonical_dir_no_escape(path):
    p = Path(path)
    need(p.is_absolute(), 'PATH_NOT_ABSOLUTE')
    need(not p.is_symlink(), 'PATH_SYMLINK_FORBIDDEN')
    resolved = p.resolve()
    need(str(resolved) == str(p.absolute()), 'PATH_ALIAS_FORBIDDEN')
    need(resolved.is_dir(), 'DIR_MISSING')
    return resolved


def _is_related_to_real_legacy(ws_path):
    ws_res = ws_path.resolve()
    real_res = REAL_LEGACY_WORKSPACE.resolve()
    if ws_res == real_res:
        return True
    try:
        if ws_res.is_relative_to(real_res) or real_res.is_relative_to(ws_res):
            return True
    except Exception:
        pass
    return False


def verify_disposable_sidecar_context(
    workspace,
    project_dir,
    *,
    expected_sidecar_id,
    expected_project_uuid=None,
    env=None,
    which=shutil.which,
):
    """Verify Antigravity Sidecar context for an isolated disposable Sidecar ID.
    Never modifies R03 or legacy AB21 verifier, never prints token values,
    never invokes agentapi.
    """
    need(
        isinstance(expected_sidecar_id, str) and SIDECAR_ID_RE.fullmatch(expected_sidecar_id) is not None,
        'EXPECTED_SIDECAR_ID_INVALID',
    )
    need(expected_sidecar_id != LEGACY_SIDECAR_ID, 'DISPOSABLE_MUST_NOT_USE_LEGACY_SIDECAR_ID')

    ws = _canonical_dir_no_escape(workspace)
    need(not _is_related_to_real_legacy(ws), 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE')
    pdir = _canonical_dir_no_escape(project_dir)

    env_map = os.environ if env is None else env
    required_keys = ('ANTIGRAVITY_PROJECT_ID', 'ANTIGRAVITY_LS_ADDRESS', 'ANTIGRAVITY_CSRF_TOKEN')
    need(all(bool(env_map.get(k)) for k in required_keys), 'SIDECAR_CONTEXT_MISSING')

    project_id = env_map['ANTIGRAVITY_PROJECT_ID']
    try:
        valid_uuid = (isinstance(project_id, str) and str(uuid.UUID(project_id)) == project_id)
    except (ValueError, TypeError, AttributeError):
        valid_uuid = False
    need(valid_uuid, 'INVALID_DISPOSABLE_PROJECT_ID')
    if expected_project_uuid is not None:
        need(project_id == expected_project_uuid, 'WRONG_DISPOSABLE_PROJECT_UUID')

    meta_path = pdir / (project_id + '.json')
    need(not meta_path.is_symlink(), 'PROJECT_METADATA_SYMLINK_FORBIDDEN')
    need(meta_path.resolve().is_relative_to(pdir), 'PROJECT_METADATA_PATH_ESCAPE')
    need(meta_path.is_file(), 'PROJECT_METADATA_MISSING')
    need(meta_path.stat().st_size <= 262144, 'PROJECT_METADATA_TOO_LARGE')

    try:
        data = json.loads(meta_path.read_text(encoding='utf-8-sig'))
    except Exception:
        raise Invalid('PROJECT_METADATA_JSON_INVALID') from None

    need(isinstance(data, dict), 'PROJECT_METADATA_SHAPE_INVALID')
    need(data.get('id') == project_id, 'PROJECT_METADATA_ID_MISMATCH')
    sidecar_obj = data.get('sidecar')
    need(isinstance(sidecar_obj, dict), 'PROJECT_METADATA_SIDECAR_MISSING')
    need(sidecar_obj.get('sidecarId') == expected_sidecar_id, 'WRONG_DISPOSABLE_SIDECAR_ID')

    # Verify workspace binding inside projectResources
    res_block = data.get('projectResources', {})
    resources = res_block.get('resources') if isinstance(res_block, dict) else None
    need(isinstance(resources, list) and len(resources) == 1, 'DISPOSABLE_WORKSPACE_RESOURCE_INVALID')
    folder_uri = resources[0].get('folderUri') if isinstance(resources[0], dict) else None
    need(_norm_uri(folder_uri) == _norm_uri(ws.as_uri()), 'DISPOSABLE_WORKSPACE_MISMATCH')

    # Verify exact 3 minimal access grants on fixture workspace
    grants = data.get('permissionGrants')
    need(isinstance(grants, dict), 'DISPOSABLE_GRANTS_MISSING')
    need('allow' not in grants, 'AMBIGUOUS_DISPOSABLE_GRANTS')
    inner = grants.get('permissionGrants')
    need(isinstance(inner, dict), 'DISPOSABLE_GRANTS_MISSING')
    allow = inner.get('allow')
    need(isinstance(allow, list) and len(allow) == 3, 'UNEXPECTED_DISPOSABLE_GRANTS')
    expected_grants = {
        _norm_grant(f'read_file({ws}/{slot.RULE})'),
        _norm_grant(f'read_file({ws}/{slot.IN})'),
        _norm_grant(f'write_file({ws}/{slot.OUT})'),
    }
    actual_grants = {_norm_grant(g) for g in allow}
    need(actual_grants == expected_grants, 'UNEXPECTED_DISPOSABLE_GRANTS')

    need(bool(which('agentapi')), 'AGENTAPI_MISSING')
    try:
        slot.rules_ok(ws)
    except Exception:
        raise Invalid('SLOT_RULES_INVALID') from None

    return {
        'context_present': True,
        'sidecar_id_verified': expected_sidecar_id,
        'project_uuid': project_id,
        'workspace_verified': True,
        'grants_verified': True,
        'agentapi_available': True,
        'rules_verified': True,
    }


def disposable_watcher_main(argv=None, *, env=None, which=shutil.which, clock=utc_text):
    parser = argparse.ArgumentParser(description='AB84D Disposable Sidecar READY-only Watcher Entrypoint')
    parser.add_argument('--session-dir', required=True)
    parser.add_argument('--project-dir', required=True)
    parser.add_argument('--expected-sidecar-id', required=True)
    parser.add_argument('--expected-project-uuid', default=None)
    parser.add_argument('--hold-seconds', type=float, default=10.0)
    args = parser.parse_args(argv)

    try:
        need(MIN_WATCHER_HOLD_SECONDS <= args.hold_seconds <= MAX_WATCHER_HOLD_SECONDS, 'HOLD_SECONDS_OUT_OF_RANGE')
        sdir = _canonical_dir_no_escape(args.session_dir)

        revoked_path = sdir / 'handoff.revoked.json'
        armed_path = sdir / 'handoff.armed.json'
        need(not os.path.lexists(revoked_path), 'HANDOFF_REVOKED_NO_LATE_LAUNCH')
        need(armed_path.is_file() and not armed_path.is_symlink(), 'HANDOFF_NOT_ARMED')

        contract = _read_json_strict(sdir / 'external_session_contract.json')
        manifest = load((sdir / 'manifest.json').read_bytes())
        plan = load((sdir / 'plan.json').read_bytes())
        ws, db_p = validate_session_manifest(manifest, plan=plan)
        need(db_p.parent == sdir, 'AUTHORITY_DB_OUTSIDE_SESSION_DIR')

        need(not _is_related_to_real_legacy(ws), 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE')
        need(contract.get('mode') == 'DISPOSABLE_SIDECAR_READY_ONLY', 'CONTRACT_MODE_MISMATCH')
        need(contract.get('expected_sidecar_id') == args.expected_sidecar_id, 'CONTRACT_SIDECAR_ID_MISMATCH')
        pinned_proj_uuid = args.expected_project_uuid or contract.get('expected_project_uuid')
        if args.expected_project_uuid is not None and contract.get('expected_project_uuid') is not None:
            need(args.expected_project_uuid == contract['expected_project_uuid'], 'CONTRACT_PROJECT_UUID_MISMATCH')
        handshake_nonce = contract.get('handshake_nonce')
        need(isinstance(handshake_nonce, str) and len(handshake_nonce) == 32, 'HANDSHAKE_NONCE_INVALID')
        need(
            contract.get('session_id') == manifest['session_id']
            and contract.get('authority_db_uuid') == manifest['authority_db_uuid']
            and contract.get('watcher_role_id') == manifest['watcher_role_id'],
            'CONTRACT_IDENTITY_MISMATCH',
        )

        store = AuthorityStore(manifest, plan)
        with admission_fence_lock(sdir, timeout=2.0):
            _verify_live_admission_under_fence(
                sdir=sdir, store=store, manifest=manifest, contract=contract, clock=clock
            )

        # Verify disposable Sidecar context & exact 3 grants OUTSIDE fence
        ctx_info = verify_disposable_sidecar_context(
            ws,
            args.project_dir,
            expected_sidecar_id=args.expected_sidecar_id,
            expected_project_uuid=pinned_proj_uuid,
            env=env,
            which=which,
        )

        proc_id = get_current_process_identity()
        entrypoint_path = Path(__file__).resolve()
        entrypoint_sha256 = hashlib.sha256(entrypoint_path.read_bytes()).hexdigest()
        pkg_sums = entrypoint_path.parent / 'SHA256SUMS.txt'
        pkg_manifest_sha256 = hashlib.sha256(pkg_sums.read_bytes()).hexdigest() if pkg_sums.is_file() else None
        lock_path = canonical_role_lock_path(ws, 'watcher')
        ready_path = sdir / 'watcher.ready.json'
        stop_path = sdir / 'watcher.stop'
        exit_path = sdir / 'watcher.exit.json'

        exit_reason = 'HOLD_TIMEOUT_EXPIRED'
        stop_file_sha256 = None
        lease = LiveRoleLease(
            lock_path, 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store
        )
        lease_id = None
        effective_hold = args.hold_seconds

        try:
            with admission_fence_lock(sdir, timeout=2.0):
                armed = _verify_live_admission_under_fence(
                    sdir=sdir, store=store, manifest=manifest, contract=contract, clock=clock
                )
                bound_hold = armed.get('bound_hold_seconds', MAX_WATCHER_HOLD_SECONDS)
                need(
                    isinstance(bound_hold, (int, float))
                    and MIN_WATCHER_HOLD_SECONDS <= float(bound_hold) <= MAX_WATCHER_HOLD_SECONDS,
                    'BOUND_HOLD_INVALID',
                )
                effective_hold = min(float(args.hold_seconds), float(bound_hold))

                lease.acquire()
                lease.verify(expected_role='watcher', expected_store=store)
                lease_id = lease.lease_id

                _verify_live_admission_under_fence(
                    sdir=sdir, store=store, manifest=manifest, contract=contract, clock=clock
                )
                ready_payload = {
                    'status': 'READY_NO_DISPATCH',
                    'persistent_ready': True,
                    'lease_held': True,
                    'disposable_mode': 'DISPOSABLE_SIDECAR_READY_ONLY',
                    'role': 'watcher',
                    'role_id': manifest['watcher_role_id'],
                    'sidecar_id': args.expected_sidecar_id,
                    'project_uuid': ctx_info['project_uuid'],
                    'workspace_path': str(ws),
                    'session_id': manifest['session_id'],
                    'authority_db_uuid': manifest['authority_db_uuid'],
                    'handshake_nonce': handshake_nonce,
                    'pid': proc_id['pid'],
                    'creation_time_100ns': proc_id['creation_time_100ns'],
                    'executable_path': proc_id['executable_path'],
                    'entrypoint_path': str(entrypoint_path),
                    'entrypoint_sha256': entrypoint_sha256,
                    'package_manifest_sha256': pkg_manifest_sha256,
                    'lease_id': lease_id,
                    'ready_at': clock(),
                    'effective_hold_seconds': effective_hold,
                    'real_adapter_enabled': False,
                    'live_authorization': 'DISABLED',
                    'github_requests': 0,
                    'ai_dispatch': 0,
                }
                try:
                    with ready_path.open('xb') as f:
                        f.write(canonical(ready_payload))
                except FileExistsError:
                    raise Invalid('DUPLICATE_WATCHER_READY_RECEIPT') from None

            deadline = time.monotonic() + effective_hold
            while time.monotonic() < deadline:
                if stop_path.is_file() and not stop_path.is_symlink():
                    sha = _validate_stop_file(
                        stop_path,
                        session_id=manifest['session_id'],
                        handshake_nonce=handshake_nonce,
                        pid=proc_id['pid'],
                        lease_id=lease_id,
                    )
                    if sha is not None:
                        exit_reason = 'STOP_FILE_CONSUMED'
                        stop_file_sha256 = sha
                        break
                if os.path.lexists(revoked_path):
                    exit_reason = 'HANDOFF_REVOKED_DURING_HOLD'
                    break
                time.sleep(POLL_INTERVAL)

            lease.verify(expected_role='watcher', expected_store=store)
        finally:
            lease.release()

        exit_payload = {
            'status': 'EXTERNAL_WATCHER_EXITED',
            'disposable_mode': 'DISPOSABLE_SIDECAR_READY_ONLY',
            'role': 'watcher',
            'role_id': manifest['watcher_role_id'],
            'sidecar_id': args.expected_sidecar_id,
            'project_uuid': ctx_info['project_uuid'],
            'workspace_path': str(ws),
            'session_id': manifest['session_id'],
            'authority_db_uuid': manifest['authority_db_uuid'],
            'handshake_nonce': handshake_nonce,
            'pid': proc_id['pid'],
            'creation_time_100ns': proc_id['creation_time_100ns'],
            'executable_path': proc_id['executable_path'],
            'entrypoint_path': str(entrypoint_path),
            'entrypoint_sha256': entrypoint_sha256,
            'package_manifest_sha256': pkg_manifest_sha256,
            'lease_id': lease_id,
            'exit_reason': exit_reason,
            'stop_file_sha256': stop_file_sha256,
            'lease_released': True,
            'exited_at': clock(),
            'real_adapter_enabled': False,
            'live_authorization': 'DISABLED',
            'github_requests': 0,
            'ai_dispatch': 0,
        }
        try:
            with exit_path.open('xb') as f:
                f.write(canonical(exit_payload))
        except FileExistsError:
            raise Invalid('DUPLICATE_WATCHER_EXIT_RECEIPT') from None
        return 0
    except Exception as e:
        print('DISPOSABLE_WATCHER_BLOCKED: ' + redact_text(type(e).__name__ + ':' + str(e)), file=sys.stderr, flush=True)
        return 3


if __name__ == '__main__':
    sys.exit(disposable_watcher_main())
