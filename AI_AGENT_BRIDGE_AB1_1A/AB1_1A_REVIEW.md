# AB1.1a — Independent offline patch

Original immutable archive: AI_AGENT_BRIDGE_AB1_1.zip; SHA-256 76984a3ba4948e11bdda483fc7b8e132251bcda1f9f8500fb6668e2f2c69dd0d.

Status: PASS_ISOLATED for offline patch on Linux only. Original 91 tests preserved byte-for-byte; 7 additional tests passed (98/98, 0 failures/errors/skips). No actual GitHub requests or agentapi execution. No credentials, no live polling, no deployment.

Changes:
- state.py: refresh state after acquiring OS lock; persistent lockfile, no time-based lock stealing. Linux flock branch tested; Windows msvcrt branch needs local verification. Do not run old and new Bridge versions concurrently. Lock covers Bridge.run_once; direct StateStore write callers must coordinate separately.
- bridge.py: recover NEW state without skipping approval; check expiry before reading result; persist terminal result before archiving; audit refresh and run_complete under lock.
- audit.py: refresh chain tip under state lock; not a cryptographically authenticated audit system.
- config.py: require valid bridge_github_login for live gate.
- agentapi_adapter.py: restrictive OS/context environment allowlist for subprocess; exclude configured PAT env name; no CSRF token or arbitrary secrets inherited. Real agentapi compatibility untested; if it requires more context, stop and verify supported authentication/launch method. Never print secrets or widen allowlist blindly. Environment filtering is not OS sandboxing.
- tests/test_ab11a_regressions.py: seven offline regression cases. Original reports/test_results.json and TEST_REPORT.md refer to historical AB1.1, not this patch.

Open gates before LIVE: Windows locking branch; actual GitHub private repository permissions, identity, and authenticated read/write; agentapi launch/output/model mapping; local workspace isolation and agent permission enforcement; crash after dispatch can leave uncertain outcome (use max_attempts=1 for POC, no automatic retry); cross-process approval/state writers and stale backups still require verification. Expired tasks reject results observed at or after expiry; may discard an earlier result collected late (intentional conservative policy). CLI poll remains blocked by design.

Quota policy for next POC: one harmless echo task, one attempt, no Claude/GPT-group model, no autonomous follow-up or scheduler. Require Owner-observed fresh 5h and weekly quota and verified model selection before dispatch. No verified programmatic quota interface or model mapping yet. If unknown, blocked; do not silently fall back to an unspecified model. This is a proposed operational gate, not an implemented automatic quota manager. No new paid usage. Preserve Request Review and AI Credit Overages OFF.

Do not overwrite the original workspace baseline. Extract this candidate into a separate review location; verify manifest before use. No real token in prompts or archive. No permission changes or GitHub setup authorized by this patch.
