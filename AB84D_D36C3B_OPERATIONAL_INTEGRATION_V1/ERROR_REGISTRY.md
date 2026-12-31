# ERROR REGISTRY & REMAINING BLOCKERS — `AB84D-D36C3B-OPERATIONAL-INTEGRATION-01`

## 1. Mã lỗi Fail-Closed mới
- `PRODUCTION_ACTIVATION_DISABLED:PLATFORM_HOST_ATTESTATION_UNVERIFIED`: Chặn cấp phép/kết nối LIVE khi chưa có Platform Host Attestation.
- `PRODUCTION_ACTIVATION_DISABLED:RUNTIME_CUTOVER_UNVERIFIED`: Chặn khi chưa hoàn tất Runtime Cutover.
- `PRODUCTION_ACTIVATION_DISABLED:OWNER_LIVE_APPROVAL_REQUIRED`: Chặn khi chưa có Owner LIVE Approval.
- `SYNTHETIC_CREDENTIAL_FORBIDDEN_IN_OPERATIONAL`: Từ chối `SYNTHETIC_PAT` trong `OperationalHTTPSWire`.
- `REHEARSAL_PERMIT_FORBIDDEN_IN_OPERATIONAL`: Từ chối rehearsal permit trong `OperationalHTTPSWire`.
- `OPERATIONAL_ROUTE_OUT_OF_SCOPE` / `OPERATIONAL_ROUTE_MISMATCH`: Từ chối mọi host/repo/endpoint ngoài `BASE` đã pin.
- `AUTO_APPROVE_FORBIDDEN_FOR_LIVE` / `INJECTED_VERIFIER_FORBIDDEN_FOR_LIVE` / `REHEARSAL_RECEIPT_FORBIDDEN_FOR_LIVE`: Chặn bypass consent trong `owner_permit_issuer.py`.
- `LIVE_PERMIT_ACTIVE_LEASES_REQUIRED`: Bắt buộc cả `controller` và `watcher` leases đang active khi kích hoạt LIVE permit.

## 2. Các Blocker còn lại trước LIVE Activation
1. **Platform Host Attestation (`UNVERIFIED` / `NO_DOCUMENTED_INTERFACE_FOUND`)**: Antigravity hiện chưa cung cấp cryptographic Platform Host Attestation API chính thức.
2. **Real Dispatch Adapter (`REAL_ADAPTER_DISABLED` tại `unified_live_candidate.py:1618`)**: Giữ tắt có chủ đích (chưa gọi AgentAPI hoặc AI dispatch thật).
3. **Runtime Cutover & Legacy HALT Disposition**: Chưa thực hiện cutover và chưa có Owner LIVE Approval.
