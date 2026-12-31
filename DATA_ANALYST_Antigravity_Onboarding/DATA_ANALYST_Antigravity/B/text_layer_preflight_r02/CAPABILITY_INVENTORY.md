# Existing Capability Inventory — B TEXT_LAYER_PREFLIGHT_R01

- **Project:** DATA ANALYST — Master Timeline V2.0, Giai đoạn 3 (Luồng B / EXTRACTION)
- **Date:** 2026-12-19
- **Scope:** Read-only audit of existing local workspace artifacts prior to constructing the standalone PDF Text-Layer Preflight Core.

---

## 1. Sources Read and Verified

All 64/64 baseline onboarding files in `WORKSPACE_SHA256SUMS.txt` were verified intact (`0` missing, `0` SHA-256 mismatch). Key artifacts inspected:

| Artifact Path | SHA-256 (first 16 hex) | Role / Findings |
|---|---|---|
| `AGENTS.md` | `2956b5f17e064449` | Governance, fail-closed rules, budget 0 USD, non-production boundaries |
| `CHECKPOINT.md` | `c72a1f95cf773668` | Baseline checkpoint (A/B status, AAN fixture metadata, OCR runtime status) |
| `WORKSPACE_SHA256SUMS.txt` | verified 64/64 | Integrity anchor for onboarding baseline |
| `B/runtime_baseline/deploy/app.py` | `b1306199b887e874` | OCR Sandbox API (`ocr-sandbox-v0.1.2`): HMAC auth, SHA-256 pre-parse, `%PDF-` magic, 45 MB / 300-page bounds, subprocess isolation, `VmHWM`/cgroup telemetry |
| `B/runtime_baseline/deploy/page_ocr.py` | `139b1aac8464cc6a` | Single-page OCR worker using `pypdfium2` + Tesseract (`vie+eng`). Explicitly rejects pages with text layer (`has_text -> TEXT_OR_MIXED_PAGE_NOT_SUPPORTED_IN_THIS_SANDBOX`) |
| `B/runtime_baseline/deploy/coordinate_binder.py` | `67b16bfb17225b11` | Offline coordinate binder (Vietnamese Unicode folding `fold()`, strict integer parser `parse()`, header/code/row geometry binding; never sets `VERIFIED`) |
| `B/runtime_baseline/PROTOCOL_v012.md` & `SECURITY_PREFLIGHT.txt` & `HANDOFF.txt` | intact | Historical OCR sandbox protocol, PyMuPDF exclusion (`CVE-2026-3308` + license), PDFium provenance caveats |
| `B/python_preflight/requirements-linux-x86_64-cp313.lock` & `pip-audit.json` | intact | 16 hash-pinned Python packages for OCR runtime (all 0 vulns in `pip-audit`, native OS vulnerabilities remain in container) |
| `B/m4_head_5044649_baseline/deploy/*` | byte-identical to `runtime_baseline` | Confirmed `app.py`, `page_ocr.py`, `coordinate_binder.py` unchanged through M4 HEAD `504464987a087540f9de506cae5ce3fe588015e0` |
| `B/m4_audit_guard_sbom_parity/M4_AUDIT_GUARD_SBOM_PARITY_REPORT.md` | intact | Explains container audit block: 55 HIGH / 15 CVE / 0 CRITICAL in Debian/OS packages (`VEX_APPLIED=0`, 21 active findings even under hypothetical 34-VEX scenario) |
| `B/m4_audit_integration_candidate/VEX_GUARD_BLOCKER_REGISTRY.md` | intact | 6 open VEX guard blockers (`BLK-VEX-01..06`) & merged rootfs inventory requirements |
| `G2_B1_R02_WORK/input/DATA_ANALYST_G2_B1_INTEGRATION_DESIGN_R02.md` | intact | Luồng B queue/store/discovery/evidence/receipt contract (`Market_Scan`, `Finance_Evidence`, `Research_Status`); references `R04 e088397597e6f316a4142fa8e84483b9429c065c` as `BLOCKED` |
| `G2_B1_R02_WORK/candidate/baseline/BIntegrationSandbox.core.gs` | intact | Pinned Apps Script B.1/B.2/B.4 core (`daB2Step_`, `daB21Apply_`, `daB4Documents_`, `daB1Queue_`) |

---

## 2. Sources Missing from Local Workspace (Explicitly Reported)

No missing files were fabricated or inferred:

1. **Standalone OCR Runtime R04 Security Report** (commit `e088397597e6f316a4142fa8e84483b9429c065c`): Referenced by commit hash in `DATA_ANALYST_G2_B1_INTEGRATION_DESIGN_R02.md` line 5, but the standalone R04 report artifact is not present in this local workspace. Only M2/M3/M4 OCR security artifacts up to `HEAD 5044649...` exist locally.
2. **HNX Integrated Discovery & HTTP Range Acquisition source code / reports** (Work B3): Not present in this local workspace; untouched per supervisor boundary.
3. **Gemini Neon High architecture study** ("deterministic-first two-tier extraction"): Not stored as a file in this workspace.
4. **Real BCTC PDF fixtures** (e.g., AAN FY2025 PDF `e808ff98...` or HNX/CEO filings): Intentionally excluded from local onboarding workspace. Therefore this candidate is strictly verified on deterministic synthetic fixtures (`PASS_ISOLATED`), with **no claim** of real financial statement extraction.

---

## 3. Reusable Capabilities vs. Non-Rewrite Boundaries

| Existing Component | Status | Decision in R01 |
|---|---|---|
| `B/runtime_baseline/deploy/coordinate_binder.py` | PASS (17/17 binder regression) | **REUSE DOWNSTREAM / DO NOT REWRITE.** Coordinate schema (`x, y` spans preserved in Preflight Core) is designed to remain compatible with future Tier-1 coordinate binding adapters without modifying `coordinate_binder.py`. |
| `B/runtime_baseline/deploy/app.py` (guard patterns) | PASS_SANDBOX (46/46 security) | **REUSE PATTERNS ONLY / DO NOT MODIFY.** Adopted matching `45_000_000` byte file cap, `300`-page cap, pre-parse SHA-256 + `%PDF-` magic check, minimal child env, subprocess timeout, and peak memory telemetry. |
| `B/runtime_baseline/deploy/page_ocr.py` | BLOCKED in container CI (R04/M4) | **DO NOT MODIFY / DO NOT REOPEN.** Currently rejects any page with text (`count_chars() > 0`). Preflight Core fills this deterministic text-layer gap independently with zero native/OCR/PDFium dependencies. |
| `G2_B1_R02_WORK` (B.1/B.2/B.4 Apps Script) | PASS_ISOLATED / SANDBOX | **DO NOT MODIFY.** Integration interface maps Preflight Core outputs cleanly onto existing `Finance_Evidence` / `Research_Status` semantics (`verification_status='PENDING'` or `NEEDS_REVIEW`, never `VERIFIED`). |
