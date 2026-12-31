"""AB1-PING-001 offline scenario (Echo Nonce). Mocks only: fake GitHub, fake agentapi.

Run:  python -m agent_bridge.scenario
Prints the step trace and ends with 'SCENARIO RESULT: PASS_ISOLATED' or FAIL.
This proves ONLY the isolated logic. It does NOT prove ChatGPT/GitHub/Antigravity
connectivity.
"""
import json
import sys

from .mocks import FAKE_TOKEN, make_env, make_task, task_body


def run(verbose=True):
    env = make_env()
    trace = []

    def log(msg):
        trace.append(msg)
        if verbose:
            print(msg)

    task = make_task(now=env.clock.now())
    env.gh.add_issue(1, task_body(task))
    log("1. Supervisor (mock) opened Issue #1 label=%s" % env.gh.label_names(1))

    s1 = env.bridge.run_once()
    log("2. run_once #1 -> %s ; labels=%s ; agentapi calls=%d" % (
        s1, env.gh.label_names(1), len(env.runner.calls)))
    s2 = env.bridge.run_once()
    log("3. run_once #2 -> %s ; labels=%s" % (s2, env.gh.label_names(1)))
    s3 = env.bridge.run_once()
    log("4. run_once #3 (idempotency) -> %s ; agentapi calls=%d" % (s3, len(env.runner.calls)))

    comments = env.gh.bridge_comments(1)
    ok = (
        len(comments) == 1
        and env.gh.label_names(1) == ["bridge:awaiting-supervisor"]
        and len(env.runner.calls) == 1
        and task["nonce"] in comments[0]["body"]
        and FAKE_TOKEN not in json.dumps(env.gh.comments)
    )
    st = env.state.get(task["task_id"])
    log("5. state=%s attempts=%d result_status=%s published=%s" % (
        st["status"], st["attempts"], st["result_status"], st["published"]))
    log("   argv (no shell): %s" % (env.runner.calls[0][:2],))
    log("SCENARIO RESULT: " + ("PASS_ISOLATED" if ok else "FAIL"))
    return ok


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
