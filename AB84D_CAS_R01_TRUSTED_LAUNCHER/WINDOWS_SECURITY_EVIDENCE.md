# WINDOWS_SECURITY_EVIDENCE — AB84D-CAS-R01-TRUSTED-LAUNCHER

**CHECKPOINT:** D3.6c3b / M8 PARTIAL  
**MODE:** Isolated Development / Mock Only (Zero account creation, zero elevation, zero system ACL changes outside isolated workspace)

---

## 1. Verified Windows Host Process Security Context (`PASS_WINDOWS_SCOPED`)

Observed directly via Win32 `OpenProcessToken` + `GetTokenInformation` (`TokenUser`, `TokenElevation`, `TokenIntegrityLevel`) and cross-checked with `whoami /user /groups /priv`:

- **User Account:** `LAPTOP-TC7CENAI\Asus-FPT`
- **User SID:** `S-1-5-21-4289134530-110986745-2926543397-1001`
- **Integrity Level:** `MEDIUM` (`Mandatory Label\Medium Mandatory Level`, `S-1-16-8192`)
- **Elevated Token (`TokenElevation`):** `false` (`BUILTIN\Administrators` present only with `Group used for deny only`)
- **Enforcement Verified (`test_tl10`):**
  - Mismatched `expected_user_sid` → rejected (`USER_SID_MISMATCH`)
  - Elevated token (`is_elevated=True`) when `require_non_elevated=True` → rejected (`UNEXPECTED_ELEVATED_PROCESS_DENIED`)
  - Low integrity token (`LOW`) when `min_integrity_level="MEDIUM"` → rejected (`INTEGRITY_LEVEL_TOO_LOW`)

---

## 2. Real Windows NTFS ACL & Ownership Verification (`PASS_WINDOWS_SCOPED`)

- **Owner SID Check:** Win32 `GetNamedSecurityInfoW(OWNER_SECURITY_INFORMATION)` verifies workspace and journal owner SID equals current process SID (`S-1-5-21-4289134530-110986745-2926543397-1001`).
- **Reparse-Point Guard:** Win32 `GetFileAttributesW` (`FILE_ATTRIBUTE_REPARSE_POINT = 0x0400`) + `Path.is_symlink()` blocks symlinks and NTFS junctions on workspace, source, journal, and anchor paths.
- **Broad-Write DACL Guard:** `icacls` inspection rejects `Everyone`, `BUILTIN\Users`, or `NT AUTHORITY\Authenticated Users` write/modify/full ACEs on hardened workspace and journal paths.
- **Real NTFS Access-Denied Tests (`test_tl11`, disposable probe file inside isolated temp dir):**
  1. `icacls <probe> /inheritance:r /grant:r LAPTOP-TC7CENAI\Asus-FPT:(R)` → actual Python `open(probe, "ab")` failed with **`PermissionError` (`WinError 5: Access is denied`)** (`readonly_ace_blocked_write = true`).
  2. `icacls <probe> /deny LAPTOP-TC7CENAI\Asus-FPT:(R,W)` → actual Python `probe.read_bytes()` failed with **`PermissionError` (`WinError 5: Access is denied`)** (`deny_ace_blocked_read = true`).
  3. Disposable probe restored and removed cleanly after test; zero system ACLs outside temp dir touched.

---

## 3. Cross-Account Windows OS Identity Isolation (`BLOCKED_OS_IDENTITY_ISOLATION`)

- **Finding:** Although local accounts (`Administrator`, `Asus-FPT`, `CodexSandboxOffline`, `CodexSandboxOnline`, `DefaultAccount`, `Guest`, `WDAGUtilityAccount`) exist on `\\LAPTOP-TC7CENAI`, **no independent second non-admin Windows user credential/session is provisioned** for cross-account execution tests, and creating Windows accounts or elevating privileges is explicitly forbidden.
- **Honest Classification:** **`BLOCKED_OS_IDENTITY_ISOLATION`**.
- **Security Implication:** Same-user hostile processes running as `LAPTOP-TC7CENAI\Asus-FPT` can modify DACLs on files owned by `Asus-FPT` and can replace or roll back local SQLite files unless protected by a separate Windows service/user identity and an independently stored monotonic state anchor. This limitation is explicitly preserved and NOT disguised as a PASS.

---

## 4. Queue-to-Registry Credential & Environment Isolation (`PASS_ISOLATED`)

- `build_isolated_registry_env()` builds a minimal allowlist (`SYSTEMROOT`, `WINDIR`, `COMSPEC`, `TEMP`, `TMP`, `PATHEXT`, `PATH=System32;Windows`, `PYTHONDONTWRITEBYTECODE=1`) stripping `GITHUB_TOKEN`, `GH_TOKEN`, `AB84D_QUEUE_PAT`, `AB84D_QUEUE_REPO`, and any `QUEUE`/`GITHUB`/`TOKEN`/`SECRET`/`PAT`/`PERMIT`/`AUTH` variables.
- Verified in `test_tl09`: contaminated parent environment (`GITHUB_TOKEN=QUEUE_FIXTURE`, `AB84D_QUEUE_PAT`, `GH_TOKEN`) does not leak into `trusted_worker.py`; direct child injection fails closed (`QUEUE_CREDENTIAL_LEAK_DETECTED`).
