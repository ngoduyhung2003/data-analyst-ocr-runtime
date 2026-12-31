# DATA ANALYST — IR SOURCE ROUTING R02
Date: 23/12/2026 (Vietnam) | Task: RES-DA-IRX-SOURCE-ROUTING-R02
## Decision for review
**PASS_ISOLATED_CANDIDATE / LIVE_REGISTRY_PARTIAL / B3_INTEGRATION_BLOCKED.**
This is the offline R02 research candidate, not the production provider. Master Timeline V2.0 and Project Instructions V3.3 unchanged. No regression of historical scoped PASS. Do not dispatch Work B3 yet.
## What is actually new
- Content-addressed synthetic registry with separate directory/source pins, exact raw-byte verification, per-record time/freshness, legal identity and instance-bound provenance; no live configuration switch.
- A replayable minimal clone of actual pinned G2B1Adapter R02_C01: preclaim and prewrite identity fence, lease-bound resolver, current-journal checks. The original baseline is untouched. Existing journals are blocked for reconciliation, not auto-recovered by this clone.
- Actual historical HNX raw captures re-parsed for VHE, TIG, CEO, and CEO disclosure chain. All three records remain QUARANTINE; no independent legal registration ID/current directory or real authority binding. No fresh fetch of HNX or PDFs.
- HOSE/UPCoM remain unsupported for automatic admission. Prior discovery sources are preserved in baseline/docs/SOURCE_DISCOVERY.md and audit/INDEPENDENT_ADVERSARIAL_AUDIT_REPORT.md. Do not use page path or indexed excerpt as registry proof.
- No external IO in test entry point. "FOUND"/"VERIFIED" is solely the legacy synthetic fixture contract, not verified real-world source or financial data. All mock evidence rows remain PENDING.
## Reproduction
Requires Node v24 (tested 24.24.0) and Python 3.12 (tested 3.12.16), standard libraries only. Execute in a fresh disposable directory, not a GAS project. No pip, npm, credentials, or internet.
    python src/verify_inputs.py
    python src/replay_history.py
    node test/r02.js
    cd baseline && node test/run.js && cd ..
    node audit/independent_tests.js baseline
    python src/replay_legacy.py
To replay the adapter diff: python src/generate_adapter.py. Compare generated file and docs/adapter.patch against manifest. Do not deploy .
Results: 48/48 new targeted tests incl actual cloned adapter + mock stores. Original 31/31 R01, 130/130 original R02_C01 (these two tests run original code, not the clone), 10/10 mandatory and 3/3 compatibility replays; 12/12 R01 gap reproductions are diagnostic, NOT R02 acceptance. All exit 0. Historical replay 3 profiles / 1 chain / 2 links. See results/.
Private project evidence: nested historical captures and metadata contain project-specific identifiers, do not publish or send to external workers. Common credential pattern scan is not a guarantee no sensitive information exists.
Read docs/CONTRACT_R02.md, docs/ERROR_REGISTRY_R02.md, docs/HANDOVER_TO_MASTER_SUPERVISOR.md. Manifest SHA256SUMS.txt covers all files except itself. No cost or production change.
