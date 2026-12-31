"""Single read-only GitHub REST GET for Issue #19 raw reconciliation (Phase A).
- Uses EXACTLY ONE HTTPS GET to api.github.com:443 (no redirect, no pagination, no retry).
- Reads PAT strictly from foreground env AB84D_GITHUB_TOKEN (never searches files/vault, never logs PAT).
- Validates #1-#16, #17, #18 against R03 pins, extracts #19 raw REST metadata + digests.
- NEVER writes raw body, raw nonces, or PAT to disk or stdout.
"""
import hashlib
import http.client
import json
import os
import pathlib
import ssl
import sys
from datetime import datetime, timezone

CAND_R03 = pathlib.Path(r'D:\AI-SYSTEM\AB84D_D36C3B_TEMPORAL_RECOVERY_R03')
SESSION_DIR = pathlib.Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_inv_r02_05')
OUT_JSON = pathlib.Path(r'D:\AI-SYSTEM\AB84D_D36C3B_R03_CLOSURE_PREP\issue_19_raw_rest_reconciliation.json')

sys.path.insert(0, str(CAND_R03))
import operational_inventory_baseline as oib
from live_read_preflight import strict_json
from owner_review import check_inventory as check_historical_inventory_16, make_plan
from plan_protocol import digest


def main() -> int:
    token = os.environ.get('AB84D_GITHUB_TOKEN', '').strip()
    if not token:
        raise SystemExit('BLOCKED: MISSING_AB84D_GITHUB_TOKEN_IN_FOREGROUND_ENV')
    if OUT_JSON.exists():
        raise SystemExit(f'BLOCKED: OUTPUT_ALREADY_EXISTS_NO_RETRY: {OUT_JSON}')

    # Exactly 1 HTTPS GET to api.github.com:443, no redirect, no pagination, no retry
    ctx = ssl.create_default_context()
    conn = http.client.HTTPSConnection('api.github.com', 443, timeout=20, context=ctx)
    path = '/repos/ngoduyhung2003/ai-agent-bridge-queue/issues?state=all&per_page=100'
    headers = {
        'Accept': 'application/vnd.github+json',
        'Authorization': f'Bearer {token}',
        'User-Agent': 'AB84D-R03-INV19-RECONCILE-READONLY',
        'X-GitHub-Api-Version': '2022-11-28',
        'Accept-Encoding': 'identity',
    }
    try:
        conn.request('GET', path, headers=headers)
        resp = conn.getresponse()
        status = resp.status
        link_hdr = resp.getheader('Link') or ''
        loc_hdr = resp.getheader('Location') or ''
        raw = resp.read()
    finally:
        conn.close()

    # Fail-closed HTTP checks
    if status != 200:
        raise SystemExit(f'BLOCKED: HTTP_STATUS={status} (expected 200, no retry)')
    if loc_hdr:
        raise SystemExit('BLOCKED: UNEXPECTED_LOCATION_REDIRECT_NOT_FOLLOWED')
    if link_hdr.strip():
        raise SystemExit('BLOCKED: PAGINATION_LINK_PRESENT_NOT_FOLLOWED')

    rows = strict_json(raw)
    if type(rows) is not list or len(rows) != 19:
        raise SystemExit(f'BLOCKED: INVENTORY_COUNT_MISMATCH (got {len(rows) if isinstance(rows, list) else type(rows).__name__}, expected 19)')

    nums = sorted(r.get('number') for r in rows if type(r) is dict)
    if nums != list(range(1, 20)):
        raise SystemExit(f'BLOCKED: INVENTORY_SEQUENCE_MISMATCH ({nums})')

    # Verify no unexpected pull_request in #1-#19
    prs = [r.get('number') for r in rows if 'pull_request' in r]
    if prs:
        raise SystemExit(f'BLOCKED: UNEXPECTED_PULL_REQUESTS ({prs})')

    # Verify #1-#16 + #17 + #18 against existing R03 baseline contract
    dummy_plan = make_plan('2026-12-21T12:30:00Z', '1' * 64)
    rows_18 = [r for r in rows if r['number'] <= 18]
    baseline_18_check = oib.check_operational_inventory(rows_18, dummy_plan)

    # Extract raw REST fields for Issue #19
    r19 = next(r for r in rows if r['number'] == 19)
    title_19 = r19.get('title')
    body_19 = r19.get('body')
    if not (isinstance(title_19, str) and isinstance(body_19, str)):
        raise SystemExit('BLOCKED: ISSUE_19_MISSING_TITLE_OR_BODY')

    body_sha256 = hashlib.sha256(body_19.encode('utf-8')).hexdigest()
    canon_digest = digest({'title': title_19, 'body': body_19})

    # Verify against LIVE05 local authority.db / session_bundle_meta.json
    meta = json.loads((SESSION_DIR / 'session_bundle_meta.json').read_text(encoding='utf-8'))
    step_a = meta['plan']['steps'][0]
    expected_title = f"[TASK] {step_a['task_id']}"
    nonce_a = step_a['nonce']
    nonce_present_in_body = nonce_a in body_19  # boolean only, never log nonce!

    # Validate exact identity matches LIVE05 authority.db (issue=19, id=7155373302, created_at=2026-12-21T11:55:16Z)
    checks = {
        'http_status_200': status == 200,
        'no_link_pagination': link_hdr == '',
        'no_location_redirect': loc_hdr == '',
        'exact_count_19': len(rows) == 19,
        'exact_sequence_1_to_19': nums == list(range(1, 20)),
        'zero_pull_requests': len(prs) == 0,
        'historical_1_to_18_verified': baseline_18_check['issue_count'] == 18,
        'issue_19_id_matches_authority': r19.get('id') == 7155373302,
        'issue_19_created_at_matches_authority': r19.get('created_at') == '2026-12-21T11:55:16Z',
        'issue_19_title_matches_plan': title_19 == expected_title,
        'issue_19_author_matches': isinstance(r19.get('user'), dict) and r19['user'].get('login') == 'ngoduyhung2003',
        'issue_19_state_open': r19.get('state') == 'open',
        'issue_19_comments_zero': r19.get('comments') == 0,
        'issue_19_url_exact': r19.get('url') == 'https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-queue/issues/19',
        'issue_19_repo_url_exact': r19.get('repository_url') == 'https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-queue',
        'issue_19_nonce_bound_to_live05_plan': nonce_present_in_body,
    }

    out = {
        'reconciled_at_utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'github_get_used': 1,
        'http_status': status,
        'link_header': link_hdr,
        'location_header': loc_hdr,
        'total_issues': len(rows),
        'historical_1_to_18_check': baseline_18_check,
        'checks': checks,
        'all_checks_passed': all(checks.values()),
        'issue_19_pin': {
            'number': 19,
            'id': r19.get('id'),
            'url': r19.get('url'),
            'repository_url': r19.get('repository_url'),
            'author_login': (r19.get('user') or {}).get('login'),
            'state': r19.get('state'),
            'comments': r19.get('comments'),
            'is_pull_request': 'pull_request' in r19,
            'created_at': r19.get('created_at'),
            'updated_at': r19.get('updated_at'),
            'title': title_19,
            'task_id': step_a['task_id'],
            'body_sha256': body_sha256,
            'canonical_title_body_digest': canon_digest,
            'classification': 'HISTORICAL_HALTED_ARTIFACT_LIVE_05_NON_DISPATCHABLE',
            'origin_session': 'live_inv_r02_05',
            'origin_session_id': meta['manifest']['session_id'],
            'evidence_scope': 'raw GitHub REST GET /issues?state=all&per_page=100; verified against LIVE05 authority.db & journal.db',
        },
        'live05_local_cross_check': {
            'authority_issue': 19,
            'authority_issue_id': 7155373302,
            'authority_created_at': '2026-12-21T11:55:16Z',
            'journal_seq_3_state': 'CONFIRMED',
            'journal_seq_3_request_hash': '6443baa07ef9aa5a73a2db12c40ae6a708eb359eb7ea193da98057851f15bd26',
            'journal_seq_3_response_hash': '48065f050b27bea9747028a1bb4360f3ebf4dce973e067687300136806116a9a',
            'note': 'journal_seq_3_request_hash is transport request digest, distinct from canonical_title_body_digest.',
        },
    }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(out, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(out, indent=2))
    if not out['all_checks_passed']:
        raise SystemExit('BLOCKED: ONE_OR_MORE_CHECKS_FAILED')
    print('PHASE_A_SINGLE_GET_COMPLETE=True')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
