"""Windowless launcher for the reviewed AB74 service; no change to dispatch policy."""
import datetime
import pathlib
import sys
from contextlib import redirect_stdout, redirect_stderr


def launch(base, entry=None):
    log = base / 'AB74_SERVICE_IDLE.log'
    try:
        with log.open('a', encoding='utf-8', buffering=1) as stream:
            with redirect_stdout(stream), redirect_stderr(stream):
                print('WINDOWLESS_START;', datetime.datetime.now(datetime.timezone.utc).isoformat(), flush=True)
                old_argv = sys.argv
                try:
                    sys.argv = [str(base / 'AB74_RUNTIME_SERVICE.py'), 'worker']
                    if entry is None:
                        from AB74_RUNTIME_SERVICE import main
                        entry = main
                    result = entry()
                    code = result if type(result) is int else 3
                except Exception as exc:
                    print('WINDOWLESS_BLOCKED;', type(exc).__name__, flush=True)
                    code = 3
                finally:
                    sys.argv = old_argv
                print('WINDOWLESS_EXIT;', code, flush=True)
                return code
    except OSError:
        return 3


if __name__ == '__main__':
    sys.exit(launch(pathlib.Path(__file__).resolve().parent))
