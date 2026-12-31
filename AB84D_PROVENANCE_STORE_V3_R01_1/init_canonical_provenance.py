"""One-shot Owner Initializer for AB84D Canonical Provenance Store V3.

Requires explicit `--confirm-owner-init`. Never overwrites an existing DB or Anchor.
Prints the exact PROVENANCE_ANCHOR.json SHA-256 for Owner approval & pinning.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
for _p in (str(BASE_DIR / 'offline_test_guard'), str(BASE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

verify_and_activate_offline_guard(BASE_DIR)

from provenance_anchor import CANONICAL_ANCHOR_PATH, CANONICAL_PROVENANCE_DB_PATH
from provenance_store_v3 import ProvenanceStoreV3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Initialize AB84D Canonical Provenance Store V3 (Owner one-shot)')
    parser.add_argument('--db-path', default=str(CANONICAL_PROVENANCE_DB_PATH))
    parser.add_argument('--anchor-path', default=str(CANONICAL_ANCHOR_PATH))
    parser.add_argument('--confirm-owner-init', action='store_true', required=False)
    args = parser.parse_args(argv)

    if not args.confirm_owner_init:
        print('BLOCKED: --confirm-owner-init is required for one-shot canonical provenance initialization.', file=sys.stderr)
        return 2

    res = ProvenanceStoreV3.initialize(args.db_path, args.anchor_path)
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
