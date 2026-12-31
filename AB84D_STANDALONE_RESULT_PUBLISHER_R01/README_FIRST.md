# AB84D-STANDALONE-RESULT-PUBLISHER-R01

Checkpoint D3.6c3b / Milestone 8. PASS_ISOLATED, LIVE/DISPATCH DISABLED.
This package is a standalone, fixed-task candidate for transport of the supplied
AB84D-R053-MANIFEST-INTEGRITY-R01 Antigravity report, not a new execution of that
task. Normalized report fields were transcribed from the Owner's chat; the
publisher cannot attest the underlying Windows files. No R05.3 files are imported
or changed. No operational authority, operational ACK or Worker dispatch exists.

## Offline use
Python standard library only. In an isolated directory:
    python -B -m unittest -v test_standalone_result_publisher
    python -B standalone_result_publisher.py reported_manifest_result.json
The default CLI renders/validates locally and emits only the envelope digest.
The test suite uses synthetic issue 999 and in-memory fake HTTP responses,
not actual GitHub. The HTTP adapter is tested with mocked connections.

## Future publication (NOT authorized or executed in R01)
A separate Owner approval must specify one dedicated non-operational Issue
number and immutable GitHub issue ID in private repo
ngoduyhung2003/ai-agent-bridge-proposals (1507366094).
Issue title: [NON-OPERATIONAL RESULT] AB84D-R053-MANIFEST-INTEGRITY-R01
The exact issue body is the single JSON line in dedicated_issue_contract.json
(without its terminal newline). Do not use Issue #5 or any operational issue.
Use a fine-grained proposals-only PAT, Issues read/write, no other repository
or workflow/admin authority. Token is not read during offline mode; future
Windows personal foreground console uses getpass with echo fallback rejected.
Never place the token in command arguments, files, chat or logs. Revoke when
the separately approved operation is over. No credential vault or unattended
credential mechanism has been established.

After explicit later authorization, the CLI supports --issue-number,
--issue-id and --confirm-result-publication. It demands a second typed
foreground confirmation, then hidden PAT input. No automatic retry, redirect
or pagination. Maximum 4 GETs and 1 POST comment; zero Issue creation. Verify
repo identity, issue ID/number/title/body/author/open/unlocked state and comment
inventory before posting. Require exact body, author, issue URL, comment URL,
ID, updated_at on readback. A matching comment is a duplicate, otherwise stop.
If POST or its readback is ambiguous, preserve ledger, stop, require separate
read-only reconciliation. Never delete/reset the ledger to retry.

## Boundaries
The single-task reservation in %LOCALAPPDATA%/AB84D/standalone-result-publisher-r01/attempts.db
is durable SQLite (FULL synchronous) on one trusted host with cooperative local
access; not an independent hardware trust boundary. It prevents two concurrent
instances sharing that directory and prevents replay after interrupted POST
reservation. It does NOT prevent another host, a different state directory,
manual GitHub mutations, or same-user/administrator tampering. GitHub comment
creation does not provide a demonstrated atomic cross-host check-and-post
contract. Use one designated publisher and no concurrent external writer.
A duplicate receipt is not evidence of original Worker authorship.
The issued envelope says REPORTED_NOT_INDEPENDENTLY_VERIFIED and is not the
synthetic-only registry contract or a production ingestion authorization.
Automation integration needs an explicitly approved receiving contract for
non-operational report results; do not append to SYNTHETIC_ONLY registry.
Windows CLI, actual PAT permissions, external GitHub request/response and
Supervisor automatic ingestion of this envelope remain unexecuted.
