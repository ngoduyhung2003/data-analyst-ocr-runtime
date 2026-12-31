"""AB84D Canonical Provenance Anchor & Path Verification Module (V3).

Provides:
- Canonical host-local path constants (never auto-created in production during tests).
- Symlink, alias, path-traversal, and Windows NTFS reparse-point (junction/mount-point) rejection.
- Exclusive ('xb') PROVENANCE_ANCHOR.json creation and SHA-256 pinned verification.

Trust boundary:
- Protects against arbitrary caller-supplied DB paths, copied/substituted DBs, symlink/junction
  redirection, and accidental DB replacement.
- Cooperative local OS boundary: does NOT defend against same-user OS compromise or local
  Administrator compromise (identical to Runtime R04 AuthorityStore / IndependentAnchor).
"""
from __future__ import annotations

import ctypes
import hashlib
import hmac
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

CANONICAL_PROVENANCE_DIR = Path(r'D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL')
CANONICAL_PROVENANCE_DB_PATH = CANONICAL_PROVENANCE_DIR / 'provenance.db'
CANONICAL_ANCHOR_PATH = CANONICAL_PROVENANCE_DIR / 'PROVENANCE_ANCHOR.json'

PROVENANCE_SCHEMA_VERSION = '3.0'
PROVENANCE_DOMAIN = 'AB84D/CANONICAL_PROVENANCE_STORE/v3'
PROPOSAL_REPO_ID = 1507366094
HEX64_RE = re.compile(r'^[0-9a-f]{64}$')
FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


class ProvenanceAnchorError(ValueError):
    """Fail-closed error for anchor, path, symlink/junction, or SHA-256 verification."""


def _is_win_reparse_point(path: Path) -> bool:
    if os.name != 'nt':
        return False
    attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
    if attrs == INVALID_FILE_ATTRIBUTES:
        return False
    return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)


def verify_canonical_path(path: Path | str, *, must_exist: bool = True, is_dir: bool = False) -> Path:
    """Reject relative paths, traversal ('..'), symlinks, path aliases, and NTFS reparse points
    on the target and all existing ancestor directories.
    """
    raw_str = str(path)
    if '..' in Path(raw_str).parts:
        raise ProvenanceAnchorError('PATH_TRAVERSAL_FORBIDDEN')
    p = Path(raw_str)
    if not p.is_absolute():
        raise ProvenanceAnchorError('PATH_NOT_ABSOLUTE')

    # Check every existing ancestor and target for symlink or NTFS reparse point (junction/mount)
    check_list = list(reversed(p.parents)) + [p]
    for node in check_list:
        if node.is_symlink():
            raise ProvenanceAnchorError('PATH_SYMLINK_FORBIDDEN')
        if node.exists() and _is_win_reparse_point(node):
            raise ProvenanceAnchorError('PATH_REPARSE_POINT_FORBIDDEN')

    resolved = p.resolve()
    if os.path.normcase(str(resolved)) != os.path.normcase(str(p.absolute())):
        raise ProvenanceAnchorError('PATH_ALIAS_FORBIDDEN')

    if must_exist:
        if is_dir and not resolved.is_dir():
            raise ProvenanceAnchorError('CANONICAL_DIR_MISSING')
        if not is_dir and not resolved.is_file():
            raise ProvenanceAnchorError('CANONICAL_FILE_MISSING')
    return resolved


def canonical_json_bytes(obj: dict[str, Any]) -> bytes:
    return (json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False) + '\n').encode('utf-8')


def build_anchor_payload(
    *,
    canonical_db_path: Path | str,
    provenance_db_uuid: str,
    initialized_at: str,
    repository_id: int = PROPOSAL_REPO_ID,
) -> dict[str, Any]:
    db_p = verify_canonical_path(canonical_db_path, must_exist=True, is_dir=False)
    try:
        uuid.UUID(provenance_db_uuid)
    except Exception:
        raise ProvenanceAnchorError('PROVENANCE_DB_UUID_INVALID') from None
    if type(repository_id) is not int or repository_id != PROPOSAL_REPO_ID:
        raise ProvenanceAnchorError('PROVENANCE_REPOSITORY_ID_INVALID')
    return {
        'schema_version': PROVENANCE_SCHEMA_VERSION,
        'domain': PROVENANCE_DOMAIN,
        'canonical_db_path': str(db_p),
        'provenance_db_uuid': provenance_db_uuid,
        'repository_id': repository_id,
        'initialized_at': initialized_at,
    }


