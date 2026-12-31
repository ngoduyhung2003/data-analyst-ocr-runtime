# G2_B1_ADAPTER_R02_C01 — Offline Candidate Package (Targeted Correction R01)

- **Classification**: `PASS_ISOLATED` (130/130 offline suite cases + 3/3 unmodified Supervisor regression cases PASS; **NOT** `PASS_SANDBOX`, **NOT** `PASS_PRODUCTION_RUN`).
- **Design reference**: `DATA_ANALYST_G2_B1_INTEGRATION_DESIGN_R02.md` (SHA-256 `37bb1df2a0700d208e7553b2b067dc1cc559843ae4f80191125cfd8b01cc11e1`).
- **Pinned baseline**: `baseline/BIntegrationSandbox.core.gs` (lines 1–246, unmodified, SHA-256 `0fd9df013f6e8027be1af6851def334f3e38e91fdf6c071bc2767e24a82928ed`).
- **Supersedes**: `DATA_ANALYST_G2_B1_ADAPTER_R02_CANDIDATE.zip` (SHA-256 `807594de45c36798a70bd90e099abd4b54092080b4a806f4c4d112250d0f6663`) with targeted fixes for `DEFECT-01`, `DEFECT-02`, and `DEFECT-03`.

## Reproducible Offline Test Command
From the extracted candidate root (using Node.js >= 18; tested on portable Node.js `v24.24.0` win-x64, SHA-256 `48d1892809ac34d21aed7b21b3fbf6d6a4273b34a6637215e02f2d8fcefcb38e`, zero npm dependencies, zero network):

```powershell
<path-to-node.exe> test\run_tests.js
```

## Package Contents
- `baseline/BIntegrationSandbox.core.gs` — Exact pinned historical core excerpt (untouched).
- `src/G2B1Adapter.gs` — Minimal versioned R02 adapter (`daG2B1Step_` and pure helpers).
- `test/` — Fake dependencies (`fakes.js`), loader/harness/util, test suites `cases_A.js`–`cases_G.js`, runner `run_tests.js`.
- `results/test_run.log`, `results/test_results.json`, `results/supervisor_regression.log` — Real execution logs and per-case JSON results (130/130 suite + 3/3 Supervisor PASS).
- `docs/DIFF_AND_REUSE.md`, `docs/candidate.patch`, `docs/r02_to_c01.patch` — Exact diffs (0 baseline edits, minimal R02→C01 diff) and function reuse inventory.
- `docs/NODE_RUNTIME_RECORD.md` — Portable Node.js v24.24.0 provisioning & verification record.
- `docs/BASELINE_HASHES.txt` — Pinned input & baseline SHA-256 hashes.
- `docs/REGRESSION_MATRIX.md` — Group A–G test matrix and distinction from historical 6/6 LIVE SANDBOX.
- `docs/LIMITATIONS.md` — Fake-store atomicity limits and unsupported cases.
- `docs/SANDBOX_INTEGRATION_PREFLIGHT.md` — Section 9 gates for Work B3.
- `docs/ROLLBACK.md` — Code rollback vs data reconciliation guide.
- `SHA256SUMS.txt` — SHA-256 manifest of all files in this candidate.
