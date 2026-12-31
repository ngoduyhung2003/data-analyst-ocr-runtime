# Báo cáo Candidate Patch R03 (`CAD-M1.3-GW-SEC-01-R03`)

- **Run ID:** `gw_sec_01_r03_20261201_2118` | **Baseline HEAD:** `9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557`
- **R02 Reproduction:** Đã tái hiện cả `GW-SEC-08` (`mock_inference_calls=2`, Request B HTTP `200`) và `GW-SEC-09` (`0.25s` -> `0.643s`).
- **R03 Fixes:**
  - `GW-SEC-08`: Kích hoạt `quarantined.set()` **trước** `inference_sem.release()` và kiểm tra lại `quarantined.is_set()` ngay sau `inference_sem.acquire()`. Test `test_14` xác nhận `mock_inference_calls=1`, Request B/C nhận `503`.
  - `GW-SEC-09`: Thay `urllib` buffered read bằng raw unbuffered loopback HTTP/1.1 client kiểm soát hard monotonic deadline trên connect, send, headers, body (Content-Length/chunked/EOF) và error body. Đo thực tế (`0.25s`): `slow_headers=0.26s`, `slow_body=0.252s`, `slow_error=0.254s`.
- **Regression (`-X dev`):** 25/25 baseline + 16/16 security = **41/41 PASS**, **`0` ResourceWarnings**.
- **Diff Reconstruction:** `git apply` rc=`0`, `all_exact_match=True` (6/6 byte-level match, LF).
- **Final Gate:** `CANDIDATE_READY_FOR_SUPERVISOR_REVIEW` | `OLL-SEC-01: OPEN` | `CLAUDE_REVIEW: PENDING` | `GATEWAY_LIVE: NOT_AUTHORIZED`.
