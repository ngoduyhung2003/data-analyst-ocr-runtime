"""AB7.4b two-cycle bounded pilot. Not a daemon or reboot recovery.
prepare: local only; watch: Antigravity sidecar, no PAT; transport: GitHub only.
The old V3.2 post/stop hooks remain unchanged. No automatic retries.
Do not run old manual workers while this pilot is active.
"""
import argparse
import os
import re
import sys
import time
from pathlib import Path
import AB7_SLOT_WORKER as slot
import AB7_SLOT_RECYCLE as rec
import AB74_LIFECYCLE_PROBE_V3_2 as life
import AB74_LIFECYCLE_RELEASE as release

DIR = 'state/AB74_runtime_pilot'
NAMES = ('AB7-RUNTIME-001', 'AB7-RUNTIME-002')
WAIT = 300


def require(ok, code):
    rec.require(ok, code)


def p(root, name):
    return slot.path(root, DIR + '/' + name + '.json')


def put(root, name, value):
    from agent_bridge.util import dumps
    slot.new_file(p(root, name), dumps(value))


def read(root, name):
    return slot.read_json(p(root, name))


def wait_file(path, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while not path.exists():
        require(time.monotonic() < deadline, 'HANDSHAKE_TIMEOUT_NO_RETRY')
        time.sleep(.5)
    return path


def wait(root, name, timeout=WAIT):
    return slot.read_json(wait_file(p(root, name), timeout))


def empty(root):
    slot.rules_ok(root)
    require(not any(slot.path(root, f).exists() for f in (*rec.FILES, *release.LIFE_FILES)), 'ACTIVE_STATE_NOT_EMPTY')


def prepare(root):
    with rec.lock(root):
        empty(root)
        rec.inventory(root, slot.now())
        d = slot.path(root, DIR)
        require(not d.exists(), 'PILOT_ALREADY_PREPARED_NO_RESET')
        d.mkdir()
        put(root, 'prepared', {'version': 1, 'max_tasks': 2, 'mode': 'bounded_echo'})
    print('PILOT_PREPARED; NO_NETWORK; NO_AI', flush=True)


def check_prepared(root):
    require(read(root, 'prepared') == {'version': 1, 'max_tasks': 2, 'mode': 'bounded_echo'}, 'PILOT_NOT_PREPARED')


def check_arm(a, index):
    require(type(a) is dict and set(a) == {'issue', 'task_id', 'nonce'}, 'ARM_INVALID')
    require(type(a['issue']) is int and a['issue'] > 10 and a['task_id'] == NAMES[index-1] and isinstance(a['nonce'], str) and re.fullmatch('[a-f0-9]{32}', a['nonce']) is not None, 'ARM_INVALID')
    return a


def watch(root):
    check_prepared(root)
    empty(root)
    put(root, 'watch-started', {'version': 1})  # exclusive, persistent; never reset automatically
    print('PILOT_WATCHER_READY', flush=True)
    previous = None
    for i in (1, 2):
        a = check_arm(wait(root, f'arm-{i}'), i)
        require(previous is None or (a['issue'] > previous['issue'] and a['nonce'] != previous['nonce']), 'ARM_REPLAY')
        empty(root)
        put(root, f'ready-{i}', a)
        wait_file(slot.path(root, slot.IN))
        require(slot.read_json(slot.path(root, slot.CLAIM)) == a, 'ARM_CLAIM_MISMATCH')
        t = slot.validate(slot.read_json(slot.path(root, slot.IN))['task'], slot.config(root), slot.now())
        require(t['task_id'] == a['task_id'] and t['nonce'] == a['nonce'], 'ARM_TASK_MISMATCH')
        life.watch(root)  # exactly one dispatch; validates runtime project and lifecycle
        s = slot.read_json(slot.path(root, life.STOP))
        require(all(s.get(k) == v for k, v in a.items()), 'STOP_IDENTITY_MISMATCH')
        # After this atomic receipt, this watcher does not access any active slot
        # until the worker has released it and armed the next cycle.
        put(root, f'done-{i}', {'claim': a, 'stop': s})
        print('WATCH_CYCLE_DONE:', i, flush=True)
        require(wait(root, f'released-{i}') == a, 'RELEASE_ACK_MISMATCH')
        previous = a
    put(root, 'watch-finished', {'completed': 2})
    print('PILOT_WATCHER_DONE; TASKS: 2', flush=True)


def get_candidate(get, root, when, number, index, original):
    # The pilot is explicitly allowlisted by issue number, not a general queue.
    # Never hide comments for the selected issue. No other issue can be executed.
    def targeted(n=None):
        if n is not None:
            require(n == number, 'UNEXPECTED_ISSUE_READ')
            return get(n)
        return [x for x in get() if x.get('number') == number]
    item = original(targeted, root, when)
    require(item is not None and item[0] == number, 'PILOT_TASK_MISSING_OR_COMPLETED')
    _, t = item
    a = check_arm({'issue': number, 'task_id': t['task_id'], 'nonce': t['nonce']}, index)
    require(not any(d['issue'] == number or d['task_id'] == t['task_id'] or d['nonce'] == t['nonce'] for d in rec.inventory(root, when)), 'ARCHIVED_IDENTITY_REPLAY')
    return a, t


def transport(root, numbers):
    require(len(numbers) == 2 and all(type(n) is int and n > 10 for n in numbers) and numbers[0] < numbers[1], 'TWO_ORDERED_ISSUES_REQUIRED')
    with rec.lock(root):
        check_prepared(root)
        empty(root)
        put(root, 'transport-started', {'issues': list(numbers)})
        require(wait(root, 'watch-started') == {'version': 1}, 'WATCH_START_MISMATCH')
        original = slot.select
        get = rec.live_get()
        plans = [get_candidate(get, root, slot.now(), n, i, original) for i, n in enumerate(numbers, 1)]
        require(plans[0][0]['nonce'] != plans[1][0]['nonce'], 'PILOT_NONCE_REPLAY')
        for i, (a, expected) in enumerate(plans, 1):
            empty(root)
            n = a['issue']
            put(root, f'arm-{i}', a)
            require(wait(root, f'ready-{i}') == a, 'WATCH_READY_MISMATCH')
            def pinned(get, root, when):
                claim, task = get_candidate(get, root, when, n, i, original)
                require((claim, task) == (a, expected), 'PILOT_TASK_CHANGED')
                return n, task
            slot.select = pinned
            try:
                slot.transport(root)  # one POST, no retry; same Windows-tested transport
            finally:
                slot.select = original
            record = rec.reconcile(root, get, slot.now(), release=False)
            require(record is not None and all(record[k] == v for k, v in a.items()), 'ARCHIVE_IDENTITY_MISMATCH')
            done = wait(root, f'done-{i}', 180)
            require(done == {'claim': a, 'stop': slot.read_json(slot.path(root, life.STOP))}, 'WATCH_DONE_MISMATCH')
            # Not a forged --watcher-paused flag: watcher has returned from life.watch
            # and is now waiting exclusively for this cycle's release acknowledgement.
            release.release(root, get, slot.now(), n, record['comment_id'])
            empty(root)
            put(root, f'released-{i}', a)
            print(f'CYCLE_{i}: PASS; ISSUE: {n}; SLOT_EMPTY', flush=True)
        require(wait(root, 'watch-finished', 30) == {'completed': 2}, 'WATCH_FINISH_MISMATCH')
        put(root, 'transport-finished', {'completed': 2})
        print('RUNTIME_PILOT: PASS; TASKS: 2; NO_RETRY; STOP', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['prepare','watch','transport'])
    parser.add_argument('--issues', nargs=2, type=int)
    a = parser.parse_args()
    try:
        require(os.name == 'nt' and (slot.ROOT/'agent_bridge'/'protocol.py').is_file(), 'WRONG_WORKSPACE')
        require((a.mode == 'transport') == (a.issues is not None), 'INVALID_ARGUMENTS')
        sys.path.insert(0, str(slot.ROOT))
        if a.mode == 'prepare': prepare(slot.ROOT)
        elif a.mode == 'watch': watch(slot.ROOT)
        else: transport(slot.ROOT, a.issues)
        return 0
    except rec.Blocked as e:
        print('RUNTIME_PILOT: BLOCKED;', e.args[0], flush=True)
        return 3
    except Exception as e:
        print('RUNTIME_PILOT: BLOCKED;', type(e).__name__, flush=True)
        return 3

if __name__ == '__main__': sys.exit(main())
