# R17.3b Offline Patch & Replay — Báo cáo & Rollback

- **Phạm vi:** `PASS_ISOLATED` (offline patch & replay trên bản sao cô lập từ baseline `19b438f10a07ab99a9819b048f3b3b9f92b374d4`; **0** OCR mới, **0** GET PDF, **0** CI, **0** push, **0** USD, không sửa production).
- **Nguồn chứng cứ replay:** CI `51240120891` (`ci_evidence.zip` SHA-256 `10fed196b2654199c01f60e4f571eb9f8bfc276ea2a45447b5fefc959eb3ece5`).
- **Tệp nguồn thay đổi (2 tệp):**
  1. `r03_r16/src/deploy/coordinate_binder.py`: thu nhận khoảng kỳ tường minh hai dòng (`Từ ngày DD/MM/YYYY` + `đến ngày DD/MM/YYYY`) trong đúng biên cột `CURRENT` và đối chứng với Thuyết minh năm tài chính cùng `document_sha256` (`min_conf >= 70`, giữ nguyên `period_link_receipt`, fail-closed khi mâu thuẫn/thiếu chứng cứ).
  2. `tests/test_r17_generalized_doc_understanding.py`: bổ sung `test_15`..`test_18` (positive + 6 negative controls).
- **Kết quả replay FPT CI `51240120891`:**
  - Trước bản vá: **`2/6 PENDING`**, **`4/6 NEEDS_REVIEW`**, **`0 VERIFIED`**.
  - Sau bản vá: **`3/6 PENDING`** (`TOTAL_EQUITY = 44,039,381,339,841`, `NET_REVENUE = 40,022,659,671,369`, `OPERATING_CASH_FLOW = 951,977,889,614` kỳ `2026-01-01..2026-09-30`), **`3/6 NEEDS_REVIEW`** (`TOTAL_ASSETS`, `TOTAL_LIABILITIES`, `NET_PROFIT_AFTER_TAX`), **`0 VERIFIED`**.
- **Hồi quy:** `126/126` unit/regression tests PASS (`R17.3b` 18/18, `R03+R16` 13/13 với `pypdfium2 5.15.2` thật, `DA03` 30/30, `R06` 17/17, `R07` 21/21 + 1 optional skip, `R16` 27/27) và **`CEO 5/6 + KDC 5/6 + GMD 1/6 = 11/18 PENDING`**, `0 VERIFIED`.
- **Rollback:** Bản vá hiện chỉ nằm trên bản sao cô lập (`B/r17_3b_offline_patch_replay/work_repo`), repository sandbox `B/b_integrated_acceptance_r01_ci_repo` vẫn nguyên vẹn tại `19b438f10a07ab99a9819b048f3b3b9f92b374d4`. Nếu tích hợp sau này cần hoàn nguyên: `git checkout 19b438f10a07ab99a9819b048f3b3b9f92b374d4 -- r03_r16/src/deploy/coordinate_binder.py tests/test_r17_generalized_doc_understanding.py`.
