"""Windows Operational Watcher launcher (self-contained).
Defaults to allow_live_dispatch=False (fail-closed) unless --allow-live-dispatch is passed.
Binds expected_sidecar_id='ab84d-ready-probe-once' and require_controller_ready=True.
"""
import json
import os
import sys
from pathlib import Path

CANDIDATE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CANDIDATE_DIR))

from final_runtime_entrypoints import run_operational_watcher


def main() -> int:
    if len(sys.argv) not in (2, 3):
        raise SystemExit('Usage: launch_operational_watcher.py <session_dir> [--allow-live-dispatch]')
    sdir = Path(sys.argv[1])
    allow_live = False
    if len(sys.argv) == 3:
        if sys.argv[2] != '--allow-live-dispatch':
            raise SystemExit('INVALID_FLAG')
        allow_live = True
    meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))
    project_dir = Path(os.environ['USERPROFILE']) / '.gemini' / 'config' / 'projects'
    res = run_operational_watcher(
        session_dir=sdir,
        manifest=meta['manifest'],
        plan=meta['plan'],
        project_dir=project_dir,
        anchor_path=sdir / 'anchor.db',
        allow_live_dispatch=allow_live,
        timeout_seconds=300.0,
        expected_sidecar_id='ab84d-ready-probe-once',
        require_controller_ready=True,
    )
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
