# Báo cáo Kiểm toán Nguồn & Bảo mật (`CAD-M1.3-SYNC-01A` / `CAD-M1.3-SYNC-01A-R01`)

**Dự án:** AI MECHANICAL CAD COPILOT  
**Repository đích:** `ngoduyhung2003/ai-mechanical-cad-copilot` (GraphQL Node ID: `R_kgDOWCg3Lg`, REST ID: `1479030574`)  
**Nguồn kiểm toán:** `D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\AI_MECHANICAL_CAD_COPILOT_REPO.zip`  
**Thư mục cách ly:** `D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_audit_sync_01a\`  
**Trạng thái SYNC-01B:** `NOT_AUTHORIZED`

---

## 1. Runtime & Input Verification
- **Git Runtime (`GIT_RUNTIME_READY`: PASS):** `C:\Program Files\Git\cmd\git.exe` — `git version 2.56.1.windows.1` (exit code `0`).
- **Python Runtime (`PYTHON_RUNTIME_READY`, `PYTHON_STDLIB_READY`: PASS):** `C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe` — Python `3.15.2`, `STDLIB_OK` (exit code `0`).
- **Source ZIP (`SOURCE_ZIP_MATCH`: PASS):**
  - Dung lượng: `353789` bytes (khớp `353789` bytes).
  - SHA-256 (trước & sau): `e4ac85de73c5dc19499f53bcf864187b8f6005735e5b891619310caacb546483` (khớp hoàn toàn).

## 2. ZIP Integrity (`ZIP_INTEGRITY`: PASS)
- Kiểm tra CRC toàn bộ `144` entries bằng `zipfile.ZipFile.testzip()`: `null` (0 lỗi).
- Path traversal (`..`): `0`.
- Đường dẫn tuyệt đối: `0`.
- Symlink: `0`.
- Xung đột tên phân biệt hoa/thường trên Windows: `0`.
- Vị trí `.git`: `AI_MECHANICAL_CAD_COPILOT/.git` (hợp lệ bên trong thư mục gốc của archive).

## 3. Safe Configuration Audit (`CONFIG_AUDIT`: PASS)
- `.git/config`: Chỉ chứa `[core]` tiêu chuẩn (`repositoryformatversion = 0`, `filemode = true`, `bare = false`, `logallrefupdates = true`). Không có `hooksPath`, `include`/`includeIf`, `fsmonitor`, external filter, hay remote.
- `.git/hooks`: `0` hook thực thi (0 non-sample, 0 sample).
- `.git/objects/info/alternates`: Không tồn tại (`false`).
- `.gitmodules`: Không tồn tại (`false`).
- `.git/worktrees`: Không tồn tại (`false`).
- `.github/workflows`: Không có workflow nào (`[]`).

## 4. Git Integrity & History (`HEAD_MATCH`: PASS, `GIT_FSCK`: PASS, `HISTORY_AUDIT`: PASS)
- `git fsck --full --strict`: Exit code `0`, không lỗi object, không có dangling/unreachable objects.
- `HEAD`: `9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557` (khớp chính xác Expected HEAD).
- `Branch`: `master` (khớp Expected branch).
- `Refs`: `9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557 refs/heads/master`.
- `Working tree`: Sạch (`git status --porcelain` trống).
- **Commit inventory (2 commits):**
  1. `9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557` — `Add safe environment diagnostics and ignore generated reports` (`AI CAD Copilot Bootstrap <bootstrap@localhost.invalid>`)
  2. `b044c5b7d59f9b7f0d9099aa12ae8a76902e5d32` — `Bootstrap unified CAD parser, knowledge retrieval, Ollama lab and local gateway` (`AI CAD Copilot Bootstrap <bootstrap@localhost.invalid>`)

## 5. Security & Data Rights Audit (`SECRET_SCAN`: PASS, `DATA_RIGHTS_AUDIT`: PASS)
- **Độ bao phủ:** `78` objects (`2` commits, `12` trees, `64` blobs). Quét UTF-8 toàn bộ `64/64` blobs (`100%`), `0` binary/unscannable blobs.
- **Secret scan:** `0` phát hiện theo các mẫu AWS key, GitHub token, private key, bearer token, và gán secret/password. *(Lưu ý: kết quả dựa trên mẫu regex và kiểm tra tĩnh, không tuyên bố tuyệt đối).*
- **Data rights:** Phát hiện `25` tệp `.dxf` (`24` tệp trong `benchmark/dxf_synthetic/*.dxf` và `1` tệp `examples/MAU_KIEM_TRA.dxf`). Toàn bộ là dữ liệu DXF tổng hợp/mẫu dạng ASCII, không có `.env`, khóa riêng tư, giáo trình/PDF, dữ liệu cá nhân hay model weights.

## 6. Ref Synchronization Plan (`REF_SYNC_PLAN`: PASS)
- **Refspec đề xuất cho SYNC-01B:** `refs/heads/master:refs/heads/master`
- **Commit SHA dự kiến push:** `9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557`
- **Workflow risks:** Không có `.github/workflows`, không kích hoạt GitHub Actions, không phát sinh chi phí hoặc yêu cầu mở rộng OAuth scope `workflow`.
- **Phương án xác thực đề xuất cho SYNC-01B:** Xác thực tạm thời theo từng lệnh qua GitHub CLI hiện có, không chạy `gh auth setup-git`, không sửa Git credential helper toàn cục.

## 7. Evidence Gate Summary
| Tiêu chí | Trạng thái |
| :--- | :--- |
| `GIT_RUNTIME_READY` | **PASS** |
| `ZIP_INTEGRITY` | **PASS** |
| `CONFIG_AUDIT` | **PASS** |
| `HEAD_MATCH` | **PASS** |
| `GIT_FSCK` | **PASS** |
| `HISTORY_AUDIT` | **PASS** |
| `SECRET_SCAN` | **PASS** |
| `DATA_RIGHTS_AUDIT` | **PASS** |
| `REF_SYNC_PLAN` | **PASS** |
| `SOURCE_PRESERVED` | **PASS** |
| `SCOPE_COMPLIANCE` | **PASS** |
