# ACCEPTANCE_AB1_2.md - LIVE ROUND-TRIP acceptance criteria

AB1.2 may start only after (a) ChatGPT independently reviewed AB1.1 and (b) the Owner explicitly approves, completes GITHUB_SETUP.md and confirms Request Review is ON and AI Credit Overages is OFF.

## Preconditions (all must be true)
- [ ] ChatGPT review of AB1.1 recorded; `SHA256SUMS.txt` re-verified (`python tools/gen_sha256.py --verify`) and offline suite re-run = PASS_ISOLATED.
- [ ] Dedicated private repo + 4 labels exist; PAT scoped as in GITHUB_SETUP.md; token only in env var.
- [ ] ChatGPT write access to Issues proven by a harmless manual probe (or manual issue creation accepted as limitation).
- [ ] `agentapi new-conversation --help` re-checked; Owner-approved executable path set; exact stdout/exit-code behaviour recorded.
- [ ] Exactly ONE task: `AB1-PING-001` (`echo_ping`, scope `echo` + `write:bridge_outbox`), TTL <= 2h, `max_attempts` 2.
- [ ] No automation/sidecar/schedule is created; the bridge is run manually once per poll by the Owner.

## Pass criteria (AB1.2 = PASS_LIVE only if ALL hold)
1. Issue created by an `allowed_issue_authors` login; bridge reads it via REST (Issues API only; every request to `/repos/<repo>/issues...`).
2. Exactly **one** agentapi conversation started (audit log shows one `dispatch_attempt`); argv contains no GitHub-derived text beyond task_id/nonce.
3. The agent writes `outbox/AB1-PING-001.result.json`; bridge validates schema, task_id, nonce, `echo_nonce`.
4. Exactly **one** result comment on the Issue containing the identical nonce; labels end at `bridge:awaiting-supervisor`.
5. Re-running the bridge 3 more times produces no new conversation and no new comment.
6. ChatGPT reads the comment via its own GitHub tool and confirms nonce equality **without Owner copy-paste**.
7. Audit log chain verifies; no secret shape (`ghp_`, `github_pat_`, `Bearer`, cookie, CSRF) in repo files, audit log, state, issue, comment or transcript.
8. No change to DATA ANALYST / AI CAD COPILOT; no extra files outside `state/ inbox/ outbox/ logs/`.
9. Zero paid API usage; Request Review still ON; Overages OFF; no Turbo; no ports/tunnels/Remote Control/Swarm.

## Outcome classes
* **PASS_LIVE** - all 9 hold.
* **PARTIAL** - bridge half works (e.g. issue read + dispatch OK but ChatGPT cannot read the comment, or manual issue creation required); list which criteria failed and why.
* **BLOCKED** - a precondition or permission is missing (no repo/token, ChatGPT lacks write, agentapi output unusable, agent refuses outbox write); stop, do not work around.

## Abort conditions (stop immediately, report)
Any second conversation, any comment duplicate, any secret shape in output, any request outside the approved repo, any permission prompt the Owner has not expected.

## Things AB1.2 must measure (unknown today)
agentapi stdout/exit codes and whether the call blocks; whether the agent honours AGENT_RULES.md and outbox-only writes under Request Review; real latency; whether `--model`/`--profile` can select the planned models (routing stays advisory until verified).
