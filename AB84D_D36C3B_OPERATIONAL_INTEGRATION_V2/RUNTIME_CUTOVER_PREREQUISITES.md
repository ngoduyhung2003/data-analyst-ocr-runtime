# RUNTIME CUTOVER PREREQUISITES — `AB84D-D36C3B-OPERATIONAL-INTEGRATION-02`

1. **Platform Host Attestation:** Cần cơ chế cryptographic Platform Host Attestation chính thức từ nhà cung cấp Antigravity (hoặc quyết định chấp nhận rủi ro bằng văn bản của Owner — không tự bypass).
2. **Operational Dispatch Interface:** Cần giao diện AgentAPI/Sidecar dispatch chính thức được xác minh để thay thế fail-closed gate `BLOCKED_OPERATIONAL_DISPATCH_INTERFACE_UNVERIFIED`.
3. **Runtime Cutover Evidence (`RuntimeCutoverEvidence`):** Cần xử lý HALT legacy (`EXPLICIT_OWNER_CUTOVER_APPROVED`) và `cutover_lock_gate_sha256` đã nghiệm thu.
4. **Independent Owner LIVE Permit:** Cấp trực tiếp qua Windows foreground interactive console với `expected_owner_account` đã pin độc lập và multi-process Watcher lease đang active.
