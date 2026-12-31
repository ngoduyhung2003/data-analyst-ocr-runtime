# Báo cáo Candidate Patch R04 (`CAD-M1.3-GW-SEC-01-R04`)

- **Run ID:** `gw_sec_01_r04_20261202_1255` | **Baseline HEAD:** `9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557`
- **Tái hiện R03:** Đã tái hiện đầy đủ 5/5 lỗi `GW-SEC-10` (HTTP 304 có JSON, Content-Length mâu thuẫn, chunk terminator sai, thiếu final chunk terminator, TE+CL đồng thời) và `GW-SEC-11` (`done=false` trả 503 nhưng `quarantined=false`, Request B đạt HTTP 200, upstream hits = 2).
- **Khắc phục `GW-SEC-10` (`mechcad/ollama_lab.py`):**
  - Chỉ chấp nhận `HTTP 200` cho phản hồi thành công; từ chối 3xx redirect, 304/204/201 và status line sai định dạng.
  - Từ chối header sai cú pháp, trùng/mâu thuẫn `Content-Length`, đồng thời `Transfer-Encoding` + `Content-Length`, `Transfer-Encoding` ngoài `chunked`, và `HTTP 200` thiếu framing rõ ràng.
  - Kiểm tra chặt cú pháp chunk size (`[0-9A-Fa-f]{1,16}`), CRLF terminator sau mỗi chunk, kết thúc `0\r\n\r\n` (và trailer hợp lệ), không dữ liệu thừa, giới hạn header/body/chunk metadata/deadline.
- **Khắc phục `GW-SEC-11` (`mechcad/ollama_lab.py`, `mechcad/local_gateway.py`):**
  - Tách biệt `UpstreamTimeoutError` (`timed_out=True`), `UpstreamHTTPError` (`completion_state='terminal_error'`), và `UpstreamUnknownCompletionError` (`timed_out=False`, `completion_state='unknown'`).
  - Kích hoạt `quarantined.set()` trước `inference_sem.release()` cho cả timeout lẫn unknown completion (`done=false`, thiếu `done`, phản hồi malformed/truncated/EOF sau dispatch); giữ kiểm tra quarantine sau khi lấy semaphore.
  - Bảo toàn hành vi không quarantine cho lỗi terminal xác định (HTTP 500, connection refused trước dispatch) và tương thích legacy Lab (`strict_done=False`).
- **Kiểm thử (`python -X dev`):** 25/25 baseline + 20/20 security = **45/45 PASS**, **`0` ResourceWarnings**, **`0` BrokenPipeError tracebacks**.
- **Đo deadline thực tế (`0.25s`):** `slow_headers=0.261s`, `slow_body=0.255s`, `slow_error=0.257s`.
- **Diff Reconstruction:** `git apply` rc=`0`, `all_exact_match=True` (6/6 byte-level SHA-256 match, LF).
- **Final Gate:** `CANDIDATE_READY_FOR_SUPERVISOR_REVIEW` | `OLL-SEC-01: OPEN` | `CLAUDE_REVIEW: PENDING` | `GATEWAY_LIVE: NOT_AUTHORIZED`.
