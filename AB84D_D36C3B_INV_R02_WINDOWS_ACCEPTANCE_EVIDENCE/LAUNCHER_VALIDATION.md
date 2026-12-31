# LAUNCHER, WRAPPER & WINDOWS QUOTING VALIDATION (OFFLINE)

All checks executed offline in temporary directories; **no LIVE session was created and no TTL was started**.

## 1. Candidate Pinned Identifiers (R02)

- **Candidate Directory**: `D:\AI-SYSTEM\AB84D_D36C3B_INVENTORY_RECONCILIATION_R02`
- **`SHA256SUMS.txt` SHA-256 (`candidate_sha256`)**: `6c8c90e66db8a37a1a707739f688c2f314c2e2636a5a29236c7d97a471542bc5`
- **`final_runtime_entrypoints.py` SHA-256**: `2e52bbd9d4c5878c6377a95fc5c834375642d98ec1078789d49061c2ff890173`
- **`operational_lifecycle_hooks.py` SHA-256**: `f84ccc1aac1a8345a0c0d874fca77f04b64c432036a6883d51354eb22ac4af87`
- **Project UUID**: `7b27e1a8-2658-4eb5-906d-ea03721fb327`
- **Sidecar ID**: `ab84d-ready-probe-once`
- **Host Pin**: `language_server.exe` (`a8895eeba5c358b02ef369ce239e334aa4627b2a4e95763497b5242e098ebdee`)

## 2. CLI Arguments & Offline Validation Results

| Component | Test Case | Expected | Observed | Result |
| --- | --- | --- | --- | --- |
| `run_controller_operational.cmd` | 3 args (missing `<permit_id>`) | Exit `2` | Exit `2` | PASS |
| `run_controller_operational.cmd` | 5 args (extra arg) | Exit `2` | Exit `2` | PASS |
| `make_operational_wrapper.py` | Output encoding & line endings | Strict ASCII, no BOM, strict CRLF (no CRCRLF) | `ascii=True`, `no_bom=True`, `strict_crlf=True` | PASS |
| Pinned `.cmd` wrapper + spaces in paths | Path with spaces (`r02_space test_...\session dir`), no `AB84D_GITHUB_TOKEN` | Quoting preserved, reaches Python launcher, exits `1` with `MISSING_AB84D_GITHUB_TOKEN` | Exit `1`, stderr `MISSING_AB84D_GITHUB_TOKEN` | PASS |
| `launch_operational_watcher.py` | Unknown flag `--bad-flag` | Exit `1` (`INVALID_FLAG`) | Exit `1` (`INVALID_FLAG`) | PASS |
| `launch_operational_watcher.py` | Missing `<session_dir>` | Exit `1` (Usage) | Exit `1` | PASS |
| Permit ID Regex `^PRM-[A-Z0-9]{12,32}$` | Valid (`PRM-LIVE05INVR0201`, `PRM-A1B2C3D4E5F6`) vs Invalid (`PRM-SHORT`, lowercase, underscore, wrong prefix) | 2 valid, 4 rejected | 2 valid, 4 rejected | PASS |
| Grant Path Normalization | Windows `Path(ws)` backslashes vs project JSON forward slashes | Normalized via `.replace('\\','/').casefold()` | Verified in `platform_host_attestation.py:121-123` | PASS |

## 3. Unactivated Templates Included (`templates/`)

- `templates/START_OPERATIONAL_LIVE_R02_TEMPLATE.cmd.inactive`: Unactivated wrapper template pointing to R02 `run_controller_operational.cmd` with placeholder `<FRESH_SESSION_DIR>`, `<CUTOVER_EVIDENCE_JSON>`, `Asus-FPT`, and `<PRM-VALID_12_32_ALNUM>`.
- `templates/hooks.json.template`: Unactivated `.agents/hooks.json` template pointing to R02 `operational_lifecycle_hooks.py` (`post` and `stop` commands with Windows quoted paths).
- **Important**: Do NOT activate, copy into `.agents/hooks.json`, or run `prepare_operational_session.py` until Owner explicitly approves a new bounded LIVE session.
