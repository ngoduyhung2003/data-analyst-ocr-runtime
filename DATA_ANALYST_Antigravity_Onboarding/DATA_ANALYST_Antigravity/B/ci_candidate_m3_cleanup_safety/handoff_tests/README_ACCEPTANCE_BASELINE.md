# M3 Cleanup & Evidence Safety — independent acceptance baseline
Date 2026-12-01. Master Timeline V2.0, Stage 3 / EXTRACTION.
Source ZIP: DATA_ANALYST_M3_NATIVE_INVENTORY_FIX.zip
SHA-256: 5fc4d373082f777ab443a4534ebea3bf05f73d0118323ea186c200b9f981356f
19/19 source manifest hashes verified locally. Corresponding source commit per prior handoff: 1dde0e9559941b680f7885db50b4f969107d3ac8 (not independently compared with GitHub in this turn).

Run `python3 check_cleanup.py /path/to/extracted/source` on Linux with Bash, Python3, coreutils, grep. The script invokes original runtime and packaging scripts in separate temporary directories. Docker, synthetic HTTP, mktemp, rm failure, grep failure are simulated. No real Docker, GitHub Actions, credentials, network or PDF. Synthetic token only. The summary is an acceptance baseline, not an OCR/security/runtime PASS. If the candidate changes its scanning mechanism or CLI, adapt fault injection and prove the fault actually occurred; do not treat a bypassed mock as a PASS. No source files are changed. Keep this test pack outside the source allowlist unless explicitly revising that allowlist and manifest.

## Acceptance gate to use with pending Antigravity task
- Preserve exact source baseline and narrow scope. Verify cleanup of test dependencies owned by runner or safe alternative with verified cleanup. No permission widening on runtime image or CI flags relaxation.
- Exact token scan must execute independently of cleanup result; distinguish match, clean, read/scan failure. Never print token. No artifact upload on uncertain scan, missing receipt, failure or known leak.
- Bind affirmative receipt to final evidence content, or verify exact token against final artifact contents without uploading the token. Reject modifications after scan, symlinks/nonregular files and forbidden types. Receipt/manifest must cover final content and avoid circular dependencies. Ensure no writes between final verification and upload other than tightly controlled manifest/metadata; scan those as well. No receipt from earlier runs.
- For this candidate conservative policy: no runtime scan => no upload (including early CI failure). If safe early diagnostic artifact is needed later, it requires a distinct explicit no-secret-generated proof and gate; do not silently allow it.
- Retain final fail-closed audit/runtime gate, 10 MB limit, existing hardened runtime configuration and existing test suites. Test fault paths and normal path. No VEX, M4 hardening or live CI in this task.
- Existing baseline failure evidence: 6 of 11 acceptance cases fail; this is not proof any previous artifact leaked a real secret.
- Once Agent returns patch, verify scope, source hashes, rerun adapted fault tests and regression, then supervisor decides whether to request user approval for a single CI run.
