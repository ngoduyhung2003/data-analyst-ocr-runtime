# OPERATIONAL ENTRYPOINT MAP — `AB84D-D36C3B-OPERATIONAL-INTEGRATION-01`

## 1. Operational HTTPS Transport (`operational_https_transport.py`)
- **`ProductionActivationGate`**: Cổng kích hoạt production bắt buộc 3 điều kiện (`platform_host_attestation_verified`, `runtime_cutover_verified`, `owner_live_approval_verified`). Mặc định đều `False` → fail-closed `PRODUCTION_ACTIVATION_DISABLED:*`.
- **`OperationalHTTPSWire`**: Tích hợp duy nhất qua `UnifiedMeteredTransport` (`unified_live_candidate.py:1483, 1544`).
  - Pin cứng `https://api.github.com:443` và `BASE` (`validate_operational_route`).
  - Từ chối `SYNTHETIC_PAT` (`SYNTHETIC_CREDENTIAL_FORBIDDEN_IN_OPERATIONAL`).
  - Từ chối `REHEARSAL_BOUNDED_ONLY` permit (`REHEARSAL_PERMIT_FORBIDDEN_IN_OPERATIONAL`).
  - Ghi nhận durable claim once-only vào `operational_wire_claims(seq)` trong `AttemptJournal` trước khi mở socket; không retry sau uncertain side effect.

## 2. Independent Owner Permit Issuance (`owner_permit_issuer.py`)
- **`verify_windows_foreground_owner_console()`**: Kiểm tra native Windows TTY, `GetConsoleMode`, `ProcessIdToSessionId > 0`, `GetForegroundWindow() == GetConsoleWindow()`, và `GetUserNameW` (không nhận injected verifier).
- **`issue_independent_live_permit(...)`**:
  - Chặn `auto_approve=True`, `account_checker` injected, `rehearsal_receipt`, `source_kind != 'WINDOWS_FOREGROUND_CONSOLE'`, và biến môi trường cấm (`AB84D_AUTO_APPROVE`, `AB84D_LIVE_CONSENT`, `AB84D_PERMIT_IMPORT`, `AB84D_SYNTHETIC_CONSENT`).
  - Xác minh `AuthorityStore` + `IndependentAnchor` + cả 2 active leases (`controller`, `watcher`) + `ProductionActivationGate`.
  - Kích hoạt qua `AuthorityStore.activate_permit(..., allow_rehearsal=False, live_activation_gate=gate)`.
