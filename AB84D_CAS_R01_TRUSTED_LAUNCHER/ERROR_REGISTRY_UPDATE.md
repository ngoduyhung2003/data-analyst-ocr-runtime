# ERROR_REGISTRY_UPDATE — AB84D-CAS-R01-TRUSTED-LAUNCHER

**TASK_ID:** `AB84D-CAS-R01-TRUSTED-LAUNCHER`  
**CHECKPOINT:** D3.6c3b / M8 PARTIAL  
**STATUS:** Proposed registry updates (non-mutating; historical Error Registry files preserved untouched)

---

## 1. New Findings Observed on Windows Host

### ERR-CAS-TL-01 — Cross-Account Windows OS Identity Isolation Blocked
- **Severity:** High (Security Boundary)
- **Classification:** `BLOCKED_OS_IDENTITY_ISOLATION`
- **Detail:** Real NTFS DACL enforcement (`WinError 5`) was verified under `LAPTOP-TC7CENAI\Asus-FPT` (Medium IL), but no independent second non-admin Windows user credential/session is provisioned to verify cross-account denial against journal, permit, and source paths.
- **Disposition:** Open blocker before any future live credential provisioning; requires Owner-provisioned dedicated Windows identity separation.

### ERR-CAS-TL-02 — Local Journal Rollback Protection Requires Independent Trusted Anchor
- **Severity:** Medium (Durability / Replay Boundary)
- **Classification:** Architectural Limitation (`ROLLBACK_UNPROTECTED_NO_INDEPENDENT_ANCHOR` when anchor absent)
- **Detail:** `durable_permit_journal.py` deterministically detects SQLite rollback (`JOURNAL_ROLLBACK_DETECTED`) when an independent monotonic state anchor exists (`TL08`), but a local anchor owned by the same Windows user does not constitute an independent hardware/cross-user anti-rollback root of trust.
- **Disposition:** Documented honestly; fail-closed anchor verification enabled whenever an independent anchor is supplied.

### ERR-CAS-TL-03 — Baseline `test_process.py` Linux-Only Environment & Unclosed SQLite Handle on Windows
- **Severity:** Low (Baseline Test Portability)
- **Classification:** Confirmed Windows Portability Gap in Unmodified Baseline `test_process.py`
- **Detail:** Executing unmodified baseline `test_process.py` from `AB84D_CAS_R01_PROCESS_AUDIT_EVIDENCE.zip` on Windows Python 3.15 fails because:
  1. `test_process.py` line 8 launches subprocesses with `env={'PATH': os.defpath}` omitting `SYSTEMROOT`, which breaks Windows Python CRT initialization (`returncode=1`).
  2. `test_process.py` line 5 uses `with sqlite3.connect(self.db) as c:` without calling `c.close()`, causing `PermissionError: [WinError 32]` during `TemporaryDirectory.cleanup()` on Windows.
- **Disposition:** Baseline `test_process.py` and `process_gate.py` preserved byte-for-byte untouched; original `64/64` Linux evidence preserved in `process_regression.log` and `process_tests.log`. New `trusted_launcher.py` / `windows_security_gate.py` explicitly preserves `SYSTEMROOT`/`WINDIR` in minimal Windows env and closes every SQLite connection in `finally:` blocks.
