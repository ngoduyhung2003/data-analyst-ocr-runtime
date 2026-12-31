# EVIDENCE SCHEMA & VERIFICATION TAXONOMY — BINDER R06

Schema định danh: `b-financial-table-binder-r06-v1`

## 1. Phân biệt bắt buộc 4 mức chứng cứ (`VERIFIED` / `REPORTED` / `INFERRED` / `UNVERIFIED`)

| Mức | Định nghĩa bắt buộc trong DATA ANALYST | Binder R06 có được phát hành không? |
|---|---|---|
| `VERIFIED` | Chỉ số tài chính đã qua kiểm chứng đầy đủ từ nguồn chính thức (chứng cứ URL/hash/kỳ/scope/đơn vị/vị trí/quy tắc và đối soát độc lập theo G0–G7) | **TUYỆT ĐỐI KHÔNG.** Binder R06 không bao giờ trả `status="VERIFIED"` hay `verification_status="VERIFIED"`. |
| `REPORTED` | Giá trị gốc được trích trực tiếp từ ô bảng có đầy đủ chứng cứ tọa độ, tiêu đề cột, đơn vị khai báo tường minh, phạm vi khai báo tường minh, độ tin cậy OCR `>= min_conf` (trạng thái vận hành vẫn là `PENDING`, `verification_status="NOT_PERFORMED"`) | **CÓ** (chỉ trên trường `provenance_tier` khi đủ 100% chứng cứ cấu trúc; vẫn phải qua cổng kiểm chứng độc lập mới có thể lên `VERIFIED`). |
| `INFERRED` | Giá trị suy diễn/tính toán từ chỉ tiêu khác hoặc đẳng thức kế toán | **KHÔNG dùng để sửa OCR.** Binder R06 cấm suy diễn hay sửa chữ số OCR bằng đẳng thức kế toán. |
| `UNVERIFIED` | Giá trị thiếu/mơ hồ/xung đột chứng cứ (thiếu đơn vị, thiếu phạm vi, lệch cột, OCR hỏng, nối trang yếu, hoặc chỉ từ fixture tổng hợp) | **CÓ** (`status="NEEDS_REVIEW"`, `normalized_value_vnd=null`). |

## 2. Cấu trúc đầu ra `bind_document(pages)` và `six_indicators`

Mỗi chỉ tiêu trong 6 chỉ tiêu bắt buộc (`TOTAL_ASSETS` [270], `TOTAL_LIABILITIES` [300], `TOTAL_EQUITY` [400], `NET_REVENUE` [10], `NET_PROFIT_AFTER_TAX` [60], `OPERATING_CASH_FLOW` [20]) có schema thống nhất:

```json
{
  "indicator_key": "TOTAL_ASSETS",
  "indicator_name_vi": "Tổng tài sản",
  "status": "PENDING | NEEDS_REVIEW",
  "verification_status": "NOT_PERFORMED",
  "provenance_tier": "REPORTED | UNVERIFIED",
  "reasons": [],
  "statement_type": "BALANCE_SHEET | INCOME_STATEMENT | CASH_FLOW",
  "scope": "CONSOLIDATED | SEPARATE | null",
  "period_type": "ANNUAL | SEMI_ANNUAL | QUARTERLY | null",
  "column_role": "CLOSE | OPEN | CURRENT | PRIOR | QUARTER_CURRENT | YTD_CURRENT | ...",
  "column_header_text": "Số cuối quý",
  "period_date": "2026-06-30 | null",
  "page": 1,
  "continuation_from_page": null,
  "row_code": "270",
  "row_label": "TỔNG CỘNG TÀI SẢN",
  "raw_value": "10.000",
  "parsed_value": 10000,
  "unit_raw": "Đơn vị tính: triệu đồng",
  "unit_code": "VND | THOUSAND_VND | MILLION_VND | BILLION_VND | null",
  "unit_multiplier": 1000000,
  "normalized_value_vnd": 10000000000,
  "bbox_raw": [880, 320, 90, 24],
  "bbox_normalized": [880, 320, 90, 24],
  "confidence": 94.0
}
```

## 3. Quy tắc chống gán nhầm (Fail-Closed Guards)
1. **Chống nhầm báo cáo:** Khớp đồng thời `statement_type` + `row_code` + từ khóa nhãn bắt buộc (mã `20` ở KQKD là *Lợi nhuận gộp*, tuyệt đối không gán vào `OPERATING_CASH_FLOW` của LCTT).
2. **Chống nhầm cột:** Token số phải nằm trọn trong biên `[left, right]` của đúng 1 cột (`t.x >= left` và `t.x + t.w <= right`), số lượng token trong ô bằng đúng `1`.
3. **Chống nhầm kỳ:** Bảng 4 cột (`Năm nay / Năm trước` x 2) bắt buộc có 2 tầng tiêu đề cha phân biệt (`Quý ...` vs `Lũy kế ...`); trùng kỳ hoặc thiếu tầng cha -> `NEEDS_REVIEW`.
4. **Chống nhầm đơn vị & phạm vi:** Thiếu hoặc xung đột đơn vị/phạm vi giữa các trang -> `NEEDS_REVIEW`, `normalized_value_vnd = null`. Đơn vị ngoại tệ (`USD`, ...) -> `NEEDS_REVIEW`.
5. **Chống nối trang thiếu chứng cứ:** Chỉ kế thừa header từ trang ngay liền trước (`page == last_bound_page + 1`), không xung đột statement/scope/unit, bề rộng trang chuẩn hóa lệch `<= 5%`, và có `>= 1` dòng thẳng hàng cột `Mã số` kèm ô số hợp lệ.
