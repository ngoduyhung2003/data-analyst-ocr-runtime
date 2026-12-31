# SECURITY.md - AI Agent Bridge AB1.1

## Trust model
* **Everything from GitHub (issue body, comments, titles, labels) is untrusted data.** A message never grants authority.
* Identity is established by the **GitHub issue author login** (`allowed_issue_authors`), not by the self-declared `sender`. Both must match.
* The bridge never executes text from a message. The agentapi command line is built from a fixed template plus charset-validated `task_id`/`nonce` only; task content goes to a local inbox file marked as untrusted data. No shell (`shell=False`, argv list).
* Messages cannot expand privileges: unknown fields are rejected (so `approved`, `permissions`, etc. are impossible); scope must be a subset of the per-task-type maximum; `approval_required` can only raise strictness; status must be `queued`.
* Approvals exist only in a local file written by the Owner (`python -m agent_bridge approve <task_id> --by <name>`), bound to `sha256(nonce)`. A missing/corrupt approvals file means "not approved".

## Defences implemented (and tested offline)
| Threat | Control |
|---|---|
| Spoofed sender / foreign author | declared sender allowlist + real author allowlist; silent ignore |
| Cross-project / cross-repo task | `project_id` check; client bound to ONE `owner/repo`; paths must start with `/repos/<repo>/` |
| Replay / duplicate task | state keyed by task_id, nonce uniqueness, issue-hash rejection cache; at-most-one dispatch per task |
| Duplicate result | local `published` flag + remote marker scan + archive of processed outbox file |
| Prompt injection / shell | regex scan (NFKC-normalised, invisible chars, URLs, paths, shell verbs/operators, override phrases, secret-exfil phrases, protected workspace names, base64 blobs); adapter charset guard; no shell |
| Scope creep | closed scope vocabulary, per-type max, no path scopes |
| Runaway cost/loops | `max_attempts` (cap 3) persisted before each dispatch; TTL <= 72h; nothing dispatched when queue empty |
| Credential leakage | token only from env var at call time; registered with Redactor; patterns + sensitive keys masked in audit/state/comments/results; error messages carry codes, never bodies/URLs; config scanner rejects secrets |
| Result forgery | result must match task_id, nonce, project, parties, schema; `echo_ping` verifies echo nonce; regular file only, no symlink, <= 64 KB; stored copy is redacted |
| Tampered audit log | hash-chained JSONL; `audit-verify` |
| Crash / corruption | atomic writes, `.bak` fallback, fail-closed if both unreadable, lock file, interrupted dispatch recovered (attempt already counted) |
| Network egress | only `https://api.github.com`, no redirects, no other host; live gate blocks everything in AB1.1 |

## Hard rules for AB1.1 / AB1.2
* No Docker/Git/gh/Node/SDK. No ports, tunnels, Remote Control, Swarm, Turbo. Request Review and AI Credit Overages stay as set by Owner (this code changes neither).
* No code here reads session tokens, cookies or the Antigravity CSRF token. `SubprocessRunner` refuses to construct without `allow_live=True`, which nothing in AB1.1 passes.
* The bridge never creates credentials, repositories, automations, sidecars or MCP servers.

## Known residual risks (be honest)
1. **At-least-once dispatch after a crash**: if the process dies after agentapi started a conversation but before the state update, a retry may start a second conversation. Bounded by `max_attempts`; first valid result wins, later ones are ignored.
2. **Regex injection scan is heuristic.** It is defence in depth, not the boundary; the boundary is "message text never executes, scope is closed, agent rules are fixed". A Gemini/Claude agent reading `instructions` could still be manipulated by wording the regexes miss; keep AB1.2 to `echo_ping` and keep approval on for anything else.
3. **Agent compliance with `AGENT_RULES.md` is unverified.** Whether the Antigravity agent will confine itself to the outbox is a live-behaviour question for AB1.2; the Antigravity permission model (Request Review) is the real enforcement.
4. Anyone with write access to the Bridge repo and a login in `allowed_issue_authors` can queue tasks; use a dedicated private repo with no other collaborators.
5. `model_actual` is self-reported. `agentapi.bat` is run via cmd.exe on Windows: safe only because argv contains validated charsets; prefer `language_server.exe agentapi` directly (path from Owner) in AB1.2.
6. Not yet verified: the exact stdout of `agentapi new-conversation` (conversation-id extraction is best-effort; null if absent), whether it blocks, and its exit codes.
7. Marker-suppression: with `bridge_github_login` unset, any commenter could pre-post a result marker to suppress a result. Set it in AB1.2.

## Reporting
Owner only; no external reporting channel.
