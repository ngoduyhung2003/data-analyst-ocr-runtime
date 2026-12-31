# AB84D-LIVE-CALLBACK-TRANSPORT-PILOT-R01 — Offline remediation candidate R01.1

## Scope
This package contains a narrow offline-only correction to the callback artifact publisher.
It does not run the pilot, access OneDrive, contact the network, dispatch AgentAPI, modify
Runtime R04, or consume the Owner-approved publish attempt.

## Changes
1. The checksum filename is now exactly `<TASK_ID>.sha256`, matching Owner Approval.
2. Both files are created with exclusive `xb` mode; existing files are never overwritten.
3. If the second file creation or a subsequent readback fails during the running process,
   this invocation attempts to remove only files it created and only when their bytes still
   match this invocation's expected content.
4. Adds local readback checks for both the JSON and checksum file.
5. Rejects unsafe TASK_ID characters before deriving filenames.

## Important limitation
Two separate filesystem directory entries cannot be made crash-atomic by this implementation.
An abrupt process termination, OS crash, or power loss between the two creates may leave a
partial pair. Such a state must be treated as a blocker and inspected; no automatic retry
or overwrite is permitted. The remediation only provides exception-path rollback while the
process remains alive.

## Validation performed here
- Python syntax compilation: PASS for both files.
- Unit tests: 4/4 PASS, exit code 0.
- Tests cover exact filenames/hash, existing JSON collision, existing checksum collision
  with rollback of the newly created JSON, and unsafe TASK_ID rejection.
- Tests use temporary directories and import-time stubs for project modules. They do not
  exercise the full integrated pilot, Windows OneDrive sync, Cloud readback, or actual
  OneDrive publish.

## Required next step
Antigravity must integrate this candidate into the existing isolated pilot workspace,
run the complete offline regression with the real project dependencies and verified offline
guard, inspect the exact diff, then return evidence. Do not publish to OneDrive as part of
that task. The existing Owner approval remains unused and is not extended by this package.
