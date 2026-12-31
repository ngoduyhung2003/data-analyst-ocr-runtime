"""Fixture-bound operational lifecycle hook handlers (OC-R01-E01).
Reuses legacy AB74_LIFECYCLE_PROBE_V3_2 validators and receipt formats without modifying legacy/
or hardcoding legacy slot.ROOT.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from metered_legacy_slot import slot
import AB74_LIFECYCLE_PROBE_V3_2 as life
from operational_dispatch import build_operational_prompt


def eligible(payload: dict[str, Any], root: Path) -> dict[str, Any]:
    life.require(isinstance(payload, dict), 'PAYLOAD_INVALID')
    life.require(payload.get('error') in (None, ''), 'TOOL_ERROR')
    paths = payload.get('workspacePaths')
    life.require(
        isinstance(paths, list) and len(paths) == 1 and isinstance(paths[0], str)
        and life.v2.norm(paths[0]) == life.v2.norm(str(root)),
        'WORKSPACE_MISMATCH',
    )
    inp = payload.get('lastUserInput')
    life.require(isinstance(inp, str), 'PROMPT_TYPE_INVALID')
    life.require(slot.path(root, life.MARK).is_file(), 'NO_ACTIVE_MARKER')
    m = life.active(root)
    expected_prompt = build_operational_prompt(workspace=Path(root), marker=m['marker'])
    life.require(
        inp == expected_prompt,
        'MARKER_PRESENT_PROMPT_MISMATCH' if ('AB74-' + m['marker']) in inp else 'PROMPT_MISMATCH',
    )
    try:
        cid = life.old.canonical_id(payload.get('conversationId'))
    except ValueError:
        raise life.Reject('ID_INVALID') from None
    return {**m, 'conversationId': cid}


def post(payload: dict[str, Any], root: Path) -> str:
    c = eligible(payload, root)
    tc = payload.get('toolCall')
    life.require(isinstance(tc, dict) and tc.get('name') == 'write_file', 'TOOL_MISMATCH')
    a = tc.get('args')
    life.require(isinstance(a, dict), 'ARGS_INVALID')
    life.require(
        isinstance(a.get('Path'), str) and life.v2.norm(a['Path']) == life.v2.norm(str(Path(root) / slot.OUT)),
        'PATH_MISMATCH',
    )
    life.require(a.get('Overwrite') is False or a.get('Overwrite') == 'false', 'OVERWRITE_INVALID')
    content = a.get('Content')
    life.require(isinstance(content, str) and len(content.encode()) <= 65536, 'CONTENT_INVALID')
    from agent_bridge.protocol import load_json_strict
    try:
        parsed = load_json_strict(content)
    except Exception:
        raise life.Reject('CONTENT_INVALID') from None
    r, digest = life.v2.result_digest(root)
    life.require(parsed == r, 'RESULT_MISMATCH')
    try:
        life.v2.same_or_put(root, life.ID, {**c, 'result_sha256': digest})
    except Exception:
        raise life.Reject('RECEIPT_CONFLICT') from None
    return 'POST_ACCEPTED'


def stop(payload: dict[str, Any], root: Path) -> str:
    c = eligible(payload, root)
    life.require(payload.get('fullyIdle') is True, 'NOT_FULLY_IDLE')
    life.require(payload.get('terminationReason') == life.DONE, 'TERMINATION_MISMATCH')
    life.require(payload.get('continuationActive') is False, 'CONTINUATION_NOT_FALSE')
    p = slot.path(root, life.ID)
    life.require(p.is_file(), 'POST_RECEIPT_MISSING')
    _, digest = life.v2.result_digest(root)
    expected = {**c, 'result_sha256': digest}
    life.require(slot.read_json(p) == expected, 'POST_RECEIPT_MISMATCH')
    try:
        life.v2.same_or_put(root, life.STOP, {**expected, 'fullyIdle': True, 'terminationReason': life.DONE})
    except Exception:
        raise life.Reject('RECEIPT_CONFLICT') from None
    return 'STOP_ACCEPTED'


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] not in ('post', 'stop'):
        raise SystemExit('Usage: operational_lifecycle_hooks.py <post|stop> <fixture_workspace>')
    mode, ws = sys.argv[1], Path(sys.argv[2])
    raw = sys.stdin.read(262145)
    if len(raw.encode('utf-8')) > 262144:
        raise SystemExit('PAYLOAD_TOO_LARGE')
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        raise SystemExit('PAYLOAD_PARSE_FAILED')
    fn = post if mode == 'post' else stop
    try:
        fn(payload, ws)
    except life.Reject as exc:
        raise SystemExit(str(exc))
    print('{}' if mode == 'post' else '{"decision":"stop"}', flush=True)
