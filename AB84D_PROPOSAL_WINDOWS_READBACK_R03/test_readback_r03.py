"""Offline regression tests for R03 stdin-pipe proposal readback."""
import hashlib
import io
import json
import pathlib
import subprocess
import sys
import unittest
from unittest import mock

R03_DIR = pathlib.Path(__file__).resolve().parent
R01_PATH = pathlib.Path(r'D:\AI-SYSTEM\AB84D_PROPOSAL_WINDOWS_READBACK_R01\readback_proposal_r01.py')
sys.path.insert(0, str(R03_DIR))
import readback_proposal_r03 as mod

SYNTH_PAT = 'SYNTHETIC_DUMMY_PAT_R03_PIPE_TEST_987654321'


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


class TestReadbackR03(unittest.TestCase):
    def test_1_r01_unchanged(self):
        sha = hashlib.sha256(R01_PATH.read_bytes()).hexdigest()
        self.assertEqual(sha, 'd989fdbe3b19ef16393e61ddc1b1861d5a765d933478ad4443d823c130000f4c')

    def test_2_powershell_to_python_anonymous_stdin_pipe_synthetic(self):
        ps_cmd = (
            "$psi = New-Object System.Diagnostics.ProcessStartInfo; "
            f"$psi.FileName = '{sys.executable}'; "
            "$psi.Arguments = '-B -c \"import sys; d=sys.stdin.buffer.readline().decode().strip(); sys.stdin.close(); import hashlib; print(len(d), hashlib.sha256(d.encode()).hexdigest())\"'; "
            "$psi.UseShellExecute = $false; $psi.RedirectStandardInput = $true; $psi.RedirectStandardOutput = $true; "
            "$p = [System.Diagnostics.Process]::Start($psi); "
            f"$p.StandardInput.WriteLine('{SYNTH_PAT}'); $p.StandardInput.Close(); "
            "$out = $p.StandardOutput.ReadToEnd(); $p.WaitForExit(); Write-Output $out.Trim()"
        )
        res = subprocess.run(['powershell', '-NoProfile', '-Command', ps_cmd], capture_output=True, text=True, check=True)
        exp_sha = hashlib.sha256(SYNTH_PAT.encode('utf-8')).hexdigest()
        self.assertEqual(res.stdout.strip(), f'{len(SYNTH_PAT)} {exp_sha}')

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
        self.assertEqual(conn_cls.last_auth, f'Bearer {SYNTH_PAT}')
        self.assertNotIn(SYNTH_PAT, out)
        self.assertIn('SHA256_MATCH=true', out)
        self.assertIn('EXIT_CODE=0', out)

    def test_4_mocked_http_401(self):
        conn_cls = _make_conn_cls(_FakeResp(401, b'{"message":"Bad credentials"}'))
        rc, out = _run_with_stdin((SYNTH_PAT + '\n').encode('utf-8'), conn_cls)
        self.assertEqual(rc, 1)
        self.assertEqual(conn_cls.calls, 1)
        self.assertNotIn(SYNTH_PAT, out)
        self.assertIn('HTTP_STATUS=401', out)
        self.assertIn('RETRY_COUNT=0', out)

    def test_5_mocked_timeout(self):
        conn_cls = _make_conn_cls(TimeoutError('timed out'))
        rc, out = _run_with_stdin((SYNTH_PAT + '\n').encode('utf-8'), conn_cls)
        self.assertEqual(rc, 1)
        self.assertEqual(conn_cls.calls, 1)
        self.assertIn('REQUEST_TIMEOUT', out)
        self.assertIn('RETRY_COUNT=0', out)

    def test_6_invalid_payload_and_duplicate_json_keys(self):
        conn_dup = _make_conn_cls(_FakeResp(200, b'{"id":1,"id":2}'))
        rc_dup, out_dup = _run_with_stdin((SYNTH_PAT + '\n').encode('utf-8'), conn_dup)
        self.assertEqual(rc_dup, 1)
        self.assertIn('DUPLICATE_JSON_KEY', out_dup)

        bad_body = json.dumps({
            'id': 7189786023, 'number': 1,
            'repository_url': 'https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-proposals',
            'title': '[SYNTHETIC PROPOSAL] RES-AB-DOT-ORCH07',
            'state': 'open',
            'body': '{"tampered":true}',
        }).encode('utf-8')
        conn_bad = _make_conn_cls(_FakeResp(200, bad_body))
        rc_bad, out_bad = _run_with_stdin((SYNTH_PAT + '\n').encode('utf-8'), conn_bad)
        self.assertEqual(rc_bad, 1)
        self.assertIn('SHA256_MATCH=false', out_bad)


if __name__ == '__main__':
    unittest.main(verbosity=2)
