# AB84D-R05-1-SESSION-PREP-R01

**Status:** `SESSION_PREP_R01_PASS_ISOLATED`  
**Checkpoint:** `D3.6c3b`  
**LIVE_AUTHORIZATION:** `DISABLED`  
**R05.1 Candidate Modified:** `False` (0 files modified, 0 lines changed)

## Overview

Isolated proposal-bound session preparation adapter (`prepare_proposal_bound_r05_session.py`) closing the session preparation blocker found in `AB84D-R05-1-FINAL-LIVE-PREFLIGHT-R01`:

- Reuses unmodified R05.1 modules directly from `D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1`.
- Opens canonical `provenance.db` strictly read-only (`mode=ro`, `PRAGMA query_only=ON`, `BEGIN DEFERRED`), verifies WAL mode, v3.0 schema, DB UUID, and Anchor pin (`TRUSTED_ANCHOR_PIN.json`).
- Reads a registered `RESERVED` proposal with zero prior admissions/handoffs and computes the full 256-bit proposal-to-plan binding (`compute_proposal_plan_binding_256`).
- Validates the resulting plan with unmodified `live_plan_proposal.validate_proposal()` and `verify_plan_binds_proposal(..., require_full_256_binding=True)`.
- Exclusively creates a fresh session directory inside `D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS` containing `authority.db` (`READY_NO_DISPATCH`, `permit=None`), `anchor.db`, `journal.db`, and `session_bundle_meta.json`.
- Issues **zero** Owner Permits, makes **zero** network/GitHub/AgentAPI/OneDrive calls, and performs **zero** canonical DB mutations.

## Prerequisites (Before Any Future Authorized Preparation Run)

1. Explicit Owner approval for creating the trusted authority root and preparing one bounded session.
2. Verified immutable R05.1 candidate directory (`SHA256SUMS.txt` SHA-256 `bf46c4342760d984e79b43eac2f560cce5d7074be1f2bbf095a64598724db3da`, `262/262` files, zero `__pycache__`).
3. Verified canonical `PROVENANCE_ANCHOR.json` (`4cbbcf36656f8d102611214a41a2cff93b45fbc4cbadb7acc74afc9c81018cd0`) and `TRUSTED_ANCHOR_PIN.json` (`f0693c7a10b3e424d27231a26200a3a9ec4590ec6a11f2c76fbda9f491b3ef9e`).
4. Target proposal already registered in canonical `provenance.db` with `state='RESERVED'`, non-expired `expires_at`, and zero rows in `admissions`/`handoff_sessions`.
5. Trusted authority root directory `D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS` created and non-symlink/non-reparse.
6. Fresh, non-existent `<SESSION_NAME>` directory directly under `D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS`.

## Trusted Authority Root Creation Command (NOT EXECUTED YET)

```powershell
New-Item -ItemType Directory -Path 'D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS'
```

## Exact Session Preparation Command (For Future Authorized Run)

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
& 'C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe' -B `
  'D:\AI-SYSTEM\AB84D_R05_1_SESSION_PREP_R01\prepare_proposal_bound_r05_session.py' `
  --session-dir 'D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS\<FRESH_SESSION_NAME>' `
  --proposal-task-id '<RESERVED_PROPOSAL_TASK_ID>' `
  --expected-candidate-manifest-sha256 'bf46c4342760d984e79b43eac2f560cce5d7074be1f2bbf095a64598724db3da'
```

## Key Artifact Hashes (SHA-256)

- `prepare_proposal_bound_r05_session.py`: `8d7a5da445c15c9b2f0fe7b82e5a57cf0ee9a53a0409d42e4675f7507495d196`
- `test_prepare_proposal_bound_r05_session.py`: `310b8e0cf55c8816ffa8bf692e3460e41f2e5ff3c3e6f1f12c729ce949d7d361`
- `test_prepare_proposal_bound_r05_session.log`: `2b39d550250c9bc3c50e4b0120792dabf6ef885b5639cd0ef83f2147fa62b292`
- `SOURCE_DIFF_SESSION_PREP_R01.patch`: `d7a6561bd724cabb1a0aa383bbe65886b9132fac69a5f2d8d6e29a6ec25513a6`
- R05.1 `SHA256SUMS.txt`: `bf46c4342760d984e79b43eac2f560cce5d7074be1f2bbf095a64598724db3da`
- R05.1 Candidate ZIP: `e12efb2b7eb84596434d7bee893d879f9e2bdae207447f99e8d87bd6c0c7ca5b`
- R04 Candidate ZIP: `a146d401c1c580e1efb8cadaa2512375b6b18cb73bfc7cd412c84eac29f06151`
- Production `provenance.db`: `31cc4d7a74c2328759a82a8b4c9c59c333b5a4b782e980262d546c822b4e97c5`
- Production `PROVENANCE_ANCHOR.json`: `4cbbcf36656f8d102611214a41a2cff93b45fbc4cbadb7acc74afc9c81018cd0`
- Production `TRUSTED_ANCHOR_PIN.json`: `f0693c7a10b3e424d27231a26200a3a9ec4590ec6a11f2c76fbda9f491b3ef9e`
