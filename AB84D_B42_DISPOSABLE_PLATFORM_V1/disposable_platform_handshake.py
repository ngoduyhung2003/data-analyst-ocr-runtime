"""AB84D B4.2b — Disposable Platform Operational Wrapper (Task B).

Provides an auditable, isolated operational wrapper for a disposable
READY-only Sidecar trial using a separate synthetic fixture root without
touching the real legacy workspace (`D:\\AI-SYSTEM\\AI_AGENT_BRIDGE_AB1_1A`),
real legacy locks, real HALT, real permit, or `ab7-slot-once`:
- Strict canonical path, symlink/junction, and path-escape boundary checks;
  NEVER falls back to the real legacy workspace; NEVER exposes
  `allow_real_legacy_workspace=True`.
- Synthetic fixture data clearly labeled (`DISPOSABLE_SYNTHETIC_FIXTURE`),
  compatible with the Coordinator's 6-file evidence gate, HALT preservation,
  expired permit (`2026-11-30T11:49:08Z`), archive consistency, and 2 fixture
  locks.
- Operational entrypoint `run_disposable_platform_handshake()` uses real
  Windows quiescence check (`default_windows_quiescence_check`), real OS
  process inspection (`inspect_external_process`), real UTC clock (`utc_text`),
  independently pinned package manifest hash, entrypoint hash, fixture hashes,
  Sidecar ID, and watcher executable. Zero test hooks or mock context.
- Keeps strict 15s READY / 30s session bounds and `PENDING_PLATFORM_HANDSHAKE`.
"""
import hashlib
import json
import os
import re
from pathlib import Path

from cutover_lock_gate import LOCKS
from disposable_watcher_entrypoint import (
    LEGACY_SIDECAR_ID,
    SIDECAR_ID_RE,
    _is_related_to_real_legacy,
)
from external_watcher_adapter import (
    ExternalWatcherCoordinator,
    inspect_external_process,
    prepare_external_ready_session,
)
from https_rehearsal import utc_text
from metered_legacy_slot import slot
from plan_protocol import Invalid, canonical, need
from ready_only_coordinator import (
    EXPECTED_LEGACY_FILE_HASHES,
    EXPECTED_LEGACY_PERMIT_EXPIRY,
    MAX_READY_HOLD_SECONDS,
    REAL_LEGACY_WORKSPACE,
    _canonical_path,
    _read_json_utf8_sig,
    default_windows_quiescence_check,
    verify_package_manifest_integrity,
)

