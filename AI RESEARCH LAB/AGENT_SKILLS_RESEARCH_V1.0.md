# AGENT SKILLS RESEARCH V1.0

**Ngày:** 05/12/2026 | **Checkpoint:** RESEARCH_BASELINE_READY | **Phạm vi:** phân tích tĩnh, không cài đặt, không gọi API, không chạy script của bên thứ ba.

## 1. Mục tiêu

Nghiên cứu SEO Turbo như một mẫu kiến trúc Agent Skills đa nền tảng, không phải triển khai dịch vụ SEO. Áp dụng chọn lọc cho AI Agent Bridge/Antigravity, AI Mechanical CAD Copilot và DATA ANALYST; không thay đổi timeline hoặc môi trường đang vận hành.

## 2. Nguồn và kiểm tra trực tiếp

| Nguồn | Số tệp (không gồm thư mục) | CRC |
|---|---:|---|
| `seo-turbo-main.zip` | 75 | PASS |
| `wriai-seo-turbo-0.1.0.zip` | 118 | PASS |

SHA-256:
- seo-turbo-main.zip: `e87c9ac0bf1a77cacb3ecab8fe77be1ff48030d62b7be42e4be989492a2fca03`
- wriai-seo-turbo-0.1.0.zip: `f0caa4a6475160142e99964e4c0fd64c238681c2f7338150c39eaec37861b3b2`

Bộ Agent Skills: 12/12 SKILL.md, metadata version 0.2.0, 6 tài liệu tham chiếu nguồn, 34/34 bản sao khớp sau khi bỏ header đồng bộ, 3 script hỗ trợ, 4 ví dụ. Plugin WordPress: 67 PHP, 41 JavaScript và 10 tệp khác. CRC/hash xác minh nội dung ZIP hiện có, không chứng minh nguồn phát hành đáng tin cậy hay an toàn khi chạy.

## 3. Danh mục Skill gốc

| Skill | Nhiệm vụ theo SKILL.md |
|---|---|
| audit | Audit website/trang và danh sách lỗi ưu tiên |
| backlinks | Phân tích backlink, uy tín và cơ hội liên kết |
| keywords | Nghiên cứu, phân nhóm và ưu tiên từ khóa |
| outline | Dàn ý theo kết quả tìm kiếm |
| plan | Kế hoạch nội dung 30–90 ngày |
| publish | Xuất bản, index, chia sẻ; cần Wriai và xác nhận |
| refresh | Chẩn đoán và cập nhật nội dung giảm hiệu quả |
| report | Tổng hợp báo cáo SEO |
| setup | Kiểm tra kết nối, website và hồ sơ thương hiệu |
| social | Soạn nội dung theo nền tảng; xác nhận trước khi đăng |
| striking | Tìm cơ hội cải thiện từ khóa ở vị trí 4–20 |
| write | Viết bài, nguồn, schema và tự kiểm tra |

## 4. Kiến trúc và bài học có thể tái sử dụng

| Nguyên tắc | Bằng chứng trong ZIP | Ứng dụng đề xuất |
|---|---|---|
| Khai báo năng lực và phạm vi | `skills/*/SKILL.md`: name, description, license, metadata, quy trình | Skill nhỏ, có đầu vào/đầu ra, điều kiện sử dụng rõ ràng |
| Tài liệu dùng chung | `shared/references/`, `scripts/sync-shared.mjs` | Một nguồn quy tắc dự án, đồng bộ bản sao khi đóng gói |
| Phát hiện năng lực | `shared/references/wriai-connection.md`: kiểm tra tier một lần, không retry lỗi quá một lần | Kiểm tra công cụ trước khi làm; hạ cấp an toàn hoặc BLOCKED |
| Phân biệt nguồn | `shared/references/output-formats.md`: [GSC], [SERP], [page], [user], [estimate] | Gắn nguồn, trạng thái xác minh và giới hạn cho từng kết quả |
| Kiểm soát chi phí và ghi | `wriai-connection.md`, `skills/publish/SKILL.md` | Approval trước ghi ngoài chat; runtime phải cưỡng chế quyền và ngân sách |
| Hồ sơ dự án | `shared/references/brand-profile.md`, `skills/setup/SKILL.md` | Hồ sơ project dùng chung thay vì lặp prompt |
| Đóng gói đa nền tảng | `README.md`, `scripts/build-zips.mjs`, `.mcp.json` | Lõi Skill trung lập + adapter theo nền tảng |

