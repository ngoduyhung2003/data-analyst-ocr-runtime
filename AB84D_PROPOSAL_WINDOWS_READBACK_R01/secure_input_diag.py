"""Offline secure input diagnostic (R01). Synthetic dummy text only; zero network."""
import getpass
import hashlib
import os
import sys

EXPECTED_DUMMY = b'SYNTHETIC_DUMMY_PAT_AB84D_TEST_1234567890'
EXPECTED_LEN = len(EXPECTED_DUMMY)
EXPECTED_SHA256 = hashlib.sha256(EXPECTED_DUMMY).hexdigest()


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else 'getpass'
    if mode == 'getpass':
        if not sys.stdin.isatty():
            print('BLOCKED: INTERACTIVE_TTY_REQUIRED')
            return 2
        val = getpass.getpass('Paste synthetic dummy text (hidden): ').strip()
    elif mode == 'env':
        val = os.environ.get('AB84D_DIAG_INPUT', '').strip()
    else:
        print('Usage: secure_input_diag.py [getpass|env]')
        return 2

    raw = val.encode('utf-8')
    del val
    sha = hashlib.sha256(raw).hexdigest()
    match = (len(raw) == EXPECTED_LEN and sha == EXPECTED_SHA256)
    print(f'MODE={mode}')
    print(f'EXPECTED_LEN={EXPECTED_LEN} RECEIVED_LEN={len(raw)} LEN_MATCH={len(raw) == EXPECTED_LEN}')
    print(f'EXPECTED_SHA256={EXPECTED_SHA256}')
    print(f'RECEIVED_SHA256={sha}')
    print(f'SHA256_MATCH={sha == EXPECTED_SHA256}')
    return 0 if match else 1


if __name__ == '__main__':
    raise SystemExit(main())
