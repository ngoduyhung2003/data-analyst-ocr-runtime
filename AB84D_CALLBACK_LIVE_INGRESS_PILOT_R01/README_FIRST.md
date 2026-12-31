# AB84D Callback Live Ingress Pilot R01

- **Task ID**: `AB84D-CALLBACK-LIVE-INGRESS-PILOT-R01`
- **Checkpoint**: `D3.6c3b`
- **Milestone**: `8 — Autonomous Supervisor`
- **Authorization**: `ISOLATED_OFFLINE_IMPLEMENTATION_AND_READ_ONLY_PREFLIGHT` (`LIVE_AUTHORIZATION=DISABLED`)
- **Classification**: `PASS_ISOLATED`

## 1. Transport Capability Matrix (Read-Only Preflight)

| Capability | Verified Status | Evidence |
| --- | --- | --- |
| Synchronized OneDrive Personal Dir | **PRESENT** | `C:\Users\Asus-FPT\OneDrive` (`OneDriveConsumer`, `ngoduyhung2003@gmail.com`); distinct from university tenant `OneDrive - The University of Technology` |
| Windows `OneDrive.exe` Process | **RUNNING** | PIDs `5648`, `29972` (`C:\Users\Asus-FPT\AppData\Local\Microsoft\OneDrive\OneDrive.exe`) |
| Cloud Upload / Web Readback | **PASS_SCOPED (Historical)** | Verified in `AB84D-LIVE-CALLBACK-TRANSPORT-PILOT-R01` (`PASS_LIVE_TRANSPORT_SCOPED`); browser/Supervisor readback confirmed exact SHA-256 from OneDrive Web Cloud |
| Local Sync vs Cloud Availability | **CANNOT DISTINGUISH LOCALLY** | Local write to `C:\Users\Asus-FPT\OneDrive` proves only local staging, NOT remote Cloud commit; confirmed Cloud availability requires independent Cloud-side readback |
| Native Push Trigger | **UNAVAILABLE** | No OS-to-Supervisor webhook with existing permissions; requires deterministic poll + file-size stability + sidecar pair verification |

## 2. Ingress Architecture

```text
Publisher R01 (publish_r04_session_callback.py)
  -> Transport Outbox Fixture (<task_id>.callback.json + <task_id>.sha256 LF 0x0A)
  -> CallbackIngressReceiver (callback_ingress_receiver.py):
       1. detect_callback_files() (sorted, canonical non-symlink path)
       2. _wait_for_stable_size() (consecutive probes, non-zero)
       3. Sidecar format + independent byte SHA-256 + JSON/schema/task_id/result_sha256 validation
       4. ingress.db atomic BEGIN IMMEDIATE reservation (UNIQUE task_id, callback_id, envelope_sha256)
       5. Unmodified SupervisorCallbackAdapter R02.2.1 (submit/recover -> readback -> idempotent ACK -> HWM)
       6. ingress.db atomic transition to INGESTED_ACKED + ingress_journal
```

## 3. Test Verification
- `test_callback_ingress_receiver.py`: **11/11 PASS** (covering all 13 required scenarios, including 6-process concurrent ingestion, crash-after-reserve, crash-after-adapter-ACK, process restart recovery, and zero Worker re-execution), `EXIT_CODE=0`.
