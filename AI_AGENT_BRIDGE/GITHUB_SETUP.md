# GITHUB_SETUP.md - minimal-privilege GitHub connection (for the Owner, AB1.2 prerequisite)

> AB1.1 did **not** create any repository, token, label, automation, sidecar or MCP server. Everything below is for the Owner to do deliberately, after ChatGPT's independent review.

## 1. Repository
* Create **one new private repository** dedicated to the Bridge (e.g. `<owner>/ai-agent-bridge-queue`). No other collaborators, no project code, no secrets, Actions disabled, no deploy keys, no webhooks.
* Create labels exactly: `bridge:queued`, `bridge:running`, `bridge:awaiting-supervisor`, `bridge:failed`.
* Record the exact `owner/name` in your **local** copy of the config (`repository.allowed`).

## 2. Identities
* `allowed_issue_authors`: the GitHub login(s) that ChatGPT's connector will act as (verify by creating a harmless issue first and reading the author login).
* `bridge_github_login`: the login the bridge's token posts comments as (prevents marker suppression).

## 3. Antigravity-side token (Fine-grained PAT) - least privilege
* Resource owner: you. **Only select repositories** -> the single Bridge repo.
* Repository permissions: **Issues: Read and write**; **Metadata: Read-only** (automatic). Nothing else (no Contents, Actions, Workflows, Pull requests, Administration).
* Expiration: 30 days. Do not use a classic PAT. Do not reuse a personal full-access token.
* Store it ONLY as a user environment variable `BRIDGE_GITHUB_TOKEN` (or whatever `auth.token_env_var` names). Never paste it into chat, config, issues, command arguments or this folder.

## 4. ChatGPT side
* Verify, with a harmless issue + comment, that ChatGPT's GitHub tool can **write** to this private repo (AB0/AB1 noted this is unverified). If it can only read, issue creation must stay manual (Owner creates the issue from ChatGPT's text) - still no copy-paste of results, since results come back as comments.
* ChatGPT should not be given the Antigravity token. It needs no Antigravity credentials at all.
* Whether a ChatGPT Scheduled Task/Work trigger can fire on a new comment is **untested**; assume you will say "check AB1-PING-001" until proven.

## 5. Local config (copy, then edit the copy, never commit)
`config/bridge.config.example.json` -> `config/bridge.local.json`:
```
"mode": "live"                       (still also needs BRIDGE_ALLOW_LIVE=1)
"repository.allowed": "<owner>/<repo>"
"allowed_issue_authors": ["<login>"]
"bridge_github_login": "<bot login>"
"agentapi.enabled": true
"agentapi.executable": "<Owner-verified path to agentapi / language_server agentapi>"
```
The live gate (`python -m agent_bridge poll`) prints every unmet condition; in AB1.1 it always ends BLOCKED.

## 6. Revoke
Delete the PAT in GitHub settings; unset the env var; delete the repo if no longer needed.
