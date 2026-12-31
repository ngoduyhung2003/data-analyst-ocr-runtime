# ERROR_REGISTRY_DELTA.md — RES-014

## Các Mã Lỗi / Blocker Ghi Nhận
1. **`BLOCKED_DOCUMENTATION_LOCATION_UNRESOLVED`** (Đã giải quyết):
   - Tài liệu `docs/hooks.md` không nằm trong `pilot/docs/hooks.md` mà nằm trong Native Skill `agy-customizations` tại `C:\Users\Asus-FPT\.gemini\antigravity\builtin\skills\agy-customizations\docs\hooks.md`.
2. **Giới Hạn Kiểm Thử Symlink/Junction (`NOT_TESTED`)**:
   - Không tạo symlink/junction trên Windows do yêu cầu quyền/Developer Mode. Logic kiểm tra đường dẫn hiện tại là **lexical path normalization** (`ntpath.normcase(ntpath.normpath(...))`), chưa bao gồm cách ly filesystem cấp OS.
