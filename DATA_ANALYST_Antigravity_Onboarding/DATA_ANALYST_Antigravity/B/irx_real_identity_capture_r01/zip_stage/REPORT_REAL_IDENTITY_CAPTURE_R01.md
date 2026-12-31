# REAL IDENTITY EVIDENCE CAPTURE R01 — BÁO CÁO CHỨNG CỨ (PARTIAL)

- **Task ID:** `DA-IRX-REAL-IDENTITY-EVIDENCE-CAPTURE-R01`
- **Trạng thái:** **`PARTIAL`** *(Thu nhận thành công 3 nguồn chính thức thật bằng raw bytes + SHA-256 cho `CEO` trong đúng `6/6` HTTP requests, 0 retry, strict TLS, nạp & kiểm chứng readback độc lập SQLite R03 thành công ở chế độ `HISTORICAL_QUARANTINE`; nhưng **chưa thể promote lên `openProvider()` ready** do 4 giới hạn cấu trúc thực tế của contract R02/R03 và trang HTML tĩnh).*
- **Ngân sách:** `6/6` HTTP requests (3 lỗi TLS intermediate trên Python `urllib` + 3 tải thành công HTTP 200), `0` retry, `0` PDF BCTC lịch sử, `0` OCR, `0` CI, `0` push, `0 USD`.
- **Đối tượng ưu tiên:** `CEO` (`HNX`, `Công ty cổ phần Tập đoàn C.E.O`, MSDN `0101183550`, ISIN `VN000000CEO3`).
- **Tóm tắt chứng cứ raw đã thu:**
  1. `05_hnx_profile_ceo.html` (`205,829` B, HTTP `200`, `302 -> /vi-vn/cophieu-etfs/chi-tiet-chung-khoan-ny-ceo.html`): xác nhận `CEO`, `HNX`, `Công ty cổ phần Tập đoàn C.E.O`, `GPTL/ĐKKD 0101183550`, ĐT `84-4 3787 5136`, ĐDPL `Trần Trung Kết`.
  2. `06_vsdc_ad1_196270.html` (`71,819` B, HTTP `200`, `redirect=False`): xác nhận độc lập `Công ty cổ phần Tập đoàn C.E.O`, `CEO`, `VN000000CEO3`, `HNX`.
  3. `04_issuer_ir_ceo.html` (`2,174,106` B, HTTP `200`, `redirect=False`): `https://ceogroup.com.vn/thong-tin-tai-chinh/`, xác nhận ĐT `(+84 24) 3 787 5136`, email `banthuky@ceogroup.com.vn`, 540 liên kết PDF BCTC.
- **Proof Store R03 & Readback độc lập:**
  - SQLite cô lập `CEO_REAL_IDENTITY_PROOF_STORE_R03_ISOLATED.sqlite` (`299,008` B, `fileSha256=dcd4b289...`, `snapshotSha256=383db0cc...`): `PRAGMA integrity_check = ok`, `3/3` object khớp byte-for-byte, `openProvider()` fail-closed (`INDEPENDENT_AUTHORITY_AND_LIVE_TRANSPORT_MISSING`), mọi thử nghiệm promote/oversize/missing-pin/wrong-pin đều bị từ chối fail-closed.
- **4 điểm nghẽn cấu trúc được chứng minh:**
  1. R03 `proof_store.js`/`provider.js`/`registry.js` khóa cứng ở `HISTORICAL_QUARANTINE` & `SYNTHETIC_OFFLINE` (`.invalid` only), chưa có mode tiếp nhận chứng cứ thật.
  2. HTML cổng IR thật `ceogroup.com.vn/thong-tin-tai-chinh/` nặng `2,174,106` B vượt trần `2,000,000` B của `proof_store.js` và `500,000` B của `registry.js` + `daB4Documents_` (`IR_RESPONSE_REQUIRES_REVIEW`).
  3. HTML tĩnh HNX không in chuỗi `ceogroup.com.vn` và có `302` redirect sang `/vi-vn/...`; cần 1 nguồn chính thức in trực tiếp cả `0101183550` lẫn `ceogroup.com.vn` (như `GCN_DKKD_Tap_doan_CEO_lan_thu_30_signed.pdf` trên `owa.hnx.vn` hoặc `m-tim-kiem-CEO.html`).
  4. Python `urllib` lỗi chuỗi CA trung gian `.vn`/`.gov.vn` nếu không dùng OS trust store (Windows Schannel `curl.exe` strict TLS đạt).
