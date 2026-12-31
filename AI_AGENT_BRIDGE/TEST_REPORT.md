# TEST_REPORT.md - AB1.1 offline results

**Verdict: `PASS_ISOLATED`** (91 tests, 0 failures, 0 errors, ~2 s). Raw data: [reports/test_results.json](reports/test_results.json). Re-run: `python tools/run_tests.py`.

> `PASS_ISOLATED` means: the bridge logic behaves correctly against **self-made mocks** (fake GitHub transport, fake agentapi runner, mock agent). It does **not** mean ChatGPT, GitHub or Antigravity have been connected. No live GitHub call and no real agentapi conversation were made.

## Isolation guarantees during the run
Every test patches `socket.socket.connect`, `socket.create_connection`, `subprocess.run` and `subprocess.Popen` to raise. Any network access or process spawn would have failed the suite. State/log/inbox/outbox files are written only to per-test temp directories.

## Required checks -> evidence
| Required check | Result | Tests (group) |
|---|---|---|
| Accept valid message | PASS_ISOLATED | T01 (2), T16 |
| Reject wrong schema | PASS_ISOLATED | T02 (8): missing/unknown fields, bool-vs-int, bad JSON, duplicate keys, NaN, 2 blocks, bad formats, bad version, non-`queued` status; bad issue goes through bridge once |
| Reject expired task | PASS_ISOLATED | T03 (4): expired, TTL too long, expires while awaiting approval, expires while running |
| Reject wrong project | PASS_ISOLATED | T04: rejected + silent via bridge |
| Reject unauthorised sender | PASS_ISOLATED | T04: declared sender, **real issue author**, receiver, PRs ignored |
| Reject out-of-scope operation | PASS_ISOLATED | T05 (5): unknown/path scopes, beyond type max, unknown task type, approval cannot be lowered, attempts cap |
| Prompt-injection / shell resistance | PASS_ISOLATED | T06 (9): 17 payloads (powershell, `&&`, override phrases, approval/Turbo/overage/port, CSRF/cookie exfil, curl, protected workspaces, backticks, `$()`, `../`, zero-width char, fullwidth homoglyphs, 250-char blob); injected issue never reaches adapter; attacker text not echoed; adapter argv contains none of `& \| < > ^ % " ! ` $ ;` or task text; unsafe ids/exe refused; `SubprocessRunner` refuses without explicit live flag |
| Duplicate task protection | PASS_ISOLATED | T07: repeated polls, label drift, same task_id new issue, task_id conflict, nonce reuse |
| Duplicate result protection | PASS_ISOLATED | T07: replayed outbox file, double publish via remote marker, crash between comment and state flag |
| State recovery after interruption | PASS_ISOLATED | T08 (8): restart mid-run, crash during dispatch (attempt counted), crash-loop bounded, publish outage flushed later, corrupt state -> `.bak`, both corrupt -> fail closed, leftover `.tmp`, lock |
| No agentapi call on empty queue | PASS_ISOLATED | T09 (3): empty, only-rejected/awaiting, queue read failure |
| No credential in logs | PASS_ISOLATED | T10 (8): fake `ghp_` token (from env provider) absent from every file, audit log, state, comments, argv even when the agent's result contains it (it is redacted); HTTP error bodies echoing the token; redactor patterns; config secret scanner; source/config contain no token shapes; audit has no instruction text |
| Stop at `max_attempts` | PASS_ISOLATED | T11 (4): invalid results (2 calls exactly), dispatch failures (3 calls exactly), agent `blocked` is terminal, result-validation matrix |
| Approval gate | PASS_ISOLATED | T12 (5) |
| Routing policy | PASS_ISOLATED | T13 (7): defaults, no unverified `--model`, overrides, turbo, verified needs mapping |
| GitHub client constraints | PASS_ISOLATED | T14 (8): repo not approved -> no request, missing token -> no request, host/port/scheme allowlist, pagination, label 404, Issues-API-only paths |
| Live gate closed | PASS_ISOLATED | T15 (4): `poll` exits BLOCKED(3), path-escape rejected, files only in state/inbox/outbox/logs |
| AB1-PING-001 Echo Nonce scenario | PASS_ISOLATED | T16; also `python -m agent_bridge.scenario` |

Groups: T01 2, T02 8, T03 4, T04 6, T05 5, T06 9, T07 8, T08 8, T09 3, T10 8, T11 4, T12 5, T13 7, T14 8, T15 4, T16 2 = 91.

## Defects found and fixed during testing (initial run: 4 failures)
1. **Real bug** - agent-supplied secrets reached `state/tasks.json` and the archived outbox file unredacted (only the published comment was masked). Fixed: result is redacted before persisting; archive keeps a redacted copy only.
2. **Real bug** - a task waiting for approval never expired (expiry was checked after the approval wait). Fixed: expiry checked first.
3. Test defects: audit-tamper test edited the wrong line; secret-shape source scan was too broad (flagged `token = ...` code). Corrected.

## What was NOT tested (PARTIAL / unverified)
* Real GitHub REST behaviour (rate limits, auth failures, abuse limits, real pagination/ETags). `FakeGitHub` encodes my understanding only.
* Real `agentapi new-conversation` stdout, exit codes, blocking behaviour, `--model/--profile` semantics, and that the agent honours `AGENT_RULES.md`.
* Whether ChatGPT can write Issues / comments on a private repo or trigger on comments.
* Concurrency beyond the simple lock file; Windows file-lock edge cases; non-UTC clock skew.
* Model routing against real models (all mappings unverified by design).
* Injection resistance of an actual LLM agent (regex layer tested only).
