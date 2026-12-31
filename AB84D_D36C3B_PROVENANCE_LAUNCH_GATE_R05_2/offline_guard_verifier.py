"""AB84D R01.1 — Offline Guard Identity & Behavioral Verifier (FINDING 02).

Fail-closed verification that the exact pinned `offline_test_guard/sitecustomize.py`
is present, unmodified, not shadowed by a conflicting preloaded `sitecustomize`,
and actively blocks both external socket connections and AgentAPI subprocess execution.
"""
from __future__ import annotations

import hashlib
import importlib.util
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

EXPECTED_GUARD_SHA256 = '7a1c2b28fc82a4847d9f3b7aacdd417220d8126c672dc37521347a8b203ecab7'
_TEST_NET_HOST = '203.0.113.1'  # RFC 5737 TEST-NET-3; audit hook fires before OS connect()


class OfflineGuardError(RuntimeError):
    """Fail-closed offline guard identity or activation failure."""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def verify_and_activate_offline_guard(
    base_dir: Path | str,
    *,
    expected_sha256: str = EXPECTED_GUARD_SHA256,
) -> dict[str, Any]:
    """Verify exact guard source identity, reject conflicting preloaded sitecustomize,
    activate guard if not yet loaded, and prove socket + AgentAPI blocking.
    """
    guard_path = Path(base_dir) / 'offline_test_guard' / 'sitecustomize.py'
    if not guard_path.is_file() or guard_path.is_symlink():
        raise OfflineGuardError('OFFLINE_GUARD_MISSING')
    resolved_guard = guard_path.resolve()

    actual_sha = _sha256_file(resolved_guard)
    if actual_sha != expected_sha256:
        raise OfflineGuardError('OFFLINE_GUARD_HASH_MISMATCH')

    existing = sys.modules.get('sitecustomize')
    if existing is not None:
        existing_file = getattr(existing, '__file__', None)
        if not isinstance(existing_file, str) or not existing_file:
            raise OfflineGuardError('CONFLICTING_PRELOADED_SITECUSTOMIZE')
        try:
            resolved_existing = Path(existing_file).resolve()
        except OSError:
            raise OfflineGuardError('CONFLICTING_PRELOADED_SITECUSTOMIZE') from None
        if resolved_existing != resolved_guard:
            raise OfflineGuardError('CONFLICTING_PRELOADED_SITECUSTOMIZE')
        if not callable(getattr(existing, 'audit', None)):
            raise OfflineGuardError('CONFLICTING_PRELOADED_SITECUSTOMIZE')
    else:
        spec = importlib.util.spec_from_file_location('sitecustomize', str(resolved_guard))
        if spec is None or spec.loader is None:
            raise OfflineGuardError('OFFLINE_GUARD_SPEC_FAILED')
        mod = importlib.util.module_from_spec(spec)
        sys.modules['sitecustomize'] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException as exc:
            sys.modules.pop('sitecustomize', None)
            raise OfflineGuardError(f'OFFLINE_GUARD_LOAD_FAILED:{type(exc).__name__}') from None
        if not callable(getattr(mod, 'audit', None)):
            raise OfflineGuardError('OFFLINE_GUARD_AUDIT_MISSING')

    # Behavioral proof 1: external socket connection MUST be blocked before OS connect
    sock_blocked = False
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        try:
            s.connect((_TEST_NET_HOST, 443))
        except PermissionError as exc:
            if 'OFFLINE_GUARD_EXTERNAL_NETWORK' in str(exc):
                sock_blocked = True
    finally:
        s.close()
    if not sock_blocked:
        raise OfflineGuardError('OFFLINE_GUARD_SOCKET_NOT_BLOCKED')

    # Behavioral proof 2: AgentAPI subprocess MUST be blocked before OS spawn
    agentapi_blocked = False
    try:
        proc = subprocess.Popen(['agentapi_guard_selfcheck.exe', '--version'])
        try:
            proc.kill()
        except Exception:
            pass
    except PermissionError as exc:
        if 'OFFLINE_GUARD_AGENTAPI' in str(exc):
            agentapi_blocked = True
    except FileNotFoundError:
        agentapi_blocked = False
    if not agentapi_blocked:
        raise OfflineGuardError('OFFLINE_GUARD_AGENTAPI_NOT_BLOCKED')

    return {
        'guard_verified': True,
        'guard_path': str(resolved_guard),
        'guard_sha256': actual_sha,
        'socket_blocked': True,
        'agentapi_blocked': True,
    }
