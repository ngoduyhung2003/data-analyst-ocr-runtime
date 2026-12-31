"""Targeted Isolated Offline Test Suite for AB84D-R05-1-CUTOVER-CLOSURE-R02.

Covers all 7 required targeted scenarios under pinned R05.1 offline_test_guard:
1. Valid cutover evidence generation & validation.
2. Missing or inconsistent evidence (missing approval, duplicate file, non-quiescent workspace).
3. Incorrect session binding.
4. Incorrect candidate binding (wrong hash / forbidden R04 hash).
5. Stale / future-dated cutover evidence per actual contract.
6. Failed prerequisite prevents launch (invalid cutover / non-READY_NO_DISPATCH + PS1 AST syntax check).
7. Failed completion prevents callback publication + completed 4-archive fixture succeeds end-to-end.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

CLOSURE_DIR = Path(__file__).resolve().parent
PREP_DIR = Path(r'D:\AI-SYSTEM\AB84D_R05_1_SESSION_PREP_R01')
R05_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')
for _p in (str(R05_1_DIR / 'offline_test_guard'), str(R05_1_DIR), str(PREP_DIR), str(CLOSURE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(R05_1_DIR)

from operational_authority import RuntimeCutoverEvidence
from plan_protocol import Invalid, canonical
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest
from provenance_store_v3 import ProvenanceStoreV3
from r04_live_permit_verifier import OPERATIONAL_REPO, OPERATIONAL_REPO_ID
from r05_provenance_launch_gate import FORBIDDEN_R04_CANDIDATE_SHA256
import unified_live_candidate as ulc

from prepare_proposal_bound_r05_session import (
    PINNED_R05_1_MANIFEST_SHA256,
    prepare_proposal_bound_session,
)
from generate_cutover_evidence import (
    REQUIRED_LEGACY_HALT_DISPOSITION,
    generate_cutover_evidence,
    validate_cutover_evidence_file,
)
from run_post_controller_completion import run_post_controller_completion


class _FixedClock:
    def __init__(self, ts: str):
        self._ts = ts

    def now_utc(self) -> str:
        return self._ts


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class TestCutoverClosureR02(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_cutover_r02_'))
        self.fixed_now = '2026-12-26T12:15:00Z'
        self.clock = _FixedClock(self.fixed_now)
        self.ws_dir = self.tmp / 'workspace'
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        self.trusted_root = self.tmp / 'trusted_sessions'
        self.trusted_root.mkdir(parents=True, exist_ok=True)
        self.prov_dir = self.tmp / 'provenance'
        self.prov_dir.mkdir(parents=True, exist_ok=True)
        self.prov_db = self.prov_dir / 'provenance.db'
        self.anchor_path = self.prov_dir / 'PROVENANCE_ANCHOR.json'
        info = ProvenanceStoreV3.initialize(self.prov_db, self.anchor_path, trusted_clock=self.clock)
        self.anchor_sha = info['anchor_sha256']
        self.prov_db_uuid = info['provenance_db_uuid']
        self.v3_store = ProvenanceStoreV3(self.anchor_path, expected_anchor_sha256=self.anchor_sha, trusted_clock=self.clock)

        self.pin_path = self.prov_dir / 'TRUSTED_ANCHOR_PIN.json'
        pin_obj = {
            'schema_version': '1.0',
            'task_id': 'SYNTH-CUTOVER-PIN-R02',
            'repository_id': PROPOSAL_REPO_ID,
            'canonical_db_path': str(self.prov_db.resolve()),
            'canonical_anchor_path': str(self.anchor_path.resolve()),
            'accepted_database_uuid': self.prov_db_uuid,
            'accepted_anchor_sha256': self.anchor_sha,
            'trust_source': 'ISOLATED_TEST_FIXTURE',
        }
        pin_bytes = json.dumps(pin_obj, indent=2, sort_keys=True).encode('utf-8')
        self.pin_path.write_bytes(pin_bytes)
        self.pin_sha = _sha256_bytes(pin_bytes)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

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
            issue_id=95000 + issue_num,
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

    def test_01_valid_cutover_evidence_generation_and_validation(self):
        sdir, prep = self._prepare_session('sess_cut_valid', 'SYNTH-CUT-001', 1)
        res = generate_cutover_evidence(
            session_dir=sdir,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            owner_cutover_approved=True,
            now_fn=lambda: '2026-12-26T12:15:05Z',
        )
        self.assertEqual(res['status'], 'CUTOVER_EVIDENCE_GENERATED')
        ce_dict = res['cutover_evidence']
        self.assertEqual(ce_dict['session_id'], prep['session_id'])
        self.assertEqual(ce_dict['candidate_sha256'], PINNED_R05_1_MANIFEST_SHA256)
        self.assertEqual(ce_dict['legacy_halt_disposition'], REQUIRED_LEGACY_HALT_DISPOSITION)
        expected_clg_sha = _sha256_bytes((R05_1_DIR / 'cutover_lock_gate.py').read_bytes())
        self.assertEqual(ce_dict['cutover_lock_gate_sha256'], expected_clg_sha)

        validated = validate_cutover_evidence_file(
            res['output_path'],
            session_dir=sdir,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            now_fn=lambda: '2026-12-26T12:15:10Z',
        )
        self.assertIsInstance(validated, RuntimeCutoverEvidence)
        self.assertEqual(validated.session_id, prep['session_id'])

    def test_02_missing_or_inconsistent_evidence_rejected(self):
        sdir, _ = self._prepare_session('sess_cut_inconsistent', 'SYNTH-CUT-002', 2)
        # Missing explicit Owner cutover approval
        with self.assertRaisesRegex(Invalid, 'OWNER_CUTOVER_APPROVAL_REQUIRED'):
            generate_cutover_evidence(
                session_dir=sdir,
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                candidate_dir=R05_1_DIR,
                trusted_authority_root=self.trusted_root,
                owner_cutover_approved=False,
                now_fn=lambda: '2026-12-26T12:15:05Z',
            )
        # Non-quiescent workspace (active slot file present)
        active_file = self.ws_dir / 'inbox' / 'AB7-SLOT.task.json'
        active_file.parent.mkdir(parents=True, exist_ok=True)
        active_file.write_text('{}', encoding='utf-8')
        try:
            with self.assertRaisesRegex(Invalid, 'WORKSPACE_ACTIVE_SLOT_FILE_PRESENT'):
                generate_cutover_evidence(
                    session_dir=sdir,
                    expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                    candidate_dir=R05_1_DIR,
                    trusted_authority_root=self.trusted_root,
                    owner_cutover_approved=True,
                    now_fn=lambda: '2026-12-26T12:15:05Z',
                )
        finally:
            active_file.unlink()

        # Duplicate cutover_evidence.json rejected (exclusive write)
        generate_cutover_evidence(
            session_dir=sdir,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            owner_cutover_approved=True,
            now_fn=lambda: '2026-12-26T12:15:05Z',
        )
        with self.assertRaisesRegex(Invalid, 'CUTOVER_EVIDENCE_ALREADY_EXISTS'):
            generate_cutover_evidence(
                session_dir=sdir,
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                candidate_dir=R05_1_DIR,
                trusted_authority_root=self.trusted_root,
                owner_cutover_approved=True,
                now_fn=lambda: '2026-12-26T12:15:06Z',
            )

    def test_03_incorrect_session_binding_rejected(self):
        sdir, _ = self._prepare_session('sess_cut_bad_sess', 'SYNTH-CUT-003', 3)
        res = generate_cutover_evidence(
            session_dir=sdir,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            owner_cutover_approved=True,
            now_fn=lambda: '2026-12-26T12:15:05Z',
        )
        cp = Path(res['output_path'])
        tampered = json.loads(cp.read_text(encoding='utf-8'))
        tampered['session_id'] = str(uuid.uuid4())
        cp.write_text(json.dumps(tampered, indent=2), encoding='utf-8')
        with self.assertRaisesRegex(Invalid, 'CUTOVER_EVIDENCE_SESSION_MISMATCH'):
            validate_cutover_evidence_file(
                cp,
                session_dir=sdir,
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                candidate_dir=R05_1_DIR,
                trusted_authority_root=self.trusted_root,
                now_fn=lambda: '2026-12-26T12:15:10Z',
            )

    def test_04_incorrect_candidate_binding_rejected(self):
        sdir, _ = self._prepare_session('sess_cut_bad_cand', 'SYNTH-CUT-004', 4)
        with self.assertRaisesRegex(Invalid, 'R04_CANDIDATE_HASH_FORBIDDEN_FOR_R05'):
            generate_cutover_evidence(
                session_dir=sdir,
                expected_candidate_manifest_sha256=FORBIDDEN_R04_CANDIDATE_SHA256,
                candidate_dir=R05_1_DIR,
                trusted_authority_root=self.trusted_root,
                owner_cutover_approved=True,
                now_fn=lambda: '2026-12-26T12:15:05Z',
            )
        res = generate_cutover_evidence(
            session_dir=sdir,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            owner_cutover_approved=True,
            now_fn=lambda: '2026-12-26T12:15:05Z',
        )
        cp = Path(res['output_path'])
        tampered = json.loads(cp.read_text(encoding='utf-8'))
        tampered['candidate_sha256'] = 'a' * 64
        cp.write_text(json.dumps(tampered, indent=2), encoding='utf-8')
        with self.assertRaisesRegex(Invalid, 'CUTOVER_EVIDENCE_CANDIDATE_MISMATCH'):
            validate_cutover_evidence_file(
                cp,
                session_dir=sdir,
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                candidate_dir=R05_1_DIR,
                trusted_authority_root=self.trusted_root,
                now_fn=lambda: '2026-12-26T12:15:10Z',
            )

    def test_05_stale_or_future_evidence_rejected(self):
        sdir, _ = self._prepare_session('sess_cut_stale', 'SYNTH-CUT-005', 5)
        res = generate_cutover_evidence(
            session_dir=sdir,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            owner_cutover_approved=True,
            now_fn=lambda: '2026-12-26T12:15:05Z',
        )
        cp = Path(res['output_path'])
        # Plan expired (10m TTL -> expires at 12:25:00Z)
        with self.assertRaisesRegex(Invalid, 'CUTOVER_EVIDENCE_PLAN_EXPIRED'):
            validate_cutover_evidence_file(
                cp,
                session_dir=sdir,
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                candidate_dir=R05_1_DIR,
                trusted_authority_root=self.trusted_root,
                now_fn=lambda: '2026-12-26T12:25:00Z',
            )
        # Future-dated verified_at relative to now
        with self.assertRaisesRegex(Invalid, 'CUTOVER_EVIDENCE_FUTURE_CLOCK'):
            validate_cutover_evidence_file(
                cp,
                session_dir=sdir,
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                candidate_dir=R05_1_DIR,
                trusted_authority_root=self.trusted_root,
                now_fn=lambda: '2026-12-26T12:15:01Z',
            )

    def test_06_failed_prerequisite_and_ps1_ast_syntax_check(self):
        sdir, _ = self._prepare_session('sess_cut_prereq', 'SYNTH-CUT-006', 6)
        # Mutate authority.db to HALT -> cutover generator must fail closed
        c = sqlite3.connect(str(sdir / 'authority.db'))
        try:
            rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
            rec['status'] = 'HALT_RECONCILE_REQUIRED'
            c.execute('UPDATE meta SET record=? WHERE id=1;', (canonical(rec),))
            c.commit()
        finally:
            c.close()
        with self.assertRaisesRegex(Invalid, 'CUTOVER_SESSION_NOT_READY_NO_DISPATCH'):
            generate_cutover_evidence(
                session_dir=sdir,
                expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
                candidate_dir=R05_1_DIR,
                trusted_authority_root=self.trusted_root,
                owner_cutover_approved=True,
                now_fn=lambda: '2026-12-26T12:15:05Z',
            )

        # Verify PowerShell foreground script parses cleanly with zero syntax errors
        ps1 = CLOSURE_DIR / 'run_r05_1_pilot_foreground.ps1'
        cmd = (
            f"$errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errors); "
            f"if ($errors.Count -gt 0) {{ $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}; "
            f"Write-Output 'PS1_AST_OK'"
        )
        proc = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', cmd],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn('PS1_AST_OK', proc.stdout)

    def test_07_failed_completion_blocks_publication_and_complete_fixture_succeeds(self):
        sdir, prep = self._prepare_session('sess_post_ctrl', 'SYNTH-POST-007', 7)
        outbox = self.tmp / 'local_outbox'
        cb_db = self.tmp / 'callback.db'

        # 7a. Non-COMPLETE authority.db MUST fail closed with zero outbox files created
        with self.assertRaisesRegex(Invalid, 'AUTHORITY_NOT_COMPLETE'):
            run_post_controller_completion(
                session_dir=sdir,
                proposal_task_id='SYNTH-POST-007',
                callback_db_path=cb_db,
                outbox_dir=outbox,
                trusted_pin_path=self.pin_path,
                expected_pin_sha256=self.pin_sha,
                allow_onedrive_outbox=False,
                trusted_clock=self.clock,
            )
        self.assertFalse(outbox.exists())

        # 7b. Populate completed 4-archive fixture + V3 admission/handoff -> full reconciliation & publication PASS
        meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))
        manifest = meta['manifest']
        permit_id = 'PRM-POSTTEST000007'

        # Persist admission + handoff + executing in isolated V3 store
        pc = sqlite3.connect(str(self.prov_db))
        try:
            prow = pc.execute('SELECT id, payload_sha256, canonical_digest FROM proposals WHERE task_id=?;', ('SYNTH-POST-007',)).fetchone()
        finally:
            pc.close()
        adm = self.v3_store.record_admission(
            proposal_id=int(prow[0]),
            task_id='SYNTH-POST-007',
            permit_id=permit_id,
            authorization_origin='R04_FOREGROUND_OWNER_LIVE_PERMIT',
            payload_sha256=prow[1],
            canonical_digest=prow[2],
        )
        self.v3_store.reserve_handoff(
            admission_id=int(adm['admission_id']),
            task_id='SYNTH-POST-007',
            session_id=manifest['session_id'],
            permit_id=permit_id,
            execution_mode='R04_LIVE_BOUNDED',
            plan_sha256=manifest['plan_sha256'],
            candidate_sha256=manifest['candidate_sha256'],
            authority_db_uuid=manifest['authority_db_uuid'],
        )
        self.v3_store.mark_executing('SYNTH-POST-007', manifest['session_id'])

        # Write 4 distinct archive files on disk under ws_dir/state/AB7_slot_archive
        arch_dir = self.ws_dir / 'state' / 'AB7_slot_archive'
        arch_dir.mkdir(parents=True, exist_ok=True)
        a_issue = b'{"step":"A","issue":201,"synthetic":true}\n'
        a_life = b'{"step":"A","lifecycle":"RELEASED","issue":201}\n'
        b_issue = b'{"step":"B","issue":202,"synthetic":true}\n'
        b_life = b'{"step":"B","lifecycle":"RELEASED","issue":202}\n'
        (arch_dir / 'issue-201.json').write_bytes(a_issue)
        (arch_dir / 'lifecycle-201.json').write_bytes(a_life)
        (arch_dir / 'issue-202.json').write_bytes(b_issue)
        (arch_dir / 'lifecycle-202.json').write_bytes(b_life)

        c = sqlite3.connect(str(sdir / 'authority.db'))
        try:
            rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
            rec['status'] = 'COMPLETE'
            rec['permit'] = {
                'mode': 'LIVE_BOUNDED',
                'permit_id': permit_id,
                'plan_sha256': manifest['plan_sha256'],
                'candidate_sha256': manifest['candidate_sha256'],
                'repository': OPERATIONAL_REPO,
                'repository_id': OPERATIONAL_REPO_ID,
                'authority_db_uuid': manifest['authority_db_uuid'],
                'session_id': manifest['session_id'],
                'controller_role_id': manifest['controller_role_id'],
                'watcher_role_id': manifest['watcher_role_id'],
                'issued_at': self.fixed_now,
                'confirmed_at': self.fixed_now,
                'expires_at': meta['plan']['expires_at'],
                'ceilings': dict(ulc.PROPOSED_CEILINGS),
                'consent_proof_sha256': _sha256_bytes(b'fixture-consent'),
                'live_authorized': True,
            }
            rec['steps'] = [
                {
                    'step': 'A', 'phase': 'RELEASED', 'issue': 201,
                    'task_id': meta['plan']['steps'][0]['task_id'],
                    'nonce': meta['plan']['steps'][0]['nonce'],
                    'dispatch_confirmed_at': '2026-12-26T12:15:30Z',
                    'archive_sha256': _sha256_bytes(a_issue),
                    'lifecycle_archive_sha256': _sha256_bytes(a_life),
                },
                {
                    'step': 'B', 'phase': 'RELEASED', 'issue': 202,
                    'task_id': meta['plan']['steps'][1]['task_id'],
                    'nonce': meta['plan']['steps'][1]['nonce'],
                    'dispatch_confirmed_at': '2026-12-26T12:16:30Z',
                    'archive_sha256': _sha256_bytes(b_issue),
                    'lifecycle_archive_sha256': _sha256_bytes(b_life),
                },
            ]
            rec['history'] = [
                {'step': 'A', 'to': 'RELEASED'},
                {'step': 'B', 'to': 'RELEASED'},
            ]
            c.execute('UPDATE meta SET record=? WHERE id=1;', (canonical(rec),))
            c.commit()
        finally:
            c.close()

        pub_res = run_post_controller_completion(
            session_dir=sdir,
            proposal_task_id='SYNTH-POST-007',
            callback_db_path=cb_db,
            outbox_dir=outbox,
            trusted_pin_path=self.pin_path,
            expected_pin_sha256=self.pin_sha,
            allow_onedrive_outbox=False,
            trusted_clock=self.clock,
        )
        self.assertEqual(pub_res['status'], 'POST_CONTROLLER_COMPLETE_VERIFIED')
        self.assertEqual(pub_res['reconciliation']['state'], 'COMPLETE')
        self.assertTrue(pub_res['publication']['sidecar_ends_with_lf'])
        self.assertTrue(Path(pub_res['publication']['envelope_path']).is_file())
        self.assertTrue(Path(pub_res['publication']['sha256_path']).is_file())

        # Offline guard sanity check
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_EXTERNAL_NETWORK'):
            socket.create_connection(('api.github.com', 443), timeout=1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
