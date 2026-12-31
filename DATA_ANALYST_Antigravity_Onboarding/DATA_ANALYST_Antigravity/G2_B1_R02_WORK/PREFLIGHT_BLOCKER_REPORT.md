# G2_B1_ADAPTER_R02 — Preflight / Blocker report (16/12/2026)

Status: BLOCKED_NODE_RUNTIME (implementation not started; no PASS claimed)

## Verified (real commands, local, read-only)
- Input ZIP SHA-256 = bca49f2fa1c3dda7a4795427ffb49c8ced46f8af5db8f5df0d29a67abcf94322 (MATCH), 14774 bytes.
- ZIP CRC: Python zipfile.testzip() = None (all 4 entries OK).
- Entries / CRC32: design R02 (d0091dc2), baseline core (9b31dadd), README_FIRST (139add40), SHA256SUMS (eaa58ca9).
- Manifest SHA256SUMS.txt: design md, README_FIRST.md, baseline core .gs all MATCH extracted files.
- Baseline core: 246 lines, SHA-256 0fd9df13...82928ed (matches README_FIRST excerpt hash).
- Extracted copy (inputs unchanged): G2_B1_R02_WORK/input/
- Design R02 and baseline core fully read.

## Blocker
- Node.js is NOT available: `node` not on PATH, `where.exe node` empty, no nodejs in Program Files / nvm / Volta / fnm / scoop / chocolatey / npm.
- Only Python 3.15.2 exists. The baseline core is Apps Script JS (ES2018+ syntax) and design section 8 mandates Node.js tests; Python cannot execute it.
- AGENTS.md forbids installing software, so Node was not installed. Per rule, no tests were written-and-claimed; no results fabricated.

## Not done
Adapter code, diff, tests A–G, regression matrix, candidate ZIP: not produced.

## Decision needed
Provide Node.js (LTS, offline, any >=18) — either install it yourself or authorize install and give path/version — then rerun this task. Estimated: no network use by tests, 0 USD.
