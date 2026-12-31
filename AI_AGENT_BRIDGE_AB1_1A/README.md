# AI Agent Bridge - AB1.1 Core (offline)

Status: **PASS_ISOLATED** (mock-tested only). **Not connected** to ChatGPT, GitHub or a real Antigravity conversation. Python standard library only; no Docker/Git/gh/Node/SDK; no network access performed.

```
ChatGPT -> [GitHub private repo Issue] -> Bridge (poll) -> agentapi new-conversation -> agent writes outbox/<id>.result.json
        <- [Issue comment, labels]     <- Bridge validates + publishes (idempotent)
```

## Layout
| Path | Purpose |
|---|---|
| `agent_bridge/protocol.py` | Message Protocol 1.0 parsing/schema ([PROTOCOL.md](PROTOCOL.md)) |
| `agent_bridge/validator.py` | Sender/author/project/expiry/scope/injection checks |
| `agent_bridge/github_client.py` | REST client bound to one repo; `EnvTokenProvider` auth interface |
| `agent_bridge/queue_publisher.py` | Task Queue Reader + Result Publisher |
| `agent_bridge/state.py` | Local State Store (atomic, backup, lock, dedupe) |
| `agent_bridge/agentapi_adapter.py` | Safe argv builder, inbox staging, runners (dry-run default) |
| `agent_bridge/collector.py` | Validates agent result files |
| `agent_bridge/routing.py` + `config/routing_policy.json` | Model Routing Policy ([ROUTING_POLICY.md](ROUTING_POLICY.md)) |
| `agent_bridge/approval.py` | Approval Gate (Owner-local) |
| `agent_bridge/audit.py`, `redact.py` | Redacted hash-chained audit log |
| `agent_bridge/bridge.py` | `run_once` orchestration |
| `agent_bridge/mocks.py`, `scenario.py` | Offline fakes + AB1-PING-001 |
| `config/bridge.config.example.json` | Sample config, **no secrets**, repo `null`, mode `offline` |
| `tests/test_bridge.py` | 91 tests ([TEST_REPORT.md](TEST_REPORT.md)) |
| `AGENT_RULES.md` | Fixed rules for the executing agent |
| [SECURITY.md](SECURITY.md), [GITHUB_SETUP.md](GITHUB_SETUP.md), [ACCEPTANCE_AB1_2.md](ACCEPTANCE_AB1_2.md) | Security model, least-privilege GitHub setup, AB1.2 criteria |

## Commands (all offline)
```
python tools/run_tests.py                 # full suite -> reports/test_results.json
python -m agent_bridge.scenario           # AB1-PING-001 Echo Nonce with mocks
python -m agent_bridge validate-task examples/<file>.json --author <login>
python -m agent_bridge approve <task_id> --by <you>   # Owner-local approval
python -m agent_bridge audit-verify
python -m agent_bridge poll               # LIVE path: always BLOCKED in AB1.1
python tools/gen_sha256.py [--verify]     # SHA256SUMS.txt
```

## How a pass works (`Bridge.run_once`)
recover interrupted dispatches -> publish any unpublished results -> collect agent results from `outbox/` -> read `bridge:queued` issues, validate, dedupe, gate -> dispatch ready tasks (the **only** place agentapi is called; never when nothing is ready). Run it manually or from a future scheduler; it is idempotent.

## Safety defaults
Live mode needs ALL of: `mode=live`, `BRIDGE_ALLOW_LIVE=1`, Owner-set `repository.allowed`, token env var, `agentapi.enabled`, non-empty `allowed_issue_authors`. None are set. The code never reads session tokens, cookies or the CSRF token, and never creates repos, credentials, automations, sidecars or MCP servers.

## Limits
See "Known residual risks" in SECURITY.md and "What was NOT tested" in TEST_REPORT.md. Routing is advisory: no model-ID mapping is verified, so no `--model` is passed.