PKG_DIR = Path(__file__).resolve().parent
HEX64_RE = re.compile(r'^[a-f0-9]{64}$')
REQUIRED_FIXTURE_HASH_KEYS = frozenset(EXPECTED_LEGACY_FILE_HASHES.keys())
HALT_REL_KEY = 'AI_AGENT_BRIDGE_AB1_1A/state/AB84_loop_service/halt.json'


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_disposable_fixture_root_boundary(fixture_root):
    """Verify fixture_root and nested AI_AGENT_BRIDGE_AB1_1A are canonical,
    non-symlink/non-junction, and strictly disjoint from REAL_LEGACY_WORKSPACE.
    """
    root = _canonical_path(fixture_root, is_dir=True)
    need(not _is_related_to_real_legacy(root), 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE')
    ws = root / 'AI_AGENT_BRIDGE_AB1_1A'
    need(not ws.is_symlink(), 'PATH_SYMLINK_FORBIDDEN')
    need(ws.is_dir(), 'FIXTURE_NESTED_WORKSPACE_MISSING')
    ws_res = ws.resolve()
    need(str(ws_res) == str(ws.absolute()), 'PATH_ALIAS_FORBIDDEN')
    need(ws_res.is_relative_to(root), 'FIXTURE_WORKSPACE_PATH_ESCAPE')
    need(not _is_related_to_real_legacy(ws_res), 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE')
    return root, ws_res


def prepare_disposable_fixture_root(fixture_root):
    """Create a brand-new synthetic disposable fixture root compatible with
    the Coordinator's evidence gate. Clearly labeled synthetic (never copies
    production runtime state or secrets).
    """
    root_p = Path(fixture_root).absolute()
    need(not root_p.exists(), 'FIXTURE_ROOT_ALREADY_EXISTS')
    need(not _is_related_to_real_legacy(root_p), 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE')

    ws = root_p / 'AI_AGENT_BRIDGE_AB1_1A'
    state = ws / 'state'
    loop_dir = state / 'AB84_loop_service'
    job1 = loop_dir / 'jobs' / '1'
    arch = state / 'AB7_slot_archive'
    b41a = state / 'B41A_backup_20261201_2120'
    watch_dir = state / 'AB74_runtime_service'

    for d in (ws / 'inbox', ws / 'outbox', ws / 'config', job1, arch, b41a, watch_dir):
        d.mkdir(parents=True, exist_ok=False)

    legacy_cfg = PKG_DIR / 'legacy' / 'config' / 'bridge.config.example.json'
    (ws / 'config' / 'bridge.config.example.json').write_bytes(legacy_cfg.read_bytes())
    slot.prepare(ws)

    runtime_bytes = b'# SYNTHETIC DISPOSABLE FIXTURE ONLY - NOT PRODUCTION RUNTIME\n'
    (root_p / 'AB84_LOOP_SERVICE.py').write_bytes(runtime_bytes)

    halt_bytes = canonical({
        'fixture_marker': 'DISPOSABLE_SYNTHETIC_FIXTURE',
        'reason': 'REVIEW_REQUIRED_NO_RETRY',
    })
    (loop_dir / 'halt.json').write_bytes(halt_bytes)

    permit_bytes = canonical({
        'version': 1,
        'expires_at': EXPECTED_LEGACY_PERMIT_EXPIRY,
        'max_jobs': 2,
    })
    (loop_dir / 'permit.json').write_bytes(permit_bytes)

    claim = {'issue': 16, 'task_id': 'AB7-AB84-A', 'nonce': '00000000000000000000000000000000'}
    stop_ev = {'fullyIdle': True, 'terminationReason': 'NO_TOOL_CALL', 'conversationId': 'disposable-fixture-16'}
    for fname in ('arm.json', 'ready.json', 'released.json'):
        (job1 / fname).write_bytes(canonical(claim))
    (job1 / 'done.json').write_bytes(canonical({'claim': claim, 'stop': stop_ev}))

    issue_arch_bytes = canonical({**claim, 'comment_id': 1})
    life_arch_bytes = canonical({
        'issue': 16,
        'comment_id': 1,
        'evidence': {'state/AB74V32_stop.json': stop_ev},
    })
    (arch / 'issue-16.json').write_bytes(issue_arch_bytes)
    (arch / 'lifecycle-16.json').write_bytes(life_arch_bytes)

    xml_bytes = b'<Task><Settings><Enabled>false</Enabled></Settings></Task>\n'
    manifest_bytes = canonical({'fixture_marker': 'DISPOSABLE_SYNTHETIC_FIXTURE', 'scheduler': 'Disabled'})
    (b41a / 'AI_AGENT_BRIDGE_RUNTIME_SERVICE.xml').write_bytes(xml_bytes)
    (b41a / 'manifest.json').write_bytes(manifest_bytes)

    for rel in LOCKS:
        (ws / rel).write_bytes(b'0')

    root_res, ws_res = verify_disposable_fixture_root_boundary(root_p)
    halt_sha = _sha_bytes(halt_bytes)
    permit_sha = _sha_bytes(permit_bytes)
    fixture_hashes = {
        'AB84_LOOP_SERVICE.py': _sha_bytes(runtime_bytes),
        HALT_REL_KEY: halt_sha,
        'AI_AGENT_BRIDGE_AB1_1A/state/AB7_slot_archive/issue-16.json': _sha_bytes(issue_arch_bytes),
        'AI_AGENT_BRIDGE_AB1_1A/state/AB7_slot_archive/lifecycle-16.json': _sha_bytes(life_arch_bytes),
        'AI_AGENT_BRIDGE_AB1_1A/state/B41A_backup_20261201_2120/AI_AGENT_BRIDGE_RUNTIME_SERVICE.xml': _sha_bytes(xml_bytes),
        'AI_AGENT_BRIDGE_AB1_1A/state/B41A_backup_20261201_2120/manifest.json': _sha_bytes(manifest_bytes),
    }
    return {
        'fixture_root': root_res,
        'workspace': ws_res,
        'fixture_hashes': fixture_hashes,
        'fixture_halt_sha256': halt_sha,
        'fixture_permit_sha256': permit_sha,
    }


def prepare_disposable_ready_session(
    *,
    session_dir,
    fixture_root,
    candidate_sha256,
    expected_sidecar_id,
    now=None,
    max_hold_seconds=MAX_READY_HOLD_SECONDS,
):
    """Prepare a fresh disposable READY session bound to `expected_sidecar_id`
    and an isolated synthetic fixture workspace.
    """
    need(
        isinstance(expected_sidecar_id, str) and SIDECAR_ID_RE.fullmatch(expected_sidecar_id) is not None,
        'EXPECTED_SIDECAR_ID_INVALID',
    )
    need(expected_sidecar_id != LEGACY_SIDECAR_ID, 'DISPOSABLE_MUST_NOT_USE_LEGACY_SIDECAR_ID')
    _, ws = verify_disposable_fixture_root_boundary(fixture_root)

    created = prepare_external_ready_session(
        session_dir=session_dir,
        workspace=ws,
        candidate_sha256=candidate_sha256,
        now=now,
        max_hold_seconds=max_hold_seconds,
    )
    # Enrich contract with pinned disposable Sidecar ID before session admission
    contract = dict(created['contract'])
    contract['mode'] = 'DISPOSABLE_SIDECAR_READY_ONLY'
    contract['expected_sidecar_id'] = expected_sidecar_id
    created['contract_path'].write_bytes(canonical(contract))
    created['contract'] = contract
    return created


def run_disposable_platform_handshake(
    *,
    fixture_root,
    session_dir,
    expected_package_manifest_sha256,
    expected_fixture_hashes,
    expected_fixture_halt_sha256,
    expected_fixture_permit_sha256,
    expected_sidecar_id,
    expected_watcher_executable,
    expected_entrypoint_sha256,
    hold_seconds=10.0,
    session_timeout_seconds=25.0,
):
    """Operational wrapper for a disposable READY-only Sidecar trial.

    - Strictly isolated from ALL test hooks and mock context.
    - NEVER allows `allow_real_legacy_workspace=True`.
    - Uses real Windows quiescence check, real OS process inspection, real UTC clock.
    - Requires independently pinned package hash, entrypoint hash, fixture hashes,
      Sidecar ID (non-legacy), and watcher executable.
    - Platform handshake remains `PENDING_PLATFORM_HANDSHAKE` until executed and
      evidenced under an Owner-approved Antigravity Sidecar trial.
    """
    need(
        isinstance(expected_package_manifest_sha256, str)
        and HEX64_RE.fullmatch(expected_package_manifest_sha256) is not None,
        'APPROVED_PACKAGE_MANIFEST_HASH_REQUIRED',
    )
    need(
        isinstance(expected_fixture_halt_sha256, str)
        and HEX64_RE.fullmatch(expected_fixture_halt_sha256) is not None,
        'APPROVED_FIXTURE_HALT_HASH_REQUIRED',
    )
    need(
        isinstance(expected_fixture_permit_sha256, str)
        and HEX64_RE.fullmatch(expected_fixture_permit_sha256) is not None,
        'APPROVED_FIXTURE_PERMIT_HASH_REQUIRED',
    )
    need(
        isinstance(expected_entrypoint_sha256, str)
        and HEX64_RE.fullmatch(expected_entrypoint_sha256) is not None,
        'APPROVED_ENTRYPOINT_HASH_REQUIRED',
    )
    need(
        isinstance(expected_fixture_hashes, dict)
        and frozenset(expected_fixture_hashes.keys()) == REQUIRED_FIXTURE_HASH_KEYS
        and all(isinstance(v, str) and HEX64_RE.fullmatch(v) is not None for v in expected_fixture_hashes.values())
        and expected_fixture_hashes[HALT_REL_KEY] == expected_fixture_halt_sha256,
        'APPROVED_FIXTURE_HASHES_INVALID',
    )
    need(
        isinstance(expected_sidecar_id, str) and SIDECAR_ID_RE.fullmatch(expected_sidecar_id) is not None,
        'EXPECTED_SIDECAR_ID_INVALID',
    )
    need(expected_sidecar_id != LEGACY_SIDECAR_ID, 'DISPOSABLE_MUST_NOT_USE_LEGACY_SIDECAR_ID')
    need(
        isinstance(expected_watcher_executable, str) and Path(expected_watcher_executable).is_file(),
        'APPROVED_WATCHER_EXECUTABLE_REQUIRED',
    )

    # Verify disposable fixture root boundary (never touches or falls back to real legacy workspace)
    root, _ = verify_disposable_fixture_root_boundary(fixture_root)

    # Verify runtime package manifest & disposable entrypoint hash
    verified_pkg_sha = verify_package_manifest_integrity(
        PKG_DIR, expected_sha256=expected_package_manifest_sha256
    )
    entry_path = PKG_DIR / 'disposable_watcher_entrypoint.py'
    need(entry_path.is_file() and not entry_path.is_symlink(), 'DISPOSABLE_ENTRYPOINT_MISSING')
    actual_entry_sha = hashlib.sha256(entry_path.read_bytes()).hexdigest()
    need(actual_entry_sha == expected_entrypoint_sha256, 'ENTRYPOINT_HASH_MISMATCH')

    # Verify prepared session contract binds expected_sidecar_id
    sdir = _canonical_path(session_dir, is_dir=True)
    contract = _read_json_utf8_sig(sdir / 'external_session_contract.json')
    need(contract.get('expected_sidecar_id') == expected_sidecar_id, 'CONTRACT_SIDECAR_ID_MISMATCH')

    coord = ExternalWatcherCoordinator(
        legacy_root=root,
        candidate_sha256=verified_pkg_sha,
        quiescence_checker=default_windows_quiescence_check,
        expected_hashes=dict(expected_fixture_hashes),
        expected_halt_sha256=expected_fixture_halt_sha256,
        expected_permit_expiry=EXPECTED_LEGACY_PERMIT_EXPIRY,
        expected_permit_sha256=expected_fixture_permit_sha256,
        clock=utc_text,
        allow_real_legacy_workspace=False,
        verify_package=True,
        package_dir=PKG_DIR,
        process_inspector=inspect_external_process,
        expected_watcher_executable=expected_watcher_executable,
    )
    res = coord.run_handshake(
        session_dir=sdir,
        hold_seconds=hold_seconds,
        session_timeout_seconds=session_timeout_seconds,
    )
    res['disposable_sidecar_id'] = expected_sidecar_id
    res['disposable_entrypoint_sha256'] = actual_entry_sha
    res['fixture_mode'] = 'DISPOSABLE_SYNTHETIC_FIXTURE'
    return res
