# Báo cáo Candidate Patch Bảo mật Gateway (`CAD-M1.3-GW-SEC-01`)

- **Run ID:** `gw_sec_01_20261201_2030`
- **Baseline HEAD:** `9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557`
- **Changed files (6):** mechcad/local_gateway.py, mechcad/ollama_lab.py, tests/test_gateway.py, tests/test_ollama_resilience.py, tests/test_gateway_security.py, docs/SECURITY.md
- **Baseline Regression (`-X dev`):** 25/25 PASS, 0 ResourceWarnings (giảm từ 5 trước vá).
- **Security Suite (`-X dev`):** 8/8 PASS (bao phủ đủ 21 tiêu chí), 0 ResourceWarnings.
- **Checkpoint:** `CANDIDATE_READY_FOR_INDEPENDENT_REVIEW` | `INDEPENDENT_REVIEW: PENDING` | `OLL-SEC-01: OPEN`
