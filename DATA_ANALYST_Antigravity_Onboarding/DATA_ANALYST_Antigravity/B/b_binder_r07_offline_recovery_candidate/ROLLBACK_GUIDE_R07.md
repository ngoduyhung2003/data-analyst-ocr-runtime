# HƯỚNG DẪN ROLLBACK — B BINDER R07 OFFLINE RECOVERY CANDIDATE

1. **Trạng thái repository / production hiện tại:**
   - R07 được thực hiện hoàn toàn **ngoại tuyến** trong thư mục ứng viên cô lập `B/b_binder_r07_offline_recovery_candidate/`.
   - Không có commit/push GitHub, không có thay đổi nhánh `main` (R04 `e088397597e6f316a4142fa8e84483b9429c065c`), nhánh R05 (`f143dbfdab83692f151e6505945af4ae7e79700d`), nhánh R01 (`e14a6d61bf1a491087d99b31a95e83994af79696`), Luồng A hay production Render.
   - Do đó, ở thời điểm bàn giao ứng viên, **không cần thao tác rollback trên git/cloud** (`ZERO_CLOUD_IMPACT`).

2. **Rollback sau khi tích hợp (nếu Master Supervisor phê duyệt áp dụng lên nhánh thử nghiệm):**
   - Khôi phục đúng tệp `deploy/coordinate_binder.py` về một trong hai mốc đã ghim SHA-256:
     - **Về RES-DA03 (`b-financial-table-binder-r06-da03-r01-v1`):**
       SHA-256: `57064393317d2a14f93d7cfee503b18b47fdd05e95b63f50454f370a4279ee49`
     - **Hoặc về R06 gốc (`b-financial-table-binder-r06-v1`):**
       SHA-256: `fea90bebc2d727d149ab947e9944a1e286566cea9bd9db1be792436df7af9b3c`
   - Hoặc đảo ngược trực tiếp bằng `git apply -R patches/DIFF_FROM_RES_DA03.patch`.
   - Kiểm chứng lại sau rollback bằng `sha256sum deploy/coordinate_binder.py` và chạy `tests/test_da03_patch.py` (30/30 PASS) + `tests/regression_r06_port.py` (17/17 PASS).
