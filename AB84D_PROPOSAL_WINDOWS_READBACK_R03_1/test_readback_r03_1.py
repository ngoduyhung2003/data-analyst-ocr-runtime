"""Offline regression tests for R03.1 closing AUDIT-01, AUDIT-02, AUDIT-03."""
import hashlib
import io
import json
import pathlib
import ssl
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

R03_1_DIR = pathlib.Path(__file__).resolve().parent
R03_DIR = pathlib.Path(r'D:\AI-SYSTEM\AB84D_PROPOSAL_WINDOWS_READBACK_R03')
sys.path.insert(0, str(R03_1_DIR))
import readback_proposal_r03_1 as mod

SYNTH_PAT = 'SYNTHETIC_DUMMY_PAT_R03_1_PIPE_TEST_987654321'


class _FakeResp:
    def __init__(self, status, raw_bytes, headers=None):
        self.status = status
        self._raw = raw_bytes
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)
    def read(self, n=-1):
        return self._raw[:n] if n and n > 0 else self._raw


def _make_conn_cls(resp_or_exc):
    class _Conn:
        calls = 0
        last_auth = None
        def __init__(self, host, port, timeout=None, context=None):
            pass
        def request(self, method, path, headers=None):
            _Conn.calls += 1
            _Conn.last_auth = (headers or {}).get('Authorization')
            if isinstance(resp_or_exc, BaseException):
                raise resp_or_exc
        def getresponse(self):
            return resp_or_exc
        def close(self):
            pass
    return _Conn


def _run_with_stdin(token_bytes: bytes, conn_cls):
    buf = io.StringIO()
    fake_stdin = mock.MagicMock()
    fake_stdin.isatty.return_value = False
    fake_stdin.buffer = io.BytesIO(token_bytes)
    with mock.patch('sys.stdin', fake_stdin), \
         mock.patch('http.client.HTTPSConnection', conn_cls), \
         mock.patch('sys.stdout', buf):
        rc = mod.main()
    return rc, buf.getvalue()


class TestReadbackR031(unittest.TestCase):
    def test_1_original_r03_unchanged(self):
        exp = {
            'readback_proposal_r03.py': '84b689de87804709c5cf49891e7b00bbaf8b75fc852ca9e3d5622fa06986adfd',
            'run_readback_r03.ps1': 'c5e0daa6c9e0453c32a289c53200d1fbaf08a540e81eaad5e10e47d1056e41b9',
            'test_readback_r03.py': '8b73c6fc95ae7cd7f475244da724114f046706a536f6e575b5ef246da7826bc2',
        }
        for fn, h in exp.items():
            self.assertEqual(hashlib.sha256((R03_DIR / fn).read_bytes()).hexdigest(), h)

    def test_2_audit_02_production_ps1_wrapper_stdin_pipe_and_exit_code_with_stderr(self):
        """AUDIT-02 & AUDIT-03: Exercises actual run_readback_r03_1.ps1 with SyntheticSecureInput,
        verifies PtrToStringBSTR + UTF-8 stdin + EOF + exact byte equality + nonzero exit code with stderr.
        Never invokes the real network reader.
        """
        ps1 = R03_1_DIR / 'run_readback_r03_1.ps1'
        with tempfile.TemporaryDirectory() as tmp:
            echo_script = pathlib.Path(tmp) / 'synth_echo_hash.py'
            echo_script.write_text(
                "import hashlib, sys\n"
                "d = sys.stdin.buffer.readline(4096).decode('utf-8').strip()\n"
                "sys.stdin.close()\n"
                "print(f'{len(d)} {hashlib.sha256(d.encode(\"utf-8\")).hexdigest()}')\n"
                "sys.stderr.write('SYNTHETIC_STDERR_LINE\\n')\n"
                "raise SystemExit(7)\n",
                encoding='utf-8',
            )
            cmd = (
                f"$sec = ConvertTo-SecureString '{SYNTH_PAT}' -AsPlainText -Force; "
                f"& '{ps1}' -PythonExe '{sys.executable}' -ScriptPath '{echo_script}' -SyntheticSecureInput $sec; "
                "exit $LASTEXITCODE"
            )
            res = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', cmd], capture_output=True, text=True)
            exp_sha = hashlib.sha256(SYNTH_PAT.encode('utf-8')).hexdigest()
            self.assertEqual(res.returncode, 7)
            self.assertIn(f'{len(SYNTH_PAT)} {exp_sha}', res.stdout)
            self.assertIn('SYNTHETIC_STDERR_LINE', res.stderr)

    def test_3_mocked_http_200_success(self):
        body_raw = json.dumps({
            'id': 7189786023, 'number': 1,
            'repository_url': 'https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-proposals',
            'title': '[SYNTHETIC PROPOSAL] RES-AB-DOT-ORCH07',
            'state': 'open',
            'body': mod.EXPECTED_BODY_BYTES.decode('utf-8'),
        }).encode('utf-8')
        conn_cls = _make_conn_cls(_FakeResp(200, body_raw))
        rc, out = _run_with_stdin((SYNTH_PAT + '\r\n').encode('utf-8'), conn_cls)
        self.assertEqual(rc, 0)
        self.assertEqual(conn_cls.calls, 1)
        self.assertNotIn(SYNTH_PAT, out)
        self.assertIn('ISSUE_STATE_MATCH=true', out)
        self.assertIn('SHA256_MATCH=true', out)

    def test_4_audit_01_closed_state_rejected(self):
        body_raw = json.dumps({
            'id': 7189786023, 'number': 1,
            'repository_url': 'https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-proposals',
            'title': '[SYNTHETIC PROPOSAL] RES-AB-DOT-ORCH07',
            'state': 'closed',
            'body': mod.EXPECTED_BODY_BYTES.decode('utf-8'),
        }).encode('utf-8')
        conn_cls = _make_conn_cls(_FakeResp(200, body_raw))
        rc, out = _run_with_stdin((SYNTH_PAT + '\n').encode('utf-8'), conn_cls)
        self.assertEqual(rc, 1)
        self.assertIn('ISSUE_STATE_MATCH=false', out)
        self.assertIn('EXIT_CODE=1', out)

    def test_5_audit_03_sanitized_tls_and_timeout_and_401(self):
        for exc_or_resp, marker in [
            (TimeoutError('timed out'), 'REQUEST_TIMEOUT'),
            (ssl.SSLCertVerificationError('cert failed'), 'NETWORK_OR_TLS_ERROR:SSLCertVerificationError'),
            (_FakeResp(401, b'{"message":"Bad credentials"}'), 'HTTP_STATUS=401'),
        ]:
            conn_cls = _make_conn_cls(exc_or_resp)
            rc, out = _run_with_stdin((SYNTH_PAT + '\n').encode('utf-8'), conn_cls)
            self.assertEqual(rc, 1)
            self.assertEqual(conn_cls.calls, 1)
            self.assertNotIn(SYNTH_PAT, out)
            self.assertIn(marker, out)
            self.assertIn('RETRY_COUNT=0', out)

    def test_6_invalid_json_and_duplicate_keys(self):
        conn_dup = _make_conn_cls(_FakeResp(200, b'{"id":1,"id":2}'))
        rc_dup, out_dup = _run_with_stdin((SYNTH_PAT + '\n').encode('utf-8'), conn_dup)
        self.assertEqual(rc_dup, 1)
        self.assertIn('INVALID_JSON:ValueError', out_dup)


if __name__ == '__main__':
    unittest.main(verbosity=2)
