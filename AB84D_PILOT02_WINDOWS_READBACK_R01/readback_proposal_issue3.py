"""Standalone read-only GitHub Proposal Mailbox readback probe (Issue #3 / Pilot 02 variant).
Standard library only. Reads PAT exclusively from redirected anonymous stdin.
Performs at most ONE HTTPS GET to:
  https://api.github.com/repositories/1507366094/issues/3
"""
import hashlib
import http.client
import json
import ssl
import sys

PINNED_HOST = 'api.github.com'
PINNED_PORT = 443
PINNED_PATH = '/repositories/1507366094/issues/3'
EXPECTED_REPO_URL = 'https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-proposals'
EXPECTED_ISSUE_ID = 7293176200
EXPECTED_ISSUE_NUMBER = 3
EXPECTED_TASK_ID = 'AB84D-R05-1-INTEGRATED-PILOT-R02'
EXPECTED_STATE = 'open'
EXPECTED_BODY_BYTES = b'{"task_id":"AB84D-R05-1-INTEGRATED-PILOT-R02","operation":"echo_ping","synthetic":true,"live_authorized":false,"dispatch_authorized":false}'
EXPECTED_BODY_LEN = 139
EXPECTED_BODY_SHA256 = 'ae578f166158ce72943abd331862ad2af30f1cfa4717bb98a42423d20b8aff7e'
MAX_RESPONSE_BYTES = 1048576
TIMEOUT_SECONDS = 20


def _no_dup_pairs(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f'DUPLICATE_JSON_KEY:{k}')
        obj[k] = v
    return obj


def strict_json_loads(raw_bytes: bytes):
    return json.loads(raw_bytes.decode('utf-8'), object_pairs_hook=_no_dup_pairs)


def _read_token_from_stdin() -> str:
    if sys.stdin.isatty():
        return ''
    try:
        raw_line = sys.stdin.buffer.readline(4096)
        return raw_line.decode('utf-8').strip()
    finally:
        try:
            sys.stdin.close()
        except Exception:
            pass


def main() -> int:
    assert len(EXPECTED_BODY_BYTES) == EXPECTED_BODY_LEN
    assert hashlib.sha256(EXPECTED_BODY_BYTES).hexdigest() == EXPECTED_BODY_SHA256

    token = _read_token_from_stdin()
    if not token:
        print('BLOCKED: REDIRECTED_STDIN_PAT_REQUIRED')
        return 2

    ctx = ssl.create_default_context()
    conn = http.client.HTTPSConnection(PINNED_HOST, PINNED_PORT, timeout=TIMEOUT_SECONDS, context=ctx)
    headers = {
        'Accept': 'application/vnd.github+json',
        'Authorization': f'Bearer {token}',
        'User-Agent': 'AB84D-PILOT02-WINDOWS-READBACK-R01',
        'X-GitHub-Api-Version': '2022-11-28',
        'Accept-Encoding': 'identity',
    }
    del token

    get_attempts = 1
    try:
        conn.request('GET', PINNED_PATH, headers=headers)
        del headers
        resp = conn.getresponse()
        status = resp.status
        loc_hdr = resp.getheader('Location') or ''
        link_hdr = resp.getheader('Link') or ''
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except TimeoutError:
        print(f'FAIL: REQUEST_TIMEOUT GET_ATTEMPTS={get_attempts} RETRY_COUNT=0')
        return 1
    except (ssl.SSLError, http.client.HTTPException, OSError) as exc:
        print(f'FAIL: NETWORK_OR_TLS_ERROR:{type(exc).__name__} GET_ATTEMPTS={get_attempts} RETRY_COUNT=0')
        return 1
    finally:
        conn.close()

    if len(raw) > MAX_RESPONSE_BYTES:
        print('FAIL: RESPONSE_SIZE_EXCEEDED')
        return 1
    if status != 200:
        print(f'FAIL: HTTP_STATUS={status} GET_ATTEMPTS={get_attempts} RETRY_COUNT=0')
        return 1
    if loc_hdr:
        print('FAIL: REDIRECT_FORBIDDEN')
        return 1
    if link_hdr.strip():
        print('FAIL: PAGINATION_FORBIDDEN')
        return 1

    try:
        issue = strict_json_loads(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        print(f'FAIL: INVALID_JSON:{type(exc).__name__}')
        return 1
    if not isinstance(issue, dict):
        print('FAIL: ISSUE_NOT_DICT')
        return 1

    repo_url_ok = issue.get('repository_url') == EXPECTED_REPO_URL
    issue_id_ok = issue.get('id') == EXPECTED_ISSUE_ID
    number_ok = issue.get('number') == EXPECTED_ISSUE_NUMBER
    state_val = issue.get('state')
    state_ok = state_val == EXPECTED_STATE

    body_str = issue.get('body')
    if not isinstance(body_str, str):
        print('FAIL: BODY_NOT_STRING')
        return 1
    body_bytes = body_str.encode('utf-8')
    body_len = len(body_bytes)
    body_sha = hashlib.sha256(body_bytes).hexdigest()
    byte_match = body_bytes == EXPECTED_BODY_BYTES
    sha_match = body_sha == EXPECTED_BODY_SHA256

    try:
        payload = strict_json_loads(body_bytes)
    except (UnicodeDecodeError, ValueError) as exc:
        print(f'FAIL: INVALID_BODY_JSON:{type(exc).__name__}')
        return 1
    if not isinstance(payload, dict):
        print('FAIL: PAYLOAD_NOT_DICT')
        return 1

    task_id_ok = payload.get('task_id') == EXPECTED_TASK_ID
    synthetic_ok = payload.get('synthetic') is True
    live_auth_ok = payload.get('live_authorized') is False
    disp_auth_ok = payload.get('dispatch_authorized') is False

    all_ok = all([
        repo_url_ok, issue_id_ok, number_ok, state_ok,
        byte_match, sha_match, task_id_ok, synthetic_ok, live_auth_ok, disp_auth_ok,
    ])
    rc = 0 if all_ok else 1

    print(f'HTTP_STATUS={status}')
    print(f'GET_ATTEMPTS={get_attempts}')
    print('RETRY_COUNT=0')
    print(f'REPO_URL_MATCH={str(repo_url_ok).lower()}')
    print(f'ISSUE_ID_MATCH={str(issue_id_ok).lower()}')
    print(f'ISSUE_NUMBER_MATCH={str(number_ok).lower()}')
    print(f'ISSUE_STATE={state_val}')
    print(f'ISSUE_STATE_MATCH={str(state_ok).lower()}')
    print(f'TASK_ID_MATCH={str(task_id_ok).lower()}')
    print(f'PAYLOAD_BYTES={body_len}')
    print(f'PAYLOAD_BYTE_MATCH={str(byte_match).lower()}')
    print(f'SHA256={body_sha}')
    print(f'SHA256_MATCH={str(sha_match).lower()}')
    print(f'SYNTHETIC={str(payload.get("synthetic")).lower()}')
    print(f'LIVE_AUTHORIZED={str(payload.get("live_authorized")).lower()}')
    print(f'DISPATCH_AUTHORIZED={str(payload.get("dispatch_authorized")).lower()}')
    print('GITHUB_WRITES=0')
    print('AGENT_DISPATCH=0')
    print(f'EXIT_CODE={rc}')
    return rc


if __name__ == '__main__':
    raise SystemExit(main())