def write_anchor_exclusive(
    anchor_path: Path | str,
    payload: dict[str, Any],
    *,
    _fault: str | None = None,
) -> tuple[Path, str]:
    """Create PROVENANCE_ANCHOR.json exclusively ('xb') + fsync; never overwrites."""
    ap = verify_canonical_path(anchor_path, must_exist=False, is_dir=False)
    verify_canonical_path(ap.parent, must_exist=True, is_dir=True)
    raw = canonical_json_bytes(payload)
    digest = hashlib.sha256(raw).hexdigest()
    try:
        with ap.open('xb') as fh:
            if _fault == 'CRASH_DURING_ANCHOR_WRITE':
                fh.write(raw[: max(1, len(raw) // 2)])
                fh.flush()
                raise RuntimeError('INJECTED_CRASH_DURING_ANCHOR_WRITE')
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
    except FileExistsError:
        raise ProvenanceAnchorError('PROVENANCE_ANCHOR_ALREADY_EXISTS') from None
    return ap, digest


def verify_anchor_file(
    anchor_path: Path | str,
    *,
    expected_anchor_sha256: str,
    expected_canonical_db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Verify PROVENANCE_ANCHOR.json integrity against pinned SHA-256 and validate its fields."""
    if not isinstance(expected_anchor_sha256, str) or not HEX64_RE.fullmatch(expected_anchor_sha256):
        raise ProvenanceAnchorError('EXPECTED_ANCHOR_SHA256_INVALID')
    ap = verify_canonical_path(anchor_path, must_exist=True, is_dir=False)
    raw = ap.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    if not hmac.compare_digest(actual_sha, expected_anchor_sha256):
        raise ProvenanceAnchorError('PROVENANCE_ANCHOR_SHA256_MISMATCH')
    try:
        data = json.loads(raw.decode('utf-8'))
    except Exception:
        raise ProvenanceAnchorError('PROVENANCE_ANCHOR_INVALID_JSON') from None
    if not isinstance(data, dict):
        raise ProvenanceAnchorError('PROVENANCE_ANCHOR_NOT_DICT')
    required_keys = {
        'schema_version', 'domain', 'canonical_db_path',
        'provenance_db_uuid', 'repository_id', 'initialized_at',
    }
    if set(data.keys()) != required_keys:
        raise ProvenanceAnchorError('PROVENANCE_ANCHOR_FIELDS_INVALID')
    if data['schema_version'] != PROVENANCE_SCHEMA_VERSION or data['domain'] != PROVENANCE_DOMAIN:
        raise ProvenanceAnchorError('PROVENANCE_ANCHOR_VERSION_MISMATCH')
    if data['repository_id'] != PROPOSAL_REPO_ID:
        raise ProvenanceAnchorError('PROVENANCE_ANCHOR_REPOSITORY_MISMATCH')
    try:
        uuid.UUID(str(data['provenance_db_uuid']))
    except Exception:
        raise ProvenanceAnchorError('PROVENANCE_ANCHOR_UUID_INVALID') from None

    db_resolved = verify_canonical_path(data['canonical_db_path'], must_exist=True, is_dir=False)
    if expected_canonical_db_path is not None:
        exp_resolved = verify_canonical_path(expected_canonical_db_path, must_exist=True, is_dir=False)
        if os.path.normcase(str(db_resolved)) != os.path.normcase(str(exp_resolved)):
            raise ProvenanceAnchorError('PROVENANCE_CANONICAL_DB_PATH_MISMATCH')

    return {
        **data,
        'resolved_db_path': str(db_resolved),
        'anchor_sha256': actual_sha,
    }
