"""AB84D D3.6c3b — Final Operational Controller & Watcher Entrypoints (R01).

Fixes FR-E01, FR-E02, FR-E03, and HALT persistence readback:
- FR-E01 (`run_operational_controller`): Retains physical `controller` lease
  throughout READY wait, permit issuance, full A -> B execution via
  `UnifiedController`, and terminal close (`COMPLETE` or `HALT_RECONCILE_REQUIRED`).
- FR-E02 (`run_operational_watcher`): Starts in `READY_NO_DISPATCH`, holds
  physical `watcher` lease, publishes session-bound `watcher.ready.json`,
  awaits `ACTIVE` + durable `OperationalAuthorityBundle`, dispatches only
  reserved `DISPATCH_ARMED` steps via `UnifiedWatcher`, and releases lease
  only at terminal exit.
- Real HALT contract: Uses `store.halt(reason, now)` with mandatory terminal
  readback verification; never swallows failed HALT persistence.
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from https_rehearsal import utc_text
from live_boundary_contract import AttemptJournal, ScriptedWire
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    verify_operational_authority_bundle,
)
from operational_dispatch import AgentAPIDispatchAdapter, FixtureBoundedDispatchAdapter
from operational_https_transport import OperationalHTTPSWire
from owner_permit_issuer import (
    _inspect_windows_process,
    _probe_physical_lock_busy,
    issue_independent_live_permit,
    verify_multiprocess_watcher_lease,
)
from plan_protocol import Invalid, need
from platform_host_attestation import (
    IndependentPlatformPins,
    PlatformHostEvidence,
    refresh_cooperative_os_evidence,
)
from unified_live_candidate import (
    AuthorityStore,
    IndependentAnchor,
    LiveRoleLease,
    TERMINAL_SESSION_STATES,
    UnifiedController,
    UnifiedMeteredTransport,
    UnifiedWatcher,
    canonical_role_lock_path,
)

READY_FILE = 'watcher.ready.json'
BUNDLE_FILE = 'authority_bundle.json'
STOP_FILE = 'watcher.stop'


def _current_process_creation_time_100ns() -> int:
    if os.name == 'nt':
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.GetCurrentProcess.argtypes = []
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        k.GetProcessTimes.restype = wintypes.BOOL
        c_ft, e_ft, k_ft, u_ft = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        ok = k.GetProcessTimes(
            k.GetCurrentProcess(),
            ctypes.byref(c_ft), ctypes.byref(e_ft), ctypes.byref(k_ft), ctypes.byref(u_ft),
        )
        need(bool(ok), 'PROCESS_CREATION_TIME_UNAVAILABLE')
        return int((c_ft.dwHighDateTime << 32) | c_ft.dwLowDateTime)
    return int(time.time() * 10_000_000)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + '.tmp')
    data = json.dumps(payload, indent=2, sort_keys=True)
    with tmp.open('w', encoding='utf-8', newline='\n') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _persist_halt_with_readback(store: AuthorityStore, reason: str, now: str) -> None:
    """Persist HALT_RECONCILE_REQUIRED via reviewed AuthorityStore.halt() and
    verify durable terminal readback. Never silently swallows persistence failure.
    """
    store.halt(reason, now)
    snap = store.snapshot()
    need(
        isinstance(snap, dict) and snap.get('status') == 'HALT_RECONCILE_REQUIRED',
        'HALT_PERSISTENCE_READBACK_FAILED',
    )


def _serialize_bundle(bundle: OperationalAuthorityBundle) -> dict[str, Any]:
    return {
        'session_id': bundle.session_id,
        'authority_db_uuid': bundle.authority_db_uuid,
        'plan_sha256': bundle.plan_sha256,
        'candidate_sha256': bundle.candidate_sha256,
        'platform_evidence': {
            **bundle.platform_evidence.__dict__,
            'exact_grants': list(bundle.platform_evidence.exact_grants),
        },
        'platform_pins': {
            **bundle.platform_pins.__dict__,
            'expected_grants': list(bundle.platform_pins.expected_grants),
        },
        'cutover_evidence': dict(bundle.cutover_evidence.__dict__),
        'consent_issuance_seal': bundle.consent_issuance_seal,
    }


def _deserialize_bundle(data: dict[str, Any]) -> OperationalAuthorityBundle:
    ev_d = dict(data['platform_evidence'])
    ev_d['exact_grants'] = tuple(ev_d['exact_grants'])
    p_d = dict(data['platform_pins'])
    p_d['expected_grants'] = tuple(p_d['expected_grants'])
    return OperationalAuthorityBundle(
        session_id=data['session_id'],
        authority_db_uuid=data['authority_db_uuid'],
        plan_sha256=data['plan_sha256'],
        candidate_sha256=data['candidate_sha256'],
        platform_evidence=PlatformHostEvidence(**ev_d),
        platform_pins=IndependentPlatformPins(**p_d),
        cutover_evidence=RuntimeCutoverEvidence(**data['cutover_evidence']),
        consent_issuance_seal=data['consent_issuance_seal'],
    )


def run_operational_watcher(
    *,
    session_dir: Path,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    project_dir: Path,
    anchor_path: Path,
    allow_live_dispatch: bool = False,
    timeout_seconds: float = 60.0,
    poll_interval: float = 0.1,
    env: dict[str, str] | None = None,
    which=None,
    now_fn=utc_text,
    # Non-network offline fixture hook ONLY (never used with live AgentAPI)
    fixture_dispatch_handler=None,
) -> dict[str, Any]:
    """FR-E02: Operational Watcher entrypoint.
    1. Acquires physical `watcher` lease in READY_NO_DISPATCH.
    2. Publishes session-bound `watcher.ready.json`.
    3. Holds lease while awaiting `ACTIVE` + durable `OperationalAuthorityBundle`.
    4. Dispatches only reserved `DISPATCH_ARMED` steps (A then B) via UnifiedWatcher.
    5. Exits cleanly on terminal DB state or `watcher.stop` and releases lease.
    """
    sdir = Path(session_dir)
    need(sdir.is_dir(), 'SESSION_DIR_MISSING')
    anchor = IndependentAnchor(anchor_path)
    store = AuthorityStore(manifest, plan, anchor=anchor)
    watch_lease = LiveRoleLease(
        canonical_role_lock_path(store.workspace, 'watcher'),
        'watcher',
        manifest['session_id'],
        manifest['authority_db_uuid'],
        store,
    )
    watch_lease.acquire()
    dispatched_steps: list[str] = []
    try:
        # Step 1: Initialize UnifiedWatcher in READY_NO_DISPATCH
        watcher_kwargs = {'store': store, 'lease': watch_lease, 'clock': now_fn}
        if env is not None:
            watcher_kwargs['env'] = env
        if which is not None:
            watcher_kwargs['which'] = which
        watcher = UnifiedWatcher(manifest, plan, project_dir, **watcher_kwargs)

        # Step 2: Publish verified session-bound READY receipt
        ready_payload = {
            'status': 'READY_NO_DISPATCH',
            'session_id': manifest['session_id'],
            'authority_db_uuid': manifest['authority_db_uuid'],
            'role': 'watcher',
            'role_id': manifest['watcher_role_id'],
            'lease_id': watch_lease.lease_id,
            'pid': os.getpid(),
            'creation_time_100ns': _current_process_creation_time_100ns(),
            'executable_path': sys.executable,
            'observed_at': now_fn(),
        }
        _atomic_write_json(sdir / READY_FILE, ready_payload)

        # Step 3: Bounded loop awaiting ACTIVE + authority bundle, then reserved steps A -> B
        deadline = time.monotonic() + float(timeout_seconds)
        bundle: OperationalAuthorityBundle | None = None
        adapter = None

        while time.monotonic() < deadline:
            watch_lease.verify(expected_role='watcher', expected_store=store)
            if (sdir / STOP_FILE).exists():
                break
            snap = store.snapshot()
            status = snap.get('status')
            if status in TERMINAL_SESSION_STATES:
                break

            if status == 'ACTIVE':
                if bundle is None and (sdir / BUNDLE_FILE).is_file():
                    bundle = _deserialize_bundle(json.loads((sdir / BUNDLE_FILE).read_text(encoding='utf-8')))
                    permit = snap.get('permit')
                    is_fixture = fixture_dispatch_handler is not None
                    verify_operational_authority_bundle(
                        bundle,
                        anchor=anchor,
                        manifest=manifest,
                        plan=plan,
                        permit=permit,
                        now=now_fn(),
                        allow_fixture_origin=is_fixture,
                    )
                    if is_fixture:
                        adapter = FixtureBoundedDispatchAdapter(
                            store=store, manifest=manifest, plan=plan,
                            authority_bundle=bundle, fixture_handler=fixture_dispatch_handler,
                        )
                    else:
                        adapter = AgentAPIDispatchAdapter(
                            store=store, manifest=manifest, plan=plan,
                            authority_bundle=bundle, allow_live_dispatch=allow_live_dispatch,
                        )

                if adapter is not None:
                    for step in ('A', 'B'):
                        idx = 'AB'.index(step)
                        if snap['steps'][idx]['phase'] == 'DISPATCH_ARMED':
                            watcher.dispatch_step(step, dispatch_adapter=adapter, operational_mode=True)
                            dispatched_steps.append(step)
                            break

            time.sleep(poll_interval)
        else:
            raise Invalid('WATCHER_SESSION_TIMEOUT_EXCEEDED')

        final_snap = store.snapshot()
        return {
            'status': 'WATCHER_CLOSED',
            'session_id': manifest['session_id'],
            'authority_terminal_status': final_snap.get('status'),
            'dispatched_steps': dispatched_steps,
        }
    except BaseException:
        _persist_halt_with_readback(store, 'WATCHER_OPERATIONAL_FAIL_CLOSED', now_fn())
        raise
    finally:
        watch_lease.release()


def run_operational_controller(
    *,
    session_dir: Path,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    anchor_path: Path,
    journal_path: Path,
    token: str,
    expected_owner_account: str,
    platform_pins: IndependentPlatformPins,
    cutover_evidence: RuntimeCutoverEvidence,
    permit_id: str,
    ready_timeout_seconds: float = 15.0,
    session_timeout_seconds: float = 60.0,
    poll_interval: float = 0.1,
    now_fn=utc_text,
    # Non-network offline test boundaries ONLY (strictly rejected by OperationalHTTPSWire)
    wire_override=None,
    fixture_issuance_fn=None,
    process_inspector=None,
    lock_prober=None,
) -> dict[str, Any]:
    """FR-E01: Operational Controller entrypoint.
    Holds physical `controller` lease throughout:
    1. Awaiting Watcher READY receipt & verifying multi-process Watcher lease.
    2. Independent Owner Permit Issuance (or fixture-scoped non-network test issuance).
    3. Bounded A -> B execution via `UnifiedController` (`begin_step`, await
       `STOP_VERIFIED`, `finish_step`) with fresh OS/lease evidence refresh.
    4. Verified terminal `COMPLETE` readback (or verified `HALT_RECONCILE_REQUIRED`).
    """
    sdir = Path(session_dir)
    need(sdir.is_dir(), 'SESSION_DIR_MISSING')
    need(isinstance(platform_pins, IndependentPlatformPins), 'INDEPENDENT_PLATFORM_PINS_REQUIRED')
    need(isinstance(cutover_evidence, RuntimeCutoverEvidence), 'CUTOVER_EVIDENCE_REQUIRED')

    anchor = IndependentAnchor(anchor_path)
    store = AuthorityStore(manifest, plan, anchor=anchor)
    ctrl_lease = LiveRoleLease(
        canonical_role_lock_path(store.workspace, 'controller'),
        'controller',
        manifest['session_id'],
        manifest['authority_db_uuid'],
        store,
    )
    ctrl_lease.acquire()
    session_deadline = time.monotonic() + float(session_timeout_seconds)
    try:
        # 1. Await Watcher READY receipt within ready_timeout_seconds
        ready_deadline = min(session_deadline, time.monotonic() + float(ready_timeout_seconds))
        ready_path = sdir / READY_FILE
        while not ready_path.is_file():
            need(time.monotonic() < ready_deadline, 'WATCHER_READY_TIMEOUT')
            time.sleep(poll_interval)
        watcher_ready = json.loads(ready_path.read_text(encoding='utf-8'))

        # 2. Verify multi-process Watcher lease (separate PID, DB, OS process, physical watch.lock BUSY)
        p_insp = _inspect_windows_process if process_inspector is None else process_inspector
        l_prob = _probe_physical_lock_busy if lock_prober is None else lock_prober
        verify_multiprocess_watcher_lease(
            store=store,
            manifest=manifest,
            watcher_lease_evidence=watcher_ready,
            now=now_fn(),
            process_inspector=p_insp,
            lock_prober=l_prob,
        )

        # Build observed cooperative OS evidence from actual Watcher READY + independent pins
        platform_evidence = PlatformHostEvidence(
            launcher_executable_path=r'C:\Users\Asus-FPT\AppData\Local\Programs\antigravity\resources\bin\language_server.exe',
            launcher_executable_sha256=platform_pins.expected_host_sha256,
            watcher_pid=watcher_ready['pid'],
            watcher_creation_time_100ns=watcher_ready['creation_time_100ns'],
            watcher_executable_path=watcher_ready['executable_path'],
            parent_pid=os.getpid(),
            parent_name=platform_pins.expected_host_name,
            parsed_entrypoint_path=platform_pins.expected_entrypoint_path,
            parsed_entrypoint_sha256=platform_pins.expected_entrypoint_sha256,
            parsed_session_dir=str(sdir),
            sidecar_id=platform_pins.expected_sidecar_id,
            project_uuid=platform_pins.expected_project_uuid,
            workspace_path=manifest['workspace_path'],
            exact_grants=platform_pins.expected_grants,
            candidate_sha256=manifest['candidate_sha256'],
            session_id=manifest['session_id'],
            watcher_lease_id=watcher_ready['lease_id'],
            observed_at=now_fn(),
            physical_watch_lock_state='BUSY',
        )

        # 3. Independent Owner Permit Issuance (or explicit non-network ScriptedWire fixture issuance)
        if fixture_issuance_fn is not None:
            need(type(wire_override) is ScriptedWire, 'FIXTURE_ISSUANCE_ONLY_WITH_SCRIPTED_WIRE')
            permit, bundle = fixture_issuance_fn(store, manifest, plan, platform_evidence, platform_pins, cutover_evidence)
        else:
            permit, bundle = issue_independent_live_permit(
                store=store,
                manifest=manifest,
                plan=plan,
                controller_lease=ctrl_lease,
                watcher_lease_evidence=watcher_ready,
                expected_owner_account=expected_owner_account,
                platform_evidence=platform_evidence,
                platform_pins=platform_pins,
                cutover_evidence=cutover_evidence,
                permit_id=permit_id,
                now_fn=now_fn,
            )

        # Publish durable authority bundle reference for Watcher Process 2 (atomic)
        _atomic_write_json(sdir / BUNDLE_FILE, _serialize_bundle(bundle))

        # 4. Bind UnifiedMeteredTransport & UnifiedController
        journal = AttemptJournal(journal_path, manifest['plan_sha256'], plan['expires_at'], create=False)
        wire = wire_override if wire_override is not None else OperationalHTTPSWire(authority_bundle=bundle)
        transport = UnifiedMeteredTransport(store, journal, wire, token, ctrl_lease, clock=now_fn)
        controller = UnifiedController(manifest, plan, store=store, transport=transport, lease=ctrl_lease, clock=now_fn)

        # 5. Execute bounded A -> B lifecycle while retaining physical controller lease
        watch_lock_path = canonical_role_lock_path(store.workspace, 'watcher')
        step_results: dict[str, Any] = {}
        for step in ('A', 'B'):
            ctrl_lease.verify(expected_role='controller', expected_store=store)
            need(time.monotonic() < session_deadline, 'CONTROLLER_SESSION_TIMEOUT_EXCEEDED')

            # Refresh OS/process/lease evidence before each step (resolves 15s freshness)
            platform_evidence = refresh_cooperative_os_evidence(
                platform_evidence,
                store=store,
                manifest=manifest,
                now=now_fn(),
                process_inspector=p_insp,
                lock_prober=l_prob,
                watch_lock_path=watch_lock_path,
            )

            controller.begin_step(step)
            idx = 'AB'.index(step)
            while True:
                need(time.monotonic() < session_deadline, 'WATCHER_DISPATCH_TIMEOUT_EXCEEDED')
                snap = store.snapshot()
                need(snap['status'] == 'ACTIVE', 'SESSION_HALTED_DURING_STEP:' + str(snap['status']))
                if snap['steps'][idx]['phase'] == 'STOP_VERIFIED':
                    break
                time.sleep(poll_interval)

            step_results[step] = controller.finish_step(step)

        # 6. Verify terminal COMPLETE readback
        final_snap = store.snapshot()
        need(
            final_snap.get('status') == 'COMPLETE'
            and [s['phase'] for s in final_snap['steps']] == ['RELEASED', 'RELEASED'],
            'TERMINAL_COMPLETE_READBACK_MISMATCH',
        )
        return {
            'status': 'CONTROLLER_COMPLETE_CLOSED',
            'session_id': manifest['session_id'],
            'permit_id': permit['permit_id'],
            'authority_terminal_status': final_snap['status'],
            'steps': step_results,
        }
    except BaseException:
        _persist_halt_with_readback(store, 'CONTROLLER_OPERATIONAL_FAIL_CLOSED', now_fn())
        raise
    finally:
        ctrl_lease.release()
