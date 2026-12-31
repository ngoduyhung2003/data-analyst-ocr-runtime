# ERROR REGISTRY — `AB84D-D36C3B-FINAL-RUNTIME-INTEGRATION-01`

## 1. Các Finding Đã Khắc Phục
- **OP-E01 & OP-E01 Residual (`RESOLVED_VERIFIED`):** Loại bỏ hoàn toàn in-memory `_SEALED_CONSENT_ISSUANCE_REGISTRY` và Boolean `ProductionActivationGate`; thay bằng bảng `consent_issuances` durable trong `IndependentAnchor` SQLite DB, xác minh độc lập từ cả 2 tiến trình Controller và Watcher qua `verify_operational_authority_bundle(...)`.
- **OP-E02 (`RESOLVED_VERIFIED`):** Xác minh Watcher lease đa tiến trình (`verify_multiprocess_watcher_lease`) không giả lock handle, bắt buộc `pid != os.getpid()`, DB `active=True`, OS process identity khớp, physical `watch.lock == BUSY`, freshness `<= 15s`, và `expected_owner_account` được pin độc lập.
- **OP-E03 (`RESOLVED_VERIFIED`):** Thực thi `OWNER_APPROVED_COOPERATIVE_OS_PILOT` với `IndependentPlatformPins`, thay self-reported Boolean bằng kiểm tra OS/process/metadata/file-hash thực tế; không gán giả `cryptographic_host_attestation_verified = True`.
- **OP-E04 (`RESOLVED_VERIFIED`):** `UnifiedWatcher.dispatch_step` tự xác định `is_live_session` từ `AuthorityStore` (`permit['mode'] == LIVE_BOUNDED` hoặc `live_authorized is True`), từ chối generic callback (`OPERATIONAL_DISPATCH_BYPASS_FORBIDDEN`) ngay cả khi caller truyền `operational_mode=False`.

## 2. Điều Kiện Chặn Trước LIVE Activation (Giữ Tắt Có Chủ Đích)
- `LIVE_AGENTAPI_DISPATCH_DISABLED`: `AgentAPIDispatchAdapter` mặc định `allow_live_dispatch=False`.
- `PRODUCTION_ACTIVATION_DISABLED:LEGACY_HALT_DISPOSITION_REQUIRED`: Yêu cầu `RuntimeCutoverEvidence` đã phê duyệt.
- `LIVE_PERMIT_ISSUANCE_DISABLED`: `AuthorityStore.activate_permit(..., allow_rehearsal=False)` mặc định vẫn chặn khi không có `authority_bundle` hợp lệ.
