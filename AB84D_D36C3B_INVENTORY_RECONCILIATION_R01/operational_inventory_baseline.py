"""Operational Inventory Baseline for LIVE_BOUNDED sessions.
Preserves historical owner_review.check_inventory() for Issues #1-#16 verbatim,
and strictly validates reconciled Issue #17 (HISTORICAL_HALTED_ARTIFACT_LIVE_03_NON_DISPATCHABLE)
against pinned identity, state, and canonical content digests.
"""
import hashlib
import json
from pathlib import Path

from live_read_preflight import BASE, LOGIN
from owner_review import check_inventory as check_historical_inventory_16
from plan_protocol import digest, need

OPERATIONAL_BASELINE_PATH = Path(__file__).resolve().parent / 'operational_inventory_baseline.json'
OPERATIONAL_ISSUE_COUNT = 17
OPERATIONAL_MIN_NEW_ISSUE_EXCLUSIVE = 17

ISSUE_17_PIN = {
    'number': 17,
    'id': 7139564745,
    'url': BASE + '/issues/17',
    'repository_url': BASE,
    'author_login': LOGIN,
    'state': 'open',
    'comments': 0,
    'is_pull_request': False,
    'created_at': '2026-12-20T16:34:09Z',
    'title': '[TASK] AB7-AB84D-LIVE-658A09B64CE499E9-A',
    'task_id': 'AB7-AB84D-LIVE-658A09B64CE499E9-A',
    'body_sha256': '2e4faac701a8baa943cb90d0a975276221ca665d91996f57ef64b99c45eac19f',
    'canonical_title_body_digest': '8a009f8b0c94609f201b3dad72b3768d1d3c775b5ab283e315b0ee1953a78ac4',
    'classification': 'HISTORICAL_HALTED_ARTIFACT_LIVE_03_NON_DISPATCHABLE',
}


def load_operational_inventory_baseline() -> dict:
    need(OPERATIONAL_BASELINE_PATH.is_file(), 'OPERATIONAL_BASELINE_MISSING')
    data = json.loads(OPERATIONAL_BASELINE_PATH.read_text(encoding='utf-8'))
    need(
        type(data) is dict
        and data.get('expected_issue_count') == OPERATIONAL_ISSUE_COUNT
        and data.get('min_new_issue_exclusive') == OPERATIONAL_MIN_NEW_ISSUE_EXCLUSIVE
        and data.get('repository_url') == BASE,
        'OPERATIONAL_BASELINE_SCHEMA',
    )
    arts = data.get('reconciled_historical_artifacts')
    need(type(arts) is list and len(arts) == 1 and type(arts[0]) is dict, 'OPERATIONAL_BASELINE_ARTIFACTS')
    a17 = arts[0]
    for k, v in ISSUE_17_PIN.items():
        need(a17.get(k) == v, 'OPERATIONAL_BASELINE_PIN_MISMATCH')
    return data


def check_operational_inventory(rows, plan) -> dict:
    """Validate live operational repository inventory (Issues #1-#16 + reconciled Issue #17)."""
    baseline = load_operational_inventory_baseline()
    need(type(rows) is list and len(rows) == OPERATIONAL_ISSUE_COUNT, 'OPERATIONAL_CHECKPOINT_COUNT_CHANGED')
    nums = [x.get('number') for x in rows if type(x) is dict]
    need(len(nums) == OPERATIONAL_ISSUE_COUNT and set(nums) == set(range(1, OPERATIONAL_ISSUE_COUNT + 1)), 'OPERATIONAL_CHECKPOINT_SEQUENCE_CHANGED')

    # 1. Preserve 100% of historical Issues #1-#16 validations unchanged.
    hist_16 = [x for x in rows if x['number'] <= 16]
    check_historical_inventory_16(hist_16, plan)

    # 2. Strictly validate Issue #17 (LIVE_03 historical HALT artifact, non-dispatchable).
    r17 = next(x for x in rows if x['number'] == 17)
    need(
        r17.get('id') == ISSUE_17_PIN['id']
        and r17.get('repository_url') == ISSUE_17_PIN['repository_url']
        and r17.get('url') == ISSUE_17_PIN['url']
        and 'pull_request' not in r17
        and type(r17.get('user')) is dict
        and r17['user'].get('login') == ISSUE_17_PIN['author_login'],
        'OPERATIONAL_CHECKPOINT_17_IDENTITY',
    )
    need(
        r17.get('state') == ISSUE_17_PIN['state']
        and type(r17.get('comments')) is int
        and r17['comments'] == ISSUE_17_PIN['comments']
        and r17.get('created_at') == ISSUE_17_PIN['created_at'],
        'OPERATIONAL_CHECKPOINT_17_STATE',
    )
    title = r17.get('title')
    body = r17.get('body')
    need(type(title) is str and type(body) is str, 'OPERATIONAL_CHECKPOINT_17_CONTENT')
    body_sha = hashlib.sha256(body.encode('utf-8')).hexdigest()
    canon_digest = digest({'title': title, 'body': body})
    need(
        title == ISSUE_17_PIN['title']
        and body_sha == ISSUE_17_PIN['body_sha256']
        and canon_digest == ISSUE_17_PIN['canonical_title_body_digest'],
        'OPERATIONAL_CHECKPOINT_17_CONTENT',
    )

    # 3. Ensure fresh plan steps never collide with Issue #17 task_id or nonce.
    txt17 = title + '\n' + body
    for step in plan['steps']:
        need(
            step['task_id'] != ISSUE_17_PIN['task_id']
            and step['task_id'] not in txt17
            and step['nonce'] not in txt17,
            'PROPOSAL_COLLISION',
        )

    return {
        'baseline_id': baseline['baseline_id'],
        'issue_count': OPERATIONAL_ISSUE_COUNT,
        'min_new_issue_exclusive': OPERATIONAL_MIN_NEW_ISSUE_EXCLUSIVE,
        'issue_17_classification': ISSUE_17_PIN['classification'],
    }
