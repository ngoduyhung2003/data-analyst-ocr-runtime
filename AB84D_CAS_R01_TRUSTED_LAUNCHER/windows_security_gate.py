"""Windows Process Identity, Security Context & NTFS ACL Gate for AB84D-CAS-R01-TRUSTED-LAUNCHER.

Isolated development / mock-only security gate.
- Uses real Windows Win32 APIs (advapi32/kernel32 via ctypes) and icacls read-only inspection.
- Never creates Windows accounts, elevates privileges, or modifies system ACLs outside
  explicitly approved disposable test paths inside the isolated workspace.
- Honestly reports BLOCKED_OS_IDENTITY_ISOLATION when no independent second OS user
  identity is available for cross-account ACL verification.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Win32 constants
TOKEN_QUERY = 0x0008
TOKEN_USER = 1
TOKEN_ELEVATION = 20
TOKEN_INTEGRITY_LEVEL = 25
SE_FILE_OBJECT = 1
OWNER_SECURITY_INFORMATION = 0x00000001
FILE_ATTRIBUTE_REPARSE_POINT = 0x0400

INTEGRITY_RID_MAP = {
    0x0000: "UNTRUSTED",
    0x1000: "LOW",
    0x2000: "MEDIUM",
    0x2100: "MEDIUM_PLUS",
    0x3000: "HIGH",
    0x4000: "SYSTEM",
}
INTEGRITY_ORDER = {
    "UNTRUSTED": 0,
    "LOW": 1,
    "MEDIUM": 2,
    "MEDIUM_PLUS": 3,
    "HIGH": 4,
    "SYSTEM": 5,
}

# Environment keys & substrings that MUST NEVER leak from Queue into Registry subprocesses
FORBIDDEN_QUEUE_ENV_EXACT = frozenset({
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "GITHUB_PAT",
    "AB84D_PAT",
    "AB84D_QUEUE_TOKEN",
    "AB84D_QUEUE_PAT",
    "AB84D_QUEUE_SECRET",
    "AB84D_QUEUE_REPO",
    "AGENTAPI_TOKEN",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
})
FORBIDDEN_QUEUE_ENV_SUBSTRINGS = (
    "QUEUE",
    "GITHUB",
    "TOKEN",
    "SECRET",
    "PERMIT",
    "AUTH",
    "CREDENTIAL",
    "PASSWORD",
    "API_KEY",
)
FORBIDDEN_QUEUE_ENV_TOKENS = frozenset({"PAT"})
FORBIDDEN_QUEUE_VALUES = (
    "QUEUE_FIXTURE",
    "ai-agent-bridge-queue",
    "github_pat_",
    "ghp_",
)
ALLOWED_MINIMAL_ENV_KEYS = frozenset({
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
})


class SecurityContextError(RuntimeError):
    """Fail-closed Windows process security context violation."""


class AclSecurityError(RuntimeError):
    """Fail-closed Windows NTFS ACL, ownership, or reparse-point violation."""


class QueueCredentialLeakError(RuntimeError):
    """Fail-closed Queue credential inheritance / environment contamination error."""


@dataclass(frozen=True)
class WindowsProcessContext:
    pid: int
    ppid: int
    executable: str
    user_account: str
    user_sid: str
    integrity_level: str
    integrity_sid: str
    is_elevated: bool
    platform: str


def _win32_sid_to_str(sid_ptr: Any) -> str:
    advapi32 = ctypes.windll.advapi32
    kernel32 = ctypes.windll.kernel32
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wt.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    out = wt.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(out)):
        raise SecurityContextError("WIN32_CONVERT_SID_FAILED")
    try:
        return str(out.value)
    finally:
        kernel32.LocalFree(out)


def _win32_lookup_account_sid(sid_ptr: Any) -> str:
    advapi32 = ctypes.windll.advapi32
    advapi32.LookupAccountSidW.argtypes = [
        wt.LPCWSTR,
        ctypes.c_void_p,
        wt.LPWSTR,
        ctypes.POINTER(wt.DWORD),
        wt.LPWSTR,
        ctypes.POINTER(wt.DWORD),
        ctypes.POINTER(wt.DWORD),
    ]
    advapi32.LookupAccountSidW.restype = wt.BOOL
    name_len = wt.DWORD(256)
    dom_len = wt.DWORD(256)
    sid_use = wt.DWORD(0)
    name_buf = ctypes.create_unicode_buffer(name_len.value)
    dom_buf = ctypes.create_unicode_buffer(dom_len.value)
    if not advapi32.LookupAccountSidW(
        None, sid_ptr, name_buf, ctypes.byref(name_len), dom_buf, ctypes.byref(dom_len), ctypes.byref(sid_use)
    ):
        raise SecurityContextError("WIN32_LOOKUP_ACCOUNT_SID_FAILED")
    dom = dom_buf.value
    name = name_buf.value
    return f"{dom}\\{name}" if dom else name


def inspect_windows_process_context() -> WindowsProcessContext:
    """Query actual Windows process token identity, SID, elevation, and integrity level."""
    if os.name != "nt":
        raise SecurityContextError("WINDOWS_OS_REQUIRED")

    kernel32 = ctypes.windll.kernel32
    advapi32 = ctypes.windll.advapi32
    kernel32.GetCurrentProcess.restype = wt.HANDLE
    advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    advapi32.OpenProcessToken.restype = wt.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    token = wt.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        raise SecurityContextError("WIN32_OPEN_PROCESS_TOKEN_FAILED")

    try:
        # 1. TokenUser -> SID + Domain\User
        needed = wt.DWORD(0)
        advapi32.GetTokenInformation(token, TOKEN_USER, None, 0, ctypes.byref(needed))
        buf_user = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, TOKEN_USER, buf_user, needed.value, ctypes.byref(needed)):
            raise SecurityContextError("WIN32_GET_TOKEN_USER_FAILED")
        sid_ptr = ctypes.c_void_p.from_buffer(buf_user).value
        user_sid = _win32_sid_to_str(sid_ptr)
        user_account = _win32_lookup_account_sid(sid_ptr)

        # 2. TokenElevation -> bool
        elev = wt.DWORD(0)
        ret_len = wt.DWORD(0)
        if not advapi32.GetTokenInformation(
            token, TOKEN_ELEVATION, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret_len)
        ):
            raise SecurityContextError("WIN32_GET_TOKEN_ELEVATION_FAILED")
        is_elevated = bool(elev.value)

        # 3. TokenIntegrityLevel -> SID + RID mapping
        il_needed = wt.DWORD(0)
        advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(il_needed))
        buf_il = ctypes.create_string_buffer(il_needed.value)
        if not advapi32.GetTokenInformation(
            token, TOKEN_INTEGRITY_LEVEL, buf_il, il_needed.value, ctypes.byref(il_needed)
        ):
            raise SecurityContextError("WIN32_GET_INTEGRITY_LEVEL_FAILED")
        il_sid_ptr = ctypes.c_void_p.from_buffer(buf_il).value
        il_sid = _win32_sid_to_str(il_sid_ptr)
        try:
            rid = int(il_sid.rsplit("-", 1)[-1])
        except ValueError:
            rid = -1
        il_name = INTEGRITY_RID_MAP.get(rid, f"UNKNOWN_RID_{rid}")

        return WindowsProcessContext(
            pid=os.getpid(),
            ppid=os.getppid(),
            executable=str(Path(sys.executable).resolve()),
            user_account=user_account,
            user_sid=user_sid,
            integrity_level=il_name,
            integrity_sid=il_sid,
            is_elevated=is_elevated,
            platform=sys.platform,
        )
    finally:
        kernel32.CloseHandle(token)


def validate_windows_process_context(
    ctx: WindowsProcessContext,
    *,
    expected_user_sid: str | None = None,
    expected_user_account: str | None = None,
    require_non_elevated: bool = True,
    min_integrity_level: str = "MEDIUM",
) -> None:
    """Enforce fail-closed Windows process security context requirements."""
    if ctx.platform != "win32":
        raise SecurityContextError("PLATFORM_NOT_WIN32")
    if not re.fullmatch(r"S-1-5-21-\d+-\d+-\d+-\d+", ctx.user_sid):
        raise SecurityContextError(f"UNTRUSTED_USER_SID_FORMAT:{ctx.user_sid}")
    if expected_user_sid is not None and ctx.user_sid != expected_user_sid:
        raise SecurityContextError(f"USER_SID_MISMATCH:expected={expected_user_sid},actual={ctx.user_sid}")
    if expected_user_account is not None and ctx.user_account.lower() != expected_user_account.lower():
        raise SecurityContextError(
            f"USER_ACCOUNT_MISMATCH:expected={expected_user_account},actual={ctx.user_account}"
        )
    if require_non_elevated and ctx.is_elevated:
        raise SecurityContextError("UNEXPECTED_ELEVATED_PROCESS_DENIED")
    actual_rank = INTEGRITY_ORDER.get(ctx.integrity_level, -1)
    min_rank = INTEGRITY_ORDER.get(min_integrity_level, 99)
    if actual_rank < min_rank:
        raise SecurityContextError(
            f"INTEGRITY_LEVEL_TOO_LOW:actual={ctx.integrity_level},min={min_integrity_level}"
        )


def assert_not_reparse_point(path: Path) -> None:
    """Reject NTFS symlinks, junctions, and reparse points fail-closed."""
    p = Path(path)
    if p.is_symlink():
        raise AclSecurityError(f"SYMLINK_DENIED:{p}")
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        kernel32.GetFileAttributesW.argtypes = [wt.LPCWSTR]
        kernel32.GetFileAttributesW.restype = wt.DWORD
        attrs = kernel32.GetFileAttributesW(str(p))
        if attrs == 0xFFFFFFFF:
            raise AclSecurityError(f"PATH_ATTRIBUTES_UNREADABLE:{p}")
        if attrs & FILE_ATTRIBUTE_REPARSE_POINT:
            raise AclSecurityError(f"NTFS_REPARSE_POINT_DENIED:{p}")


def get_windows_file_owner_sid(path: Path) -> tuple[str, str]:
    """Return (owner_sid, owner_account) for a Windows NTFS file/directory via Win32 API."""
    if os.name != "nt":
        raise AclSecurityError("WINDOWS_OS_REQUIRED")
    advapi32 = ctypes.windll.advapi32
    kernel32 = ctypes.windll.kernel32
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wt.LPCWSTR,
        ctypes.c_int,
        wt.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = wt.DWORD
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    owner_sid_ptr = ctypes.c_void_p()
    sec_desc = ctypes.c_void_p()
    rc = advapi32.GetNamedSecurityInfoW(
        str(path),
        SE_FILE_OBJECT,
        OWNER_SECURITY_INFORMATION,
        ctypes.byref(owner_sid_ptr),
        None,
        None,
        None,
        ctypes.byref(sec_desc),
    )
    if rc != 0 or not owner_sid_ptr.value:
        raise AclSecurityError(f"WIN32_GET_OWNER_SID_FAILED:rc={rc}")
    try:
        sid_str = _win32_sid_to_str(owner_sid_ptr.value)
        acct = _win32_lookup_account_sid(owner_sid_ptr.value)
        return sid_str, acct
    finally:
        if sec_desc.value:
            kernel32.LocalFree(sec_desc)


def inspect_windows_path_acl(
    path: Path,
    *,
    expected_owner_sid: str | None = None,
    forbid_broad_write: bool = True,
) -> dict[str, Any]:
    """Inspect real NTFS owner SID and icacls DACL entries for a file or directory."""
    p = Path(path)
    if not p.exists():
        raise AclSecurityError(f"ACL_TARGET_MISSING:{p}")
    assert_not_reparse_point(p)
    resolved = p.resolve(strict=True)
    assert_not_reparse_point(resolved)

    owner_sid, owner_account = get_windows_file_owner_sid(resolved)
    proc = subprocess.run(
        ["icacls", str(resolved)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if proc.returncode != 0:
        raise AclSecurityError(f"ICACLS_READ_FAILED:rc={proc.returncode}")

    aces: list[str] = []
    target_str = str(resolved)
    for line in proc.stdout.splitlines():
        s = line.strip()
        if not s or s.lower().startswith("successfully processed"):
            continue
        if s.lower().startswith(target_str.lower()):
            rest = s[len(target_str):].strip()
            if rest:
                aces.append(rest)
        else:
            aces.append(s)

    broad_write_findings: list[str] = []
    broad_principals = ("everyone:", "builtin\\users:", "nt authority\\authenticated users:")
    write_tokens = ("(f)", "(m)", "(w)", "(wd)", "(ad)", "(dc)", "w,", ",w", "(oi)(ci)(f)", "(oi)(ci)(m)", "(oi)(ci)(w)")
    for ace in aces:
        al = ace.lower()
        if any(al.startswith(bp) for bp in broad_principals):
            if "(deny)" not in al and any(wtok in al for wtok in write_tokens):
                broad_write_findings.append(ace)

    if expected_owner_sid is not None and owner_sid != expected_owner_sid:
        raise AclSecurityError(
            f"ACL_OWNER_SID_MISMATCH:path={resolved},expected={expected_owner_sid},actual={owner_sid}"
        )
    if forbid_broad_write and broad_write_findings:
        raise AclSecurityError(
            f"ACL_BROAD_WRITE_FORBIDDEN:path={resolved},aces={broad_write_findings}"
        )

    return {
        "path": str(resolved),
        "owner_sid": owner_sid,
        "owner_account": owner_account,
        "aces": aces,
        "broad_write_findings": broad_write_findings,
        "reparse_point": False,
    }


def harden_workspace_path_acl(path: Path, owner_account: str) -> dict[str, Any]:
    """Restrict a workspace-local path's DACL to current owner + SYSTEM + Administrators only.

    ONLY permitted on paths explicitly inside the isolated development workspace.
    """
    p = Path(path).resolve(strict=True)
    assert_not_reparse_point(p)
    proc = subprocess.run(
        [
            "icacls",
            str(p),
            "/inheritance:r",
            "/grant:r",
            f"{owner_account}:(F)",
            "NT AUTHORITY\\SYSTEM:(F)",
            "BUILTIN\\Administrators:(F)",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if proc.returncode != 0:
        raise AclSecurityError(f"ICACLS_HARDEN_FAILED:rc={proc.returncode}")
    return inspect_windows_path_acl(p, forbid_broad_write=True)


def assert_no_queue_credentials_inherited(env: dict[str, str]) -> None:
    """Fail closed if any Queue or GitHub credential/secret variable is present in env."""
    leaked_keys: list[str] = []
    for k, v in env.items():
        ku = k.upper()
        if ku in FORBIDDEN_QUEUE_ENV_EXACT:
            leaked_keys.append(k)
            continue
        tokens = set(re.split(r"[^A-Z0-9]+", ku))
        if (tokens & FORBIDDEN_QUEUE_ENV_TOKENS) or any(sub in ku for sub in FORBIDDEN_QUEUE_ENV_SUBSTRINGS):
            leaked_keys.append(k)
            continue
        if isinstance(v, str) and any(fv in v for fv in FORBIDDEN_QUEUE_VALUES):
            leaked_keys.append(k)
    if leaked_keys:
        raise QueueCredentialLeakError(f"QUEUE_CREDENTIAL_LEAK_DETECTED:{sorted(set(leaked_keys))}")


def build_isolated_registry_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Construct a strict minimal allowlist environment for Registry subprocesses.

    Strips all Queue, GitHub, PAT, Token, and AgentAPI environment variables.
    """
    src = os.environ if base_env is None else base_env
    clean: dict[str, str] = {}
    for k, v in src.items():
        ku = k.upper()
        if ku in ALLOWED_MINIMAL_ENV_KEYS:
            clean[ku] = v
    # Minimal safe system PATH only (never arbitrary user/queue scripts)
    sysroot = clean.get("SYSTEMROOT", r"C:\Windows")
    clean["PATH"] = f"{sysroot}\\System32;{sysroot}"
    clean["PYTHONDONTWRITEBYTECODE"] = "1"
    clean["AB84D_ISOLATED_DOMAIN"] = "REGISTRY_MOCK_ONLY"
    assert_no_queue_credentials_inherited(clean)
    return clean


