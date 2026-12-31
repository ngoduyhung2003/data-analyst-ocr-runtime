# OPERATIONAL ENTRYPOINT MAP — `AB84D_D36C3B_FINAL_RUNTIME_V1`

1. **`operational_authority.py`**:
   - `record_durable_consent_issuance(...)`: Ghi bằng chứng cấp permit vào bảng `consent_issuances` trong `IndependentAnchor` SQLite DB.
   - `verify_operational_authority_bundle(...)`: Cổng xác minh duy nhất dùng chung cho `AuthorityStore`, `OperationalHTTPSWire`, và `AgentAPIDispatchAdapter` trên cả 2 tiến trình Controller và Watcher.
2. **`platform_host_attestation.py`**:
   - `IndependentPlatformPins`, `PlatformHostEvidence`, `verify_platform_host_evidence(...)`: Thực thi `OWNER_APPROVED_COOPERATIVE_OS_PILOT` (xác minh host SHA-256, PID/creation time, entrypoint, Sidecar/Project UUID, workspace, exact grants, physical `watch.lock == BUSY`, freshness `<= 15s`; giữ `cryptographic_host_attestation_verified = False`).
3. **`owner_permit_issuer.py`**:
   - `verify_multiprocess_watcher_lease(...)`: Xác minh Watcher lease đa tiến trình (`pid != os.getpid()`, DB record, OS process identity, physical `watch.lock == BUSY`, freshness).
   - `verify_windows_foreground_owner_console(...)`: Xác minh console foreground + pin `expected_owner_account`.
   - `issue_independent_live_permit(...)`: Cấp permit `LIVE_BOUNDED` và ghi durable vào `IndependentAnchor`.
4. **`operational_https_transport.py`**:
   - `OperationalHTTPSWire`: Tích hợp duy nhất qua `UnifiedMeteredTransport`, pin `api.github.com:443` + `BASE`, chặn `SYNTHETIC_PAT` và rehearsal permit, xác minh `OperationalAuthorityBundle` qua `store.anchor` trước `operational_wire_claims`.
5. **`operational_dispatch.py`**:
   - `AgentAPIDispatchAdapter`: Tích hợp qua `UnifiedWatcher.dispatch_step` (cố định `agentapi new-conversation --model=flash`, lọc sạch PAT/secret khỏi env, mặc định `allow_live_dispatch=False`).
6. **`final_runtime_entrypoints.py`**:
   - `run_operational_controller(...)` và `run_operational_watcher(...)`.