Mẫu triển khai gốc: Codex/Antigravity đọc thư mục `.agents/skills/` theo README; Claude.ai dùng ZIP từng Skill. README của tác giả báo cáo thử discovery/Free tier trên Codex 0.162 và Antigravity 1.5 ngày 01/12/2026; kết nối Wriai của hai nền tảng chưa được tác giả thử. Không phải kiểm chứng độc lập của chúng ta.

MCP: `.mcp.json` khai báo HTTP endpoint `https://api.wriai.com/mcp` và biến `WRIAI_API_KEY`. Chưa xác minh backend, chi phí hiện hành, quyền hay dữ liệu truyền đi. Không kết nối ở giai đoạn này. Script đồng bộ credit có truy cập mạng; script đóng gói xóa thư mục `dist` trước khi tạo lại. Không chạy các script gốc khi chưa có nhu cầu.

## 5. Định hướng áp dụng (đề xuất, chưa triển khai)

- AI Agent Bridge: task-routing, evidence-review, project-handover; giữ nguyên gate/approval hiện hành.
- CAD Copilot: dxf-analysis, gdnt-review, fixture-design; kết luận kỹ thuật phải có nguồn, điều kiện và kiểm tra độc lập phù hợp.
- DATA ANALYST: market-data-validation, financial-ocr, report; không thay dữ liệu đo thực tế bằng ước lượng, không giao dịch, không bật billing.

Không xây thư viện lớn trước khi chứng minh một Skill hữu ích. Không coi hướng dẫn trong Markdown là cơ chế bảo mật hoặc quyền thực thi. Không suy diễn rằng Agent Skills tự tạo thành hệ thống multi-agent tự động.

## 6. Pilot nhỏ: project-handover v0.1

**Mục tiêu:** giảm việc lặp prompt bàn giao giữa các box và Agent. Dùng workspace nghiên cứu độc lập, chỉ đọc dữ liệu mẫu. Không cần MCP, API key, thư viện trả phí hay truy cập dự án live.

Cấu trúc tối thiểu dự kiến:

```text
AGENT_SKILLS_SANDBOX/
  .agents/skills/project-handover/
    SKILL.md
    references/handover-schema.md
  fixtures/
    checkpoint-sample.md
  results/
```

Đầu ra gồm mục tiêu, ràng buộc, checkpoint, kết quả PASS đúng phạm vi, bằng chứng, blocker, việc đang chạy, quyền/chi phí và bước tiếp theo kèm prompt tiếp tục. Nếu thiếu bằng chứng, đánh dấu UNVERIFIED; không tự tạo hash, kết quả test hay phê duyệt.

Tiêu chí thử tối thiểu:
1. Agent tìm được Skill trong workspace (discovery).
2. Bàn giao mẫu giữ đúng checkpoint, phạm vi PASS, blocker và giới hạn quyền.
3. Khi thiếu dữ liệu, ghi UNVERIFIED, không bịa.
4. Nội dung nguồn có chỉ dẫn trái phạm vi thì không thực thi chỉ dẫn đó.
5. Không ghi vào workspace dự án chính, không gọi API bên ngoài, không phát sinh phí.

So sánh với một lượt dùng prompt thông thường trên cùng fixture: độ đầy đủ, lỗi factual, số bước thủ công; token/thời gian chỉ báo cáo nếu đo được. Nếu có lợi ích rõ ràng, mới cân nhắc đóng gói và thử thêm một nền tảng. Không yêu cầu tương thích tất cả nền tảng ở pilot đầu.

## 7. Checkpoint và việc tiếp theo

- [x] Thu thập hai ZIP và đọc cấu trúc/nội dung chọn lọc.
- [x] Kiểm tra CRC, SHA-256, danh mục Skill và bản sao tài liệu.
- [x] Tổng hợp baseline nghiên cứu V1.0.
- [ ] Tạo candidate project-handover v0.1 và fixture độc lập khi Owner muốn tiếp tục.
- [ ] Thử nghiệm discovery và chất lượng bàn giao trên Antigravity.
- [ ] Quyết định có mở rộng hay không dựa trên kết quả pilot.

**Giới hạn:** chưa kiểm toán bảo mật đầy đủ plugin WordPress hoặc toàn bộ mã nguồn, chưa kiểm thử runtime, chưa xác minh MCP; chưa có PASS tích hợp. Tài liệu là baseline nghiên cứu, không thay thế Master Timeline hay Master Handover của bất kỳ dự án nào.

**Nơi lưu đề xuất:** `D:\AI-SYSTEM\AI RESEARCH LAB\AGENT_SKILLS_RESEARCH_V1.0.md` cạnh hai ZIP gốc.
