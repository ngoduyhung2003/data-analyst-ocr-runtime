"""AB7.2: bounded startup health probe, no agent dispatch or credential prompts."""
from datetime import datetime, timezone
from pathlib import Path
import os
import sys
import tempfile
from AB7_CREDENTIAL import WindowsVault, check, Blocked

LOG = Path(__file__).resolve().with_name('AB7_STARTUP_PROBE.log')


def probe(vault_factory=WindowsVault, verify=check, log=LOG):
    lines = ['UTC: ' + datetime.now(timezone.utc).isoformat(), 'STARTUP_PROBE: STARTED']
    try:
        verify(vault_factory())
        lines.extend(['CREDENTIAL_READ: PASS', 'GITHUB_READ: PASS', 'NO_PROMPT: PASS', 'STARTUP_PROBE: PASS'])
        rc = 0
    except Blocked:
        lines.append('STARTUP_PROBE: BLOCKED_CREDENTIAL_OR_GITHUB')
        rc = 3
    except Exception:
        lines.append('STARTUP_PROBE: BLOCKED_LOCAL_ERROR')
        rc = 3
    # Fixed status-only log; no exception text, secrets, request details or environment.
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=log.parent, prefix='.ab7probe-', delete=False) as f:
            temp = Path(f.name)
            f.write('\n'.join(lines) + '\n')
        os.replace(temp, log)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return rc


if __name__ == '__main__':
    try:
        sys.exit(probe())
    except Exception:
        sys.exit(4)