def verify_workspace_ntfs_acl_enforcement(disposable_dir: Path, ctx: WindowsProcessContext) -> dict[str, Any]:
    """Perform real Windows NTFS access-denied tests inside an isolated disposable directory.

    Honestly distinguishes:
    - Same-account NTFS DACL enforcement (REAL WinError 5 verified via icacls + file open)
    - Cross-account OS identity isolation (BLOCKED_OS_IDENTITY_ISOLATION when no second
      independent Windows user credential/session is provisioned).
    """
    d = Path(disposable_dir).resolve(strict=True)
    assert_not_reparse_point(d)
    probe = d / "acl_enforcement_probe.tmp"
    probe.write_bytes(b"AB84D_ACL_PROBE_INITIAL")
    readonly_write_denied = False
    readonly_error = None
    deny_read_denied = False
    deny_error = None

    try:
        # Test 1: Remove inheritance & grant Read-Only (R) to current user -> write MUST fail with WinError 5
        r1 = subprocess.run(
            ["icacls", str(probe), "/inheritance:r", "/grant:r", f"{ctx.user_account}:(R)"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r1.returncode != 0:
            raise AclSecurityError(f"ICACLS_PROBE_RO_FAILED:rc={r1.returncode}")
        try:
            with open(probe, "ab") as fh:
                fh.write(b"SHOULD_FAIL")
        except PermissionError as exc:
            readonly_write_denied = True
            readonly_error = str(exc)

        # Test 2: Explicit DENY (R,W) to current user -> read MUST fail with WinError 5
        r2 = subprocess.run(
            ["icacls", str(probe), "/deny", f"{ctx.user_account}:(R,W)"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r2.returncode != 0:
            raise AclSecurityError(f"ICACLS_PROBE_DENY_FAILED:rc={r2.returncode}")
        try:
            probe.read_bytes()
        except PermissionError as exc:
            deny_read_denied = True
            deny_error = str(exc)
    finally:
        # Always restore full control and remove disposable probe cleanly
        subprocess.run(
            ["icacls", str(probe), "/remove:d", ctx.user_account, "/grant:r", f"{ctx.user_account}:(F)"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if probe.exists():
            probe.unlink()

    return {
        "disposable_dir": str(d),
        "tested_under_account": ctx.user_account,
        "tested_under_sid": ctx.user_sid,
        "integrity_level": ctx.integrity_level,
        "readonly_ace_blocked_write": readonly_write_denied,
        "readonly_ace_error": readonly_error,
        "deny_ace_blocked_read": deny_read_denied,
        "deny_ace_error": deny_error,
        "same_account_ntfs_acl_status": (
            "PASS_WINDOWS_SCOPED" if (readonly_write_denied and deny_read_denied) else "FAIL"
        ),
        "cross_account_os_identity_status": "BLOCKED_OS_IDENTITY_ISOLATION",
        "cross_account_reason": (
            "No independent second Windows OS user credential/session is provisioned for "
            "cross-account access testing; creating Windows accounts or elevating privileges "
            "is prohibited. Cross-account ACL isolation is NOT claimed as PASS."
        ),
    }
