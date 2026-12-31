"""Generate a double-clickable session-pinned Controller wrapper (.cmd).
Binds ONE exact approved session directory path; never auto-discovers latest,
never creates sessions, never retries, and preserves exact Controller exit code.
"""
import sys
from pathlib import Path

CANDIDATE_DIR = Path(__file__).resolve().parent


def generate_pinned_wrapper(*, approved_session_dir: Path, output_cmd_path: Path) -> Path:
    sdir = Path(approved_session_dir).resolve()
    out = Path(output_cmd_path)
    if out.exists():
        raise FileExistsError(f'Wrapper already exists: {out}')
    base_cmd = CANDIDATE_DIR / 'run_controller_ready.cmd'
    content = (
        '@echo off\r\n'
        'setlocal EnableExtensions\r\n'
        f'call "{base_cmd}" "{sdir}"\r\n'
        'exit /b %ERRORLEVEL%\r\n'
    )
    out.write_bytes(content.encode('ascii'))
    return out


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('Usage: make_session_wrapper.py <approved_session_dir> <output_cmd_path>')
    p = generate_pinned_wrapper(approved_session_dir=Path(sys.argv[1]), output_cmd_path=Path(sys.argv[2]))
    print('WRAPPER_CREATED:', p)
