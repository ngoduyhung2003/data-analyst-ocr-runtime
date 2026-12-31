"""Targeted Isolated Offline Tests for AB84D-R05-1-CUTOVER-CLOSURE-R02-1.

Covers all 7 required R02.1 scenarios under pinned R05.1 offline_test_guard:
1. Valid protective legacy fixture HALT with verified dual physical locks & historical cutover conditions.
2. Active operational HALT rejected (e.g. HALT_RECONCILE_REQUIRED in halt.json or authority.db).
3. Unknown or altered HALT rejected (extra keys, missing fixture_marker, invalid JSON).
4. Active slot file or staging directory rejected.
5. Missing or busy physical lock file rejected.
6. Failed pre-registration prerequisite check prevents registration (CLI exit 2 + PS1 AST check).
7. Existing successful cutover path retained (clean workspace + real fixture read-only check).
"""
from __future__ import annotations

import hashlib
import io
import json
import msvcrt
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

R02_1_DIR = Path(__file__).resolve().parent
PREP_DIR = Path(r'D:\AI-SYSTEM\AB84D_R05_1_SESSION_PREP_R01')
R05_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')
REAL_FIXTURE_WS = Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A')

for _p in (str(R05_1_DIR / 'offline_test_guard'), str(R05_1_DIR), str(PREP_DIR), str(R02_1_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(R05_1_DIR)

from plan_protocol import Invalid
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest
from provenance_store_v3 import ProvenanceStoreV3
from prepare_proposal_bound_r05_session import (
    PINNED_R05_1_MANIFEST_SHA256,
    prepare_proposal_bound_session,
)
from generate_cutover_evidence import (
    PROTECTIVE_LEGACY_FIXTURE_HALT_CONTRACT,
    REQUIRED_LEGACY_HALT_DISPOSITION,
    generate_cutover_evidence,
    main as cutover_main,
    validate_cutover_evidence_file,
    verify_pre_registration_cutover_prerequisites,
)


class _FixedClock:
    def __init__(self, ts: str):
        self._ts = ts

    def now_utc(self) -> str:
        return self._ts


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class TestCutoverClosureR021(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_cutover_r02_1_'))
        self.fixed_now = '2026-12-26T12:25:00Z'
        self.clock = _FixedClock(self.fixed_now)
        self.ws_dir = self.tmp / 'workspace'
        self._init_ws_locks(self.ws_dir)

        self.trusted_root = self.tmp / 'trusted_sessions'
        self.trusted_root.mkdir(parents=True, exist_ok=True)
        self.prov_dir = self.tmp / 'provenance'
        self.prov_dir.mkdir(parents=True, exist_ok=True)
        self.prov_db = self.prov_dir / 'provenance.db'
        self.anchor_path = self.prov_dir / 'PROVENANCE_ANCHOR.json'
        info = ProvenanceStoreV3.initialize(self.prov_db, self.anchor_path, trusted_clock=self.clock)
        self.anchor_sha = info['anchor_sha256']
        self.v3_store = ProvenanceStoreV3(self.anchor_path, expected_anchor_sha256=self.anchor_sha, trusted_clock=self.clock)

        self.pin_path = self.prov_dir / 'TRUSTED_ANCHOR_PIN.json'
        pin_obj = {
            'schema_version': '1.0',
            'task_id': 'SYNTH-CUTOVER-R021-PIN',
            'repository_id': PROPOSAL_REPO_ID,
            'canonical_db_path': str(self.prov_db.resolve()),
            'canonical_anchor_path': str(self.anchor_path.resolve()),
            'accepted_database_uuid': info['provenance_db_uuid'],
            'accepted_anchor_sha256': self.anchor_sha,
            'trust_source': 'ISOLATED_TEST_FIXTURE',
        }
        pin_bytes = json.dumps(pin_obj, indent=2, sort_keys=True).encode('utf-8')
        self.pin_path.write_bytes(pin_bytes)
        self.pin_sha = _sha256_bytes(pin_bytes)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _init_ws_locks(self, ws: Path) -> None:
        (ws / 'state' / 'AB74_runtime_service').mkdir(parents=True, exist_ok=True)
        (ws / 'state' / 'AB84_loop_service').mkdir(parents=True, exist_ok=True)
        (ws / 'state' / 'AB7_slot_recycle.lock').write_bytes(b'0')
        (ws / 'state' / 'AB74_runtime_service' / 'watch.lock').write_bytes(b'0')

    def _write_halt(self, ws: Path, payload: bytes) -> Path:
        hp = ws / 'state' / 'AB84_loop_service' / 'halt.json'
        hp.write_bytes(payload)
        return hp

    def _prepare_session(self, name: str, task_id: str, issue_num: int) -> tuple[Path, dict]:
        obj = {
            'task_id': task_id,
            'operation': 'echo_ping',
            'synthetic': True,
            'live_authorized': False,
            'dispatch_authorized': False,
        }
        raw = json.dumps(obj, sort_keys=True, separators=(',', ':')).encode('utf-8')
        self.v3_store.register_proposal(
            task_id=task_id,
            repository_id=PROPOSAL_REPO_ID,
            issue_id=96000 + issue_num,
            issue_number=issue_num,
            payload_sha256=_sha256_bytes(raw),
            canonical_digest=canonical_digest(obj),
            expires_at='2027-01-31T23:59:59Z',
        )
        sdir = self.trusted_root / name
        res = prepare_proposal_bound_session(
            session_dir=sdir,
            proposal_task_id=task_id,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            workspace_dir=self.ws_dir,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            trusted_pin_path=self.pin_path,
            expected_pin_sha256=self.pin_sha,
            now_fn=lambda: self.fixed_now,
        )
        return sdir, res

    def test_01_valid_protective_halt_with_verified_locks_passes(self):
        halt_bytes = json.dumps(PROTECTIVE_LEGACY_FIXTURE_HALT_CONTRACT, separators=(',', ':')).encode('utf-8')
        hp = self._write_halt(self.ws_dir, halt_bytes)
        sdir, prep = self._prepare_session('sess_prot_halt', 'SYNTH-R021-001', 1)

        res = generate_cutover_evidence(
            session_dir=sdir,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            owner_cutover_approved=True,
            now_fn=lambda: '2026-12-26T12:25:05Z',
        )
        self.assertEqual(res['status'], 'CUTOVER_EVIDENCE_GENERATED')
        self.assertEqual(res['workspace_check']['halt_status'], 'PROTECTIVE_LEGACY_FIXTURE_HALT_VERIFIED')
        self.assertTrue(res['workspace_check']['dual_locks_verified_free'])
        self.assertEqual(res['cutover_evidence']['legacy_halt_disposition'], REQUIRED_LEGACY_HALT_DISPOSITION)
        # Protective halt.json remains untouched byte-for-byte
        self.assertEqual(hp.read_bytes(), halt_bytes)

        validated = validate_cutover_evidence_file(
            res['output_path'],
            session_dir=sdir,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            now_fn=lambda: '2026-12-26T12:25:10Z',
        )
        self.assertEqual(validated.session_id, prep['session_id'])

    def test_02_active_operational_halt_rejected(self):
        self._write_halt(
            self.ws_dir,
            json.dumps({'reason': 'HALT_RECONCILE_REQUIRED', 'session_id': 'live-abc'}).encode('utf-8'),
        )
        with self.assertRaisesRegex(Invalid, 'WORKSPACE_UNEXPECTED_OR_OPERATIONAL_HALT'):
            verify_pre_registration_cutover_prerequisites(
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                workspace_dir=self.ws_dir,
                candidate_dir=R05_1_DIR,
                owner_cutover_approved=True,
            )

    def test_03_unknown_or_altered_halt_rejected(self):
        # Altered reason
        self._write_halt(
            self.ws_dir,
            json.dumps({'fixture_marker': 'DISPOSABLE_SYNTHETIC_FIXTURE', 'reason': 'TAMPERED'}).encode('utf-8'),
        )
        with self.assertRaisesRegex(Invalid, 'WORKSPACE_UNEXPECTED_OR_OPERATIONAL_HALT'):
            verify_pre_registration_cutover_prerequisites(
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                workspace_dir=self.ws_dir,
                candidate_dir=R05_1_DIR,
                owner_cutover_approved=True,
            )

        # Extra unexpected key
        self._write_halt(
            self.ws_dir,
            json.dumps({
                'fixture_marker': 'DISPOSABLE_SYNTHETIC_FIXTURE',
                'reason': 'REVIEW_REQUIRED_NO_RETRY',
                'extra': True,
            }).encode('utf-8'),
        )
        with self.assertRaisesRegex(Invalid, 'WORKSPACE_UNEXPECTED_OR_OPERATIONAL_HALT'):
            verify_pre_registration_cutover_prerequisites(
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                workspace_dir=self.ws_dir,
                candidate_dir=R05_1_DIR,
                owner_cutover_approved=True,
            )

        # Malformed JSON
        self._write_halt(self.ws_dir, b'{not-json')
        with self.assertRaisesRegex(Invalid, 'WORKSPACE_HALT_INVALID_JSON'):
            verify_pre_registration_cutover_prerequisites(
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                workspace_dir=self.ws_dir,
                candidate_dir=R05_1_DIR,
                owner_cutover_approved=True,
            )

    def test_04_active_slot_or_staging_rejected(self):
        active_file = self.ws_dir / 'inbox' / 'AB7-SLOT.task.json'
        active_file.parent.mkdir(parents=True, exist_ok=True)
        active_file.write_text('{}', encoding='utf-8')
        try:
            with self.assertRaisesRegex(Invalid, 'WORKSPACE_ACTIVE_SLOT_FILE_PRESENT'):
                verify_pre_registration_cutover_prerequisites(
                    expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                    workspace_dir=self.ws_dir,
                    candidate_dir=R05_1_DIR,
                    owner_cutover_approved=True,
                )
        finally:
            active_file.unlink()

        staging = self.ws_dir / 'state' / 'AB84_loop_service' / 'staging'
        staging.mkdir()
        try:
            with self.assertRaisesRegex(Invalid, 'WORKSPACE_LEGACY_STAGING_PRESENT'):
                verify_pre_registration_cutover_prerequisites(
                    expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                    workspace_dir=self.ws_dir,
                    candidate_dir=R05_1_DIR,
                    owner_cutover_approved=True,
                )
        finally:
            staging.rmdir()

    def test_05_missing_or_busy_lock_rejected(self):
        # Busy lock held by another handle
        watch_lock = self.ws_dir / 'state' / 'AB74_runtime_service' / 'watch.lock'
        with watch_lock.open('r+b') as fh:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                with self.assertRaisesRegex(Invalid, 'LEGACY_LOCK_BUSY'):
                    verify_pre_registration_cutover_prerequisites(
                        expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                        workspace_dir=self.ws_dir,
                        candidate_dir=R05_1_DIR,
                        owner_cutover_approved=True,
                    )
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

        # Missing lock file
        watch_lock.unlink()
        with self.assertRaisesRegex(Invalid, 'LOCK_MISSING_OR_ALIAS'):
            verify_pre_registration_cutover_prerequisites(
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                workspace_dir=self.ws_dir,
                candidate_dir=R05_1_DIR,
                owner_cutover_approved=True,
            )

    def test_06_failed_preflight_prevents_registration_and_ps1_ast_ok(self):
        self._write_halt(self.ws_dir, json.dumps({'reason': 'UNKNOWN_HALT'}).encode('utf-8'))
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = cutover_main([
                '--pre-registration-check',
                '--expected-candidate-manifest-sha256', PINNED_R05_1_MANIFEST_SHA256,
                '--workspace-dir', str(self.ws_dir),
                '--candidate-dir', str(R05_1_DIR),
                '--confirm-owner-cutover-approved',
            ])
        self.assertEqual(rc, 2)
        self.assertIn('WORKSPACE_UNEXPECTED_OR_OPERATIONAL_HALT', err_buf.getvalue())

        # Verify updated R02.1 PowerShell script AST parses with zero errors
        ps1 = R02_1_DIR / 'run_r05_1_pilot_foreground.ps1'
        cmd = (
            f"$errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errors); "
            f"if ($errors.Count -gt 0) {{ $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}; "
            f"Write-Output 'PS1_R021_AST_OK'"
        )
        proc = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', cmd],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn('PS1_R021_AST_OK', proc.stdout)

    def test_07_existing_clean_path_and_real_fixture_read_only_prereq_pass(self):
        # Clean workspace without halt.json still succeeds
        sdir, _ = self._prepare_session('sess_clean_no_halt', 'SYNTH-R021-007', 7)
        res = generate_cutover_evidence(
            session_dir=sdir,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            owner_cutover_approved=True,
            now_fn=lambda: '2026-12-26T12:25:05Z',
        )
        self.assertEqual(res['workspace_check']['halt_status'], 'ABSENT')

        # Read-only pre-registration gate against the ACTUAL real fixture workspace passes
        # while preserving its protective halt.json byte-for-byte
        real_halt = REAL_FIXTURE_WS / 'state' / 'AB84_loop_service' / 'halt.json'
        before_sha = _sha256_bytes(real_halt.read_bytes())
        pre = verify_pre_registration_cutover_prerequisites(
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            workspace_dir=REAL_FIXTURE_WS,
            candidate_dir=R05_1_DIR,
            owner_cutover_approved=True,
        )
        after_sha = _sha256_bytes(real_halt.read_bytes())
        self.assertEqual(pre['status'], 'PRE_REGISTRATION_CUTOVER_PREREQUISITES_PASS')
        self.assertEqual(pre['workspace']['halt_status'], 'PROTECTIVE_LEGACY_FIXTURE_HALT_VERIFIED')
        self.assertEqual(before_sha, after_sha)

        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_EXTERNAL_NETWORK'):
            socket.create_connection(('api.github.com', 443), timeout=1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
