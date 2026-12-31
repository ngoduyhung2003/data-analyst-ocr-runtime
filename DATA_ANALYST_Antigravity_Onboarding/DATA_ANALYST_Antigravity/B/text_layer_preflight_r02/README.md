# DATA ANALYST — PDF Text-Layer Preflight Core (`TEXT_LAYER_PREFLIGHT_R02`)

- **Project:** DATA ANALYST — Master Timeline V2.0, Giai đoạn 3 (Luồng B / EXTRACTION)
- **Candidate Status:** **`PASS_ISOLATED`** *(31/31 automated tests PASS: 21/21 R01 regression + 10/10 R02 negative isolation & fail-closed tests; NOT `PASS_SANDBOX`, NOT `PASS_PRODUCTION_RUN`; no `DOCUMENT_ACCESS` or `FINANCIAL_VERIFICATION` advancement)*
- **Date:** 2026-12-19
- **Baseline:** Derived directly from verified `TEXT_LAYER_PREFLIGHT_R01` (`SHA-256 063a287d0c5ca504844f18b73f5264a7165742c085a3adf9151a35fe1305df0a`, `20/20` manifest PASS).

---

## 1. Exact Scope of R01 → R02 Change

**Zero changes** to `classifier.py`, `extractor.py`, `config.py`, `models.py`, `structure.py`, `__init__.py`, `requirements.lock`, or output JSON schema (`pdf-text-layer-preflight-v1`). All 7 files are verified byte-identical to R01 (see `evidence/r01_to_r02_unchanged_hashes.json`).

**Modified source file (1 file only — see `DIFF_R01_TO_R02.patch`):**
- `src/pdf_text_layer_preflight/runner.py`:
  1. **Removed untrusted `PYTHONPATH` and `PYTHONHOME` inheritance** from `_minimal_child_env()` (only `PATH`, `SYSTEMROOT`, `WINDIR`, `TEMP`, `TMP` are inherited; `PYTHONNOUSERSITE=1`, `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUTF8=1` are set explicitly).
  2. **Enabled Python Isolated Mode (`-I`)** in `run_preflight_isolated()` (`python -I <abs_runner.py> ...`), blocking all `PYTHON*` environment variables, user site-packages, and CWD/script-dir `sys.path` injection. Preserves venv symlink paths via `os.path.abspath(...)` instead of `.resolve()`.
  3. **Pinned neutral empty working directory (`cwd`)** per subprocess invocation using `tempfile.TemporaryDirectory`, eliminating CWD module shadowing.
  4. **Added `verify_runtime_origin()`** in child startup: asserts `sys.flags.isolated == 1`, `site.ENABLE_USER_SITE is False`, `pypdf.__version__ == "7.4.2"`, `pypdf.__file__` inside `sys.prefix`, and `pdf_text_layer_preflight.__file__` inside the verified `src` directory. Exits with code `86` (`SUBPROCESS_DEPENDENCY_VERIFICATION_FAILED`) on mismatch.
  5. **Added fail-closed stdout validation (`_validate_subprocess_payload()`)**: catches malformed JSON (`SUBPROCESS_INVALID_JSON_OUTPUT`), missing schema keys, tampered `verification_status != "NOT_PERFORMED"`, or unexpected `parser` identity (`SUBPROCESS_DEPENDENCY_VERIFICATION_FAILED`).

---

## 2. Reproducible Verification Commands

```powershell
# Using the existing isolated venv (pypdf==7.4.2 locked via requirements.lock)
$env:PYTHONDONTWRITEBYTECODE = "1"

# 1. Run full 31-test suite (21 R01 regression + 10 R02 negative isolation/fail-closed tests)
.\B\text_layer_preflight_r01_env\Scripts\python.exe .\tests\run_benchmark_and_audit.py

# 2. Print live isolated child runtime & dependency origin JSON
.\B\text_layer_preflight_r01_env\Scripts\python.exe -I .\src\pdf_text_layer_preflight\runner.py `
    --print-runtime-origin --expected-src-dir .\src --subprocess-flag
```

---

## 3. Observed Test & Origin Evidence Summary

- **Automated Tests (`evidence/test_run_raw.log`):** **`31 / 31 PASS`** (`0` failures, `0` errors):
  - `21 / 21` R01 synthetic regression tests unchanged (`TEXT_CLEAN`, Vietnamese Unicode, `IMAGE_SCAN`, `MIXED`, truncated/corrupt, encrypted, resource/decompression bomb limits, garbled/mojibake/borderline text, cyclic XObject).
  - `10 / 10` R02 negative & fail-closed tests:
    - `test_r02_01`: `PYTHONPATH` module shadowing (`pypdf.py` + `pdf_text_layer_preflight.py`) blocked.
    - `test_r02_02`: `PYTHONHOME` contamination blocked.
    - `test_r02_03`: `PYTHONUSERBASE` / user site-packages contamination blocked.
    - `test_r02_04`: CWD module shadowing blocked via neutral empty temp `cwd` + `-I`.
    - `test_r02_05`: Combined contamination probe verifies `isolated_mode=true`, `site_enable_user_site=false`, verified `pypdf_origin` inside `sys_prefix`, verified `package_origin` inside `src`, neutral `cwd`.
    - `test_r02_06` & `test_r02_07`: Malformed JSON, missing keys, and tampered `verification_status="VERIFIED"` fail closed with `SUBPROCESS_INVALID_JSON_OUTPUT`.
    - `test_r02_08` & `test_r02_09`: Wrong dependency version in child or stdout fails closed with `SUBPROCESS_DEPENDENCY_VERIFICATION_FAILED`.
    - `test_r02_10`: Classification parity between `run_preflight_isolated` and in-process `preflight_pdf` confirmed across all 6 core archetypes.
- **Dependency Origin Evidence (`evidence/dependency_origin_evidence.json`):**
  - `pypdf==7.4.2` loaded strictly from `...\B\text_layer_preflight_r01_env\Lib\site-packages\pypdf\__init__.py`.
  - `isolated_mode=true`, `no_user_site=true`, `site_enable_user_site=false`, `verified=true`, `failures=[]`.
