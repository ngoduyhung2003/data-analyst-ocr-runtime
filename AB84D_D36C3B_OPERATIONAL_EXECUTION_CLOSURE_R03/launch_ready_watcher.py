"""Windows READY-only Watcher launcher (HARDENING_R02 self-contained)."""
import json
import os
import sys
from pathlib import Path

CANDIDATE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CANDIDATE_DIR))

from final_runtime_entrypoints import run_ready_only_watcher


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit('Usage: launch_ready_watcher.py <session_dir>')
    sdir = Path(sys.argv[1])
    meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))
    project_dir = Path(os.environ['USERPROFILE']) / '.gemini' / 'config' / 'projects'
    res = run_ready_only_watcher(
        session_dir=sdir,
        manifest=meta['manifest'],
        plan=meta['plan'],
        project_dir=project_dir,
        anchor_path=sdir / 'anchor.db',
        hold_seconds=15.0,
        expected_sidecar_id='ab84d-ready-probe-once',
        require_controller_ready=True,
    )
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
