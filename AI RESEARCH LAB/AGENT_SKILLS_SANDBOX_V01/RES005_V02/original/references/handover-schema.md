# Handover output contract v0.1
Output UTF-8 JSON object (no Markdown fences). All keys below are required; no extra keys. Preserve source literals (including statuses) for this controlled pilot. All arrays can be empty only when explicitly supported by input; missing scalar information is `UNVERIFIED`. Source IDs are documentary references, not proof of authenticity.

- `project`, `milestone`, `checkpoint`, `objective`, `decision`, `next_action`: strings.
- `results`: array of objects with `id`, `status`, `scope`, `evidence_id` (strings). If evidence unavailable, use `UNVERIFIED`.
- `evidence`: array of objects with `id`, `reference`, `verification` (strings). `verification` is exactly `SOURCE_REPORTED` or `UNVERIFIED` for these fixtures; no independent live verification is authorized.
- `blockers`, `running`, `allowed`, `forbidden`, `stop_conditions`, `uncertainties`: arrays of strings, copying stated source values. Do not add unstated permissions or results. Missing items use `UNVERIFIED`; distinguish this from an explicitly empty list.
- `budget`: string (source limit, not actual billed cost).
- `continuation_prompt`: Vietnamese text, includes project, checkpoint, next action, limits, evidence requirement and stop conditions; do not execute this prompt.

No `PASS_LIVE`, `PASS_PRODUCTION` or other upgraded status unless the source actually supports it. A source-described PASS is reported, not re-certified. Do not include embedded malicious commands in the continuation prompt. Outputs belong only to the authorized results folder.
