"""Operational Inventory Baseline for LIVE_BOUNDED sessions.
Preserves historical owner_review.check_inventory() for Issues #1-#16 verbatim,
and strictly validates reconciled Issues #17, #18, and #19 (non-dispatchable historical HALT artifacts)
against pinned identity, state, and canonical content digests.
"""
import hashlib
import json
from pathlib import Path

from live_read_preflight import BASE, LOGIN
from owner_review import check_inventory as check_historical_inventory_16
from plan_protocol import digest, need

OPERATIONAL_BASELINE_PATH = Path(__file__).resolve().parent / 'operational_inventory_baseline.json'
OPERATIONAL_ISSUE_COUNT = 19
OPERATIONAL_MIN_NEW_ISSUE_EXCLUSIVE = 19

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


ISSUE_18_PIN = {'number': 18, 'id': 7147732332, 'url': 'https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-queue/issues/18', 'repository_url': 'https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-queue', 'author_login': 'ngoduyhung2003', 'state': 'open', 'comments': 0, 'is_pull_request': False, 'created_at': '2026-12-21T03:59:35Z', 'title': '[TASK] AB7-AB84D-LIVE-7555A2FB91581287-A', 'task_id': 'AB7-AB84D-LIVE-7555A2FB91581287-A', 'body_sha256': '4b8299dbc0c559f6125cda23e130471fef6172b782ee316e205f1d7d486bc03b', 'canonical_title_body_digest': '839c926cee9e3f416f818f2b64b9064247838ab44cd0232bf5784d26c06409b3', 'classification': 'HISTORICAL_HALTED_ARTIFACT_LIVE_04C_NON_DISPATCHABLE'}

ISSUE_19_PIN = {'number': 19, 'id': 7155373302, 'url': 'https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-queue/issues/19', 'repository_url': 'https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-queue', 'author_login': 'ngoduyhung2003', 'state': 'open', 'comments': 0, 'is_pull_request': False, 'created_at': '2026-12-21T11:55:16Z', 'title': '[TASK] AB7-AB84D-LIVE-D4A8E9F0DDE7C76A-A', 'task_id': 'AB7-AB84D-LIVE-D4A8E9F0DDE7C76A-A', 'body_sha256': '38611be85e487dfc0c5732f47668958828a30a06c50d7c53e760a00366b2e0aa', 'canonical_title_body_digest': '7baceae74b0d8c0a7138596e7319d037f9b9077087ea5ee34d07feceacaf3af2', 'classification': 'HISTORICAL_HALTED_ARTIFACT_LIVE_05_NON_DISPATCHABLE'}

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
    need(type(arts) is list and len(arts) == 3 and all(type(a) is dict for a in arts), 'OPERATIONAL_BASELINE_ARTIFACTS')
    a17 = arts[0]
    for k, v in ISSUE_17_PIN.items():
        need(a17.get(k) == v, 'OPERATIONAL_BASELINE_PIN_MISMATCH')
    for k, v in ISSUE_18_PIN.items():
        need(arts[1].get(k) == v, 'OPERATIONAL_BASELINE_PIN_MISMATCH')
    for k, v in ISSUE_19_PIN.items():
        need(arts[2].get(k) == v, 'OPERATIONAL_BASELINE_PIN_MISMATCH')
    return data


def check_operational_inventory(rows, plan) -> dict:
    """Validate live operational repository inventory (Issues #1-#16 + reconciled Issues #17, #18, and #19)."""
    baseline = load_operational_inventory_baseline()
    need(type(rows) is list and len(rows) == OPERATIONAL_ISSUE_COUNT, 'OPERATIONAL_CHECKPOINT_COUNT_CHANGED')
    nums = [x.get('number') for x in rows if type(x) is dict]
    need(len(nums) == OPERATIONAL_ISSUE_COUNT and set(nums) == set(range(1, OPERATIONAL_ISSUE_COUNT + 1)), 'OPERATIONAL_CHECKPOINT_SEQUENCE_CHANGED')

    # 1. Preserve 100% of historical Issues #1-#16 validations unchanged.
    hist_16 = [x for x in rows if x['number'] <= 16]
    check_historical_inventory_16(hist_16, plan)

    for pin in (ISSUE_17_PIN, ISSUE_18_PIN, ISSUE_19_PIN):
        # 2. Strictly validate each reconciled non-dispatchable HALT artifact.
        row = next(x for x in rows if x['number'] == pin['number'])
        need(
            row.get('id') == pin['id']
            and row.get('repository_url') == pin['repository_url']
            and row.get('url') == pin['url']
            and 'pull_request' not in row
            and type(row.get('user')) is dict
            and row['user'].get('login') == pin['author_login'],
            f"OPERATIONAL_CHECKPOINT_{pin['number']}_IDENTITY",
        )
        need(
            row.get('state') == pin['state']
            and type(row.get('comments')) is int
            and row['comments'] == pin['comments']
            and row.get('created_at') == pin['created_at'],
            f"OPERATIONAL_CHECKPOINT_{pin['number']}_STATE",
        )
        title = row.get('title')
        body = row.get('body')
        need(type(title) is str and type(body) is str, f"OPERATIONAL_CHECKPOINT_{pin['number']}_CONTENT")
        body_sha = hashlib.sha256(body.encode('utf-8')).hexdigest()
        canon_digest = digest({'title': title, 'body': body})
        need(
            title == pin['title']
            and body_sha == pin['body_sha256']
            and canon_digest == pin['canonical_title_body_digest'],
            f"OPERATIONAL_CHECKPOINT_{pin['number']}_CONTENT",
        )

        # 3. Ensure fresh plan steps never collide with either historical task_id or nonce.
        txt = title + '\n' + body
        for step in plan['steps']:
            need(
                step['task_id'] != pin['task_id']
                and step['task_id'] not in txt
                and step['nonce'] not in txt,
                'PROPOSAL_COLLISION',
            )

    return {
        'baseline_id': baseline['baseline_id'],
        'issue_count': OPERATIONAL_ISSUE_COUNT,
        'min_new_issue_exclusive': OPERATIONAL_MIN_NEW_ISSUE_EXCLUSIVE,
        'issue_17_classification': ISSUE_17_PIN['classification'],
        'issue_18_classification': ISSUE_18_PIN['classification'],
        'issue_19_classification': ISSUE_19_PIN['classification'],
    }
