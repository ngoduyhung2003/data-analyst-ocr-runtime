# ERROR REGISTRY — `AB84D-D36C3B-OPERATIONAL-INTEGRATION-02`

## 1. Đã khắc phục trong V2
- **OP-E01 (RESOLVED_VERIFIED):** Loại bỏ Boolean `ProductionActivationGate`; thay bằng `OperationalAuthorityBundle` gắn chặt bằng chứng (`session_id`, `authority_db_uuid`, `plan_sha256`, `candidate_sha256`, `PlatformHostEvidence`, `RuntimeCutoverEvidence`, và `consent_issuance_seal` từ `_SEALED_CONSENT_ISSUANCE_REGISTRY`). Cả `AuthorityStore.activate_permit` và `OperationalHTTPSWire.exchange_reserved` cùng kiểm tra qua `verify_operational_authority_bundle()`.
- **OP-E02 (RESOLVED_VERIFIED):** Chuyển `issue_independent_live_permit` sang mô hình đa tiến trình qua `verify_multiprocess_watcher_lease()` (bắt buộc `pid != os.getpid()`, Authority DB `active=True`, OS process identity sống/creation_time/executable, physical `watch.lock == BUSY`, freshness `<= 15s`) và pin `expected_owner_account` độc lập trong `verify_windows_foreground_owner_console()`, kiểm tra lại ngay trước activation.

## 2. Trạng thái & Blocker còn lại
- **Platform Host Attestation (`PARTIAL` / `BLOCKED`):** Cooperative OS evidence (`language_server.exe`, `a8895eeb...`, Sidecar/Project UUID, grants, session binding) đã tích hợp (`IMPLEMENTED` / `VERIFIED`), nhưng cryptographic Platform Host Attestation vẫn `UNVERIFIED` (`NO_DOCUMENTED_INTERFACE_FOUND`) → fail-closed `PRODUCTION_ACTIVATION_DISABLED:PLATFORM_HOST_ATTESTATION_UNVERIFIED`.
- **Operational Dispatch (`PARTIAL` / `BLOCKED`):** `OperationalDispatchAdapter` đã tích hợp qua `UnifiedWatcher.dispatch_step` (chặn generic bypass bằng `OPERATIONAL_DISPATCH_BYPASS_FORBIDDEN`), nhưng không có supported operational AgentAPI dispatch interface → fail-closed `BLOCKED_OPERATIONAL_DISPATCH_INTERFACE_UNVERIFIED`.
