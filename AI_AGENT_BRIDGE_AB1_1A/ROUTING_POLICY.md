# Model Routing Policy (PLANNED_UNVERIFIED)

Source of truth: [config/routing_policy.json](config/routing_policy.json). These are **intended** selection rules.

| task_type | Default (logical) | Allowed override via `model_preference` |
|---|---|---|
| research | Gemini Neon | Claude Sonnet |
| code | Claude Sonnet | Claude Opus |
| review (complex verification) | Claude Opus | Claude Sonnet |
| general (routine operations) | Gemini Hydrogen | - |
| echo_ping | Gemini Hydrogen | - |

ChatGPT is the Master Supervisor and is **not** an execution target.

## What is deliberately NOT assumed

* Every model has `agentapi_model: null`, `verified: false`. **No model ID or API mapping is guessed.**
* An unverified entry is never passed to agentapi: no `--model=` flag is emitted (test `test_no_unverified_model_id_ever_emitted`). The agent therefore runs on whatever model the Antigravity app has selected; the routing decision is recorded in the audit log/state and written into the staged task file as an *advisory* `logical_model`.
* Known from `agentapi new-conversation --help` (AB0): tier aliases `flash_lite|flash|pro`, arbitrary model IDs, and `--profile`. How "Gemini Neon/Hydrogen" or "Claude Sonnet/Opus" map to those is **unverified**. Owner/ChatGPT must verify before setting `verified: true` + `agentapi_model`.
* `model_actual` in results is agent self-reported and unverified; `null` means not observed.

## Rules
* `model_preference` containing `turbo` is rejected; policy files containing a `turbo` model fail to load.
* A preference is honoured only if it equals the default or is in the type's `allowed_overrides`; otherwise it is ignored (logged as `preference_ignored_not_allowed_for_task_type`).
* A model cannot be marked verified without an `agentapi_model`.
