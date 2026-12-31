# Message Protocol v1.0

Transport: one GitHub Issue per task. The Issue **body** holds exactly one fenced block:

````
```agent-bridge-task
{ ...task JSON... }
```
````

The bridge answers with **one** comment containing a marker and one `agent-bridge-result` block:

````
<!-- agent-bridge:result task_id=<id> nonce=<nonce> -->
```agent-bridge-result
{ ...result JSON... }
```
````

Strict parsing: exactly one block, <= 16 KB, JSON object, no duplicate keys, no NaN, **no unknown fields**, exact types (`bool`/`int` are not interchangeable).

## Task fields (all required)

| Field | Type | Rule |
|---|---|---|
| protocol_version | str | must be `"1.0"` |
| project_id | str | must equal configured project (else silently ignored) |
| task_id | str | `^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$`, unique forever |
| sender | str | must be in `allowed_senders` (self-declared, therefore *also* checked against the real GitHub issue author in `allowed_issue_authors`) |
| receiver | str | must equal `receiver_id` |
| nonce | str | `^[A-Za-z0-9]{8,64}$`, unique across tasks |
| task_type | str | one of config `task_types` |
| instructions | str | 1-4000 chars, scanned for injection |
| allowed_scope | list[str] | non-empty subset of the task type's `max_scope`; vocabulary: `echo`, `read:bridge_inbox`, `write:bridge_outbox`, `read:bridge_workspace` |
| model_preference | str \| null | advisory only; see ROUTING_POLICY.md; `turbo` forbidden |
| expected_output | str | 1-2000 chars, scanned |
| approval_required | bool | can only *raise* strictness (effective = message OR policy) |
| max_attempts | int | 1-10 and <= `max_attempts_cap` (3) |
| expires_at | str | `YYYY-MM-DDTHH:MM:SSZ`, in the future, <= `max_ttl_hours` (72h) |
| status | str | must be `"queued"` on submission |
| checkpoint | object | only `step` (int 0-1000) and `note` (<=500 chars, scanned) |

## Result fields (all required)

`protocol_version, project_id, task_id, nonce, sender, receiver, status, completed_at, model_actual, result, evidence, blocker`

* `status`: `completed | failed | blocked | rejected | expired` (agents may only set the first three; `rejected`/`expired` are produced by the bridge).
* `model_actual`: string or `null`. **Self-reported by the agent, not verified** by the bridge. `null` = not observed.
* `result`: object, string or null (<= 20 KB). `evidence`: <= 20 short strings. `blocker`: stable code or null.
* `echo_ping` + `completed` additionally requires `result.echo_nonce == nonce`.

## Validation order (first failure wins; only a stable code is reported, never attacker text)

schema -> version -> project -> receiver -> sender -> issue author -> status -> expiry -> ttl -> max_attempts cap -> task_type -> scope -> model preference -> injection scan.

Codes: `schema_invalid, version_unsupported, project_mismatch, receiver_mismatch, sender_not_allowed, author_not_allowed, bad_status, expired, ttl_too_long, limit_exceeded, task_type_unknown, scope_violation, model_pref_forbidden, injection_suspected, task_id_conflict, nonce_reuse`.

Silent (no comment, no label): `project_mismatch, receiver_mismatch, sender_not_allowed, author_not_allowed, task_id_conflict` - the issue may belong to someone else or an untrusted author.

## Task state machine

`new -> awaiting_approval | ready -> dispatching -> running -> completed | failed | expired`, with `retry` between dispatching/running and dispatching. The attempt counter is persisted **before** agentapi is called. Terminal results are published idempotently (remote marker scan + local flag).

Labels (configurable): `bridge:queued -> bridge:running -> bridge:awaiting-supervisor` (completed) or `bridge:failed` (failed/rejected/expired).
