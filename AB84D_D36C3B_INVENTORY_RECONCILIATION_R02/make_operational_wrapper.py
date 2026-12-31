"""Generate a double-clickable session-pinned Operational Controller wrapper (.cmd).
Writes strict ASCII CRLF bytes (no BOM, no CRCRLF) and preserves exact Controller exit code.
"""
import sys
from pathlib import Path

CANDIDATE_DIR = Path(__file__).resolve().parent


def generate_operational_wrapper(
    *,
    approved_session_dir: Path,
    cutover_evidence_path: Path,
    owner_account: str,
    permit_id: str,
    output_cmd_path: Path,
) -> Path:
    sdir = Path(approved_session_dir).resolve()
    ce = Path(cutover_evidence_path).resolve()
    out = Path(output_cmd_path)
    if out.exists():
        raise FileExistsError(f'Wrapper already exists: {out}')
    base_cmd = CANDIDATE_DIR / 'run_controller_operational.cmd'
    content = (
        '@echo off\r\n'
        'setlocal EnableExtensions\r\n'
        f'call "{base_cmd}" "{sdir}" "{ce}" "{owner_account}" "{permit_id}"\r\n'
        'exit /b %ERRORLEVEL%\r\n'
    )
    out.write_bytes(content.encode('ascii'))
    return out


if __name__ == '__main__':
    if len(sys.argv) != 6:
        raise SystemExit(
            'Usage: make_operational_wrapper.py <session_dir> <cutover_evidence_json> <owner_account> <permit_id> <output_cmd_path>'
        )
    p = generate_operational_wrapper(
        approved_session_dir=Path(sys.argv[1]),
        cutover_evidence_path=Path(sys.argv[2]),
        owner_account=sys.argv[3],
        permit_id=sys.argv[4],
        output_cmd_path=Path(sys.argv[5]),
    )
    print('OPERATIONAL_WRAPPER_CREATED:', p)
