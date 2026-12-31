# EXTERNAL DATA ALLOWLIST & BUDGET — OPERATIONAL LAUNCH CLOSURE R01

## 1. Private Repository Scope
- **Allowed Repository:** `ngoduyhung2003/ai-agent-bridge-queue` (repository_id `1476547815`, private)
- **Allowed Endpoints:** GitHub REST API v3 Issues & Issue Comments on the pinned repository only, exclusively via `UnifiedMeteredTransport` + `OperationalHTTPSWire`.

## 2. Allowed Outbound Payload Fields (echo_ping A → B)
- Synthetic `echo_ping` task JSON (`task_id`, `step`, `nonce`, `protocol: echo_ping`, harmless synthetic echo payload).
- Fixed-slot `echo_ping` result JSON (`task_id`, `nonce`, `status`, `result_digest` / echo output).
- **STRICTLY FORBIDDEN:** GitHub PATs, `ANTIGRAVITY_CSRF_TOKEN`, `ANTIGRAVITY_LS_ADDRESS`, raw environment dumps, private source code, unrelated workspace files, or PII.

## 3. Hard Execution Budget (Future LIVE_BOUNDED Pilot)
| Resource | Hard Limit |
| :--- | :---: |
| `LIVE_BOUNDED` sessions | `1` |
| GitHub `GET` requests | `≤ 32` |
| GitHub Issue `POST` | `≤ 2` (Steps A & B) |
| GitHub Result Comment `POST` | `≤ 2` (Steps A & B) |
| `AgentAPI` (`--model=flash`) dispatch | `≤ 2` (Steps A & B) |
| Automatic Retry | `0` (fail-closed `HALT_RECONCILE_REQUIRED`) |

## 4. Cost & Quota Status
- **Model:** `--model=flash` (Gemini Flash via Antigravity `agentapi new-conversation --model=flash`).
- **Billing:** Covered under existing signed-in Google AI Pro subscription; **0 additional API billing** (no external paid API key configured or invoked).
